#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Image-to-PBR map generator. Blinder Provider Protocol v1.

This adapter does not vendor a model, download weights, or open a network
connection until a job asks for maps. The host points it at a local HTTP
endpoint or a ComfyUI-compatible server. Paths come from ``--config`` or the
environment, never from a guessed vendor default.

The process writes map files only. Building a Principled BSDF material and
honoring ``assign_to`` happens on the Blinder host after the job completes.
CI sets ``BLINDER_PBR_MAPS_STUB``. Stub mode writes small PNG maps and does
not contact a backend. ``--print-registry`` works when no backend is
configured. A missing backend without stub writes ``error.json`` and exits
nonzero.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from pathlib import Path
import struct
import sys

TASKS = ("generate_pbr", "pbr_maps")
OUTPUTS = ("image",)
REQUIRED_MAPS = ("base_color", "normal", "roughness", "metallic")
OPTIONAL_MAPS = ("ao", "height")
ALL_MAPS = REQUIRED_MAPS + OPTIONAL_MAPS
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
DEFAULT_CONFIG = Path("/etc/blinder/pbr_maps.json")
DEFAULT_TIMEOUT_S = 120.0
PNG_SIG = b"\x89PNG\r\n\x1a\n"
JPEG_SIG = b"\xff\xd8\xff"
_TRUE_FLAGS = frozenset({"1", "true", "yes", "on"})
_METADATA_HOSTS = frozenset({"169.254.169.254", "metadata.google.internal"})
_MAP_ALIASES = {
    "base_color": "base_color",
    "basecolor": "base_color",
    "albedo": "base_color",
    "diffuse": "base_color",
    "color": "base_color",
    "normal": "normal",
    "normal_map": "normal",
    "nrm": "normal",
    "roughness": "roughness",
    "rough": "roughness",
    "metallic": "metallic",
    "metalness": "metallic",
    "metal": "metallic",
    "ao": "ao",
    "occlusion": "ao",
    "ambient_occlusion": "ao",
    "height": "height",
    "displacement": "height",
    "disp": "height",
}

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "seed": {"type": "integer", "description": "Optional generation seed forwarded to the backend."},
        "material": {
            "type": "string",
            "minLength": 1,
            "description": "Material name created on the first completed blinder_job_status. Default PBRMaps.",
        },
        "assign_to": {
            "type": "string",
            "minLength": 1,
            "description": (
                "Optional mesh object name. The first completed status assigns the wired material "
                "to that object. The provider process does not modify the scene."
            ),
        },
        "import_material": {
            "type": "boolean",
            "default": True,
            "description": (
                "When true, the first completed blinder_job_status builds a Principled BSDF "
                "material from the written maps. The provider process does not modify the scene."
            ),
        },
        "output_dir": {
            "type": "string",
            "minLength": 1,
            "description": "Optional absolute directory. Written maps are copied there.",
        },
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_PBR_MAPS_URL",
    "timeout_s": "BLINDER_PBR_MAPS_TIMEOUT",
    "api_key": "BLINDER_PBR_MAPS_API_KEY",
    "protocol": "BLINDER_PBR_MAPS_PROTOCOL",
    "workflow": "BLINDER_PBR_MAPS_WORKFLOW",
    "stub": "BLINDER_PBR_MAPS_STUB",
}


class PbrMapsError(Exception):
    """Structured generator failure. ``code`` is stable for callers."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "PBR maps provider failed"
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


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_FLAGS
    return False


def load_config(path: Path | None) -> dict:
    if path is None:
        return {}
    if not path.is_file():
        raise PbrMapsError("CONFIG", f"Config file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PbrMapsError("CONFIG", f"Config file is not JSON: {path} ({exc})") from exc
    if not isinstance(payload, dict):
        raise PbrMapsError("CONFIG", "Config file must be a JSON object")
    unknown = sorted(set(payload) - set(_CONFIG_KEYS))
    if unknown:
        raise PbrMapsError(
            "CONFIG",
            "Unknown config keys " + ", ".join(unknown) + ". Expected " + ", ".join(sorted(_CONFIG_KEYS)) + ".",
        )
    loaded: dict = {}
    for key in _CONFIG_KEYS:
        if key not in payload or payload[key] is None:
            continue
        value = payload[key]
        if key == "stub":
            if isinstance(value, bool):
                loaded[key] = value
            elif isinstance(value, str) and value.strip():
                loaded[key] = _truthy(value)
            else:
                raise PbrMapsError("CONFIG", "Config key 'stub' must be a boolean")
            continue
        if key == "timeout_s" and isinstance(value, (int, float)) and not isinstance(value, bool):
            loaded[key] = str(value)
            continue
        if not isinstance(value, str) or not value.strip():
            raise PbrMapsError("CONFIG", f"Config key {key!r} must be a non-empty string")
        loaded[key] = value.strip()
    return loaded


def settings_from(config_path: Path | None = None) -> dict:
    """Environment variables override the same fields in ``--config``."""
    if config_path is None:
        env_config = _env_value("BLINDER_PBR_MAPS_CONFIG")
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


def timeout_seconds(settings: dict) -> float:
    raw = settings.get("timeout_s")
    if raw is None:
        return DEFAULT_TIMEOUT_S
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise PbrMapsError("CONFIG", f"BLINDER_PBR_MAPS_TIMEOUT must be a positive number, got {raw!r}") from exc
    if value <= 0:
        raise PbrMapsError("CONFIG", "BLINDER_PBR_MAPS_TIMEOUT must be a positive number")
    return value


def _missing_backend_message(detail: str) -> str:
    return (
        "PBR maps generator is not configured for Blinder. "
        + detail
        + " Set BLINDER_PBR_MAPS_URL to a local HTTP or ComfyUI-compatible endpoint, "
        "or set BLINDER_PBR_MAPS_STUB=1 for offline maps. Blinder does not download a PBR model."
    )


def install_error(settings: dict) -> str | None:
    if settings.get("stub"):
        return None
    url = settings.get("url")
    if not url:
        return _missing_backend_message("No HTTP URL is set.")
    if not (str(url).startswith("http://") or str(url).startswith("https://")):
        return "BLINDER_PBR_MAPS_URL must be an http or https URL. " f"Got {url!r}."
    protocol = str(settings.get("protocol") or "auto").strip().lower()
    if protocol not in {"auto", "http", "comfyui"}:
        return "BLINDER_PBR_MAPS_PROTOCOL must be auto, http, or comfyui."
    workflow = settings.get("workflow")
    if workflow and not Path(workflow).is_file():
        return f"BLINDER_PBR_MAPS_WORKFLOW is not a file ({workflow})."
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
            "pbr_maps": {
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
        raise PbrMapsError("BAD_RESPONSE", f"Map payload is not base64 ({exc})") from exc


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


def _check_download_url(url: str, base_url: str | None) -> None:
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if scheme not in {"http", "https"}:
        raise PbrMapsError("BAD_RESPONSE", f"Map URL must be http or https, got {url!r}.", url=url)
    if not host:
        raise PbrMapsError("BAD_RESPONSE", f"Map URL is missing a hostname: {url!r}.", url=url)
    if host in _METADATA_HOSTS or host.endswith(".metadata.google.internal"):
        raise PbrMapsError(
            "BAD_RESPONSE",
            f"Map URL host {host!r} is a blocked cloud metadata endpoint.",
            url=url,
        )
    if not isinstance(base_url, str) or not base_url.strip():
        raise PbrMapsError("BAD_RESPONSE", "Map URL download requires a configured HTTP endpoint origin.", url=url)
    if _url_origin(url) != _url_origin(base_url):
        raise PbrMapsError(
            "BAD_RESPONSE",
            "Map URL origin "
            + repr(_url_origin(url))
            + " does not match the configured generator origin "
            + repr(_url_origin(base_url))
            + ".",
            url=url,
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


def _http_open(request: urllib.request.Request, timeout: float, base_url: str | None):
    opener = urllib.request.build_opener(_OriginLockedRedirectHandler(base_url))
    try:
        return opener.open(request, timeout=timeout)
    except TimeoutError as exc:
        raise PbrMapsError("TIMEOUT", f"PBR maps HTTP endpoint timed out after {timeout:g}s") from exc
    except urllib.error.HTTPError:
        raise
    except urllib.error.URLError as exc:
        reason = str(exc.reason)
        if "timed out" in reason.lower():
            raise PbrMapsError("TIMEOUT", f"PBR maps HTTP endpoint timed out after {timeout:g}s") from exc
        raise PbrMapsError("BACKEND", f"PBR maps HTTP endpoint is unreachable ({exc.reason})") from exc


def _download_bytes(url: str, *, timeout: float, base_url: str | None) -> bytes:
    _check_download_url(url, base_url)
    request = urllib.request.Request(url, method="GET")
    try:
        with _http_open(request, timeout, base_url) as response:
            final_url = response.geturl() or url
            _check_download_url(final_url, base_url)
            payload = response.read()
    except urllib.error.HTTPError as exc:
        raise PbrMapsError("BACKEND", f"Map URL returned HTTP {exc.code} ({url})") from exc
    if not image_kind(payload):
        raise PbrMapsError("BAD_RESPONSE", f"Downloaded map is not PNG or JPEG ({url})")
    return payload


def _canonical_map(name: str) -> str | None:
    token = "".join(ch.lower() if ch.isalnum() else "_" for ch in name).strip("_")
    while "__" in token:
        token = token.replace("__", "_")
    if token in _MAP_ALIASES:
        return _MAP_ALIASES[token]
    for alias, canonical in _MAP_ALIASES.items():
        if alias in token:
            return canonical
    return None


def _payload_bytes(value, *, timeout: float, base_url: str | None) -> bytes | None:
    if isinstance(value, (bytes, bytearray)):
        data = bytes(value)
        return data if image_kind(data) else None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.startswith("http://") or text.startswith("https://"):
            return _download_bytes(text, timeout=timeout, base_url=base_url)
        decoded = _decode_b64(text)
        return decoded if image_kind(decoded) else None
    if isinstance(value, dict):
        for key in ("b64_json", "image_base64", "data_base64", "b64", "data", "image"):
            nested = value.get(key)
            if nested is not None:
                found = _payload_bytes(nested, timeout=timeout, base_url=base_url)
                if found:
                    return found
        url = value.get("url")
        if isinstance(url, str) and url.strip():
            return _download_bytes(url.strip(), timeout=timeout, base_url=base_url)
    return None


def extract_maps(document, *, timeout: float, base_url: str | None) -> dict[str, bytes]:
    """Collect canonical PBR maps from a JSON object."""
    if not isinstance(document, dict):
        raise PbrMapsError("BAD_RESPONSE", "PBR maps JSON response must be an object")
    if isinstance(document.get("error"), str) and document["error"].strip():
        raise PbrMapsError("BACKEND", "PBR maps generator error: " + document["error"].strip())
    if isinstance(document.get("error"), dict):
        message = document["error"].get("message") or document["error"].get("error")
        if isinstance(message, str) and message.strip():
            raise PbrMapsError("BACKEND", "PBR maps generator error: " + message.strip())
    found: dict[str, bytes] = {}

    def take(name: str, value) -> None:
        canonical = _canonical_map(name)
        if canonical is None or canonical in found:
            return
        payload = _payload_bytes(value, timeout=timeout, base_url=base_url)
        if payload:
            found[canonical] = payload

    maps = document.get("maps")
    if isinstance(maps, dict):
        for name, value in maps.items():
            if isinstance(name, str):
                take(name, value)
    for name in list(document):
        if isinstance(name, str):
            take(name, document.get(name))
    artifacts = document.get("artifacts")
    if isinstance(artifacts, list):
        for item in artifacts:
            if not isinstance(item, dict):
                continue
            label = item.get("name") or item.get("map") or item.get("type") or item.get("filename") or ""
            if isinstance(label, str) and label:
                take(label, item)
    return found


def require_maps(found: dict[str, bytes]) -> dict[str, bytes]:
    missing = [name for name in REQUIRED_MAPS if name not in found]
    if missing:
        raise PbrMapsError(
            "MISSING_MAPS",
            "PBR maps generator did not return required maps: " + ", ".join(missing) + ".",
            missing=missing,
        )
    return found


def _png_rgb(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        PNG_SIG
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


_STUB_COLORS = {
    "base_color": (196, 92, 48),
    "normal": (128, 128, 255),
    "roughness": (140, 140, 140),
    "metallic": (20, 20, 20),
    "ao": (230, 230, 230),
    "height": (90, 90, 90),
}


def stub_maps() -> dict[str, bytes]:
    return {name: _png_rgb(8, 8, color) for name, color in _STUB_COLORS.items()}


def _protocol(settings: dict) -> str:
    raw = str(settings.get("protocol") or "auto").strip().lower()
    if raw in {"http", "comfyui"}:
        return raw
    url = str(settings.get("url") or "")
    path = urllib.parse.urlparse(url).path.rstrip("/")
    if path.endswith("/prompt") or path.endswith("/comfy"):
        return "comfyui"
    return "http"


def _http_endpoint(url: str) -> str:
    trimmed = url.rstrip("/")
    parsed = urllib.parse.urlparse(trimmed)
    if parsed.path in {"", "/"}:
        return trimmed + "/v1/pbr"
    return trimmed


def _auth_headers(settings: dict) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    api_key = settings.get("api_key")
    if api_key:
        headers["Authorization"] = "Bearer " + str(api_key)
    return headers


def _post_json(url: str, body: dict, settings: dict, timeout: float) -> tuple[bytes, str]:
    payload = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in _auth_headers(settings).items():
        request.add_header(key, value)
    try:
        with _http_open(request, timeout, settings.get("url")) as response:
            return response.read(), response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise PbrMapsError(
            "BACKEND",
            f"PBR maps HTTP endpoint returned {exc.code} for {url}. " + (detail or "Check BLINDER_PBR_MAPS_URL."),
        ) from exc


def run_http(settings: dict, image_path: Path, seed: int | None) -> tuple[dict[str, bytes], dict]:
    endpoint = _http_endpoint(settings["url"])
    body = {
        "image_base64": base64.b64encode(image_path.read_bytes()).decode("ascii"),
        "maps": list(ALL_MAPS),
    }
    if seed is not None:
        body["seed"] = seed
    timeout = timeout_seconds(settings)
    raw, content_type = _post_json(endpoint, body, settings, timeout)
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind.startswith("image/") or image_kind(raw):
        raise PbrMapsError("BAD_RESPONSE", "PBR maps HTTP endpoint returned a single image, not a map set")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PbrMapsError("BAD_RESPONSE", f"PBR maps HTTP response is not JSON ({exc})") from exc
    found = require_maps(extract_maps(document, timeout=timeout, base_url=settings["url"]))
    return found, {"backend": "http", "endpoint": endpoint, "protocol": "http"}


def _comfy_base(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.rstrip("/")
    if path.endswith("/prompt"):
        path = path[: -len("/prompt")]
    elif path.endswith("/comfy"):
        path = path[: -len("/comfy")]
    origin = f"{parsed.scheme}://{parsed.netloc}"
    return origin + path


def _multipart_image(path: Path) -> tuple[bytes, str]:
    boundary = "blinder-pbr-maps"
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{path.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    extra = (
        f"\r\n--{boundary}\r\n"
        'Content-Disposition: form-data; name="overwrite"\r\n\r\n'
        "true\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    return header + path.read_bytes() + extra, f"multipart/form-data; boundary={boundary}"


def _comfy_upload(base: str, image_path: Path, settings: dict, timeout: float) -> str:
    payload, content_type = _multipart_image(image_path)
    request = urllib.request.Request(base + "/upload/image", data=payload, method="POST")
    request.add_header("Content-Type", content_type)
    for key, value in _auth_headers(settings).items():
        request.add_header(key, value)
    try:
        with _http_open(request, timeout, settings.get("url")) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise PbrMapsError("BACKEND", f"ComfyUI upload returned {exc.code}. " + (detail or base)) from exc
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PbrMapsError("BAD_RESPONSE", f"ComfyUI upload response is not JSON ({exc})") from exc
    name = document.get("name") if isinstance(document, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise PbrMapsError("BAD_RESPONSE", "ComfyUI upload response has no image name")
    return name.strip()


def _load_workflow(settings: dict, image_name: str) -> dict:
    workflow_path = settings.get("workflow")
    if workflow_path:
        try:
            text = Path(workflow_path).read_text(encoding="utf-8")
        except OSError as exc:
            raise PbrMapsError("CONFIG", f"Could not read ComfyUI workflow ({exc})") from exc
        text = text.replace("{{image}}", image_name)
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PbrMapsError("CONFIG", f"ComfyUI workflow is not JSON ({exc})") from exc
        if not isinstance(document, dict):
            raise PbrMapsError("CONFIG", "ComfyUI workflow must be a JSON object")
        return document
    return {"image": image_name, "task": "pbr_maps", "maps": list(ALL_MAPS)}


def _comfy_history_maps(history: dict, prompt_id: str, *, timeout: float, base: str, settings: dict) -> dict[str, bytes]:
    entry = history.get(prompt_id) if isinstance(history, dict) else None
    if not isinstance(entry, dict):
        return {}
    found: dict[str, bytes] = {}
    if isinstance(entry.get("maps"), dict):
        found.update(extract_maps({"maps": entry["maps"]}, timeout=timeout, base_url=settings["url"]))
        if all(name in found for name in REQUIRED_MAPS):
            return found
    outputs = entry.get("outputs")
    if isinstance(outputs, dict):
        if any(key in outputs for key in ("maps", "base_color", "albedo", "normal")):
            found.update(extract_maps(outputs, timeout=timeout, base_url=settings["url"]))
        for node in outputs.values():
            if not isinstance(node, dict):
                continue
            images = node.get("images")
            if not isinstance(images, list):
                continue
            for item in images:
                if not isinstance(item, dict):
                    continue
                filename = item.get("filename")
                if not isinstance(filename, str) or not filename:
                    continue
                canonical = _canonical_map(filename)
                if canonical is None or canonical in found:
                    continue
                query = urllib.parse.urlencode(
                    {
                        "filename": filename,
                        "subfolder": item.get("subfolder") or "",
                        "type": item.get("type") or "output",
                    }
                )
                found[canonical] = _download_bytes(base + "/view?" + query, timeout=timeout, base_url=settings["url"])
    return found


def run_comfyui(settings: dict, image_path: Path, seed: int | None) -> tuple[dict[str, bytes], dict]:
    timeout = timeout_seconds(settings)
    base = _comfy_base(settings["url"])
    uploaded = _comfy_upload(base, image_path, settings, timeout)
    prompt = _load_workflow(settings, uploaded)
    client_id = uuid.uuid4().hex
    body = {"prompt": prompt, "client_id": client_id}
    if seed is not None:
        body["extra_data"] = {"seed": seed}
    raw, _content_type = _post_json(base + "/prompt", body, settings, timeout)
    try:
        queued = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PbrMapsError("BAD_RESPONSE", f"ComfyUI prompt response is not JSON ({exc})") from exc
    prompt_id = queued.get("prompt_id") if isinstance(queued, dict) else None
    if not isinstance(prompt_id, str) or not prompt_id:
        # Some wrappers return the map set directly from /prompt.
        if isinstance(queued, dict):
            found = extract_maps(queued, timeout=timeout, base_url=settings["url"])
            if found:
                return require_maps(found), {"backend": "http", "endpoint": base, "protocol": "comfyui"}
        raise PbrMapsError("BAD_RESPONSE", "ComfyUI prompt response has no prompt_id")
    deadline = time.monotonic() + timeout
    found: dict[str, bytes] = {}
    while time.monotonic() < deadline:
        request = urllib.request.Request(base + "/history/" + urllib.parse.quote(prompt_id), method="GET")
        for key, value in _auth_headers(settings).items():
            request.add_header(key, value)
        try:
            with _http_open(request, min(timeout, 30.0), settings.get("url")) as response:
                history = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                time.sleep(0.1)
                continue
            raise PbrMapsError("BACKEND", f"ComfyUI history returned {exc.code}") from exc
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise PbrMapsError("BAD_RESPONSE", f"ComfyUI history is not JSON ({exc})") from exc
        found = _comfy_history_maps(history, prompt_id, timeout=timeout, base=base, settings=settings)
        if all(name in found for name in REQUIRED_MAPS):
            break
        time.sleep(0.1)
    else:
        raise PbrMapsError("TIMEOUT", f"ComfyUI prompt {prompt_id} did not finish within {timeout:g}s")
    return require_maps(found), {
        "backend": "http",
        "endpoint": base,
        "protocol": "comfyui",
        "prompt_id": prompt_id,
    }


def generate_maps(settings: dict, image_path: Path, seed: int | None) -> tuple[dict[str, bytes], dict]:
    problem = install_error(settings)
    if problem:
        code = "UNCONFIGURED" if "not configured" in problem else "CONFIG"
        raise PbrMapsError(code, problem)
    if settings.get("stub"):
        return stub_maps(), {"backend": "stub", "protocol": "stub"}
    if _protocol(settings) == "comfyui":
        return run_comfyui(settings, image_path, seed)
    return run_http(settings, image_path, seed)


def write_maps(found: dict[str, bytes], output_dir: Path | None = None) -> dict[str, str]:
    written: dict[str, str] = {}
    for name, data in found.items():
        kind = image_kind(data)
        if kind is None:
            raise PbrMapsError("BAD_RESPONSE", f"{name} map is not PNG or JPEG")
        filename = f"{name}.png" if kind == "png" else f"{name}.jpg"
        Path(filename).write_bytes(data)
        written[name] = filename
        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / filename).write_bytes(data)
    return written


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
        if source.suffix.lower() not in IMAGE_EXTS:
            fail(f"Input is not a reference image: {source}")
        paths.append(source)
    if len(paths) != 1:
        fail("Pass exactly one reference or albedo image")
    seed = parameters.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        fail("seed must be an integer")
    request["_paths"] = paths
    request["_parameters"] = parameters
    return request


def run_job(settings: dict) -> None:
    incoming = read_request()
    parameters = incoming["_parameters"]
    image_path = incoming["_paths"][0]
    try:
        progress(0.1, "generate")
        found, metadata = generate_maps(settings, image_path, parameters.get("seed"))
        output_dir = None
        raw_dir = parameters.get("output_dir")
        if isinstance(raw_dir, str) and raw_dir.strip():
            output_dir = Path(raw_dir)
            if not output_dir.is_absolute():
                raise PbrMapsError("INVALID_PARAM", "output_dir must be an absolute path")
        written = write_maps(found, output_dir)
    except PbrMapsError as exc:
        fail(exc.message)
    metadata.update(
        {
            "adapter": "pbr_maps",
            "maps": written,
            "source_image": str(image_path),
        }
    )
    if parameters.get("seed") is not None:
        metadata["seed"] = parameters["seed"]
    if isinstance(parameters.get("material"), str) and parameters["material"].strip():
        metadata["material"] = parameters["material"].strip()
    if isinstance(parameters.get("assign_to"), str) and parameters["assign_to"].strip():
        metadata["assign_to"] = parameters["assign_to"].strip()
    metadata["import_material"] = parameters.get("import_material", True) is not False
    if output_dir is not None:
        metadata["output_dir"] = str(output_dir)
    result = {
        "version": 1,
        "artifacts": [{"type": "image", "path": written[name]} for name in written],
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
    except PbrMapsError as exc:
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
