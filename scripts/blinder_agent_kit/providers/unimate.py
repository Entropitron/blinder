#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UniMate provider adapter. Blinder Provider Protocol v1.

UniMate generates motion for diverse skeletons. This script does not import
it, vendor its source, or download its weights. The host points the adapter
at an HTTP endpoint, a user-installed CLI, or a clone directory. Paths come
from ``--config`` or the environment, never from the request.

Stub mode writes a synthetic BVH clip and does not call UniMate. CI uses
stub mode. A missing real backend writes error.json and exits nonzero.
"""

from __future__ import annotations

import base64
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

TASKS = ("generate", "inbetween", "edit")
OUTPUTS = ("motion",)
MODES = ("generate", "inbetween", "edit")
SKELETON_EXTS = {".bvh", ".json", ".glb", ".gltf"}
CONSTRAINT_EXTS = {".bvh", ".json"}
DEFAULT_CONFIG = Path("/etc/blinder/unimate.json")
DEFAULT_FRAMES = 60
DEFAULT_FPS = 30.0
HTTP_TIMEOUT_S = 1800
CLI_TIMEOUT_S = 1800
QUADRUPED_WORDS = ("dog", "cat", "horse", "wolf", "quadruped", "trot", "gallop")
INFER_SCRIPTS = (
    "infer.py",
    "generate.py",
    "sample.py",
    "unimate/inference/sample.py",
)

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "prompt": {
            "type": "string",
            "description": "Motion prompt forwarded to UniMate. Short captions that start with 'An object' match the training style.",
        },
        "frames": {
            "type": "integer",
            "minimum": 2,
            "default": DEFAULT_FRAMES,
            "description": "Clip length in frames. Released UniMate checkpoints sample a 60-frame window.",
        },
        "fps": {
            "type": "number",
            "exclusiveMinimum": 0,
            "default": DEFAULT_FPS,
            "description": "Playback rate written into the BVH Frame Time.",
        },
        "seed": {
            "type": "integer",
            "description": "Generation seed forwarded to the external backend when set.",
        },
        "mode": {
            "type": "string",
            "enum": list(MODES),
            "default": "generate",
            "description": "generate, inbetween, or edit. The job task overrides this when the task is inbetween or edit.",
        },
        "import_motion": {
            "type": "boolean",
            "default": True,
            "description": "When true, a later scene import may load generated.bvh onto the target armature.",
        },
        "target": {
            "type": "string",
            "description": "Optional target armature name for later scene import.",
        },
        "foot_lock": {
            "type": "boolean",
            "default": True,
            "description": "Ask a later retarget step to lock planted feet. Recorded in metadata.",
        },
        "skeleton_format": {
            "type": "string",
            "description": "Optional skeleton format hint forwarded to the backend.",
        },
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_UNIMATE_URL",
    "command": "BLINDER_UNIMATE_CMD",
    "directory": "BLINDER_UNIMATE_DIR",
    "python": "BLINDER_UNIMATE_PYTHON",
    "stub": "BLINDER_UNIMATE_STUB",
}


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "UniMate provider failed"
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
            fail("Config key 'stub' must be a boolean or a truthy string")
        if not isinstance(value, str) or not value.strip():
            fail(f"Config key {key!r} must be a non-empty string")
        loaded[key] = value.strip()
    return loaded


def settings_from(config_path: Path | None) -> dict:
    """Environment variables override the same fields in ``--config``."""
    if config_path is None:
        env_config = _env_value("BLINDER_UNIMATE_CONFIG")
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
        "UniMate is not configured for Blinder. "
        + detail
        + " Set BLINDER_UNIMATE_URL to an HTTP endpoint, or set "
        "BLINDER_UNIMATE_CMD or BLINDER_UNIMATE_DIR to a user-installed "
        "UniMate CLI. Set BLINDER_UNIMATE_STUB for a synthetic clip. "
        "Blinder does not download UniMate, Linzhan/UniMate, or its weights. "
        "See UNIMATE.md."
    )


def _command_argv(settings: dict) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        fail(f"BLINDER_UNIMATE_CMD is not a valid command ({exc})")
    if not parts:
        fail("BLINDER_UNIMATE_CMD is empty")
    return parts


def _find_infer_script(directory: str) -> Path | None:
    root = Path(directory)
    for relative in INFER_SCRIPTS:
        candidate = root / relative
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
                "BLINDER_UNIMATE_URL must be an http or https URL. "
                f"Got {url!r}. See UNIMATE.md."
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
                    f"BLINDER_UNIMATE_CMD does not exist ({command[0]})."
                )
        elif shutil.which(command[0]) is None:
            return _missing_backend_message(
                f"BLINDER_UNIMATE_CMD is not on PATH ({command[0]})."
            )
        if command[0].endswith(".py") or (len(command) > 1 and command[1].endswith(".py")):
            python = settings.get("python") or sys.executable
            if command[0].endswith(".py") and not Path(python).is_file() and shutil.which(python) is None:
                return _missing_backend_message(
                    f"BLINDER_UNIMATE_PYTHON is not available ({python})."
                )
        return None
    root = Path(directory)
    if not root.is_dir():
        return _missing_backend_message(f"BLINDER_UNIMATE_DIR is not a directory ({directory}).")
    script = _find_infer_script(directory)
    if script is None:
        looked = ", ".join(INFER_SCRIPTS)
        return _missing_backend_message(
            f"BLINDER_UNIMATE_DIR has no infer script ({directory}). Looked for {looked}."
        )
    python = settings.get("python")
    if python:
        executable = Path(python)
        if not executable.is_file() and shutil.which(python) is None:
            return _missing_backend_message(
                f"BLINDER_UNIMATE_PYTHON is not a file ({python})."
            )
    return None


def registry_document(config_path: Path | None = None) -> dict:
    cache = os.environ.get("BLINDER_PROVIDER_CACHE", "/var/tmp/blinder-provider-cache")
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path)])
    stub = bool(settings_from(config_path).get("stub"))
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            "unimate": {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": list(OUTPUTS),
                "deterministic": False,
                "timeout_s": 1800,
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
    if not isinstance(inputs, list):
        fail("inputs must be an array")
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


def _classify(paths: list[Path], mode: str) -> tuple[Path | None, Path | None]:
    unknown = [
        path for path in paths
        if path.suffix.lower() not in SKELETON_EXTS
    ]
    if unknown:
        fail(
            "Unsupported input "
            + ", ".join(path.name for path in unknown)
            + ". Pass a .bvh, .json, .glb, or .gltf skeleton, and an optional .bvh or .json constraint clip."
        )
    meshes = [path for path in paths if path.suffix.lower() in {".glb", ".gltf"}]
    clips = [path for path in paths if path.suffix.lower() in CONSTRAINT_EXTS]
    if len(meshes) > 1:
        fail("Pass at most one .glb or .gltf skeleton.")
    skeleton = meshes[0] if meshes else None
    constraint = None
    if mode == "generate":
        if len(clips) > 1:
            fail("generate accepts at most one skeleton clip.")
        if clips:
            if skeleton is not None:
                fail("Pass a mesh skeleton or a BVH/JSON skeleton, not both.")
            skeleton = clips[0]
    else:
        if len(clips) > 2:
            fail("inbetween and edit accept a skeleton and a constraint clip.")
        if len(clips) == 1:
            if skeleton is None:
                constraint = clips[0]
            else:
                constraint = clips[0]
        elif len(clips) == 2:
            if skeleton is not None:
                fail("Pass one mesh skeleton plus one constraint clip, or two BVH/JSON files.")
            skeleton, constraint = clips[0], clips[1]
    return skeleton, constraint


def _resolved_parameters(parameters: dict, task: str) -> dict:
    prompt = parameters.get("prompt", "")
    if prompt is None:
        prompt = ""
    if not isinstance(prompt, str):
        fail("prompt must be a string")
    frames = parameters.get("frames", DEFAULT_FRAMES)
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 2:
        fail("frames must be an integer >= 2")
    fps = parameters.get("fps", DEFAULT_FPS)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(float(fps)) or float(fps) <= 0:
        fail("fps must be a positive number")
    mode = parameters.get("mode", task if task in MODES else "generate")
    if task in ("inbetween", "edit"):
        mode = task
    if mode not in MODES:
        fail("mode must be generate, inbetween, or edit")
    import_motion = parameters.get("import_motion", True)
    if not isinstance(import_motion, bool):
        fail("import_motion must be a boolean")
    foot_lock = parameters.get("foot_lock", True)
    if not isinstance(foot_lock, bool):
        fail("foot_lock must be a boolean")
    resolved = {
        "prompt": prompt,
        "frames": frames,
        "fps": float(fps),
        "mode": mode,
        "import_motion": import_motion,
        "foot_lock": foot_lock,
    }
    if "seed" in parameters:
        seed = parameters["seed"]
        if isinstance(seed, bool) or not isinstance(seed, int):
            fail("seed must be an integer")
        resolved["seed"] = seed
    if "target" in parameters:
        target = parameters["target"]
        if not isinstance(target, str):
            fail("target must be a string")
        resolved["target"] = target
    if "skeleton_format" in parameters:
        skeleton_format = parameters["skeleton_format"]
        if not isinstance(skeleton_format, str):
            fail("skeleton_format must be a string")
        resolved["skeleton_format"] = skeleton_format
    return resolved


def _fmt(value: float) -> str:
    number = float(f"{float(value):.6f}")
    if number == 0.0:
        number = 0.0
    return f"{number:.6f}"


def _is_quadruped(prompt: str) -> bool:
    text = prompt.lower()
    return any(word in text for word in QUADRUPED_WORDS)


def _emit_joint(lines: list[str], name: str, offset: tuple[float, float, float], indent: int, root: bool, children: list) -> None:
    pad = "  " * indent
    lines.append(f"{pad}{'ROOT' if root else 'JOINT'} {name}")
    lines.append(pad + "{")
    lines.append(f"{pad}  OFFSET {_fmt(offset[0])} {_fmt(offset[1])} {_fmt(offset[2])}")
    if root:
        lines.append(f"{pad}  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation")
    else:
        lines.append(f"{pad}  CHANNELS 3 Zrotation Xrotation Yrotation")
    if not children:
        lines.append(f"{pad}  End Site")
        lines.append(f"{pad}  {{")
        lines.append(f"{pad}    OFFSET 0.000000 0.050000 0.000000")
        lines.append(f"{pad}  }}")
    for child in children:
        _emit_joint(lines, child[0], child[1], indent + 1, False, child[2])
    lines.append(pad + "}")


def _biped_tree() -> tuple:
    left_arm = (
        "LeftShoulder", (0.05, 0.12, 0.0),
        [("LeftArm", (0.12, 0.0, 0.0),
          [("LeftForeArm", (0.25, 0.0, 0.0),
            [("LeftHand", (0.22, 0.0, 0.0), [])])])],
    )
    right_arm = (
        "RightShoulder", (-0.05, 0.12, 0.0),
        [("RightArm", (-0.12, 0.0, 0.0),
          [("RightForeArm", (-0.25, 0.0, 0.0),
            [("RightHand", (-0.22, 0.0, 0.0), [])])])],
    )
    spine = (
        "Spine", (0.0, 0.10, 0.0),
        [("Spine1", (0.0, 0.12, 0.0),
          [("Spine2", (0.0, 0.12, 0.0),
            [("Neck", (0.0, 0.10, 0.0),
              [("Head", (0.0, 0.10, 0.0), [])]),
             left_arm, right_arm])])],
    )
    left_leg = (
        "LeftUpLeg", (0.10, -0.05, 0.0),
        [("LeftLeg", (0.0, -0.40, 0.0),
          [("LeftFoot", (0.0, -0.40, 0.0),
            [("LeftToeBase", (0.0, -0.05, 0.12), [])])])],
    )
    right_leg = (
        "RightUpLeg", (-0.10, -0.05, 0.0),
        [("RightLeg", (0.0, -0.40, 0.0),
          [("RightFoot", (0.0, -0.40, 0.0),
            [("RightToeBase", (0.0, -0.05, 0.12), [])])])],
    )
    return ("Hips", (0.0, 0.95, 0.0), [spine, left_leg, right_leg])


def _quadruped_tree() -> tuple:
    head = (
        "Neck", (0.0, 0.08, 0.12),
        [("Head", (0.0, 0.06, 0.10), [])],
    )
    left_front = (
        "LeftFrontUpper", (0.08, -0.04, 0.10),
        [("LeftFrontLower", (0.0, -0.22, 0.0),
          [("LeftFrontPaw", (0.0, -0.20, 0.0), [])])],
    )
    right_front = (
        "RightFrontUpper", (-0.08, -0.04, 0.10),
        [("RightFrontLower", (0.0, -0.22, 0.0),
          [("RightFrontPaw", (0.0, -0.20, 0.0), [])])],
    )
    chest = ("Chest", (0.0, 0.04, 0.12), [head, left_front, right_front])
    spine = ("Spine", (0.0, 0.02, 0.10), [chest])
    left_back = (
        "LeftBackUpper", (0.08, -0.04, -0.08),
        [("LeftBackLower", (0.0, -0.22, 0.0),
          [("LeftBackPaw", (0.0, -0.20, 0.0), [])])],
    )
    right_back = (
        "RightBackUpper", (-0.08, -0.04, -0.08),
        [("RightBackLower", (0.0, -0.22, 0.0),
          [("RightBackPaw", (0.0, -0.20, 0.0), [])])],
    )
    tail = ("Tail", (0.0, 0.04, -0.10), [("Tail1", (0.0, 0.02, -0.12), [])])
    return ("Hips", (0.0, 0.45, 0.0), [spine, left_back, right_back, tail])


def _walk_names(node: tuple, names: list[str]) -> None:
    names.append(node[0])
    for child in node[2]:
        _walk_names(child, names)


def _phase(index: int, frames: int, seed: int) -> float:
    shift = (seed % 17) * 0.01
    return ((index / max(frames - 1, 1)) * math.tau) + shift


def _biped_frame(index: int, frames: int, seed: int, root_xyz: tuple[float, float, float] | None) -> list[float]:
    phase = _phase(index, frames, seed)
    swing = 18.0 * math.sin(phase)
    arm = 12.0 * math.sin(phase + math.pi)
    stride = 0.025 * index
    x, y, z = root_xyz if root_xyz is not None else (0.0, 0.95, stride)
    values = [x, y, z, 0.0, 0.0, 0.0]
    # Spine, Spine1, Spine2, Neck, Head
    values.extend([0.0, 2.0 * math.sin(phase), 0.0])
    values.extend([0.0, 1.5 * math.sin(phase), 0.0])
    values.extend([0.0, 1.0 * math.sin(phase), 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    # Left arm
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, arm, 0.0])
    values.extend([0.0, abs(arm) * 0.3, 0.0])
    values.extend([0.0, 0.0, 0.0])
    # Right arm
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, -arm, 0.0])
    values.extend([0.0, abs(arm) * 0.3, 0.0])
    values.extend([0.0, 0.0, 0.0])
    # Left leg
    values.extend([0.0, swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.6, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    # Right leg
    values.extend([0.0, -swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.6, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    return values


def _quadruped_frame(index: int, frames: int, seed: int) -> list[float]:
    phase = _phase(index, frames, seed)
    swing = 16.0 * math.sin(phase)
    stride = 0.03 * index
    values = [0.0, 0.45, stride, 0.0, 0.0, 0.0]
    # Spine, Chest, Neck, Head
    values.extend([0.0, 1.5 * math.sin(phase), 0.0])
    values.extend([0.0, 1.0 * math.sin(phase), 0.0])
    values.extend([0.0, 2.0 * math.sin(phase * 0.5), 0.0])
    values.extend([0.0, 0.0, 0.0])
    # Front left / right
    values.extend([0.0, swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.5, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, -swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.5, 0.0])
    values.extend([0.0, 0.0, 0.0])
    # Back left / right (opposite phase)
    values.extend([0.0, -swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.5, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.5, 0.0])
    values.extend([0.0, 0.0, 0.0])
    # Tail, Tail1
    values.extend([8.0 * math.sin(phase), 0.0, 0.0])
    values.extend([6.0 * math.sin(phase + 0.4), 0.0, 0.0])
    return values


def write_stub_bvh(path: Path, frames: int, fps: float, prompt: str, seed: int, root_path: list[tuple[float, float, float]] | None = None) -> str:
    quadruped = _is_quadruped(prompt) and root_path is None
    tree = _quadruped_tree() if quadruped else _biped_tree()
    lines = ["HIERARCHY"]
    _emit_joint(lines, tree[0], tree[1], 0, True, tree[2])
    lines.append("MOTION")
    lines.append(f"Frames: {frames}")
    lines.append(f"Frame Time: {_fmt(1.0 / fps)}")
    names: list[str] = []
    _walk_names(tree, names)
    expected = 6 + 3 * (len(names) - 1)
    for index in range(frames):
        if quadruped:
            values = _quadruped_frame(index, frames, seed)
        else:
            root_xyz = root_path[index] if root_path is not None else None
            values = _biped_frame(index, frames, seed, root_xyz)
        if len(values) != expected:
            fail(f"Stub BVH channel count {len(values)} does not match skeleton {expected}")
        lines.append(" ".join(_fmt(value) for value in values))
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    return "quadruped" if quadruped else "biped"


def _file_payload(path: Path | None) -> dict | None:
    if path is None:
        return None
    suffix = path.suffix.lower()
    payload = {"filename": path.name, "format": suffix.lstrip(".")}
    if suffix in {".bvh", ".json"}:
        payload["text"] = path.read_text(encoding="utf-8", errors="replace")
    else:
        payload["base64"] = base64.b64encode(path.read_bytes()).decode("ascii")
    return payload


def _decode_bvh_response(payload: bytes, content_type: str) -> str:
    kind = content_type.split(";", 1)[0].strip().lower()
    text = payload.decode("utf-8", errors="replace")
    stripped = text.lstrip()
    if stripped.startswith("HIERARCHY"):
        return text if text.endswith("\n") else text + "\n"
    if kind == "application/json" or stripped[:1] in "{[":
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            fail(f"UniMate HTTP response is not JSON ({exc})")
        if not isinstance(document, dict):
            fail("UniMate HTTP response must be a JSON object")
        if isinstance(document.get("error"), str) and document["error"].strip():
            fail("UniMate HTTP error: " + document["error"].strip())
        if isinstance(document.get("bvh"), str) and document["bvh"].lstrip().startswith("HIERARCHY"):
            bvh = document["bvh"]
            return bvh if bvh.endswith("\n") else bvh + "\n"
        encoded = document.get("bvh_base64")
        if isinstance(encoded, str) and encoded:
            try:
                decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            except (ValueError, TypeError, UnicodeError) as exc:
                fail(f"UniMate HTTP bvh_base64 is not valid ({exc})")
            if not decoded.lstrip().startswith("HIERARCHY"):
                fail("UniMate HTTP bvh_base64 did not decode to a BVH clip")
            return decoded if decoded.endswith("\n") else decoded + "\n"
        fail("UniMate HTTP response has no BVH text, bvh field, or bvh_base64 field")
    fail("UniMate HTTP response was not BVH text or JSON")
    raise AssertionError("unreachable")


def _http_body(params: dict, skeleton: Path | None, constraint: Path | None) -> dict:
    body = {
        "prompt": params["prompt"],
        "frames": params["frames"],
        "fps": params["fps"],
        "mode": params["mode"],
        "skeleton": _file_payload(skeleton),
        "constraints": _file_payload(constraint),
    }
    if "seed" in params:
        body["seed"] = params["seed"]
    if "skeleton_format" in params:
        body["skeleton_format"] = params["skeleton_format"]
    return body


def _run_http(settings: dict, params: dict, skeleton: Path | None, constraint: Path | None) -> str:
    url = settings["url"]
    payload = json.dumps(_http_body(params, skeleton, constraint)).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST")
    request.add_header("Content-Type", "application/json")
    progress(0.35, "infer")
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as response:
            raw = response.read()
            response_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        fail(
            f"UniMate HTTP endpoint returned {exc.code} for {url}. "
            + (detail or "Check BLINDER_UNIMATE_URL.")
        )
    except urllib.error.URLError as exc:
        fail(
            f"UniMate HTTP endpoint is unreachable at {url} ({exc.reason}). "
            "Check BLINDER_UNIMATE_URL. See UNIMATE.md."
        )
    except TimeoutError:
        fail(f"UniMate HTTP endpoint timed out at {url}. Check BLINDER_UNIMATE_URL.")
    return _decode_bvh_response(raw, response_type)


def _cli_argv(settings: dict, params: dict, skeleton: Path | None, constraint: Path | None, output: Path) -> list[str]:
    command = _command_argv(settings)
    python = settings.get("python") or sys.executable
    script = None
    if command is None:
        script = _find_infer_script(settings["directory"])
        if script is None:
            fail(_missing_backend_message("BLINDER_UNIMATE_DIR has no infer script."))
        argv = [python, str(script)]
        stock = script.as_posix().endswith("unimate/inference/sample.py")
    elif command[0].endswith(".py"):
        argv = [python, *command]
        stock = command[0].endswith("unimate/inference/sample.py") or (
            len(command) > 0 and command[-1].endswith("unimate/inference/sample.py")
        )
    else:
        argv = list(command)
        stock = False
    if stock:
        argv.extend(["--prompt", params["prompt"] or "An object walks forward.", "--output_dir", str(output.parent / "unimate_out")])
        if skeleton is not None:
            argv.extend(["--asset", str(skeleton)])
        if "seed" in params:
            argv.extend(["--seed", str(params["seed"])])
        if params["mode"] == "inbetween":
            argv.extend(["--keep_frames", "0,-1"])
        return argv
    argv.extend([
        "--prompt", params["prompt"],
        "--frames", str(params["frames"]),
        "--fps", str(params["fps"]),
        "--mode", params["mode"],
        "--output", str(output),
    ])
    if "seed" in params:
        argv.extend(["--seed", str(params["seed"])])
    if skeleton is not None:
        argv.extend(["--skeleton", str(skeleton)])
    if constraint is not None:
        argv.extend(["--constraints", str(constraint)])
    if "skeleton_format" in params:
        argv.extend(["--skeleton_format", params["skeleton_format"]])
    return argv


def _collect_bvh(output: Path, search_roots: list[Path]) -> str:
    if output.is_file():
        text = output.read_text(encoding="utf-8", errors="replace")
        if text.lstrip().startswith("HIERARCHY"):
            return text if text.endswith("\n") else text + "\n"
    found: list[Path] = []
    for root in search_roots:
        if root.is_file() and root.suffix.lower() == ".bvh":
            found.append(root)
        elif root.is_dir():
            found.extend(sorted(path for path in root.rglob("*.bvh") if path.is_file()))
    if not found:
        fail("UniMate wrote no BVH clip. Expected generated.bvh or another .bvh file.")
    text = found[0].read_text(encoding="utf-8", errors="replace")
    if not text.lstrip().startswith("HIERARCHY"):
        fail(f"UniMate BVH {found[0].name} does not start with HIERARCHY")
    return text if text.endswith("\n") else text + "\n"


def _run_cli(settings: dict, params: dict, skeleton: Path | None, constraint: Path | None) -> str:
    work = Path.cwd()
    output = work / "generated.bvh"
    argv = _cli_argv(settings, params, skeleton, constraint, output)
    progress(0.35, "infer")
    env = os.environ.copy()
    env["BLINDER_UNIMATE_PROMPT"] = params["prompt"]
    env["BLINDER_UNIMATE_FRAMES"] = str(params["frames"])
    env["BLINDER_UNIMATE_FPS"] = str(params["fps"])
    env["BLINDER_UNIMATE_MODE"] = params["mode"]
    if "seed" in params:
        env["BLINDER_UNIMATE_SEED"] = str(params["seed"])
    try:
        completed = subprocess.run(
            argv,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            timeout=CLI_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        fail("UniMate CLI timed out. See UNIMATE.md.")
    except OSError as exc:
        fail(f"UniMate CLI could not start ({exc}). See UNIMATE.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"UniMate CLI failed: {detail}")
    search = [output, work / "unimate_out", work]
    if settings.get("directory"):
        search.append(Path(settings["directory"]))
    return _collect_bvh(output, search)


def _write_outputs(bvh: str, params: dict, stub: bool, skeleton_kind: str | None) -> None:
    Path("generated.bvh").write_text(bvh if bvh.endswith("\n") else bvh + "\n", encoding="utf-8")
    motion = {
        "fps": params["fps"],
        "frames": params["frames"],
        "format": "bvh",
        "provider": "unimate",
    }
    Path("motion.json").write_text(json.dumps(motion) + "\n", encoding="utf-8")
    metadata = {
        "adapter": "unimate",
        "stub": stub,
        "import_motion": params["import_motion"],
        "fps": params["fps"],
        "frames": params["frames"],
        "prompt": params["prompt"],
        "mode": params["mode"],
        "foot_lock": params["foot_lock"],
    }
    if "target" in params:
        metadata["target"] = params["target"]
    if "seed" in params:
        metadata["seed"] = params["seed"]
    if skeleton_kind:
        metadata["skeleton"] = skeleton_kind
    result = {
        "version": 1,
        "artifacts": [
            {"type": "motion", "path": "generated.bvh"},
            {"type": "motion", "path": "motion.json"},
        ],
        "metadata": metadata,
    }
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")
    progress(1.0, "done")


def run_stub(params: dict) -> None:
    progress(0.05, "starting")
    progress(0.4, "stub")
    seed = int(params.get("seed", 0))
    kind = write_stub_bvh(Path("generated.bvh"), params["frames"], params["fps"], params["prompt"], seed)
    bvh = Path("generated.bvh").read_text(encoding="utf-8")
    _write_outputs(bvh, params, True, kind)


def run_job(settings: dict) -> None:
    request = read_request()
    params = _resolved_parameters(request["_parameters"], request["task"])
    skeleton, constraint = _classify(request["_paths"], params["mode"])
    progress(0.05, "starting")
    if settings.get("stub"):
        run_stub(params)
        return
    if settings.get("url"):
        bvh = _run_http(settings, params, skeleton, constraint)
    else:
        bvh = _run_cli(settings, params, skeleton, constraint)
    _write_outputs(bvh, params, False, None)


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
