#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""NVIDIA Audio2Face provider adapter. Blinder Provider Protocol v1.

Audio2Face is under the NVIDIA Open Model License. This script does not
import it, vendor its source, or download its weights. The host points the
adapter at an HTTP endpoint or at a user-installed CLI. Paths come from
``--config`` or the environment, never from the request.

Stub mode writes ``curves.json`` from a PCM WAV envelope, or from a short
synthetic envelope when the audio is not a readable WAV. CI uses stub mode.
A missing backend without stub writes error.json and exits nonzero.
"""

from __future__ import annotations

import base64
import json
import math
import os
import shlex
import shutil
import struct
import subprocess
import sys
import urllib.error
import urllib.request
import wave
from pathlib import Path

PROVIDER = "audio2face"
TASKS = ("lipsync",)
OUTPUTS = ("curves",)
AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg"}
DEFAULT_CONFIG = Path("/etc/blinder/audio2face.json")
HTTP_TIMEOUT_S = 3600
DEFAULT_FPS = 30.0

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "fps": {
            "type": "number",
            "exclusiveMinimum": 0,
            "default": DEFAULT_FPS,
            "description": "Curve sample rate. Default 30.",
        },
        "emotion": {
            "type": "string",
            "description": "Optional emotion label forwarded to the external backend.",
        },
        "import_curves": {
            "type": "boolean",
            "default": True,
            "description": "When true, a later job-status import can bake curves.json onto a face mesh.",
        },
        "target": {
            "type": "string",
            "description": "Optional face mesh name for a later import.",
        },
        "blink": {"type": "boolean", "description": "Ask the backend to include blink curves."},
        "saccades": {"type": "boolean", "description": "Ask the backend to include eye saccade curves."},
        "nods": {"type": "boolean", "description": "Ask the backend to include head nod values."},
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_AUDIO2FACE_URL",
    "command": "BLINDER_AUDIO2FACE_CMD",
    "directory": "BLINDER_AUDIO2FACE_DIR",
    "python": "BLINDER_AUDIO2FACE_PYTHON",
    "stub": "BLINDER_AUDIO2FACE_STUB",
}


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "Audio2Face provider failed"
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
    """Environment variables override the same fields in ``--config``."""
    if config_path is None:
        env_config = _env_value("BLINDER_AUDIO2FACE_CONFIG")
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
        "Audio2Face is not configured for Blinder. "
        + detail
        + " Set BLINDER_AUDIO2FACE_URL to an HTTP endpoint, or set "
        "BLINDER_AUDIO2FACE_CMD or BLINDER_AUDIO2FACE_DIR to a user-installed "
        "Audio2Face CLI. Set BLINDER_AUDIO2FACE_STUB=1 for the offline stub. "
        "Blinder does not download Audio2Face or its weights. See AUDIO2FACE.md."
    )


def _command_argv(settings: dict) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        fail(f"BLINDER_AUDIO2FACE_CMD is not a valid command ({exc})")
    if not parts:
        fail("BLINDER_AUDIO2FACE_CMD is empty")
    return parts


def install_error(settings: dict) -> str | None:
    if settings.get("stub"):
        return None
    url = settings.get("url")
    if url:
        if not (url.startswith("http://") or url.startswith("https://")):
            return (
                "BLINDER_AUDIO2FACE_URL must be an http or https URL. "
                f"Got {url!r}. See AUDIO2FACE.md."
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
                    f"BLINDER_AUDIO2FACE_CMD does not exist ({command[0]})."
                )
        elif shutil.which(command[0]) is None:
            return _missing_backend_message(
                f"BLINDER_AUDIO2FACE_CMD is not on PATH ({command[0]})."
            )
        return None
    root = Path(directory)
    if not root.is_dir():
        return _missing_backend_message(f"BLINDER_AUDIO2FACE_DIR is not a directory ({directory}).")
    script = _dir_script(root)
    if script is None:
        return _missing_backend_message(
            f"BLINDER_AUDIO2FACE_DIR has no infer.py, run.py, or audio2face.py ({directory})."
        )
    python = settings.get("python")
    if python:
        executable = Path(python)
        if not executable.is_file() and shutil.which(python) is None:
            return _missing_backend_message(
                f"BLINDER_AUDIO2FACE_PYTHON is not a file ({python})."
            )
    return None


def _dir_script(root: Path) -> Path | None:
    for name in ("infer.py", "run.py", "audio2face.py"):
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def registry_document(config_path: Path | None = None) -> dict:
    cache = os.environ.get("BLINDER_PROVIDER_CACHE", "/var/tmp/blinder-provider-cache")
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path)])
    stub = _truthy(os.environ.get("BLINDER_AUDIO2FACE_STUB", ""))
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
        "import_curves": parameters.get("import_curves", True),
    }
    if not isinstance(resolved["import_curves"], bool):
        fail("import_curves must be a boolean")
    if "emotion" in parameters:
        emotion = parameters["emotion"]
        if not isinstance(emotion, str):
            fail("emotion must be a string")
        resolved["emotion"] = emotion
    if "target" in parameters:
        target = parameters["target"]
        if not isinstance(target, str) or not target:
            fail("target must be a nonempty string")
        resolved["target"] = target
    for key in ("blink", "saccades", "nods"):
        if key in parameters:
            value = parameters[key]
            if not isinstance(value, bool):
                fail(f"{key} must be a boolean")
            resolved[key] = value
    return resolved


def _pcm_mono(path: Path) -> tuple[list[float], int] | None:
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
            raw = handle.readframes(frames)
    except (wave.Error, EOFError, OSError):
        return None
    if rate <= 0 or frames <= 0 or width not in (1, 2, 4):
        return None
    if width == 1:
        samples = [(byte - 128) / 128.0 for byte in raw]
    elif width == 2:
        count = len(raw) // 2
        samples = [value / 32768.0 for value in struct.unpack("<" + "h" * count, raw[: count * 2])]
    else:
        count = len(raw) // 4
        samples = [value / 2147483648.0 for value in struct.unpack("<" + "i" * count, raw[: count * 4])]
    if channels > 1:
        mono = []
        for index in range(0, len(samples) - channels + 1, channels):
            mono.append(sum(samples[index : index + channels]) / channels)
        samples = mono
    return samples, int(rate)


def _envelope_frames(samples: list[float], sample_rate: int, fps: float) -> list[float]:
    hop = max(1, int(round(sample_rate / fps)))
    window = max(hop, int(round(0.04 * sample_rate)))
    peak = max((abs(value) for value in samples), default=0.0) or 1.0
    envelopes = []
    for start in range(0, len(samples), hop):
        chunk = samples[start : start + window]
        if not chunk:
            break
        rms = math.sqrt(sum(value * value for value in chunk) / len(chunk)) / peak
        envelopes.append(float(min(1.0, max(0.0, rms))))
    return envelopes or [0.0]


def _synthetic_envelope(path: Path, fps: float) -> list[float]:
    size = path.stat().st_size
    count = max(8, min(90, int(round(fps * (0.4 + (size % 17) / 20.0)))))
    frames = []
    for index in range(count):
        phase = index / max(count - 1, 1)
        frames.append(0.15 + 0.55 * abs(math.sin(math.pi * phase * 3.0 + (size % 7) * 0.2)))
    return frames


def _shapes_from_envelope(envelope: float, emotion: str | None) -> dict[str, float]:
    scale = 1.0
    if emotion:
        lowered = emotion.lower()
        if "happy" in lowered or "joy" in lowered:
            scale = 1.1
        elif "sad" in lowered:
            scale = 0.75
        elif "angry" in lowered:
            scale = 1.2
    jaw = float(min(1.0, max(0.0, envelope * 0.85 * scale)))
    shapes = {}
    if jaw > 0.04:
        shapes["jaw_drop"] = jaw
        shapes["lower_lip_depressor_l"] = float(min(1.0, 0.45 * jaw))
        shapes["lower_lip_depressor_r"] = shapes["lower_lip_depressor_l"]
        if envelope > 0.35:
            shapes["lip_funneler_lt"] = float(min(1.0, 0.4 * envelope))
            shapes["lip_funneler_rt"] = shapes["lip_funneler_lt"]
    return shapes


def _idle_overlay(index: int, fps: float, params: dict, shapes: dict[str, float]) -> tuple[dict[str, float], float]:
    time = index / fps
    nod = 0.0
    if params.get("blink"):
        phase = time % 3.2
        if phase < 0.12:
            weight = float(math.sin(math.pi * phase / 0.12))
            shapes["eyes_closed_l"] = weight
            shapes["eyes_closed_r"] = weight
    if params.get("saccades"):
        step = int(time / 0.7)
        look = ("eyes_look_left_l", "eyes_look_right_l", "eyes_look_up_l", "eyes_look_down_l")[step % 4]
        shapes[look] = 0.25
        shapes[look[:-1] + "r"] = 0.25
    if params.get("nods"):
        nod = 0.035 * math.sin(2.0 * math.pi * time / 2.4)
    return shapes, nod


def run_stub(audio: Path, params: dict) -> None:
    progress(0.1, "read")
    decoded = _pcm_mono(audio) if audio.suffix.lower() == ".wav" else None
    if decoded is None:
        envelopes = _synthetic_envelope(audio, params["fps"])
        source = "synthetic"
    else:
        samples, rate = decoded
        envelopes = _envelope_frames(samples, rate, params["fps"])
        source = "wav"
    progress(0.55, "curves")
    frames = []
    emotion = params.get("emotion")
    for index, envelope in enumerate(envelopes):
        shapes = _shapes_from_envelope(envelope, emotion)
        shapes, nod = _idle_overlay(index, params["fps"], params, shapes)
        frames.append({"shapes": shapes, "nod": nod})
    document = {"fps": params["fps"], "frames": frames}
    Path("curves.json").write_text(json.dumps(document) + "\n", encoding="utf-8")
    metadata = {
        "adapter": PROVIDER,
        "backend": "stub",
        "stub": True,
        "source": source,
        "fps": params["fps"],
        "frames": len(frames),
        "import_curves": params["import_curves"],
        "input": audio.name,
    }
    if "emotion" in params:
        metadata["emotion"] = params["emotion"]
    if "target" in params:
        metadata["target"] = params["target"]
    _write_result([{"type": "curves", "path": "curves.json"}], metadata)


def _cli_argv(settings: dict, audio: Path, output: Path, params: dict) -> list[str]:
    command = _command_argv(settings)
    python = settings.get("python") or sys.executable
    if command is None:
        script = _dir_script(Path(settings["directory"]))
        if script is None:
            fail(_missing_backend_message("BLINDER_AUDIO2FACE_DIR has no runnable script."))
        argv = [python, str(script)]
    elif command[0].endswith(".py"):
        argv = [python, *command]
    else:
        argv = list(command)
    argv.extend(["--input", str(audio), "--output", str(output), "--fps", str(params["fps"])])
    if "emotion" in params:
        argv.extend(["--emotion", params["emotion"]])
    for key in ("blink", "saccades", "nods"):
        if params.get(key):
            argv.append(f"--{key}")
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
        fail(f"Audio2Face CLI could not start ({exc}). See AUDIO2FACE.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"Audio2Face CLI failed: {detail}")
    return argv


def _endpoint(url: str) -> str:
    trimmed = url.rstrip("/")
    if trimmed.endswith("/v1/lipsync"):
        return trimmed
    return trimmed + "/v1/lipsync"


def _multipart(fields: dict[str, str], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = "blinder-audio2face"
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
            fail(f"Audio2Face HTTP response is not JSON ({exc})")
        if not isinstance(document, dict):
            fail("Audio2Face HTTP response must be a JSON object")
        if isinstance(document.get("error"), str) and document["error"].strip():
            fail("Audio2Face HTTP error: " + document["error"].strip())
        if isinstance(document.get("frames"), list):
            (output / "curves.json").write_text(json.dumps(document) + "\n", encoding="utf-8")
            return
        items = document.get("artifacts")
        if items is None and isinstance(document.get("data_base64"), str):
            items = [document]
        if not isinstance(items, list) or not items:
            fail("Audio2Face HTTP response has no artifacts")
        for item in items:
            if not isinstance(item, dict):
                fail("Audio2Face HTTP artifact must be an object")
            filename = item.get("filename") or "curves.json"
            encoded = item.get("data_base64")
            if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                fail("Audio2Face HTTP artifact filename must be a bare file name")
            if not isinstance(encoded, str) or not encoded:
                fail(f"Audio2Face HTTP artifact {filename} has no data_base64")
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as exc:
                fail(f"Audio2Face HTTP artifact {filename} is not base64 ({exc})")
            (output / filename).write_bytes(data)
        return
    fail("Audio2Face HTTP response was not curves JSON or an artifact list")


def _run_http(settings: dict, audio: Path, params: dict, output: Path) -> str:
    url = _endpoint(settings["url"])
    body_params = {"fps": params["fps"], "import_curves": params["import_curves"]}
    for key in ("emotion", "target", "blink", "saccades", "nods"):
        if key in params:
            body_params[key] = params[key]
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
            f"Audio2Face HTTP endpoint returned {exc.code} for {url}. "
            + (detail or "Check BLINDER_AUDIO2FACE_URL.")
        )
    except urllib.error.URLError as exc:
        fail(
            f"Audio2Face HTTP endpoint is unreachable at {url} ({exc.reason}). "
            "Check BLINDER_AUDIO2FACE_URL. See AUDIO2FACE.md."
        )
    except TimeoutError:
        fail(f"Audio2Face HTTP endpoint timed out at {url}. Check BLINDER_AUDIO2FACE_URL.")
    _write_http_artifacts(raw, response_type, output)
    return url


def _collect_curves(output: Path, work: Path) -> Path:
    candidates = []
    if (work / "curves.json").is_file():
        candidates.append(work / "curves.json")
    if output.is_dir():
        for path in sorted(output.rglob("*.json")):
            if path.is_file() and path.name not in {"request.json", "result.json", "error.json", "progress.json"}:
                candidates.append(path)
    for path in candidates:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(document, dict) and isinstance(document.get("frames"), list):
            target = work / "curves.json"
            if path.resolve() != target.resolve():
                shutil.copy2(path, target)
            return target
    fail("Audio2Face wrote no curves.json with a frames list.")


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
    output = work / "audio2face_out"
    metadata = {
        "adapter": PROVIDER,
        "stub": False,
        "fps": params["fps"],
        "import_curves": params["import_curves"],
        "input": audio.name,
    }
    if "emotion" in params:
        metadata["emotion"] = params["emotion"]
    if "target" in params:
        metadata["target"] = params["target"]
    if settings.get("url"):
        metadata["backend"] = "http"
        metadata["endpoint"] = _run_http(settings, audio, params, output)
    else:
        metadata["backend"] = "cli"
        metadata["command_flags"] = _run_cli(settings, audio, output, params)
    progress(0.9, "collect")
    _collect_curves(output, work)
    _write_result([{"type": "curves", "path": "curves.json"}], metadata)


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
