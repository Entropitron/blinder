#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""ActionMeshV2 provider adapter. Blinder Provider Protocol v1.

ActionMeshV2 is Meta's noncommercial research model. This script does not
import it, vendor its source, or download its weights. The host points the
adapter at an HTTP endpoint or at a user-installed CLI. Paths come from
``--config`` or the environment, never from the request.

A missing or unreachable backend writes error.json and exits nonzero.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

TASKS = ("animate", "video_to_4d")
OUTPUTS = ("mesh",)
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
FRAME_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
MESH_EXTS = {".glb", ".gltf", ".obj", ".usd", ".usda", ".usdc", ".usdz"}
ARTIFACT_EXTS = {".glb", ".gltf", ".obj", ".usd", ".usda", ".usdc", ".usdz"}
OUTPUT_FORMATS = ("glb", "usd")
MIN_FRAMES = 16
DEFAULT_CONFIG = Path("/etc/blinder/actionmesh_v2.json")
HTTP_TIMEOUT_S = 3600

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "low_vram": {
            "type": "boolean",
            "default": False,
            "description": "Pass --low_vram to the external CLI, or low_vram in the HTTP body. Use this on a 12 GB GPU.",
        },
        "fps": {
            "type": "number",
            "exclusiveMinimum": 0,
            "description": "Playback rate forwarded to the external backend when set.",
        },
        "seed": {
            "type": "integer",
            "description": "Generation seed forwarded to the external backend when set.",
        },
        "output_format": {
            "type": "string",
            "enum": list(OUTPUT_FORMATS),
            "default": "glb",
            "description": "Preferred mesh suffix. ActionMeshV2 writes animated.glb; a USD file is kept when the backend returns one.",
        },
        "import_mesh": {
            "type": "boolean",
            "default": True,
            "description": "When true, the first completed blinder_job_status imports the animated mesh into the current scene.",
        },
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_ACTIONMESH_V2_URL",
    "command": "BLINDER_ACTIONMESH_V2_CMD",
    "directory": "ACTIONMESH_V2_DIR",
    "python": "BLINDER_ACTIONMESH_V2_PYTHON",
}


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "ActionMeshV2 provider failed"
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


def load_config(path: Path | None) -> dict[str, str]:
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
    loaded: dict[str, str] = {}
    for key in _CONFIG_KEYS:
        if key not in payload or payload[key] is None:
            continue
        value = payload[key]
        if not isinstance(value, str) or not value.strip():
            fail(f"Config key {key!r} must be a non-empty string")
        loaded[key] = value.strip()
    return loaded


def settings_from(config_path: Path | None) -> dict[str, str]:
    """Environment variables override the same fields in ``--config``."""
    if config_path is None:
        env_config = _env_value("BLINDER_ACTIONMESH_V2_CONFIG")
        if env_config:
            config_path = Path(env_config)
        elif DEFAULT_CONFIG.is_file():
            config_path = DEFAULT_CONFIG
    file_cfg = load_config(config_path)
    resolved: dict[str, str] = {}
    for key, env_name in _CONFIG_KEYS.items():
        env_value = _env_value(env_name)
        if env_value is not None:
            resolved[key] = env_value
        elif key in file_cfg:
            resolved[key] = file_cfg[key]
    if "directory" not in resolved:
        alias = _env_value("BLINDER_ACTIONMESH_V2_DIR")
        if alias:
            resolved["directory"] = alias
    return resolved


def _missing_backend_message(detail: str) -> str:
    return (
        "ActionMeshV2 is not configured for Blinder. "
        + detail
        + " Set BLINDER_ACTIONMESH_V2_URL to an HTTP endpoint, or set "
        "BLINDER_ACTIONMESH_V2_CMD or ACTIONMESH_V2_DIR to a user-installed "
        "ActionMeshV2 CLI. Blinder does not download ActionMeshV2, its weights, "
        "or its noncommercial dependencies. See ACTIONMESH_V2.md."
    )


def _command_argv(settings: dict[str, str]) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        fail(f"BLINDER_ACTIONMESH_V2_CMD is not a valid command ({exc})")
    if not parts:
        fail("BLINDER_ACTIONMESH_V2_CMD is empty")
    return parts


def install_error(settings: dict[str, str]) -> str | None:
    url = settings.get("url")
    if url:
        if not (url.startswith("http://") or url.startswith("https://")):
            return (
                "BLINDER_ACTIONMESH_V2_URL must be an http or https URL. "
                f"Got {url!r}. See ACTIONMESH_V2.md."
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
                    f"BLINDER_ACTIONMESH_V2_CMD does not exist ({command[0]})."
                )
        elif shutil.which(command[0]) is None:
            return _missing_backend_message(
                f"BLINDER_ACTIONMESH_V2_CMD is not on PATH ({command[0]})."
            )
        if command[0].endswith(".py") or (len(command) > 1 and command[1].endswith(".py")):
            python = settings.get("python") or sys.executable
            if command[0].endswith(".py") and not Path(python).is_file() and shutil.which(python) is None:
                return _missing_backend_message(
                    f"BLINDER_ACTIONMESH_V2_PYTHON is not available ({python})."
                )
        return None
    root = Path(directory)
    script = root / "inference" / "video_to_4d.py"
    if not root.is_dir():
        return _missing_backend_message(f"ACTIONMESH_V2_DIR is not a directory ({directory}).")
    if not script.is_file():
        return _missing_backend_message(
            f"ACTIONMESH_V2_DIR has no inference/video_to_4d.py ({directory})."
        )
    python = settings.get("python")
    if python:
        executable = Path(python)
        if not executable.is_file() and shutil.which(python) is None:
            return _missing_backend_message(
                f"BLINDER_ACTIONMESH_V2_PYTHON is not a file ({python})."
            )
    return None


def registry_document(config_path: Path | None = None) -> dict:
    cache = os.environ.get("BLINDER_PROVIDER_CACHE", "/var/tmp/blinder-provider-cache")
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path)])
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            "actionmesh_v2": {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": list(OUTPUTS),
                "deterministic": False,
                "timeout_s": 3600,
                "hardware": "cuda",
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


def _classify(paths: list[Path]) -> tuple[Path | None, list[Path], Path | None]:
    videos = [path for path in paths if path.suffix.lower() in VIDEO_EXTS]
    frames = [path for path in paths if path.suffix.lower() in FRAME_EXTS]
    meshes = [path for path in paths if path.suffix.lower() in MESH_EXTS]
    unknown = [
        path for path in paths
        if path.suffix.lower() not in VIDEO_EXTS | FRAME_EXTS | MESH_EXTS
    ]
    if unknown:
        fail(
            "Unsupported input "
            + ", ".join(path.name for path in unknown)
            + ". Pass a video, frame images, and an optional .glb, .usd, or .obj mesh."
        )
    if len(videos) > 1:
        fail("Pass one video.")
    if len(meshes) > 1:
        fail("Pass at most one reference mesh (.glb, .usd, or .obj).")
    if videos and frames:
        fail("Pass a video or frame images, not both.")
    if not videos and not frames:
        fail("Pass a video or at least 16 frame images.")
    if frames and len(frames) < MIN_FRAMES:
        fail(f"A frame sequence needs at least {MIN_FRAMES} images. Got {len(frames)}.")
    frames = sorted(frames, key=lambda path: path.name)
    return (videos[0] if videos else None), frames, (meshes[0] if meshes else None)


def _resolved_parameters(parameters: dict) -> dict:
    output_format = parameters.get("output_format", "glb")
    if output_format not in OUTPUT_FORMATS:
        fail("output_format must be glb or usd")
    low_vram = parameters.get("low_vram", False)
    if not isinstance(low_vram, bool):
        fail("low_vram must be a boolean")
    import_mesh = parameters.get("import_mesh", True)
    if not isinstance(import_mesh, bool):
        fail("import_mesh must be a boolean")
    resolved = {
        "low_vram": low_vram,
        "output_format": output_format,
        "import_mesh": import_mesh,
    }
    if "fps" in parameters:
        fps = parameters["fps"]
        if isinstance(fps, bool) or not isinstance(fps, (int, float)) or fps <= 0:
            fail("fps must be a positive number")
        resolved["fps"] = float(fps)
    if "seed" in parameters:
        seed = parameters["seed"]
        if isinstance(seed, bool) or not isinstance(seed, int):
            fail("seed must be an integer")
        resolved["seed"] = seed
    return resolved


def _stage_input(video: Path | None, frames: list[Path], work: Path) -> Path:
    if video is not None:
        return video
    folder = work / "frames_in"
    folder.mkdir(parents=True, exist_ok=True)
    for index, frame in enumerate(frames):
        target = folder / f"{index:04d}{frame.suffix.lower()}"
        shutil.copy2(frame, target)
    return folder


def _cli_argv(settings: dict[str, str], source: Path, output: Path, asset: Path | None, params: dict) -> list[str]:
    command = _command_argv(settings)
    python = settings.get("python") or sys.executable
    if command is None:
        script = Path(settings["directory"]) / "inference" / "video_to_4d.py"
        argv = [python, str(script)]
    elif command[0].endswith(".py"):
        argv = [python, *command]
    else:
        argv = list(command)
    argv.extend(["--input", str(source), "--output", str(output)])
    if asset is not None:
        argv.extend(["--asset", str(asset)])
    if params["low_vram"]:
        argv.append("--low_vram")
    # The public ActionMeshV2 CLI documents --input, --output, --asset, and
    # --low_vram. fps, seed, and output_format go to a custom command, which
    # can be a wrapper. The stock script receives them only in the environment.
    if command is not None:
        if "fps" in params:
            argv.extend(["--fps", str(params["fps"])])
        if "seed" in params:
            argv.extend(["--seed", str(params["seed"])])
        argv.extend(["--output_format", params["output_format"]])
    return argv


def _run_cli(settings: dict[str, str], source: Path, output: Path, asset: Path | None, params: dict) -> list[str]:
    output.mkdir(parents=True, exist_ok=True)
    argv = _cli_argv(settings, source, output, asset, params)
    progress(0.2, "cli")
    env = os.environ.copy()
    env["BLINDER_ACTIONMESH_V2_LOW_VRAM"] = "1" if params["low_vram"] else "0"
    if "fps" in params:
        env["BLINDER_ACTIONMESH_V2_FPS"] = str(params["fps"])
    if "seed" in params:
        env["BLINDER_ACTIONMESH_V2_SEED"] = str(params["seed"])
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
        fail(f"ActionMeshV2 CLI could not start ({exc}). See ACTIONMESH_V2.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"ActionMeshV2 CLI failed: {detail}")
    return argv


def _endpoint(url: str) -> str:
    trimmed = url.rstrip("/")
    if trimmed.endswith("/v1/animate"):
        return trimmed
    return trimmed + "/v1/animate"


def _multipart(fields: dict[str, str], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = "blinder-actionmesh-v2"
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
    if kind == "application/json" or payload[:1] in (b"{", b"["):
        try:
            document = json.loads(payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            fail(f"ActionMeshV2 HTTP response is not JSON ({exc})")
        if not isinstance(document, dict):
            fail("ActionMeshV2 HTTP response must be a JSON object")
        if isinstance(document.get("error"), str) and document["error"].strip():
            fail("ActionMeshV2 HTTP error: " + document["error"].strip())
        items = document.get("artifacts")
        if items is None and isinstance(document.get("data_base64"), str):
            items = [document]
        if not isinstance(items, list) or not items:
            fail("ActionMeshV2 HTTP response has no artifacts")
        for item in items:
            if not isinstance(item, dict):
                fail("ActionMeshV2 HTTP artifact must be an object")
            filename = item.get("filename")
            encoded = item.get("data_base64")
            if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                fail("ActionMeshV2 HTTP artifact filename must be a bare file name")
            if not isinstance(encoded, str) or not encoded:
                fail(f"ActionMeshV2 HTTP artifact {filename} has no data_base64")
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as exc:
                fail(f"ActionMeshV2 HTTP artifact {filename} is not base64 ({exc})")
            (output / filename).write_bytes(data)
        return
    if payload.startswith(b"glTF"):
        (output / "animated.glb").write_bytes(payload)
        return
    if payload.startswith(b"#usda") or payload.startswith(b"PXR-USDC"):
        (output / "animated.usd").write_bytes(payload)
        return
    fail("ActionMeshV2 HTTP response was not a mesh or a JSON artifact list")


def _run_http(settings: dict[str, str], video: Path | None, frames: list[Path], asset: Path | None, params: dict, output: Path) -> str:
    url = _endpoint(settings["url"])
    body_params = {
        "low_vram": params["low_vram"],
        "output_format": params["output_format"],
    }
    if "fps" in params:
        body_params["fps"] = params["fps"]
    if "seed" in params:
        body_params["seed"] = params["seed"]
    files: list[tuple[str, Path]] = []
    if video is not None:
        files.append(("input", video))
    for frame in frames:
        files.append(("frames", frame))
    if asset is not None:
        files.append(("asset", asset))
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
            f"ActionMeshV2 HTTP endpoint returned {exc.code} for {url}. "
            + (detail or "Check BLINDER_ACTIONMESH_V2_URL.")
        )
    except urllib.error.URLError as exc:
        fail(
            f"ActionMeshV2 HTTP endpoint is unreachable at {url} ({exc.reason}). "
            "Check BLINDER_ACTIONMESH_V2_URL. See ACTIONMESH_V2.md."
        )
    except TimeoutError:
        fail(f"ActionMeshV2 HTTP endpoint timed out at {url}. Check BLINDER_ACTIONMESH_V2_URL.")
    _write_http_artifacts(raw, response_type, output)
    return url


def _collect(output: Path, work: Path, preferred: str) -> list[dict[str, str]]:
    found: list[Path] = []
    if output.is_dir():
        for path in sorted(output.rglob("*")):
            if path.is_file() and path.suffix.lower() in ARTIFACT_EXTS:
                found.append(path)
    if not found:
        fail("ActionMeshV2 wrote no mesh. Expected animated.glb, a USD file, or frame meshes.")
    preferred_names = []
    if preferred == "usd":
        preferred_names = ["animated.usd", "animated.usdc", "animated.usda", "animated.usdz"]
    preferred_names.append("animated.glb")
    ordered: list[Path] = []
    for name in preferred_names:
        for path in found:
            if path.name == name and path not in ordered:
                ordered.append(path)
    for path in found:
        if path not in ordered:
            ordered.append(path)
    artifacts = []
    used: set[str] = set()
    for path in ordered:
        relative = path.relative_to(output).as_posix()
        if relative in used or Path(relative).name in {"request.json", "result.json", "error.json", "progress.json"}:
            relative = path.name
        if relative in used:
            relative = f"mesh_{len(used)}{path.suffix.lower()}"
        target = work / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.resolve() != target.resolve():
            shutil.copy2(path, target)
        used.add(relative)
        artifacts.append({"type": "mesh", "path": relative})
    return artifacts


def run_job(settings: dict[str, str]) -> None:
    request = read_request()
    params = _resolved_parameters(request["_parameters"])
    video, frames, asset = _classify(request["_paths"])
    work = Path.cwd()
    source = _stage_input(video, frames, work)
    output = work / "actionmesh_out"
    progress(0.05, "starting")
    metadata = {
        "adapter": "actionmesh_v2",
        "low_vram": params["low_vram"],
        "output_format": params["output_format"],
        "import_mesh": params["import_mesh"],
        "input": "video" if video is not None else "frames",
        "reference_mesh": asset.name if asset is not None else None,
    }
    if "fps" in params:
        metadata["fps"] = params["fps"]
    if "seed" in params:
        metadata["seed"] = params["seed"]
    if settings.get("url"):
        metadata["backend"] = "http"
        metadata["endpoint"] = _run_http(settings, video, frames, asset, params, output)
    else:
        metadata["backend"] = "cli"
        metadata["command_flags"] = _run_cli(settings, source, output, asset, params)
    progress(0.9, "collect")
    artifacts = _collect(output, work, params["output_format"])
    metadata["written_format"] = Path(artifacts[0]["path"]).suffix.lower().lstrip(".")
    result = {"version": 1, "artifacts": artifacts, "metadata": metadata}
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")
    progress(1.0, "done")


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
