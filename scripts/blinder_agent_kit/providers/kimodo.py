#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Kimodo provider adapter. Blinder Provider Protocol v1.

Kimodo generates humanoid motion from text and kinematic constraints. This
script does not import it, vendor its source, or download its weights. The
host points the adapter at an HTTP endpoint, a user-installed CLI, or a
clone directory. Paths come from ``--config`` or the environment, never
from the request.

Stub mode writes a synthetic BVH clip and does not call Kimodo. CI uses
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

TASKS = ("generate",)
OUTPUTS = ("motion",)
DEFAULT_CONFIG = Path("/etc/blinder/kimodo.json")
DEFAULT_FRAMES = 60
DEFAULT_FPS = 30.0
MAX_FRAMES = 300
HTTP_TIMEOUT_S = 1800
CLI_TIMEOUT_S = 1800
INFER_SCRIPTS = (
    "infer.py",
    "generate.py",
    "kimodo/scripts/generate.py",
    "scripts/generate.py",
)

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "prompt": {
            "type": "string",
            "description": "Motion prompt forwarded to Kimodo. The provider requires a nonempty prompt.",
        },
        "frames": {
            "type": "integer",
            "minimum": 2,
            "maximum": MAX_FRAMES,
            "default": DEFAULT_FRAMES,
            "description": "Clip length in frames.",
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
        "path": {
            "type": "array",
            "description": "Optional root waypoints. Each item is [x, y] or [x, y, z].",
            "items": {
                "type": "array",
                "minItems": 2,
                "maxItems": 3,
                "items": {"type": "number"},
            },
        },
        "keyframes": {
            "type": "array",
            "description": "Optional pose keyframes forwarded to the backend.",
            "items": {"type": "object"},
        },
        "targets": {
            "description": "Optional end-effector targets forwarded to the backend.",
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
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_KIMODO_URL",
    "command": "BLINDER_KIMODO_CMD",
    "directory": "BLINDER_KIMODO_DIR",
    "python": "BLINDER_KIMODO_PYTHON",
    "stub": "BLINDER_KIMODO_STUB",
}


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "Kimodo provider failed"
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
        env_config = _env_value("BLINDER_KIMODO_CONFIG")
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
        "Kimodo is not configured for Blinder. "
        + detail
        + " Set BLINDER_KIMODO_URL to an HTTP endpoint, or set "
        "BLINDER_KIMODO_CMD or BLINDER_KIMODO_DIR to a user-installed "
        "Kimodo CLI. Set BLINDER_KIMODO_STUB for a synthetic clip. "
        "Blinder does not download Kimodo or its weights. "
        "See KIMODO.md."
    )


def _command_argv(settings: dict) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        fail(f"BLINDER_KIMODO_CMD is not a valid command ({exc})")
    if not parts:
        fail("BLINDER_KIMODO_CMD is empty")
    return parts


def _find_infer_script(directory: str) -> Path | None:
    root = Path(directory)
    for relative in INFER_SCRIPTS:
        candidate = root / relative
        if candidate.is_file():
            return candidate
    generate_mod = root / "kimodo" / "scripts" / "generate.py"
    if generate_mod.is_file():
        return generate_mod
    return None


def install_error(settings: dict) -> str | None:
    if settings.get("stub"):
        return None
    url = settings.get("url")
    if url:
        if not (url.startswith("http://") or url.startswith("https://")):
            return (
                "BLINDER_KIMODO_URL must be an http or https URL. "
                f"Got {url!r}. See KIMODO.md."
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
                    f"BLINDER_KIMODO_CMD does not exist ({command[0]})."
                )
        elif shutil.which(command[0]) is None:
            return _missing_backend_message(
                f"BLINDER_KIMODO_CMD is not on PATH ({command[0]})."
            )
        if command[0].endswith(".py") or (len(command) > 1 and command[1].endswith(".py")):
            python = settings.get("python") or sys.executable
            if command[0].endswith(".py") and not Path(python).is_file() and shutil.which(python) is None:
                return _missing_backend_message(
                    f"BLINDER_KIMODO_PYTHON is not available ({python})."
                )
        return None
    root = Path(directory)
    if not root.is_dir():
        return _missing_backend_message(f"BLINDER_KIMODO_DIR is not a directory ({directory}).")
    script = _find_infer_script(directory)
    kimodo_gen = shutil.which("kimodo_gen")
    if script is None and kimodo_gen is None:
        looked = ", ".join(INFER_SCRIPTS)
        return _missing_backend_message(
            f"BLINDER_KIMODO_DIR has no infer script ({directory}). Looked for {looked} and kimodo_gen."
        )
    python = settings.get("python")
    if python:
        executable = Path(python)
        if not executable.is_file() and shutil.which(python) is None:
            return _missing_backend_message(
                f"BLINDER_KIMODO_PYTHON is not a file ({python})."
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
            "kimodo": {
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


def _as_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        fail(f"{label} must be a finite number")
    return float(value)


def _resolved_path(raw) -> list[tuple[float, float, float | None]] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw:
        fail("path must be a nonempty array of waypoints")
    points = []
    for index, item in enumerate(raw):
        if not isinstance(item, list) or len(item) not in (2, 3):
            fail(f"path[{index}] must be [x, y] or [x, y, z]")
        x = _as_number(item[0], f"path[{index}][0]")
        y = _as_number(item[1], f"path[{index}][1]")
        z = _as_number(item[2], f"path[{index}][2]") if len(item) == 3 else None
        points.append((x, y, z))
    return points


def _resolved_parameters(parameters: dict) -> dict:
    prompt = parameters.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        fail("prompt must be a nonempty string")
    frames = parameters.get("frames", DEFAULT_FRAMES)
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 2 or frames > MAX_FRAMES:
        fail(f"frames must be an integer from 2 to {MAX_FRAMES}")
    fps = parameters.get("fps", DEFAULT_FPS)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(float(fps)) or float(fps) <= 0:
        fail("fps must be a positive number")
    import_motion = parameters.get("import_motion", True)
    if not isinstance(import_motion, bool):
        fail("import_motion must be a boolean")
    foot_lock = parameters.get("foot_lock", True)
    if not isinstance(foot_lock, bool):
        fail("foot_lock must be a boolean")
    resolved = {
        "prompt": prompt.strip(),
        "frames": frames,
        "fps": float(fps),
        "import_motion": import_motion,
        "foot_lock": foot_lock,
        "path": _resolved_path(parameters.get("path")),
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
    if "keyframes" in parameters:
        keyframes = parameters["keyframes"]
        if not isinstance(keyframes, list):
            fail("keyframes must be an array")
        resolved["keyframes"] = keyframes
    if "targets" in parameters:
        resolved["targets"] = parameters["targets"]
    return resolved


def _fmt(value: float) -> str:
    number = float(f"{float(value):.6f}")
    if number == 0.0:
        number = 0.0
    return f"{number:.6f}"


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


def _walk_names(node: tuple, names: list[str]) -> None:
    names.append(node[0])
    for child in node[2]:
        _walk_names(child, names)


def _phase(index: int, frames: int, seed: int) -> float:
    shift = (seed % 17) * 0.01
    return ((index / max(frames - 1, 1)) * math.tau) + shift


def _sample_path(path: list[tuple[float, float, float | None]], frames: int) -> list[tuple[float, float, float]]:
    """Follow waypoints across the clip. [x, y] is the BVH ground plane (X, Z)."""
    if len(path) == 1:
        x, y, z = path[0]
        if z is None:
            return [(x, 0.95, y)] * frames
        return [(x, y, z)] * frames
    samples = []
    last = len(path) - 1
    for index in range(frames):
        t = 0.0 if frames == 1 else index / (frames - 1)
        scaled = t * last
        left = min(int(math.floor(scaled)), last - 1)
        frac = scaled - left
        ax, ay, az = path[left]
        bx, by, bz = path[left + 1]
        x = ax + (bx - ax) * frac
        y = ay + (by - ay) * frac
        if az is None and bz is None:
            samples.append((x, 0.95, y))
        else:
            az_v = 0.95 if az is None else az
            bz_v = 0.95 if bz is None else bz
            samples.append((x, az_v + (bz_v - az_v) * frac, y))
    return samples


def _biped_frame(index: int, frames: int, seed: int, root_xyz: tuple[float, float, float]) -> list[float]:
    phase = _phase(index, frames, seed)
    swing = 18.0 * math.sin(phase)
    arm = 12.0 * math.sin(phase + math.pi)
    x, y, z = root_xyz
    values = [x, y, z, 0.0, 0.0, 0.0]
    values.extend([0.0, 2.0 * math.sin(phase), 0.0])
    values.extend([0.0, 1.5 * math.sin(phase), 0.0])
    values.extend([0.0, 1.0 * math.sin(phase), 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, arm, 0.0])
    values.extend([0.0, abs(arm) * 0.3, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, -arm, 0.0])
    values.extend([0.0, abs(arm) * 0.3, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.6, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, -swing, 0.0])
    values.extend([0.0, -abs(swing) * 0.6, 0.0])
    values.extend([0.0, 0.0, 0.0])
    values.extend([0.0, 0.0, 0.0])
    return values


def write_stub_bvh(path: Path, frames: int, fps: float, seed: int, waypoints: list[tuple[float, float, float | None]] | None) -> None:
    tree = _biped_tree()
    lines = ["HIERARCHY"]
    _emit_joint(lines, tree[0], tree[1], 0, True, tree[2])
    lines.append("MOTION")
    lines.append(f"Frames: {frames}")
    lines.append(f"Frame Time: {_fmt(1.0 / fps)}")
    names: list[str] = []
    _walk_names(tree, names)
    expected = 6 + 3 * (len(names) - 1)
    if waypoints:
        roots = _sample_path(waypoints, frames)
    else:
        roots = [(0.0, 0.95, 0.025 * index) for index in range(frames)]
    for index in range(frames):
        values = _biped_frame(index, frames, seed, roots[index])
        if len(values) != expected:
            fail(f"Stub BVH channel count {len(values)} does not match skeleton {expected}")
        lines.append(" ".join(_fmt(value) for value in values))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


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
            fail(f"Kimodo HTTP response is not JSON ({exc})")
        if not isinstance(document, dict):
            fail("Kimodo HTTP response must be a JSON object")
        if isinstance(document.get("error"), str) and document["error"].strip():
            fail("Kimodo HTTP error: " + document["error"].strip())
        if isinstance(document.get("bvh"), str) and document["bvh"].lstrip().startswith("HIERARCHY"):
            bvh = document["bvh"]
            return bvh if bvh.endswith("\n") else bvh + "\n"
        encoded = document.get("bvh_base64")
        if isinstance(encoded, str) and encoded:
            try:
                decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            except (ValueError, TypeError, UnicodeError) as exc:
                fail(f"Kimodo HTTP bvh_base64 is not valid ({exc})")
            if not decoded.lstrip().startswith("HIERARCHY"):
                fail("Kimodo HTTP bvh_base64 did not decode to a BVH clip")
            return decoded if decoded.endswith("\n") else decoded + "\n"
        fail("Kimodo HTTP response has no BVH text, bvh field, or bvh_base64 field")
    fail("Kimodo HTTP response was not BVH text or JSON")
    raise AssertionError("unreachable")


def _http_body(params: dict) -> dict:
    body = {
        "prompt": params["prompt"],
        "frames": params["frames"],
        "fps": params["fps"],
        "path": None if params["path"] is None else [
            [point[0], point[1]] if point[2] is None else [point[0], point[1], point[2]]
            for point in params["path"]
        ],
        "keyframes": params.get("keyframes"),
        "targets": params.get("targets"),
    }
    if "seed" in params:
        body["seed"] = params["seed"]
    return body


def _run_http(settings: dict, params: dict) -> str:
    url = settings["url"]
    payload = json.dumps(_http_body(params)).encode("utf-8")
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
            f"Kimodo HTTP endpoint returned {exc.code} for {url}. "
            + (detail or "Check BLINDER_KIMODO_URL.")
        )
    except urllib.error.URLError as exc:
        fail(
            f"Kimodo HTTP endpoint is unreachable at {url} ({exc.reason}). "
            "Check BLINDER_KIMODO_URL. See KIMODO.md."
        )
    except TimeoutError:
        fail(f"Kimodo HTTP endpoint timed out at {url}. Check BLINDER_KIMODO_URL.")
    return _decode_bvh_response(raw, response_type)


def _write_constraints(params: dict, work: Path) -> Path | None:
    if params.get("path") is None and "keyframes" not in params and "targets" not in params:
        return None
    payload = {
        "path": None if params.get("path") is None else [
            [point[0], point[1]] if point[2] is None else [point[0], point[1], point[2]]
            for point in params["path"]
        ],
        "keyframes": params.get("keyframes"),
        "targets": params.get("targets"),
    }
    path = work / "kimodo_constraints.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _cli_argv(settings: dict, params: dict, output: Path, constraints: Path | None) -> list[str]:
    command = _command_argv(settings)
    python = settings.get("python") or sys.executable
    duration = params["frames"] / params["fps"]
    stock = False
    if command is None:
        directory = settings.get("directory")
        script = _find_infer_script(directory) if directory else None
        kimodo_gen = shutil.which("kimodo_gen")
        if script is not None:
            argv = [python, str(script)]
            stock = script.name == "generate.py"
        elif kimodo_gen:
            argv = [kimodo_gen]
            stock = True
        else:
            fail(_missing_backend_message("BLINDER_KIMODO_DIR has no infer script."))
    elif command[0].endswith(".py"):
        argv = [python, *command]
        stock = command[0].endswith("generate.py") or command[0].endswith("kimodo_gen")
    else:
        argv = list(command)
        stock = Path(command[0]).name in {"kimodo_gen", "generate.py"}
    if stock:
        argv.extend([
            params["prompt"],
            "--duration", str(duration),
            "--output", str(output.with_suffix("")),
            "--bvh",
        ])
        if "seed" in params:
            argv.extend(["--seed", str(params["seed"])])
        if constraints is not None:
            argv.extend(["--constraints", str(constraints)])
        if not params["foot_lock"]:
            argv.append("--no-postprocess")
        return argv
    argv.extend([
        "--prompt", params["prompt"],
        "--frames", str(params["frames"]),
        "--fps", str(params["fps"]),
        "--output", str(output),
    ])
    if "seed" in params:
        argv.extend(["--seed", str(params["seed"])])
    if constraints is not None:
        argv.extend(["--constraints", str(constraints)])
    return argv


def _collect_bvh(output: Path, search_roots: list[Path]) -> str:
    candidates = [output, output.with_suffix(".bvh")]
    for path in candidates:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if text.lstrip().startswith("HIERARCHY"):
                return text if text.endswith("\n") else text + "\n"
    found: list[Path] = []
    for root in search_roots:
        if root.is_file() and root.suffix.lower() == ".bvh":
            found.append(root)
        elif root.is_dir():
            found.extend(sorted(path for path in root.rglob("*.bvh") if path.is_file()))
    if not found:
        fail("Kimodo wrote no BVH clip. Expected generated.bvh or another .bvh file. Pass --bvh to kimodo_gen.")
    text = found[0].read_text(encoding="utf-8", errors="replace")
    if not text.lstrip().startswith("HIERARCHY"):
        fail(f"Kimodo BVH {found[0].name} does not start with HIERARCHY")
    return text if text.endswith("\n") else text + "\n"


def _run_cli(settings: dict, params: dict) -> str:
    work = Path.cwd()
    output = work / "generated.bvh"
    constraints = _write_constraints(params, work)
    argv = _cli_argv(settings, params, output, constraints)
    progress(0.35, "infer")
    env = os.environ.copy()
    env["BLINDER_KIMODO_PROMPT"] = params["prompt"]
    env["BLINDER_KIMODO_FRAMES"] = str(params["frames"])
    env["BLINDER_KIMODO_FPS"] = str(params["fps"])
    if "seed" in params:
        env["BLINDER_KIMODO_SEED"] = str(params["seed"])
    try:
        completed = subprocess.run(
            argv,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            timeout=CLI_TIMEOUT_S,
            cwd=str(work),
        )
    except subprocess.TimeoutExpired:
        fail("Kimodo CLI timed out. See KIMODO.md.")
    except OSError as exc:
        fail(f"Kimodo CLI could not start ({exc}). See KIMODO.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"Kimodo CLI failed: {detail}")
    search = [output, work]
    if settings.get("directory"):
        search.append(Path(settings["directory"]))
    return _collect_bvh(output, search)


def _write_outputs(bvh: str, params: dict, stub: bool) -> None:
    Path("generated.bvh").write_text(bvh if bvh.endswith("\n") else bvh + "\n", encoding="utf-8")
    motion = {
        "fps": params["fps"],
        "frames": params["frames"],
        "format": "bvh",
        "provider": "kimodo",
    }
    Path("motion.json").write_text(json.dumps(motion) + "\n", encoding="utf-8")
    metadata = {
        "adapter": "kimodo",
        "stub": stub,
        "import_motion": params["import_motion"],
        "fps": params["fps"],
        "frames": params["frames"],
        "prompt": params["prompt"],
        "foot_lock": params["foot_lock"],
    }
    if "target" in params:
        metadata["target"] = params["target"]
    if "seed" in params:
        metadata["seed"] = params["seed"]
    if params.get("path") is not None:
        metadata["path"] = True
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
    write_stub_bvh(Path("generated.bvh"), params["frames"], params["fps"], seed, params.get("path"))
    bvh = Path("generated.bvh").read_text(encoding="utf-8")
    _write_outputs(bvh, params, True)


def run_job(settings: dict) -> None:
    request = read_request()
    params = _resolved_parameters(request["_parameters"])
    progress(0.05, "starting")
    if settings.get("stub"):
        run_stub(params)
        return
    if settings.get("url"):
        bvh = _run_http(settings, params)
    else:
        bvh = _run_cli(settings, params)
    _write_outputs(bvh, params, False)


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
