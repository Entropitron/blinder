#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MoCapAnything / GVHMR / SAM-3D-Body provider adapter. Protocol v1.

MoCapAnythingV2 is MIT. GVHMR is noncommercial. This script does not import
those models, vendor their source, or download weights. The host points the
adapter at an HTTP endpoint or at a user-installed CLI. Paths come from
``--config`` or the environment, never from the request.

Stub mode writes a biped or quadruped BVH for video, or pose.json with joints
and keypoints for a still image. CI uses stub mode. A missing backend without
stub writes error.json and exits nonzero.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

PROVIDER = "mocap_anything"
TASKS = ("video_to_motion", "image_pose")
OUTPUTS = ("motion",)
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SKELETON_EXTS = {".bvh", ".json"}
BACKENDS = ("mocap_anything", "gvhmr", "sam3d")
DEFAULT_CONFIG = Path("/etc/blinder/mocap_anything.json")
HTTP_TIMEOUT_S = 3600
DEFAULT_FPS = 30.0
DEFAULT_FRAMES = 16

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "fps": {
            "type": "number",
            "exclusiveMinimum": 0,
            "default": DEFAULT_FPS,
            "description": "Motion sample rate. Default 30.",
        },
        "seed": {
            "type": "integer",
            "description": "Optional generation seed forwarded to the backend.",
        },
        "backend": {
            "type": "string",
            "enum": list(BACKENDS),
            "description": "Host backend: mocap_anything, gvhmr, or sam3d. The adapter does not vendor any of them.",
        },
        "import_motion": {
            "type": "boolean",
            "default": True,
            "description": "When true, a later job-status import can ingest the motion.",
        },
        "target": {
            "type": "string",
            "description": "Optional armature name for a later import.",
        },
        "foot_lock": {
            "type": "boolean",
            "default": True,
            "description": "Forwarded for a later video_motion ingest.",
        },
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_MOCAP_ANYTHING_URL",
    "command": "BLINDER_MOCAP_ANYTHING_CMD",
    "directory": "BLINDER_MOCAP_ANYTHING_DIR",
    "python": "BLINDER_MOCAP_ANYTHING_PYTHON",
    "stub": "BLINDER_MOCAP_ANYTHING_STUB",
}

_BIPED = (
    ("Hips", None, (0.0, 0.9, 0.0), True),
    ("Spine", "Hips", (0.0, 0.12, 0.0), False),
    ("Neck", "Spine", (0.0, 0.18, 0.0), False),
    ("Head", "Neck", (0.0, 0.12, 0.0), False),
    ("LeftArm", "Spine", (0.18, 0.12, 0.0), False),
    ("LeftForeArm", "LeftArm", (0.25, 0.0, 0.0), False),
    ("LeftHand", "LeftForeArm", (0.22, 0.0, 0.0), False),
    ("RightArm", "Spine", (-0.18, 0.12, 0.0), False),
    ("RightForeArm", "RightArm", (-0.25, 0.0, 0.0), False),
    ("RightHand", "RightForeArm", (-0.22, 0.0, 0.0), False),
    ("LeftUpLeg", "Hips", (0.1, -0.1, 0.0), False),
    ("LeftLeg", "LeftUpLeg", (0.0, -0.4, 0.0), False),
    ("LeftFoot", "LeftLeg", (0.0, -0.4, 0.0), False),
    ("RightUpLeg", "Hips", (-0.1, -0.1, 0.0), False),
    ("RightLeg", "RightUpLeg", (0.0, -0.4, 0.0), False),
    ("RightFoot", "RightLeg", (0.0, -0.4, 0.0), False),
)

_QUADRUPED = (
    ("Hips", None, (0.0, 0.55, 0.0), True),
    ("Spine", "Hips", (0.0, 0.08, 0.18), False),
    ("Neck", "Spine", (0.0, 0.1, 0.16), False),
    ("Head", "Neck", (0.0, 0.06, 0.12), False),
    ("Tail", "Hips", (0.0, 0.04, -0.22), False),
    ("FrontLeftUpper", "Spine", (0.1, -0.08, 0.12), False),
    ("FrontLeftLower", "FrontLeftUpper", (0.0, -0.22, 0.0), False),
    ("FrontLeftPaw", "FrontLeftLower", (0.0, -0.18, 0.0), False),
    ("FrontRightUpper", "Spine", (-0.1, -0.08, 0.12), False),
    ("FrontRightLower", "FrontRightUpper", (0.0, -0.22, 0.0), False),
    ("FrontRightPaw", "FrontRightLower", (0.0, -0.18, 0.0), False),
    ("BackLeftUpper", "Hips", (0.1, -0.08, -0.08), False),
    ("BackLeftLower", "BackLeftUpper", (0.0, -0.22, 0.0), False),
    ("BackLeftPaw", "BackLeftLower", (0.0, -0.18, 0.0), False),
    ("BackRightUpper", "Hips", (-0.1, -0.08, -0.08), False),
    ("BackRightLower", "BackRightUpper", (0.0, -0.22, 0.0), False),
    ("BackRightPaw", "BackRightLower", (0.0, -0.18, 0.0), False),
)

_QUAD_HINTS = ("dog", "horse", "quad", "wolf", "cat", "paw", "hoof")
_QUAD_JOINTS = (
    "frontleft",
    "frontright",
    "backleft",
    "backright",
    "paw",
    "hoof",
    "tail",
)


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "MoCapAnything provider failed"
    try:
        Path("error.json").write_text(json.dumps({"error": text}) + "\n", encoding="utf-8")
    except OSError:
        pass
    print(text, file=sys.stderr, flush=True)
    raise SystemExit(2)


def progress(fraction: float, stage: str) -> None:
    Path("progress.json").write_text(
        json.dumps({"fraction": float(fraction), "stage": stage}),
        encoding="utf-8",
    )


def parse_cli(argv: list[str]) -> tuple[Path | None, bool]:
    config_path = None
    print_registry = False
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--print-registry":
            print_registry = True
            index += 1
            continue
        if item == "--config":
            if index + 1 >= len(argv) or not argv[index + 1] or argv[index + 1].startswith("--"):
                fail("--config requires a JSON file path")
            config_path = Path(argv[index + 1])
            index += 2
            continue
        fail(f"Unknown argument {item!r}. Expected --config <path.json> or --print-registry.")
    return config_path, print_registry


def _env_value(name: str) -> str | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    text = raw.strip()
    return text or None


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_config(path: Path | None) -> dict:
    if path is None:
        return {}
    if not path.is_file():
        fail(f"Config file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"Config file is not JSON: {path} ({exc})")
    if not isinstance(payload, dict):
        fail("Config file must be a JSON object")
    unknown = sorted(set(payload) - set(_CONFIG_KEYS))
    if unknown:
        fail(
            "Unknown config keys "
            + ", ".join(unknown)
            + ". Expected "
            + ", ".join(sorted(_CONFIG_KEYS))
            + "."
        )
    loaded: dict = {}
    for key in _CONFIG_KEYS:
        if key not in payload or payload[key] is None:
            continue
        value = payload[key]
        if key == "stub":
            if isinstance(value, bool):
                loaded[key] = value
                continue
            if isinstance(value, str) and value.strip():
                loaded[key] = _truthy(value)
                continue
            fail("Config key 'stub' must be a boolean")
        if not isinstance(value, str) or not value.strip():
            fail(f"Config key {key!r} must be a non-empty string")
        loaded[key] = value.strip()
    return loaded


def settings_from(config_path: Path | None) -> dict:
    if config_path is None:
        env_config = _env_value("BLINDER_MOCAP_ANYTHING_CONFIG")
        if env_config:
            config_path = Path(env_config)
        elif DEFAULT_CONFIG.is_file():
            config_path = DEFAULT_CONFIG
    file_cfg = load_config(config_path)
    resolved: dict = {"stub": False}
    for key, env_name in _CONFIG_KEYS.items():
        env_value = _env_value(env_name)
        if env_value is not None:
            resolved[key] = _truthy(env_value) if key == "stub" else env_value
        elif key in file_cfg:
            resolved[key] = file_cfg[key]
    return resolved


def _missing_backend_message(detail: str) -> str:
    return (
        "MoCapAnything is not configured for Blinder. "
        + detail
        + " Set BLINDER_MOCAP_ANYTHING_URL to an HTTP endpoint, or set "
        "BLINDER_MOCAP_ANYTHING_CMD or BLINDER_MOCAP_ANYTHING_DIR to a "
        "user-installed CLI. Set BLINDER_MOCAP_ANYTHING_STUB=1 for the offline "
        "stub. Blinder does not download MoCapAnything, GVHMR, SAM-3D-Body, or "
        "their weights. See MOCAP_ANYTHING.md."
    )


def _command_argv(settings: dict) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        fail(f"BLINDER_MOCAP_ANYTHING_CMD is not a valid command ({exc})")
    if not parts:
        fail("BLINDER_MOCAP_ANYTHING_CMD is empty")
    return parts


def _dir_script(root: Path) -> Path | None:
    for name in ("infer.py", "demo.py", "mocap_anything.py", "run.py"):
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def install_error(settings: dict) -> str | None:
    if settings.get("stub"):
        return None
    url = settings.get("url")
    if url:
        if not (url.startswith("http://") or url.startswith("https://")):
            return (
                "BLINDER_MOCAP_ANYTHING_URL must be an http or https URL. "
                f"Got {url!r}. See MOCAP_ANYTHING.md."
            )
        return None
    command = _command_argv(settings)
    directory = settings.get("directory")
    if command is None and not directory:
        return _missing_backend_message("No HTTP URL and no CLI path are set.")
    if command is not None:
        executable = Path(command[0])
        if executable.is_absolute() or len(executable.parts) > 1:
            if not executable.is_file():
                return _missing_backend_message(
                    f"BLINDER_MOCAP_ANYTHING_CMD does not exist ({command[0]})."
                )
        elif shutil.which(command[0]) is None:
            return _missing_backend_message(
                f"BLINDER_MOCAP_ANYTHING_CMD is not on PATH ({command[0]})."
            )
        return None
    root = Path(directory)
    if not root.is_dir():
        return _missing_backend_message(
            f"BLINDER_MOCAP_ANYTHING_DIR is not a directory ({directory})."
        )
    if _dir_script(root) is None:
        return _missing_backend_message(
            "BLINDER_MOCAP_ANYTHING_DIR has no infer.py, demo.py, "
            f"mocap_anything.py, or run.py ({directory})."
        )
    python = settings.get("python")
    if python:
        executable = Path(python)
        if not executable.is_file() and shutil.which(python) is None:
            return _missing_backend_message(
                f"BLINDER_MOCAP_ANYTHING_PYTHON is not a file ({python})."
            )
    return None


def registry_document(config_path: Path | None = None) -> dict:
    cache = os.environ.get("BLINDER_PROVIDER_CACHE", "/var/tmp/blinder-provider-cache")
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path)])
    stub = _truthy(os.environ.get("BLINDER_MOCAP_ANYTHING_STUB", ""))
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            PROVIDER: {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": list(OUTPUTS),
                "deterministic": bool(stub),
                "timeout_s": 3600,
                "hardware": "cpu" if stub else "cuda",
                "parameters": PARAMETER_SCHEMA,
            }
        },
    }


def read_request() -> dict:
    path = Path("request.json")
    if not path.is_file():
        fail("request.json is missing")
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"request.json is not JSON ({exc})")
    if not isinstance(request, dict) or request.get("version") != 1:
        fail("Expected provider request version 1")
    task = request.get("task")
    if task not in TASKS:
        fail(f"Unknown task {task!r}")
    parameters = request.get("parameters") or {}
    if not isinstance(parameters, dict):
        fail("parameters must be an object")
    unknown = sorted(set(parameters) - set(PARAMETER_SCHEMA["properties"]))
    if unknown:
        fail("Unknown parameters: " + ", ".join(unknown))
    inputs = request.get("inputs") or []
    if not isinstance(inputs, list) or not inputs:
        fail("At least one input file is required")
    paths = []
    for item in inputs:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            fail("Each input must be an object with a path")
        source = Path(item["path"])
        if not source.is_file():
            fail(f"Input is not a file: {source}")
        paths.append(source)
    request["_paths"] = paths
    request["_parameters"] = parameters
    return request


def _classify(task: str, paths: list[Path]) -> tuple[Path, Path | None]:
    if task == "image_pose":
        images = [path for path in paths if path.suffix.lower() in IMAGE_EXTS]
        unknown = [path for path in paths if path.suffix.lower() not in IMAGE_EXTS]
        if unknown:
            fail(
                "Unsupported input "
                + ", ".join(path.name for path in unknown)
                + ". image_pose needs one image (.png, .jpg, .jpeg, or .webp)."
            )
        if len(images) != 1:
            fail("image_pose needs one image.")
        return images[0], None
    videos = [path for path in paths if path.suffix.lower() in VIDEO_EXTS]
    skeletons = [path for path in paths if path.suffix.lower() in SKELETON_EXTS]
    unknown = [
        path for path in paths
        if path.suffix.lower() not in VIDEO_EXTS | SKELETON_EXTS
    ]
    if unknown:
        fail(
            "Unsupported input "
            + ", ".join(path.name for path in unknown)
            + ". video_to_motion needs one video and an optional .bvh or .json skeleton."
        )
    if len(videos) != 1:
        fail("video_to_motion needs one video.")
    if len(skeletons) > 1:
        fail("Pass at most one skeleton (.bvh or .json).")
    return videos[0], (skeletons[0] if skeletons else None)


def _resolved_parameters(parameters: dict) -> dict:
    fps = parameters.get("fps", DEFAULT_FPS)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or fps <= 0:
        fail("fps must be a positive number")
    resolved = {
        "fps": float(fps),
        "import_motion": parameters.get("import_motion", True),
        "foot_lock": parameters.get("foot_lock", True),
        "backend": parameters.get("backend", "mocap_anything"),
    }
    if not isinstance(resolved["import_motion"], bool):
        fail("import_motion must be a boolean")
    if not isinstance(resolved["foot_lock"], bool):
        fail("foot_lock must be a boolean")
    if resolved["backend"] not in BACKENDS:
        fail("backend must be mocap_anything, gvhmr, or sam3d")
    if "seed" in parameters:
        seed = parameters["seed"]
        if isinstance(seed, bool) or not isinstance(seed, int):
            fail("seed must be an integer")
        resolved["seed"] = seed
    if "target" in parameters:
        target = parameters["target"]
        if not isinstance(target, str) or not target:
            fail("target must be a nonempty string")
        resolved["target"] = target
    return resolved


def _fold(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _skeleton_joint_names(path: Path) -> list[str]:
    if path.suffix.lower() == ".json":
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return []
        names: list[str] = []
        if isinstance(document, dict):
            joints = document.get("joints")
            if isinstance(joints, dict):
                names.extend(str(key) for key in joints)
            elif isinstance(joints, list):
                for item in joints:
                    if isinstance(item, dict) and isinstance(item.get("name"), str):
                        names.append(item["name"])
                    elif isinstance(item, str):
                        names.append(item)
            parents = document.get("parents")
            if isinstance(parents, dict):
                names.extend(str(key) for key in parents)
        return names
    text = path.read_text(encoding="utf-8", errors="replace")
    names = []
    tokens = text.replace("\r", "\n").split()
    index = 0
    while index < len(tokens):
        if tokens[index] in ("ROOT", "JOINT") and index + 1 < len(tokens):
            names.append(tokens[index + 1])
            index += 2
            continue
        index += 1
    return names


def _wants_quadruped(video: Path, skeleton: Path | None) -> bool:
    haystack = video.name.lower()
    if skeleton is not None:
        haystack += " " + skeleton.name.lower()
        for name in _skeleton_joint_names(skeleton):
            folded = _fold(name)
            if any(hint in folded for hint in _QUAD_JOINTS):
                return True
    return any(hint in haystack for hint in _QUAD_HINTS)


def _digest(path: Path, seed: int | None) -> bytes:
    hasher = hashlib.sha256()
    hasher.update(path.name.encode("utf-8"))
    hasher.update(str(path.stat().st_size).encode("ascii"))
    hasher.update(path.read_bytes()[:4096])
    if seed is not None:
        hasher.update(str(seed).encode("ascii"))
    return hasher.digest()


def _children_map(joints: tuple) -> dict[str | None, list[str]]:
    children: dict[str | None, list[str]] = {None: []}
    for name, parent, _offset, _root in joints:
        children.setdefault(name, [])
        children.setdefault(parent, []).append(name)
    return children


def write_skeleton_bvh(path: Path, joints: tuple, frames: int, fps: float, digest: bytes, quadruped: bool) -> None:
    swing = 6.0 + digest[0] / 255.0 * 10.0
    children = _children_map(joints)
    by_name = {name: (parent, offset, root) for name, parent, offset, root in joints}
    root_name = joints[0][0]
    lines = ["HIERARCHY"]

    def emit(name: str, indent: int) -> None:
        parent, offset, root = by_name[name]
        pad = "  " * indent
        lines.append(f"{pad}{'ROOT' if root else 'JOINT'} {name}")
        lines.append(pad + "{")
        lines.append(f"{pad}  OFFSET {offset[0]} {offset[1]} {offset[2]}")
        if root:
            lines.append(f"{pad}  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation")
        else:
            lines.append(f"{pad}  CHANNELS 3 Zrotation Xrotation Yrotation")
        kids = children.get(name) or []
        if not kids:
            lines.append(f"{pad}  End Site")
            lines.append(f"{pad}  {{")
            lines.append(f"{pad}    OFFSET 0.0 0.05 0.0")
            lines.append(f"{pad}  }}")
        for child in kids:
            emit(child, indent + 1)
        lines.append(pad + "}")

    emit(root_name, 0)
    lines.append("MOTION")
    lines.append(f"Frames: {frames}")
    lines.append(f"Frame Time: {1.0 / fps:.7f}")
    order = []

    def walk(name: str) -> None:
        order.append(name)
        for child in children.get(name) or []:
            walk(child)

    walk(root_name)
    rest_y = 0.55 if quadruped else 0.9
    for index in range(frames):
        phase = (index / max(frames - 1, 1)) * math.tau
        left = swing * math.sin(phase)
        right = swing * math.sin(phase + math.pi)
        values = []
        for name in order:
            if name == root_name:
                values.extend([0.0, rest_y, 0.02 * index, 0.0, 0.0, 0.0])
            elif name in ("LeftArm", "FrontLeftUpper", "BackLeftUpper"):
                values.extend([0.0, left, 0.0])
            elif name in ("RightArm", "FrontRightUpper", "BackRightUpper"):
                values.extend([0.0, right, 0.0])
            elif name in ("LeftLeg", "FrontLeftLower", "BackLeftLower"):
                values.extend([0.0, -abs(left) * 0.5, 0.0])
            elif name in ("RightLeg", "FrontRightLower", "BackRightLower"):
                values.extend([0.0, -abs(right) * 0.5, 0.0])
            elif name == "Spine":
                values.extend([0.0, 2.0 * math.sin(phase * 0.5), 0.0])
            else:
                values.extend([0.0, 0.0, 0.0])
        lines.append(" ".join(f"{value:.5f}" for value in values))
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _biped_pose_document() -> dict:
    joints = {
        "Hips": [[0.0, 0.0, 0.95], [0.0, 0.0, 0.95]],
        "LeftUpLeg": [[0.1, 0.0, 0.85], [0.1, 0.0, 0.85]],
        "LeftLeg": [[0.1, 0.0, 0.45], [0.1, 0.0, 0.45]],
        "LeftFoot": [[0.1, 0.0, 0.05], [0.1, 0.0, 0.05]],
        "RightUpLeg": [[-0.1, 0.0, 0.85], [-0.1, 0.0, 0.85]],
        "RightLeg": [[-0.1, 0.0, 0.45], [-0.1, 0.0, 0.45]],
        "RightFoot": [[-0.1, 0.0, 0.05], [-0.1, 0.0, 0.05]],
        "Spine": [[0.0, 0.0, 1.15], [0.0, 0.0, 1.15]],
        "LeftArm": [[0.22, 0.0, 1.12], [0.22, 0.0, 1.12]],
        "RightArm": [[-0.22, 0.0, 1.12], [-0.22, 0.0, 1.12]],
        "LeftHand": [[0.42, 0.05, 0.95], [0.42, 0.05, 0.95]],
        "RightHand": [[-0.42, 0.05, 0.95], [-0.42, 0.05, 0.95]],
        "Head": [[0.0, 0.0, 1.35], [0.0, 0.0, 1.35]],
    }
    parents = {
        "LeftUpLeg": "Hips",
        "LeftLeg": "LeftUpLeg",
        "LeftFoot": "LeftLeg",
        "RightUpLeg": "Hips",
        "RightLeg": "RightUpLeg",
        "RightFoot": "RightLeg",
        "Spine": "Hips",
        "LeftArm": "Spine",
        "RightArm": "Spine",
        "LeftHand": "LeftArm",
        "RightHand": "RightArm",
        "Head": "Spine",
    }
    keypoints = {name: samples[0] for name, samples in joints.items()}
    return {
        "fps": 1,
        "up": "z",
        "joints": joints,
        "parents": parents,
        "keypoints": keypoints,
    }


def run_stub(task: str, source: Path, skeleton: Path | None, params: dict) -> None:
    digest = _digest(source, params.get("seed"))
    metadata = {
        "adapter": PROVIDER,
        "backend": "stub",
        "stub": True,
        "task": task,
        "fps": params["fps"],
        "import_motion": params["import_motion"],
        "foot_lock": params["foot_lock"],
        "input": source.name,
        "requested_backend": params["backend"],
    }
    if "seed" in params:
        metadata["seed"] = params["seed"]
    if "target" in params:
        metadata["target"] = params["target"]
    if task == "image_pose":
        progress(0.4, "pose")
        document = _biped_pose_document()
        Path("pose.json").write_text(json.dumps(document) + "\n", encoding="utf-8")
        metadata["skeleton"] = "biped"
        metadata["frames"] = 2
        _write_result([{"type": "motion", "path": "pose.json"}], metadata)
        return
    progress(0.35, "skeleton")
    quadruped = _wants_quadruped(source, skeleton)
    joints = _QUADRUPED if quadruped else _BIPED
    progress(0.7, "bvh")
    write_skeleton_bvh(
        Path("generated.bvh"),
        joints,
        DEFAULT_FRAMES,
        params["fps"],
        digest,
        quadruped,
    )
    motion = {
        "fps": params["fps"],
        "frames": DEFAULT_FRAMES,
        "format": "bvh",
        "path": "generated.bvh",
        "skeleton": "quadruped" if quadruped else "biped",
        "stub": True,
    }
    Path("motion.json").write_text(json.dumps(motion) + "\n", encoding="utf-8")
    metadata["skeleton"] = motion["skeleton"]
    metadata["frames"] = DEFAULT_FRAMES
    _write_result(
        [
            {"type": "motion", "path": "generated.bvh"},
            {"type": "motion", "path": "motion.json"},
        ],
        metadata,
    )


def _cli_argv(settings: dict, source: Path, skeleton: Path | None, output: Path, task: str, params: dict) -> list[str]:
    command = _command_argv(settings)
    python = settings.get("python") or sys.executable
    if command is None:
        script = _dir_script(Path(settings["directory"]))
        if script is None:
            fail(_missing_backend_message("BLINDER_MOCAP_ANYTHING_DIR has no runnable script."))
        argv = [python, str(script)]
    elif command[0].endswith(".py"):
        argv = [python, *command]
    else:
        argv = list(command)
    argv.extend(["--input", str(source), "--output", str(output), "--task", task])
    argv.extend(["--fps", str(params["fps"]), "--backend", params["backend"]])
    if skeleton is not None:
        argv.extend(["--skeleton", str(skeleton)])
    if "seed" in params:
        argv.extend(["--seed", str(params["seed"])])
    if params["foot_lock"]:
        argv.append("--foot-lock")
    return argv


def _run_cli(settings: dict, source: Path, skeleton: Path | None, output: Path, task: str, params: dict) -> list[str]:
    output.mkdir(parents=True, exist_ok=True)
    argv = _cli_argv(settings, source, skeleton, output, task, params)
    progress(0.2, "cli")
    env = os.environ.copy()
    env["BLINDER_MOCAP_ANYTHING_BACKEND"] = params["backend"]
    try:
        completed = subprocess.run(
            argv,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
    except OSError as exc:
        fail(f"MoCapAnything CLI could not start ({exc}). See MOCAP_ANYTHING.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"MoCapAnything CLI failed: {detail}")
    return argv


def _endpoint(url: str, task: str) -> str:
    trimmed = url.rstrip("/")
    suffix = "/v1/image_pose" if task == "image_pose" else "/v1/video_to_motion"
    if trimmed.endswith(suffix):
        return trimmed
    return trimmed + suffix


def _multipart(fields: dict[str, str], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = "blinder-mocap-anything"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    for name, path in files:
        header = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
        chunks.append(header + path.read_bytes() + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _write_http_artifacts(payload: bytes, content_type: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    kind = content_type.split(";", 1)[0].strip().lower()
    if payload.lstrip().startswith(b"HIERARCHY"):
        (output / "generated.bvh").write_bytes(payload)
        return
    if kind == "application/json" or payload[:1] in (b"{", b"["):
        try:
            document = json.loads(payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            fail(f"MoCapAnything HTTP response is not JSON ({exc})")
        if not isinstance(document, dict):
            fail("MoCapAnything HTTP response must be a JSON object")
        if isinstance(document.get("error"), str) and document["error"].strip():
            fail("MoCapAnything HTTP error: " + document["error"].strip())
        if isinstance(document.get("joints"), dict) or isinstance(document.get("keypoints"), (dict, list)):
            (output / "pose.json").write_text(json.dumps(document) + "\n", encoding="utf-8")
            return
        if isinstance(document.get("bvh"), str) and document["bvh"].lstrip().startswith("HIERARCHY"):
            (output / "generated.bvh").write_text(document["bvh"], encoding="utf-8")
            return
        items = document.get("artifacts")
        if items is None and isinstance(document.get("data_base64"), str):
            items = [document]
        if not isinstance(items, list) or not items:
            fail("MoCapAnything HTTP response has no artifacts")
        for item in items:
            if not isinstance(item, dict):
                fail("MoCapAnything HTTP artifact must be an object")
            filename = item.get("filename") or "generated.bvh"
            encoded = item.get("data_base64")
            if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                fail("MoCapAnything HTTP artifact filename must be a bare file name")
            if not isinstance(encoded, str) or not encoded:
                fail(f"MoCapAnything HTTP artifact {filename} has no data_base64")
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as exc:
                fail(f"MoCapAnything HTTP artifact {filename} is not base64 ({exc})")
            (output / filename).write_bytes(data)
        return
    fail("MoCapAnything HTTP response was not BVH, pose JSON, or an artifact list")


def _run_http(settings: dict, source: Path, skeleton: Path | None, task: str, params: dict, output: Path) -> str:
    url = _endpoint(settings["url"], task)
    body_params = {
        "fps": params["fps"],
        "backend": params["backend"],
        "import_motion": params["import_motion"],
        "foot_lock": params["foot_lock"],
        "task": task,
    }
    if "seed" in params:
        body_params["seed"] = params["seed"]
    if "target" in params:
        body_params["target"] = params["target"]
    files = [("input", source)]
    if skeleton is not None:
        files.append(("skeleton", skeleton))
    payload, content_type = _multipart(
        {"parameters": json.dumps(body_params, sort_keys=True)},
        files,
    )
    request = urllib.request.Request(url, data=payload, method="POST")
    request.add_header("Content-Type", content_type)
    progress(0.2, "http")
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as response:
            raw = response.read()
            response_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        fail(
            f"MoCapAnything HTTP endpoint returned {exc.code} for {url}. "
            + (detail or "Check BLINDER_MOCAP_ANYTHING_URL.")
        )
    except urllib.error.URLError as exc:
        fail(
            f"MoCapAnything HTTP endpoint is unreachable at {url} ({exc.reason}). "
            "Check BLINDER_MOCAP_ANYTHING_URL. See MOCAP_ANYTHING.md."
        )
    except TimeoutError:
        fail(f"MoCapAnything HTTP endpoint timed out at {url}. Check BLINDER_MOCAP_ANYTHING_URL.")
    _write_http_artifacts(raw, response_type, output)
    return url


def _collect_motion(output: Path, work: Path, task: str) -> list[dict[str, str]]:
    artifacts = []
    pose = None
    bvh = None
    search_roots = [work]
    if output.is_dir():
        search_roots.append(output)
    for root in search_roots:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.name in {"request.json", "result.json", "error.json", "progress.json"}:
                continue
            if path.suffix.lower() == ".bvh" and bvh is None:
                bvh = path
            if path.suffix.lower() == ".json" and path.name in {"pose.json", "motion.json"} and pose is None:
                pose = path
            elif path.suffix.lower() == ".json" and pose is None:
                try:
                    document = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError):
                    continue
                if isinstance(document, dict) and (
                    isinstance(document.get("joints"), dict) or isinstance(document.get("keypoints"), (dict, list))
                ):
                    pose = path
    if task == "image_pose":
        if pose is None:
            fail("MoCapAnything image_pose wrote no pose.json.")
        target = work / "pose.json"
        if pose.resolve() != target.resolve():
            shutil.copy2(pose, target)
        return [{"type": "motion", "path": "pose.json"}]
    if bvh is not None:
        target = work / "generated.bvh"
        if bvh.resolve() != target.resolve():
            shutil.copy2(bvh, target)
        artifacts.append({"type": "motion", "path": "generated.bvh"})
    if pose is not None:
        name = "pose.json" if pose.name != "motion.json" else "motion.json"
        target = work / name
        if pose.resolve() != target.resolve():
            shutil.copy2(pose, target)
        artifacts.append({"type": "motion", "path": name})
    if not artifacts:
        fail("MoCapAnything wrote no BVH or pose JSON.")
    return artifacts


def _write_result(artifacts: list[dict[str, str]], metadata: dict) -> None:
    result = {"version": 1, "artifacts": artifacts, "metadata": metadata}
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")
    progress(1.0, "done")


def run_job(settings: dict) -> None:
    request = read_request()
    params = _resolved_parameters(request["_parameters"])
    source, skeleton = _classify(request["task"], request["_paths"])
    progress(0.05, "starting")
    if settings.get("stub"):
        run_stub(request["task"], source, skeleton, params)
        return
    work = Path.cwd()
    output = work / "mocap_out"
    metadata = {
        "adapter": PROVIDER,
        "stub": False,
        "task": request["task"],
        "fps": params["fps"],
        "import_motion": params["import_motion"],
        "foot_lock": params["foot_lock"],
        "requested_backend": params["backend"],
        "input": source.name,
    }
    if "seed" in params:
        metadata["seed"] = params["seed"]
    if "target" in params:
        metadata["target"] = params["target"]
    if settings.get("url"):
        metadata["backend"] = "http"
        metadata["endpoint"] = _run_http(settings, source, skeleton, request["task"], params, output)
    else:
        metadata["backend"] = "cli"
        metadata["command_flags"] = _run_cli(settings, source, skeleton, output, request["task"], params)
    progress(0.9, "collect")
    artifacts = _collect_motion(output, work, request["task"])
    _write_result(artifacts, metadata)


def main(argv: list[str] | None = None) -> None:
    config_path, print_registry = parse_cli(list(sys.argv[1:] if argv is None else argv))
    if print_registry:
        json.dump(registry_document(config_path), sys.stdout)
        sys.stdout.write("\n")
        return
    configured = settings_from(config_path)
    problem = install_error(configured)
    if problem:
        fail(problem)
    run_job(configured)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")
