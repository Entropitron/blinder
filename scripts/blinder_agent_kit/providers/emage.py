#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""EMAGE co-speech gesture provider adapter. Blinder Provider Protocol v1.

EMAGE weights are research / noncommercial as published upstream. This script
does not import EMAGE, vendor its source, or download its weights. The host
points the adapter at an HTTP endpoint or at a user-installed CLI. Paths come
from ``--config`` or the environment, never from the request.

Stub mode writes a Mixamo-like biped BVH whose arm and spine motion is driven
by a hash of the audio bytes. CI uses stub mode. A missing backend without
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

PROVIDER = "emage"
TASKS = ("gesture",)
OUTPUTS = ("motion",)
AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg"}
DEFAULT_CONFIG = Path("/etc/blinder/emage.json")
HTTP_TIMEOUT_S = 3600
DEFAULT_FPS = 30.0
DEFAULT_FRAMES = 24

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
        "frames": {
            "type": "integer",
            "minimum": 2,
            "description": "Optional frame count. Stub mode defaults to 24.",
        },
        "seed": {
            "type": "integer",
            "description": "Optional generation seed forwarded to the backend.",
        },
        "import_motion": {
            "type": "boolean",
            "default": True,
            "description": "When true, a later job-status import can retarget the BVH.",
        },
        "target": {
            "type": "string",
            "description": "Optional armature name for a later import.",
        },
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_EMAGE_URL",
    "command": "BLINDER_EMAGE_CMD",
    "directory": "BLINDER_EMAGE_DIR",
    "python": "BLINDER_EMAGE_PYTHON",
    "stub": "BLINDER_EMAGE_STUB",
}

_BIPED = (
    ("Hips", None, (0.0, 0.9, 0.0), True),
    ("Spine", "Hips", (0.0, 0.12, 0.0), False),
    ("Spine1", "Spine", (0.0, 0.12, 0.0), False),
    ("Neck", "Spine1", (0.0, 0.1, 0.0), False),
    ("Head", "Neck", (0.0, 0.12, 0.0), False),
    ("LeftShoulder", "Spine1", (0.08, 0.08, 0.0), False),
    ("LeftArm", "LeftShoulder", (0.12, 0.0, 0.0), False),
    ("LeftForeArm", "LeftArm", (0.25, 0.0, 0.0), False),
    ("LeftHand", "LeftForeArm", (0.22, 0.0, 0.0), False),
    ("RightShoulder", "Spine1", (-0.08, 0.08, 0.0), False),
    ("RightArm", "RightShoulder", (-0.12, 0.0, 0.0), False),
    ("RightForeArm", "RightArm", (-0.25, 0.0, 0.0), False),
    ("RightHand", "RightForeArm", (-0.22, 0.0, 0.0), False),
    ("LeftUpLeg", "Hips", (0.1, -0.1, 0.0), False),
    ("LeftLeg", "LeftUpLeg", (0.0, -0.4, 0.0), False),
    ("LeftFoot", "LeftLeg", (0.0, -0.4, 0.0), False),
    ("RightUpLeg", "Hips", (-0.1, -0.1, 0.0), False),
    ("RightLeg", "RightUpLeg", (0.0, -0.4, 0.0), False),
    ("RightFoot", "RightLeg", (0.0, -0.4, 0.0), False),
)


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "EMAGE provider failed"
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
        env_config = _env_value("BLINDER_EMAGE_CONFIG")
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
        "EMAGE is not configured for Blinder. "
        + detail
        + " Set BLINDER_EMAGE_URL to an HTTP endpoint, or set "
        "BLINDER_EMAGE_CMD or BLINDER_EMAGE_DIR to a user-installed "
        "EMAGE CLI. Set BLINDER_EMAGE_STUB=1 for the offline stub. "
        "Blinder does not download EMAGE or its weights. See EMAGE.md."
    )


def _command_argv(settings: dict) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        fail(f"BLINDER_EMAGE_CMD is not a valid command ({exc})")
    if not parts:
        fail("BLINDER_EMAGE_CMD is empty")
    return parts


def _dir_script(root: Path) -> Path | None:
    for name in ("infer.py", "demo.py", "emage.py", "run.py"):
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
                "BLINDER_EMAGE_URL must be an http or https URL. "
                f"Got {url!r}. See EMAGE.md."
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
                    f"BLINDER_EMAGE_CMD does not exist ({command[0]})."
                )
        elif shutil.which(command[0]) is None:
            return _missing_backend_message(
                f"BLINDER_EMAGE_CMD is not on PATH ({command[0]})."
            )
        return None
    root = Path(directory)
    if not root.is_dir():
        return _missing_backend_message(f"BLINDER_EMAGE_DIR is not a directory ({directory}).")
    if _dir_script(root) is None:
        return _missing_backend_message(
            f"BLINDER_EMAGE_DIR has no infer.py, demo.py, emage.py, or run.py ({directory})."
        )
    python = settings.get("python")
    if python:
        executable = Path(python)
        if not executable.is_file() and shutil.which(python) is None:
            return _missing_backend_message(
                f"BLINDER_EMAGE_PYTHON is not a file ({python})."
            )
    return None


def registry_document(config_path: Path | None = None) -> dict:
    cache = os.environ.get("BLINDER_PROVIDER_CACHE", "/var/tmp/blinder-provider-cache")
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path)])
    stub = _truthy(os.environ.get("BLINDER_EMAGE_STUB", ""))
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


def _audio_input(paths: list[Path]) -> Path:
    audio = [path for path in paths if path.suffix.lower() in AUDIO_EXTS]
    unknown = [path for path in paths if path.suffix.lower() not in AUDIO_EXTS]
    if unknown:
        fail(
            "Unsupported input "
            + ", ".join(path.name for path in unknown)
            + ". Pass one audio file (.wav, .mp3, .flac, or .ogg)."
        )
    if len(audio) != 1:
        fail("Pass one audio file.")
    return audio[0]


def _resolved_parameters(parameters: dict) -> dict:
    fps = parameters.get("fps", DEFAULT_FPS)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or fps <= 0:
        fail("fps must be a positive number")
    resolved = {
        "fps": float(fps),
        "import_motion": parameters.get("import_motion", True),
        "frames": parameters.get("frames", DEFAULT_FRAMES),
    }
    if not isinstance(resolved["import_motion"], bool):
        fail("import_motion must be a boolean")
    frames = resolved["frames"]
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 2:
        fail("frames must be an integer >= 2")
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


def _audio_digest(path: Path, seed: int | None) -> bytes:
    hasher = hashlib.sha256()
    hasher.update(path.read_bytes())
    hasher.update(str(path.stat().st_size).encode("ascii"))
    if seed is not None:
        hasher.update(str(seed).encode("ascii"))
    return hasher.digest()


def _children_map() -> dict[str | None, list[str]]:
    children: dict[str | None, list[str]] = {None: []}
    for name, parent, _offset, _root in _BIPED:
        children.setdefault(name, [])
        children.setdefault(parent, []).append(name)
    return children


def write_biped_bvh(path: Path, frames: int, fps: float, digest: bytes) -> None:
    swing = 8.0 + digest[0] / 255.0 * 14.0
    spine = 3.0 + digest[1] / 255.0 * 6.0
    children = _children_map()
    by_name = {name: (parent, offset, root) for name, parent, offset, root in _BIPED}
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

    emit("Hips", 0)
    lines.append("MOTION")
    lines.append(f"Frames: {frames}")
    lines.append(f"Frame Time: {1.0 / fps:.7f}")
    order = []

    def walk(name: str) -> None:
        order.append(name)
        for child in children.get(name) or []:
            walk(child)

    walk("Hips")
    for index in range(frames):
        phase = (index / max(frames - 1, 1)) * math.tau
        left = swing * math.sin(phase)
        right = swing * math.sin(phase + math.pi)
        nod = spine * math.sin(phase * 0.5)
        values = []
        for name in order:
            if name == "Hips":
                values.extend([0.0, 0.9, 0.0, 0.0, 0.0, 0.0])
            elif name == "Spine":
                values.extend([0.0, nod, 0.0])
            elif name == "LeftArm":
                values.extend([0.0, left, 8.0])
            elif name == "RightArm":
                values.extend([0.0, right, -8.0])
            elif name == "LeftForeArm":
                values.extend([0.0, -abs(left) * 0.4, 0.0])
            elif name == "RightForeArm":
                values.extend([0.0, -abs(right) * 0.4, 0.0])
            else:
                values.extend([0.0, 0.0, 0.0])
        lines.append(" ".join(f"{value:.5f}" for value in values))
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def run_stub(audio: Path, params: dict) -> None:
    progress(0.15, "hash")
    digest = _audio_digest(audio, params.get("seed"))
    progress(0.55, "bvh")
    write_biped_bvh(Path("generated.bvh"), params["frames"], params["fps"], digest)
    motion = {
        "fps": params["fps"],
        "frames": params["frames"],
        "format": "bvh",
        "path": "generated.bvh",
        "skeleton": "biped",
        "stub": True,
        "digest": digest.hex()[:16],
    }
    Path("motion.json").write_text(json.dumps(motion) + "\n", encoding="utf-8")
    metadata = {
        "adapter": PROVIDER,
        "backend": "stub",
        "stub": True,
        "fps": params["fps"],
        "frames": params["frames"],
        "import_motion": params["import_motion"],
        "input": audio.name,
        "skeleton": "biped",
    }
    if "seed" in params:
        metadata["seed"] = params["seed"]
    if "target" in params:
        metadata["target"] = params["target"]
    _write_result(
        [
            {"type": "motion", "path": "generated.bvh"},
            {"type": "motion", "path": "motion.json"},
        ],
        metadata,
    )


def _cli_argv(settings: dict, audio: Path, output: Path, params: dict) -> list[str]:
    command = _command_argv(settings)
    python = settings.get("python") or sys.executable
    if command is None:
        script = _dir_script(Path(settings["directory"]))
        if script is None:
            fail(_missing_backend_message("BLINDER_EMAGE_DIR has no runnable script."))
        argv = [python, str(script)]
    elif command[0].endswith(".py"):
        argv = [python, *command]
    else:
        argv = list(command)
    argv.extend(["--input", str(audio), "--output", str(output), "--fps", str(params["fps"])])
    argv.extend(["--frames", str(params["frames"])])
    if "seed" in params:
        argv.extend(["--seed", str(params["seed"])])
    return argv


def _run_cli(settings: dict, audio: Path, output: Path, params: dict) -> list[str]:
    output.mkdir(parents=True, exist_ok=True)
    argv = _cli_argv(settings, audio, output, params)
    progress(0.2, "cli")
    try:
        completed = subprocess.run(
            argv,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as exc:
        fail(f"EMAGE CLI could not start ({exc}). See EMAGE.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"EMAGE CLI failed: {detail}")
    return argv


def _endpoint(url: str) -> str:
    trimmed = url.rstrip("/")
    if trimmed.endswith("/v1/gesture"):
        return trimmed
    return trimmed + "/v1/gesture"


def _multipart(fields: dict[str, str], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = "blinder-emage"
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
            fail(f"EMAGE HTTP response is not JSON ({exc})")
        if not isinstance(document, dict):
            fail("EMAGE HTTP response must be a JSON object")
        if isinstance(document.get("error"), str) and document["error"].strip():
            fail("EMAGE HTTP error: " + document["error"].strip())
        if isinstance(document.get("bvh"), str) and document["bvh"].lstrip().startswith("HIERARCHY"):
            (output / "generated.bvh").write_text(document["bvh"], encoding="utf-8")
            (output / "motion.json").write_text(json.dumps(document) + "\n", encoding="utf-8")
            return
        items = document.get("artifacts")
        if items is None and isinstance(document.get("data_base64"), str):
            items = [document]
        if not isinstance(items, list) or not items:
            fail("EMAGE HTTP response has no artifacts")
        for item in items:
            if not isinstance(item, dict):
                fail("EMAGE HTTP artifact must be an object")
            filename = item.get("filename") or "generated.bvh"
            encoded = item.get("data_base64")
            if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                fail("EMAGE HTTP artifact filename must be a bare file name")
            if not isinstance(encoded, str) or not encoded:
                fail(f"EMAGE HTTP artifact {filename} has no data_base64")
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as exc:
                fail(f"EMAGE HTTP artifact {filename} is not base64 ({exc})")
            (output / filename).write_bytes(data)
        return
    fail("EMAGE HTTP response was not BVH or a JSON artifact list")


def _run_http(settings: dict, audio: Path, params: dict, output: Path) -> str:
    url = _endpoint(settings["url"])
    body_params = {
        "fps": params["fps"],
        "frames": params["frames"],
        "import_motion": params["import_motion"],
    }
    if "seed" in params:
        body_params["seed"] = params["seed"]
    if "target" in params:
        body_params["target"] = params["target"]
    payload, content_type = _multipart(
        {"parameters": json.dumps(body_params, sort_keys=True)},
        [("input", audio)],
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
            f"EMAGE HTTP endpoint returned {exc.code} for {url}. "
            + (detail or "Check BLINDER_EMAGE_URL.")
        )
    except urllib.error.URLError as exc:
        fail(
            f"EMAGE HTTP endpoint is unreachable at {url} ({exc.reason}). "
            "Check BLINDER_EMAGE_URL. See EMAGE.md."
        )
    except TimeoutError:
        fail(f"EMAGE HTTP endpoint timed out at {url}. Check BLINDER_EMAGE_URL.")
    _write_http_artifacts(raw, response_type, output)
    return url


def _collect_motion(output: Path, work: Path) -> list[dict[str, str]]:
    bvh = None
    motion = None
    search = [work]
    if output.is_dir():
        search.append(output)
        search.extend(path for path in output.rglob("*") if path.is_dir())
    for folder in search:
        for path in sorted(folder.glob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() == ".bvh" and bvh is None:
                bvh = path
            if path.name == "motion.json" and motion is None:
                motion = path
    if bvh is None:
        fail("EMAGE wrote no BVH motion.")
    target_bvh = work / "generated.bvh"
    if bvh.resolve() != target_bvh.resolve():
        shutil.copy2(bvh, target_bvh)
    artifacts = [{"type": "motion", "path": "generated.bvh"}]
    target_motion = work / "motion.json"
    if motion is not None:
        if motion.resolve() != target_motion.resolve():
            shutil.copy2(motion, target_motion)
        artifacts.append({"type": "motion", "path": "motion.json"})
    elif not target_motion.is_file():
        target_motion.write_text(
            json.dumps({"format": "bvh", "path": "generated.bvh"}) + "\n",
            encoding="utf-8",
        )
        artifacts.append({"type": "motion", "path": "motion.json"})
    else:
        artifacts.append({"type": "motion", "path": "motion.json"})
    return artifacts


def _write_result(artifacts: list[dict[str, str]], metadata: dict) -> None:
    result = {"version": 1, "artifacts": artifacts, "metadata": metadata}
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")
    progress(1.0, "done")


def run_job(settings: dict) -> None:
    request = read_request()
    params = _resolved_parameters(request["_parameters"])
    audio = _audio_input(request["_paths"])
    progress(0.05, "starting")
    if settings.get("stub"):
        run_stub(audio, params)
        return
    work = Path.cwd()
    output = work / "emage_out"
    metadata = {
        "adapter": PROVIDER,
        "stub": False,
        "fps": params["fps"],
        "frames": params["frames"],
        "import_motion": params["import_motion"],
        "input": audio.name,
    }
    if "seed" in params:
        metadata["seed"] = params["seed"]
    if "target" in params:
        metadata["target"] = params["target"]
    if settings.get("url"):
        metadata["backend"] = "http"
        metadata["endpoint"] = _run_http(settings, audio, params, output)
    else:
        metadata["backend"] = "cli"
        metadata["command_flags"] = _run_cli(settings, audio, output, params)
    progress(0.9, "collect")
    artifacts = _collect_motion(output, work)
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
