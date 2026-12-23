#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""External image and texture generator. Blinder Provider Protocol v1.

This adapter does not vendor a model, download weights, or open a network
connection until a job asks for an image. The host points it at an HTTP
endpoint or a local CLI. Paths come from ``--config``, the environment, or
an explicit call, never from a guessed vendor default.

A missing backend is reported to the caller. Importing this module does not
require a configured generator.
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
import urllib.parse
import urllib.request
from pathlib import Path

TASKS = ("generate_image", "image_gen")
OUTPUTS = ("image",)
DEFAULT_CONFIG = Path("/etc/blinder/image_gen.json")
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_WIDTH = 1024
DEFAULT_HEIGHT = 1024
MIN_SIDE = 16
MAX_SIDE = 4096
PNG_SIG = b"\x89PNG\r\n\x1a\n"
JPEG_SIG = b"\xff\xd8\xff"
_TRUE_FLAGS = frozenset({"1", "true", "yes", "on"})
_METADATA_HOSTS = frozenset({"169.254.169.254", "metadata.google.internal"})

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["prompt"],
    "properties": {
        "prompt": {"type": "string", "minLength": 1, "description": "Image or texture prompt."},
        "negative_prompt": {"type": "string", "description": "Optional negative prompt forwarded to the backend."},
        "width": {"type": "integer", "minimum": MIN_SIDE, "maximum": MAX_SIDE, "default": DEFAULT_WIDTH},
        "height": {"type": "integer", "minimum": MIN_SIDE, "maximum": MAX_SIDE, "default": DEFAULT_HEIGHT},
        "seed": {"type": "integer", "description": "Optional generation seed."},
        "tileable": {"type": "boolean", "default": False, "description": "Ask the backend for a tileable texture."},
        "output_path": {"type": "string", "description": "Optional absolute PNG or JPEG path for the written image."},
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_IMAGE_GEN_URL",
    "command": "BLINDER_IMAGE_GEN_CMD",
    "timeout_s": "BLINDER_IMAGE_GEN_TIMEOUT",
    "api_key": "BLINDER_IMAGE_GEN_API_KEY",
    "model": "BLINDER_IMAGE_GEN_MODEL",
}


class ImageGenError(Exception):
    """Structured generator failure. ``code`` is stable for callers."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict:
        payload = {"ok": False, "code": self.code, "error": self.message}
        payload.update(self.details)
        return payload


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "Image generator failed"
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
        raise ImageGenError("CONFIG", f"Config file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ImageGenError("CONFIG", f"Config file is not JSON: {path} ({exc})") from exc
    if not isinstance(payload, dict):
        raise ImageGenError("CONFIG", "Config file must be a JSON object")
    unknown = sorted(set(payload) - set(_CONFIG_KEYS))
    if unknown:
        raise ImageGenError(
            "CONFIG",
            "Unknown config keys " + ", ".join(unknown) + ". Expected " + ", ".join(sorted(_CONFIG_KEYS)) + ".",
        )
    loaded: dict[str, str] = {}
    for key in _CONFIG_KEYS:
        if key not in payload or payload[key] is None:
            continue
        value = payload[key]
        if key == "timeout_s" and isinstance(value, (int, float)) and not isinstance(value, bool):
            loaded[key] = str(value)
            continue
        if not isinstance(value, str) or not value.strip():
            raise ImageGenError("CONFIG", f"Config key {key!r} must be a non-empty string")
        loaded[key] = value.strip()
    return loaded


def settings_from(
    config_path: Path | None = None,
    *,
    url: str | None = None,
    command: str | None = None,
    timeout_s: float | None = None,
) -> dict[str, str]:
    """Explicit arguments override environment variables, which override ``--config``."""
    if config_path is None:
        env_config = _env_value("BLINDER_IMAGE_GEN_CONFIG")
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
    if isinstance(url, str) and url.strip():
        resolved["url"] = url.strip()
    if isinstance(command, str) and command.strip():
        resolved["command"] = command.strip()
    if timeout_s is not None:
        resolved["timeout_s"] = str(timeout_s)
    return resolved


def timeout_seconds(settings: dict[str, str]) -> float:
    raw = settings.get("timeout_s")
    if raw is None:
        return DEFAULT_TIMEOUT_S
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ImageGenError("CONFIG", f"BLINDER_IMAGE_GEN_TIMEOUT must be a positive number, got {raw!r}") from exc
    if value <= 0:
        raise ImageGenError("CONFIG", "BLINDER_IMAGE_GEN_TIMEOUT must be a positive number")
    return value


def _missing_backend_message(detail: str) -> str:
    return (
        "Image generator is not configured for Blinder. "
        + detail
        + " Set BLINDER_IMAGE_GEN_URL to an HTTP endpoint, or set "
        "BLINDER_IMAGE_GEN_CMD to a local CLI. Blinder does not download an image model."
    )


def command_argv(settings: dict[str, str]) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        raise ImageGenError("CONFIG", f"BLINDER_IMAGE_GEN_CMD is not a valid command ({exc})") from exc
    if not parts:
        raise ImageGenError("CONFIG", "BLINDER_IMAGE_GEN_CMD is empty")
    return parts


def install_error(settings: dict[str, str]) -> str | None:
    url = settings.get("url")
    if url:
        if not (url.startswith("http://") or url.startswith("https://")):
            return "BLINDER_IMAGE_GEN_URL must be an http or https URL. " f"Got {url!r}."
        return None
    try:
        command = command_argv(settings)
    except ImageGenError as exc:
        return exc.message
    if command is None:
        return _missing_backend_message("No HTTP URL and no CLI command are set.")
    executable = Path(command[0])
    if executable.is_absolute() or len(executable.parts) > 1:
        if not executable.is_file():
            return _missing_backend_message(f"BLINDER_IMAGE_GEN_CMD does not exist ({command[0]}).")
    elif shutil.which(command[0]) is None:
        return _missing_backend_message(f"BLINDER_IMAGE_GEN_CMD is not on PATH ({command[0]}).")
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
            "image_gen": {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": list(OUTPUTS),
                "deterministic": False,
                "timeout_s": 600,
                "parameters": PARAMETER_SCHEMA,
            }
        },
    }


def _side(name: str, value, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ImageGenError("INVALID_PARAM", f"{name} must be an integer")
    if value < MIN_SIDE or value > MAX_SIDE:
        raise ImageGenError("INVALID_PARAM", f"{name} must be between {MIN_SIDE} and {MAX_SIDE}")
    return value


def normalize_request(
    *,
    prompt: str,
    negative_prompt: str | None = None,
    width: int | None = None,
    height: int | None = None,
    seed: int | None = None,
    tileable: bool = False,
    reference_image: str | None = None,
) -> dict:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ImageGenError("INVALID_PARAM", "prompt must be a non-empty string")
    if negative_prompt is not None and not isinstance(negative_prompt, str):
        raise ImageGenError("INVALID_PARAM", "negative_prompt must be a string")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise ImageGenError("INVALID_PARAM", "seed must be an integer")
    if not isinstance(tileable, bool):
        raise ImageGenError("INVALID_PARAM", "tileable must be a boolean")
    reference = None
    if reference_image is not None:
        if not isinstance(reference_image, str) or not reference_image.strip():
            raise ImageGenError("INVALID_PARAM", "reference_image must be a file path")
        reference = Path(reference_image)
        if not reference.is_file():
            raise ImageGenError("INVALID_PARAM", f"reference_image is not a file: {reference_image}")
    return {
        "prompt": prompt.strip(),
        "negative_prompt": negative_prompt.strip() if isinstance(negative_prompt, str) and negative_prompt.strip() else None,
        "width": _side("width", width, DEFAULT_WIDTH),
        "height": _side("height", height, DEFAULT_HEIGHT),
        "seed": seed,
        "tileable": tileable,
        "reference_image": str(reference) if reference is not None else None,
    }


def image_kind(data: bytes) -> str | None:
    if data.startswith(PNG_SIG):
        return "png"
    if data.startswith(JPEG_SIG):
        return "jpeg"
    return None


def _decode_b64(text: str) -> bytes:
    raw = text.strip()
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        return base64.b64decode(raw, validate=False)
    except (ValueError, TypeError) as exc:
        raise ImageGenError("BAD_RESPONSE", f"Image payload is not base64 ({exc})") from exc


def _allow_external_urls() -> bool:
    raw = os.environ.get("BLINDER_IMAGE_GEN_ALLOW_EXTERNAL_URLS", "")
    return raw.strip().lower() in _TRUE_FLAGS


def _url_origin(url: str) -> tuple[str, str, int]:
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.port is not None:
        port = int(parsed.port)
    elif scheme == "https":
        port = 443
    elif scheme == "http":
        port = 80
    else:
        port = -1
    return scheme, host, port


def _reject_image_url(url: str, message: str) -> None:
    raise ImageGenError(
        "BAD_RESPONSE",
        message
        + " Return PNG or JPEG bytes, or base64, from the generator, or set "
        "BLINDER_IMAGE_GEN_ALLOW_EXTERNAL_URLS=1 to allow a different origin.",
        url=url,
    )


def _check_download_url(url: str, base_url: str | None) -> None:
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if scheme not in {"http", "https"}:
        _reject_image_url(url, f"Image URL must be http or https, got {url!r}.")
    if not host:
        _reject_image_url(url, f"Image URL is missing a hostname: {url!r}.")
    if host in _METADATA_HOSTS or host.endswith(".metadata.google.internal"):
        raise ImageGenError(
            "BAD_RESPONSE",
            f"Image URL host {host!r} is a blocked cloud metadata endpoint. "
            "Point BLINDER_IMAGE_GEN_URL at the generator, not a metadata service.",
            url=url,
        )
    if _allow_external_urls():
        return
    if not isinstance(base_url, str) or not base_url.strip():
        _reject_image_url(
            url,
            "Image URL download requires a configured HTTP endpoint origin.",
        )
    if _url_origin(url) != _url_origin(base_url):
        _reject_image_url(
            url,
            "Image URL origin "
            + repr(_url_origin(url))
            + " does not match the configured generator origin "
            + repr(_url_origin(base_url))
            + ".",
        )


class _OriginLockedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects onto a different origin or a blocked metadata host."""

    def __init__(self, base_url: str | None):
        super().__init__()
        self.base_url = base_url

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        absolute = urllib.parse.urljoin(req.full_url, newurl)
        _check_download_url(absolute, self.base_url)
        return super().redirect_request(req, fp, code, msg, headers, absolute)


def extract_image_bytes(
    payload: bytes,
    content_type: str = "",
    *,
    timeout: float | None = None,
    base_url: str | None = None,
) -> bytes:
    kind = content_type.split(";", 1)[0].strip().lower()
    if image_kind(payload) and (kind.startswith("image/") or kind in {"", "application/octet-stream"}):
        return payload
    if image_kind(payload) and not payload[:1] in (b"{", b"["):
        return payload
    if kind.startswith("image/") and image_kind(payload):
        return payload
    text = None
    document = None
    if kind == "application/json" or payload[:1] in (b"{", b"["):
        try:
            text = payload.decode("utf-8")
            document = json.loads(text)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ImageGenError("BAD_RESPONSE", f"Image generator response is not JSON ({exc})") from exc
    elif image_kind(payload):
        return payload
    else:
        try:
            text = payload.decode("utf-8")
            document = json.loads(text)
        except (UnicodeError, json.JSONDecodeError):
            if image_kind(payload):
                return payload
            raise ImageGenError("BAD_RESPONSE", "Image generator response was not PNG, JPEG, or JSON")
    if not isinstance(document, dict):
        raise ImageGenError("BAD_RESPONSE", "Image generator JSON response must be an object")
    if isinstance(document.get("error"), str) and document["error"].strip():
        raise ImageGenError("BACKEND", "Image generator error: " + document["error"].strip())
    if isinstance(document.get("error"), dict):
        message = document["error"].get("message") or document["error"].get("error")
        if isinstance(message, str) and message.strip():
            raise ImageGenError("BACKEND", "Image generator error: " + message.strip())
    candidates: list[str] = []
    for key in ("b64_json", "image_base64", "data_base64", "image"):
        value = document.get(key)
        if isinstance(value, str) and value.strip():
            candidates.append(value)
    data = document.get("data")
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                for key in ("b64_json", "image_base64", "data_base64"):
                    value = item.get(key)
                    if isinstance(value, str) and value.strip():
                        candidates.append(value)
                url = item.get("url")
                if isinstance(url, str) and url.strip():
                    return _download_image(url.strip(), timeout=timeout, base_url=base_url)
            elif isinstance(item, str) and item.strip():
                candidates.append(item)
    artifacts = document.get("artifacts")
    if isinstance(artifacts, list):
        for item in artifacts:
            if isinstance(item, dict) and isinstance(item.get("data_base64"), str):
                candidates.append(item["data_base64"])
    for encoded in candidates:
        decoded = _decode_b64(encoded)
        if image_kind(decoded):
            return decoded
    url = document.get("url")
    if isinstance(url, str) and url.strip():
        return _download_image(url.strip(), timeout=timeout, base_url=base_url)
    raise ImageGenError("BAD_RESPONSE", "Image generator JSON response has no PNG or JPEG image")


def _download_image(
    url: str,
    *,
    timeout: float | None = None,
    base_url: str | None = None,
) -> bytes:
    wait = DEFAULT_TIMEOUT_S if timeout is None else float(timeout)
    _check_download_url(url, base_url)
    request = urllib.request.Request(url, method="GET")
    opener = urllib.request.build_opener(_OriginLockedRedirectHandler(base_url))
    try:
        with opener.open(request, timeout=wait) as response:
            final_url = response.geturl() or url
            _check_download_url(final_url, base_url)
            payload = response.read()
            content_type = response.headers.get("Content-Type", "")
    except ImageGenError:
        raise
    except TimeoutError as exc:
        raise ImageGenError("TIMEOUT", f"Image URL timed out after {wait:g}s") from exc
    except urllib.error.HTTPError as exc:
        raise ImageGenError("BACKEND", f"Image URL returned HTTP {exc.code} ({url})") from exc
    except urllib.error.URLError as exc:
        reason = str(exc.reason)
        if "timed out" in reason.lower():
            raise ImageGenError("TIMEOUT", f"Image URL timed out after {wait:g}s") from exc
        raise ImageGenError("BACKEND", f"Image URL is unreachable ({exc})") from exc
    data = extract_image_bytes(payload, content_type, timeout=wait, base_url=base_url)
    if not image_kind(data):
        raise ImageGenError("BAD_RESPONSE", "Downloaded image is not PNG or JPEG")
    return data


def _openai_endpoint(url: str) -> tuple[str, bool]:
    trimmed = url.rstrip("/")
    if trimmed.endswith("/v1/images/generations"):
        return trimmed, True
    parsed_path = trimmed.split("://", 1)[-1]
    if "/" not in parsed_path:
        return trimmed + "/v1/images/generations", True
    return trimmed, False


def _http_body(request: dict, openai: bool, model: str | None) -> dict:
    if openai:
        body = {
            "prompt": request["prompt"],
            "n": 1,
            "size": f"{request['width']}x{request['height']}",
            "response_format": "b64_json",
        }
        if model:
            body["model"] = model
    else:
        body = {
            "prompt": request["prompt"],
            "width": request["width"],
            "height": request["height"],
            "tileable": request["tileable"],
        }
    if request["negative_prompt"]:
        body["negative_prompt"] = request["negative_prompt"]
    if request["seed"] is not None:
        body["seed"] = request["seed"]
    if openai:
        body["width"] = request["width"]
        body["height"] = request["height"]
        body["tileable"] = request["tileable"]
    if request["reference_image"]:
        body["reference_image_base64"] = base64.b64encode(Path(request["reference_image"]).read_bytes()).decode("ascii")
    return body


def run_http(settings: dict[str, str], request: dict) -> tuple[bytes, dict]:
    endpoint, openai = _openai_endpoint(settings["url"])
    body = _http_body(request, openai, settings.get("model"))
    payload = json.dumps(body).encode("utf-8")
    http_request = urllib.request.Request(endpoint, data=payload, method="POST")
    http_request.add_header("Content-Type", "application/json")
    http_request.add_header("Accept", "application/json, image/png, image/jpeg")
    api_key = settings.get("api_key")
    if api_key:
        http_request.add_header("Authorization", "Bearer " + api_key)
    timeout = timeout_seconds(settings)
    try:
        with urllib.request.urlopen(http_request, timeout=timeout) as response:
            raw = response.read()
            content_type = response.headers.get("Content-Type", "")
    except TimeoutError as exc:
        raise ImageGenError("TIMEOUT", f"Image generator HTTP endpoint timed out at {endpoint}") from exc
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise ImageGenError(
            "BACKEND",
            f"Image generator HTTP endpoint returned {exc.code} for {endpoint}. " + (detail or "Check BLINDER_IMAGE_GEN_URL."),
        ) from exc
    except urllib.error.URLError as exc:
        reason = str(exc.reason)
        if "timed out" in reason.lower():
            raise ImageGenError("TIMEOUT", f"Image generator HTTP endpoint timed out at {endpoint}") from exc
        raise ImageGenError(
            "BACKEND",
            f"Image generator HTTP endpoint is unreachable at {endpoint} ({exc.reason}). Check BLINDER_IMAGE_GEN_URL.",
        ) from exc
    image = extract_image_bytes(raw, content_type, timeout=timeout, base_url=settings["url"])
    return image, {"backend": "http", "endpoint": endpoint, "openai_compatible": openai}


def _cli_argv(settings: dict[str, str], request: dict, output: Path) -> list[str]:
    command = command_argv(settings)
    if command is None:
        raise ImageGenError("UNCONFIGURED", _missing_backend_message("No CLI command is set."))
    argv = list(command)
    if argv[0].endswith(".py"):
        argv = [sys.executable, *argv]
    argv.extend(
        [
            "--prompt",
            request["prompt"],
            "--output",
            str(output),
            "--width",
            str(request["width"]),
            "--height",
            str(request["height"]),
        ]
    )
    if request["negative_prompt"]:
        argv.extend(["--negative-prompt", request["negative_prompt"]])
    if request["seed"] is not None:
        argv.extend(["--seed", str(request["seed"])])
    if request["tileable"]:
        argv.append("--tileable")
    if request["reference_image"]:
        argv.extend(["--reference-image", request["reference_image"]])
    return argv


def run_cli(settings: dict[str, str], request: dict, work: Path) -> tuple[bytes, dict]:
    work.mkdir(parents=True, exist_ok=True)
    output = work / "cli_output.png"
    argv = _cli_argv(settings, request, output)
    env = os.environ.copy()
    env["BLINDER_IMAGE_GEN_PROMPT"] = request["prompt"]
    env["BLINDER_IMAGE_GEN_OUTPUT"] = str(output)
    env["BLINDER_IMAGE_GEN_WIDTH"] = str(request["width"])
    env["BLINDER_IMAGE_GEN_HEIGHT"] = str(request["height"])
    env["BLINDER_IMAGE_GEN_TILEABLE"] = "1" if request["tileable"] else "0"
    if request["negative_prompt"]:
        env["BLINDER_IMAGE_GEN_NEGATIVE_PROMPT"] = request["negative_prompt"]
    if request["seed"] is not None:
        env["BLINDER_IMAGE_GEN_SEED"] = str(request["seed"])
    timeout = timeout_seconds(settings)
    try:
        completed = subprocess.run(
            argv,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ImageGenError("TIMEOUT", f"Image generator CLI timed out after {timeout:g}s") from exc
    except OSError as exc:
        raise ImageGenError("BACKEND", f"Image generator CLI could not start ({exc})") from exc
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or b"").decode("utf-8", errors="replace").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        raise ImageGenError("BACKEND", f"Image generator CLI failed: {detail}")
    if output.is_file() and output.stat().st_size:
        data = output.read_bytes()
        if image_kind(data):
            return data, {"backend": "cli", "command": argv[0]}
        try:
            return extract_image_bytes(
                data, "application/json", timeout=timeout, base_url=settings.get("url")
            ), {"backend": "cli", "command": argv[0]}
        except ImageGenError:
            pass
    stdout = completed.stdout or b""
    if stdout:
        return extract_image_bytes(stdout, "", timeout=timeout, base_url=settings.get("url")), {
            "backend": "cli",
            "command": argv[0],
        }
    raise ImageGenError("BAD_RESPONSE", "Image generator CLI wrote no PNG or JPEG")


def generate_bytes(settings: dict[str, str], request: dict, work: Path | None = None) -> tuple[bytes, dict]:
    problem = install_error(settings)
    if problem:
        code = "UNCONFIGURED" if "not configured" in problem or "No HTTP URL" in problem else "CONFIG"
        if problem.startswith("Image generator is not configured"):
            code = "UNCONFIGURED"
        raise ImageGenError(code, problem, configured=False)
    if settings.get("url"):
        return run_http(settings, request)
    folder = work if work is not None else Path.cwd()
    return run_cli(settings, request, folder)


def write_image(path: Path, data: bytes) -> str:
    kind = image_kind(data)
    if kind is None:
        raise ImageGenError("BAD_RESPONSE", "Generated bytes are not PNG or JPEG")
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg"}:
        path = path.with_suffix(".png" if kind == "png" else ".jpg")
    path.write_bytes(data)
    return str(path)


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
    if len(paths) > 1:
        fail("Pass at most one reference image")
    request["_paths"] = paths
    request["_parameters"] = parameters
    return request


def run_job(settings: dict[str, str]) -> None:
    incoming = read_request()
    parameters = incoming["_parameters"]
    reference = str(incoming["_paths"][0]) if incoming["_paths"] else None
    try:
        request = normalize_request(
            prompt=parameters.get("prompt", ""),
            negative_prompt=parameters.get("negative_prompt"),
            width=parameters.get("width"),
            height=parameters.get("height"),
            seed=parameters.get("seed"),
            tileable=parameters.get("tileable", False),
            reference_image=reference,
        )
        progress(0.1, "generate")
        image, metadata = generate_bytes(settings, request, Path.cwd())
        filename = "generated.png" if image_kind(image) == "png" else "generated.jpg"
        Path(filename).write_bytes(image)
        output_path = parameters.get("output_path")
        copied = None
        if isinstance(output_path, str) and output_path.strip():
            copied = write_image(Path(output_path), image)
    except ImageGenError as exc:
        fail(exc.message)
    metadata.update(
        {
            "adapter": "image_gen",
            "width": request["width"],
            "height": request["height"],
            "tileable": request["tileable"],
            "format": image_kind(image),
        }
    )
    if request["seed"] is not None:
        metadata["seed"] = request["seed"]
    if copied:
        metadata["output_path"] = copied
    result = {
        "version": 1,
        "artifacts": [{"type": "image", "path": filename}],
        "metadata": metadata,
    }
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")
    progress(1.0, "done")


def main(argv: list[str] | None = None) -> None:
    config_path, print_registry = parse_cli(list(sys.argv[1:] if argv is None else argv))
    if print_registry:
        json.dump(registry_document(config_path), sys.stdout)
        sys.stdout.write("\n")
        return
    try:
        configured = settings_from(config_path)
    except ImageGenError as exc:
        fail(exc.message)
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
