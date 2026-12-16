# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sculpt_brush``: define, list, and preview reusable brushes.

A brush is a JSON file in a directory the caller passes. Nothing in this
module stores a package path. The file name is ``<name>.json``. The object
has five fields:

- ``base``: the op the stroke applies (``clay``, ``crease``, or ``pinch``)
- ``falloff``: ``curve`` (``smooth``, ``linear``, ``constant``), ``hardness``
  in 0..1, and optional ``radius_m`` in metres
- ``alpha``: optional ``image`` PNG. Gray uses that channel. RGB uses
  Rec. 709 luma. RGBA uses the alpha channel.
- ``mapping``: ``mode`` is ``stamp`` or ``tube``
- ``noise``: ``kind`` ``none`` or ``value``, ``amplitude_m`` in metres,
  ``scale_m`` in metres, and ``seed``

``preview`` writes one stamp: alpha times falloff, as an 8-bit gray PNG.
Noise is not baked into that image. It is added, in metres, when a stroke
runs. Lengths in the file are metres.

``stroke`` loads the same file. An unknown name is ``INVALID_PARAM`` and the
message lists the names in the directory.
"""

from __future__ import annotations

import json
import re
import struct
import zlib
from pathlib import Path

import numpy as np

from .falloff import CURVES, weights_from_t
from .regions import InputError

DESCRIPTION = (
    "Define, list, and preview reusable sculpt brushes. "
    "A brush is a JSON file in the directory argument. The directory is the caller's; "
    "it is not a path inside the package. The file is <directory>/<name>.json. "
    "action define writes one brush. action list returns the names in that directory. "
    "action preview writes one stamp as an 8-bit gray PNG at filepath. "
    "The stamp is the alpha image times the falloff. Noise is not drawn into the PNG. "
    "Fields are base, falloff, alpha, mapping, and noise. "
    "base.op is clay, crease, or pinch. "
    "falloff.curve is smooth, linear, or constant. hardness is 0..1. radius_m is metres. "
    "alpha.image is a PNG path. Gray uses that channel, RGB uses Rec. 709 luma, RGBA uses alpha. "
    "mapping.mode is stamp or tube. "
    "noise.kind is none or value. amplitude_m and scale_m are metres. seed is an integer. "
    "blinder_sculpt op stroke loads one of these files and applies it along a path. "
    "An unknown brush name is INVALID_PARAM and lists the names in the directory. "
    "Unknown keys are INVALID_PARAM and list the valid keys. "
    "Lengths are metres."
)

_ACTIONS = ("define", "list", "preview")
_TOOL_KEYS = ("action", "directory", "name", "brush", "filepath")
_BRUSH_KEYS = ("base", "falloff", "alpha", "mapping", "noise")
_BASE_OPS = ("clay", "crease", "pinch")
_CLAY_KEYS = ("op", "amount_m", "plane", "accumulate")
_CREASE_KEYS = ("op", "depth_m", "pinch", "profile", "sharp_edge")
_FALLOFF_KEYS = ("curve", "hardness", "radius_m")
_ALPHA_KEYS = ("image",)
_MAPPING_KEYS = ("mode",)
_MAPPING_MODES = ("stamp", "tube")
_NOISE_KEYS = ("kind", "amplitude_m", "scale_m", "seed")
_NOISE_KINDS = ("none", "value")
_PROFILES = ("v", "round", "u")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PREVIEW_SIZE = 128
_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)


class Brush:
    """One parsed brush. ``alpha`` is float64 ``H x W`` in 0..1, or None."""

    def __init__(self, name: str, directory: str, raw: dict, alpha):
        self.name = name
        self.directory = directory
        self.raw = raw
        base = raw["base"]
        falloff = raw["falloff"]
        noise = raw["noise"]
        self.base_op = base["op"]
        self.amount_m = base.get("amount_m")
        self.plane = base.get("plane", "local_avg")
        self.accumulate = bool(base.get("accumulate", False))
        self.depth_m = float(base.get("depth_m", 0.0))
        self.pinch = float(base.get("pinch", 0.0))
        self.profile = base.get("profile", "v")
        self.sharp_edge = bool(base.get("sharp_edge", False))
        self.curve = falloff.get("curve", "smooth")
        self.hardness = float(falloff.get("hardness", 0.0))
        self.radius_m = falloff.get("radius_m")
        self.alpha = alpha
        self.mode = raw["mapping"]["mode"]
        self.noise_kind = noise.get("kind", "none")
        self.amplitude_m = float(noise.get("amplitude_m", 0.0))
        self.scale_m = float(noise.get("scale_m", 0.01))
        self.seed = int(noise.get("seed", 0))


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _keys(spec: dict, allowed: tuple, path: str) -> None:
    unknown = sorted(set(spec) - set(allowed))
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: {list(allowed)}.",
            f"{path}.{unknown[0]}" if path else unknown[0],
            {"valid_keys": list(allowed), "unknown": unknown},
        )


def _object(value, path: str) -> dict:
    if not isinstance(value, dict):
        _fail("Expected an object.", path, {})
    return value


def _finite(value, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("Expected a finite number of metres.", path, {})
    return float(value)


def _name(value, path: str) -> str:
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        _fail(
            "Brush name must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}.",
            path,
            {"pattern": "[A-Za-z0-9][A-Za-z0-9_-]{0,63}"},
        )
    return value


def _directory(value, path: str, *, create: bool) -> Path:
    if not isinstance(value, str) or not value:
        _fail("directory must be a non-empty path.", path, {})
    folder = Path(value)
    if create:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            _fail(f"Could not create directory {value!r}: {exc}.", path, {})
    if not folder.is_dir():
        _fail(f"directory {value!r} is not a directory.", path, {})
    return folder


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_png(values: np.ndarray) -> bytes:
    """8-bit gray PNG, filter 0. ``values`` is float ``H x W`` in 0..1."""
    plane = np.asarray(values, dtype=np.float64)
    if plane.ndim != 2:
        raise ValueError("PNG writer expects HxW")
    height, width = int(plane.shape[0]), int(plane.shape[1])
    samples = np.clip(np.rint(plane * 255.0), 0.0, 255.0).astype(np.uint8)
    raw = bytearray()
    for row in samples:
        raw.append(0)
        raw.extend(row.tobytes())
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )


def _unfilter(raw: bytes, height: int, stride: int, bpp: int) -> bytes:
    rows = bytearray()
    previous = bytearray(stride)
    cursor = 0
    for _ in range(height):
        if cursor >= len(raw):
            raise ValueError("PNG pixel data ended early")
        filter_type = raw[cursor]
        cursor += 1
        row = bytearray(raw[cursor : cursor + stride])
        cursor += stride
        if len(row) != stride:
            raise ValueError("PNG row is short")
        if filter_type == 1:
            for index in range(bpp, stride):
                row[index] = (row[index] + row[index - bpp]) & 255
        elif filter_type == 2:
            for index in range(stride):
                row[index] = (row[index] + previous[index]) & 255
        elif filter_type == 3:
            for index in range(stride):
                left = row[index - bpp] if index >= bpp else 0
                row[index] = (row[index] + ((left + previous[index]) // 2)) & 255
        elif filter_type == 4:
            for index in range(stride):
                left = row[index - bpp] if index >= bpp else 0
                up = previous[index]
                up_left = previous[index - bpp] if index >= bpp else 0
                estimate = left + up - up_left
                nearest = left
                best = abs(estimate - left)
                if abs(estimate - up) < best:
                    nearest = up
                    best = abs(estimate - up)
                if abs(estimate - up_left) < best:
                    nearest = up_left
                row[index] = (row[index] + nearest) & 255
        elif filter_type != 0:
            raise ValueError(f"Unsupported PNG filter {filter_type}")
        previous = row
        rows.extend(row)
    return bytes(rows)


def decode_png(data: bytes, path: str) -> np.ndarray:
    """Decode an 8- or 16-bit gray, RGB, or RGBA PNG to float ``H x W`` in 0..1.

    Gray stays gray. RGB becomes Rec. 709 luma. RGBA uses the alpha channel.
    """
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    pos = 8
    width = height = bit = color = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if comp != 0 or inter != 0:
                raise ValueError(f"{path} uses PNG compression or interlacing this reader does not support")
            if bit not in (8, 16) or color not in (0, 2, 6):
                raise ValueError(f"{path} must be 8- or 16-bit gray, RGB, or RGBA")
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    if width is None or height is None or bit is None or color is None:
        raise ValueError(f"{path} is missing an IHDR chunk")
    channels = {0: 1, 2: 3, 6: 4}[color]
    bpp = channels * (2 if bit == 16 else 1)
    stride = width * bpp
    expected = (stride + 1) * height
    raw = zlib.decompress(idat)
    if len(raw) < expected:
        raise ValueError(f"Invalid PNG pixel data in {path}")
    pixels = _unfilter(raw, height, stride, bpp)
    if bit == 16:
        wide = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, channels, 2)
        samples = (wide[..., 0].astype(np.uint16) << 8) | wide[..., 1].astype(np.uint16)
        values = samples.astype(np.float64) / 65535.0
    else:
        values = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, channels).astype(np.float64) / 255.0
    if channels == 1:
        return np.ascontiguousarray(values[:, :, 0])
    if channels == 4:
        return np.ascontiguousarray(values[:, :, 3])
    return np.ascontiguousarray(values[:, :, :3] @ _LUMA)


def read_png(filepath: str) -> np.ndarray:
    try:
        data = Path(filepath).read_bytes()
    except OSError as exc:
        raise ValueError(str(exc)) from exc
    return decode_png(data, filepath)


def sample_image(image: np.ndarray, u, v) -> np.ndarray:
    """Bilinear sample. ``u`` and ``v`` are 0..1. Row 0 is ``v = 0``.

    ``x = u * (width - 1)`` and ``y = v * (height - 1)``, so ``u = 0`` is the
    first pixel and ``u = 1`` is the last.
    """
    height, width = int(image.shape[0]), int(image.shape[1])
    x = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0) * (width - 1)
    y = np.clip(np.asarray(v, dtype=np.float64), 0.0, 1.0) * (height - 1)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    tx = x - x0
    ty = y - y0
    return (
        image[y0, x0] * (1.0 - tx) * (1.0 - ty)
        + image[y0, x1] * tx * (1.0 - ty)
        + image[y1, x0] * (1.0 - tx) * ty
        + image[y1, x1] * tx * ty
    )


def list_names(folder: Path) -> list[str]:
    names = []
    for file in sorted(folder.glob("*.json")):
        if file.is_file() and _NAME.fullmatch(file.stem):
            names.append(file.stem)
    return names


def _plane(value, path: str):
    if value == "local_avg":
        return "local_avg"
    plane = _object(value, path)
    _keys(plane, ("point", "normal"), path)
    if "point" not in plane or "normal" not in plane:
        _fail("plane object requires point and normal.", path, {"required": ["point", "normal"]})
    point = _vec3(plane["point"], f"{path}.point")
    normal = np.array(_vec3(plane["normal"], f"{path}.normal"), dtype=np.float64)
    length = float(np.linalg.norm(normal))
    if length <= 1e-12:
        _fail("plane normal must be non-zero.", f"{path}.normal", {})
    return {"point": point, "normal": (normal / length).tolist()}


def _vec3(value, path: str) -> list[float]:
    if not isinstance(value, list) or len(value) != 3:
        _fail("Expected [x, y, z].", path, {})
    return [_finite(item, f"{path}[{index}]") for index, item in enumerate(value)]


def _profile(value, path: str):
    if isinstance(value, str):
        if value not in _PROFILES:
            _fail(
                f"profile {value!r} is not one of {list(_PROFILES)}.",
                path,
                {"valid": list(_PROFILES)},
            )
        return value
    spec = _object(value, path)
    _keys(spec, ("points",), path)
    if "points" not in spec:
        _fail("profile object requires points.", path, {"required": ["points"]})
    points = spec["points"]
    if not isinstance(points, list) or len(points) < 2:
        _fail("profile.points must be a list of at least two [t, weight] pairs.", f"{path}.points", {})
    parsed = []
    previous = -1.0
    for index, pair in enumerate(points):
        if not isinstance(pair, list) or len(pair) != 2:
            _fail("Each profile point is [t, weight].", f"{path}.points[{index}]", {})
        t_value = _finite(pair[0], f"{path}.points[{index}][0]")
        weight = _finite(pair[1], f"{path}.points[{index}][1]")
        if not 0.0 <= t_value <= 1.0:
            _fail("profile t must be from 0 to 1.", f"{path}.points[{index}][0]", {})
        if t_value <= previous:
            _fail("profile t values must increase.", f"{path}.points[{index}][0]", {})
        previous = t_value
        parsed.append([t_value, weight])
    return {"points": parsed}


def _parse_base(value, path: str) -> dict:
    base = _object(value, path)
    if "op" not in base:
        _fail("base requires op.", f"{path}.op", {"valid": list(_BASE_OPS)})
    name = base["op"]
    if name not in _BASE_OPS:
        _fail(
            f"base op {name!r} is not one of {list(_BASE_OPS)}.",
            f"{path}.op",
            {"valid": list(_BASE_OPS)},
        )
    if name == "clay":
        _keys(base, _CLAY_KEYS, path)
        if "amount_m" not in base:
            _fail("clay base requires amount_m (metres).", f"{path}.amount_m", {})
        amount = _finite(base["amount_m"], f"{path}.amount_m")
        plane = _plane(base.get("plane", "local_avg"), f"{path}.plane")
        accumulate = base.get("accumulate", False)
        if not isinstance(accumulate, bool):
            _fail("accumulate must be a boolean.", f"{path}.accumulate", {})
        stored = {"op": "clay", "amount_m": amount, "plane": _json_plane(plane), "accumulate": accumulate}
        return stored
    _keys(base, _CREASE_KEYS, path)
    if name == "crease" and "depth_m" not in base:
        _fail("crease base requires depth_m (metres).", f"{path}.depth_m", {})
    if name == "pinch" and "pinch" not in base:
        _fail("pinch base requires pinch.", f"{path}.pinch", {})
    depth = _finite(base.get("depth_m", 0.0), f"{path}.depth_m")
    pinch = _finite(base.get("pinch", 0.0), f"{path}.pinch")
    profile = _profile(base.get("profile", "v"), f"{path}.profile")
    sharp = base.get("sharp_edge", False)
    if not isinstance(sharp, bool):
        _fail("sharp_edge must be a boolean.", f"{path}.sharp_edge", {})
    return {
        "op": name,
        "depth_m": depth,
        "pinch": pinch,
        "profile": profile,
        "sharp_edge": sharp,
    }


def _json_plane(plane):
    if plane == "local_avg":
        return "local_avg"
    return {"point": plane["point"], "normal": [float(item) for item in plane["normal"]]}


def _parse_falloff(value, path: str) -> dict:
    falloff = _object(value, path)
    _keys(falloff, _FALLOFF_KEYS, path)
    curve = falloff.get("curve", "smooth")
    if not isinstance(curve, str) or curve not in CURVES:
        _fail(
            f"falloff.curve must be one of {list(CURVES)}.",
            f"{path}.curve",
            {"valid": list(CURVES)},
        )
    hardness = falloff.get("hardness", 0.0)
    if isinstance(hardness, bool) or not isinstance(hardness, (int, float)) or not np.isfinite(hardness):
        _fail("hardness must be a finite number from 0 to 1.", f"{path}.hardness", {})
    if not 0.0 <= float(hardness) <= 1.0:
        _fail("hardness must be from 0 to 1.", f"{path}.hardness", {})
    stored = {"curve": curve, "hardness": float(hardness)}
    if "radius_m" in falloff:
        radius = _finite(falloff["radius_m"], f"{path}.radius_m")
        if radius <= 0.0:
            _fail("radius_m must be a number of metres greater than 0.", f"{path}.radius_m", {})
        stored["radius_m"] = radius
    return stored


def _parse_alpha(value, path: str, folder: Path):
    alpha = _object(value, path)
    _keys(alpha, _ALPHA_KEYS, path)
    if "image" not in alpha:
        return {}, None
    image = alpha["image"]
    if not isinstance(image, str) or not image:
        _fail("alpha.image must be a PNG path.", f"{path}.image", {})
    candidate = Path(image)
    if not candidate.is_file():
        beside = folder / image
        if beside.is_file():
            candidate = beside
        else:
            _fail(f"alpha image {image!r} was not found.", f"{path}.image", {})
    try:
        pixels = read_png(str(candidate))
    except (OSError, ValueError, zlib.error) as exc:
        _fail(str(exc), f"{path}.image", {})
    if pixels.size == 0:
        _fail("alpha image has no pixels.", f"{path}.image", {})
    return {"image": image}, pixels


def _parse_mapping(value, path: str) -> dict:
    mapping = _object(value, path)
    _keys(mapping, _MAPPING_KEYS, path)
    mode = mapping.get("mode")
    if mode not in _MAPPING_MODES:
        _fail(
            f"mapping.mode must be one of {list(_MAPPING_MODES)}.",
            f"{path}.mode",
            {"valid": list(_MAPPING_MODES)},
        )
    return {"mode": mode}


def _parse_noise(value, path: str) -> dict:
    noise = _object(value, path)
    _keys(noise, _NOISE_KEYS, path)
    kind = noise.get("kind", "none")
    if kind not in _NOISE_KINDS:
        _fail(
            f"noise.kind must be one of {list(_NOISE_KINDS)}.",
            f"{path}.kind",
            {"valid": list(_NOISE_KINDS)},
        )
    amplitude = _finite(noise.get("amplitude_m", 0.0), f"{path}.amplitude_m")
    scale = _finite(noise.get("scale_m", 0.01), f"{path}.scale_m")
    if scale <= 0.0:
        _fail("scale_m must be a number of metres greater than 0.", f"{path}.scale_m", {})
    seed = noise.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        _fail("seed must be an integer.", f"{path}.seed", {})
    if kind == "none" and amplitude != 0.0:
        _fail("noise.kind none requires amplitude_m 0.", f"{path}.amplitude_m", {})
    return {"kind": kind, "amplitude_m": amplitude, "scale_m": scale, "seed": int(seed)}


def parse_brush(value, path: str, folder: Path, name: str) -> Brush:
    spec = _object(value, path)
    _keys(spec, _BRUSH_KEYS, path)
    missing = [key for key in _BRUSH_KEYS if key not in spec]
    if missing:
        _fail(
            f"Brush requires {list(_BRUSH_KEYS)}.",
            path,
            {"required": list(_BRUSH_KEYS), "missing": missing},
        )
    raw = {
        "base": _parse_base(spec["base"], f"{path}.base"),
        "falloff": _parse_falloff(spec["falloff"], f"{path}.falloff"),
        "mapping": _parse_mapping(spec["mapping"], f"{path}.mapping"),
        "noise": _parse_noise(spec["noise"], f"{path}.noise"),
    }
    alpha_raw, pixels = _parse_alpha(spec["alpha"], f"{path}.alpha", folder)
    raw["alpha"] = alpha_raw
    # Keep the documented field order.
    ordered = {key: raw[key] for key in _BRUSH_KEYS}
    return Brush(name, str(folder), ordered, pixels)


def _brush_file(folder: Path, name: str) -> Path:
    return folder / f"{name}.json"


def load_brush(directory: str, name: str, path: str) -> Brush:
    """Load ``directory/name.json``. Unknown names list the directory."""
    folder = _directory(directory, f"{path}.directory" if path else "directory", create=False)
    brush_name = _name(name, f"{path}.brush" if path else "name")
    file = _brush_file(folder, brush_name)
    names = list_names(folder)
    if not file.is_file():
        _fail(
            f"Unknown brush {brush_name!r}. Available names: {names}.",
            f"{path}.brush" if path else "name",
            {"available": names, "name": brush_name},
        )
    try:
        payload = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _fail(f"Brush file {file.name} is not JSON: {exc}.", f"{path}.brush" if path else "name", {})
    return parse_brush(payload, f"{path}.brush" if path else "name", folder, brush_name)


def _write_brush(folder: Path, name: str, raw: dict) -> Path:
    file = _brush_file(folder, name)
    text = json.dumps(raw, indent=2) + "\n"
    temporary = file.with_suffix(".json.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(file)
    return file


def _preview_dab(brush: Brush) -> np.ndarray:
    """One stamp in UV. ``t`` is the radius of the disk inscribed in the square."""
    coords = (np.arange(PREVIEW_SIZE, dtype=np.float64) + 0.5) / PREVIEW_SIZE
    u, v = np.meshgrid(coords, coords, indexing="xy")
    t = np.hypot(u - 0.5, v - 0.5) * 2.0
    if brush.alpha is None:
        alpha = np.ones_like(t)
    else:
        alpha = sample_image(brush.alpha, u, v)
    falloff = weights_from_t(t, brush.curve, brush.hardness)
    return np.clip(alpha * falloff, 0.0, 1.0)


def _define(folder: Path, name: str, payload) -> dict:
    brush = parse_brush(payload, "brush", folder, name)
    file = _write_brush(folder, name, brush.raw)
    return {
        "ok": True,
        "action": "define",
        "name": name,
        "directory": str(folder),
        "path": str(file),
        "brush": brush.raw,
    }


def _list(folder: Path) -> dict:
    return {
        "ok": True,
        "action": "list",
        "directory": str(folder),
        "names": list_names(folder),
    }


def _preview(folder: Path, name: str, filepath: str) -> dict:
    brush = load_brush(str(folder), name, "")
    if not isinstance(filepath, str) or not filepath:
        _fail("filepath must be a PNG path.", "filepath", {})
    if not filepath.lower().endswith(".png"):
        _fail("filepath must end in .png.", "filepath", {})
    destination = Path(filepath)
    parent = destination.parent
    if parent and not parent.is_dir():
        _fail(f"Preview directory {str(parent)!r} does not exist.", "filepath", {})
    dab = _preview_dab(brush)
    try:
        destination.write_bytes(encode_png(dab))
    except OSError as exc:
        _fail(f"Could not write preview {filepath!r}: {exc}.", "filepath", {})
    return {
        "ok": True,
        "action": "preview",
        "name": name,
        "directory": str(folder),
        "path": str(destination),
        "width": PREVIEW_SIZE,
        "height": PREVIEW_SIZE,
    }


def brush(action: str = "", directory: str = "", name=None, brush=None, filepath=None, **extra):
    """Define, list, or preview brushes. Returns the sculpt error object on failure."""
    try:
        if extra:
            unknown = sorted(extra)
            _fail(
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_TOOL_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_TOOL_KEYS), "unknown": unknown},
            )
        if action not in _ACTIONS:
            _fail(
                f"action must be one of {list(_ACTIONS)}.",
                "action",
                {"valid": list(_ACTIONS)},
            )
        if action == "list":
            if name is not None or brush is not None or filepath is not None:
                _fail(
                    "list only accepts action and directory.",
                    "action",
                    {"valid_keys": ["action", "directory"]},
                )
            return _list(_directory(directory, "directory", create=False))
        if action == "define":
            if filepath is not None:
                _fail("define does not take filepath.", "filepath", {"valid_keys": list(_TOOL_KEYS)})
            folder = _directory(directory, "directory", create=True)
            return _define(folder, _name(name, "name"), brush)
        if name is None:
            _fail("preview requires name.", "name", {})
        if brush is not None:
            _fail("preview does not take brush.", "brush", {})
        folder = _directory(directory, "directory", create=False)
        return _preview(folder, name, filepath)
    except InputError as exc:
        return exc.as_dict()
