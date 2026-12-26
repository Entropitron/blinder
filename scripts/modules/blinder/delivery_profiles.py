# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Opt-in delivery verification profiles for WebGL, Unreal, Unity, and 3D print.

The profiles inspect files already written to a delivery directory. They do
not rewrite assets. RealityKit stays in ``realitykit_profile``; this module
resolves that name too so callers can list every valid delivery profile.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any
from urllib.parse import unquote, unquote_to_bytes, urlsplit

from .realitykit_profile import PROFILE_ALIASES as REALITYKIT_ALIASES
from .realitykit_profile import resolve_profile as resolve_realitykit_profile


PROFILE_WEBGL = "webgl"
PROFILE_UNREAL = "unreal"
PROFILE_UNITY = "unity"
PROFILE_PRINT3D = "print3d"
PROFILE_REALITYKIT = "realitykit"

PROFILE_ALIASES = {
    **REALITYKIT_ALIASES,
    "webgl": PROFILE_WEBGL,
    "threejs": PROFILE_WEBGL,
    "web": PROFILE_WEBGL,
    "unreal": PROFILE_UNREAL,
    "ue5": PROFILE_UNREAL,
    "nanite": PROFILE_UNREAL,
    "unity": PROFILE_UNITY,
    "urp": PROFILE_UNITY,
    "hdrp": PROFILE_UNITY,
    "print3d": PROFILE_PRINT3D,
    "manufacturing": PROFILE_PRINT3D,
    "3dprint": PROFILE_PRINT3D,
    "stl": PROFILE_PRINT3D,
}

WEBGL_LIMITS = {
    "warn_file_bytes": 15 * 1024 * 1024,
    "max_file_bytes": 25 * 1024 * 1024,
    "max_draws": 32,
    "max_triangles": 150_000,
    "max_texture_resolution": 2048,
    "draco_triangle_threshold": 20_000,
}
UNREAL_LIMITS = {
    "min_extent_m": 0.001,
    "max_extent_m": 1000.0,
    "max_triangles": 2_000_000,
    "lod_triangle_threshold": 100_000,
}
UNITY_LIMITS = {
    "max_bones": 256,
    "max_influences": 4,
    "max_texture_resolution": 4096,
}
PRINT3D_LIMITS = {
    "min_dimension_mm": 1.0,
    "max_build_mm": 300.0,
    "overhang_degrees": 45.0,
    # Cube bottoms sit near 1/6 of the surface. Warn above half the area.
    "max_overhang_ratio": 0.5,
    # Documented FDM default: thinner walls than 1 mm fail the print check.
    "min_wall_mm": 1.0,
}

WEBGL_MIME = {"image/png", "image/jpeg", "image/webp", "image/ktx2"}
GLTF_SUFFIXES = {".glb", ".gltf"}
USD_SUFFIXES = {".usd", ".usda", ".usdc", ".usdz"}
PRINT_SUFFIXES = GLTF_SUFFIXES | USD_SUFFIXES | {".stl", ".obj", ".3mf"}
PROFILE_SUFFIXES = {
    PROFILE_WEBGL: GLTF_SUFFIXES,
    PROFILE_UNREAL: GLTF_SUFFIXES | USD_SUFFIXES,
    PROFILE_UNITY: GLTF_SUFFIXES | USD_SUFFIXES,
    PROFILE_PRINT3D: PRINT_SUFFIXES,
}

_JSON_CHUNK = 0x4E4F534A
_BIN_CHUNK = 0x004E4942
_PNG_ID = b"\x89PNG\r\n\x1a\n"
_KTX2_ID = bytes((0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A))
_COMPONENTS = {
    5120: ("b", 1),
    5121: ("B", 1),
    5122: ("h", 2),
    5123: ("H", 2),
    5125: ("I", 4),
    5126: ("f", 4),
}
_TYPE_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def resolve_profile(name: str | None) -> str | None:
    if name is None:
        return None
    if not isinstance(name, str) or not name.strip():
        raise ValueError("profile must be a non-empty string")
    key = name.strip().lower()
    if key not in PROFILE_ALIASES:
        known = ", ".join(sorted(PROFILE_ALIASES))
        raise ValueError(f"Unknown delivery profile {name!r}. Valid profiles: {known}.")
    canonical = PROFILE_ALIASES[key]
    if canonical == PROFILE_REALITYKIT:
        return resolve_realitykit_profile(name)
    return canonical


def valid_profile_names() -> list[str]:
    return sorted(PROFILE_ALIASES)


def _issue(issues: list[dict[str, Any]], ident: str, message: str, hint: str, path: str = "") -> None:
    issues.append({"id": ident, "message": message, "hint": hint, "path": path})


def _limits_for(profile: str) -> dict[str, Any]:
    return {
        PROFILE_WEBGL: dict(WEBGL_LIMITS),
        PROFILE_UNREAL: dict(UNREAL_LIMITS),
        PROFILE_UNITY: dict(UNITY_LIMITS),
        PROFILE_PRINT3D: dict(PRINT3D_LIMITS),
    }[profile]


def normalize_limits(profile: str, limits: dict[str, Any] | None) -> dict[str, Any]:
    resolved = _limits_for(profile)
    if limits is None:
        return resolved
    if not isinstance(limits, dict):
        raise ValueError("limits must be an object")
    unknown = sorted(set(limits) - set(resolved))
    if unknown:
        raise ValueError(f"Unknown {profile} limits: {unknown}")
    for key, value in limits.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number")
        if value < 0:
            raise ValueError(f"{key} must be a non-negative number")
        resolved[key] = value
    return resolved


def find_profile_assets(directory: str | Path, profile: str) -> list[Path]:
    root = Path(directory)
    suffixes = PROFILE_SUFFIXES[profile]
    found = sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in suffixes and path.name != "delivery.json"
    )
    return found


def _png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != _PNG_ID or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    offset = 2
    while offset + 9 <= len(data):
        if data[offset] != 0xFF:
            return None
        marker = data[offset + 1]
        offset += 2
        if marker in {0xD8, 0xD9}:
            continue
        if offset + 2 > len(data):
            return None
        length = struct.unpack(">H", data[offset:offset + 2])[0]
        if length < 2 or offset + length > len(data):
            return None
        if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            height, width = struct.unpack(">HH", data[offset + 3:offset + 7])
            return int(width), int(height)
        offset += length
    return None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 16 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    offset = 12
    while offset + 8 <= len(data):
        tag = data[offset:offset + 4]
        size = struct.unpack_from("<I", data, offset + 4)[0]
        payload = offset + 8
        if payload + size > len(data):
            return None
        chunk = data[payload:payload + size]
        if tag == b"VP8X" and len(chunk) >= 10:
            width = 1 + int.from_bytes(chunk[4:7], "little")
            height = 1 + int.from_bytes(chunk[7:10], "little")
            return width, height
        if tag == b"VP8 " and len(chunk) >= 10 and chunk[3:6] == b"\x9d\x01\x2a":
            width, height = struct.unpack_from("<HH", chunk, 6)
            return int(width & 0x3FFF), int(height & 0x3FFF)
        if tag == b"VP8L" and len(chunk) >= 5 and chunk[0] == 0x2F:
            bits = struct.unpack_from("<I", chunk, 1)[0]
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        offset = payload + size + (size & 1)
    return None


def _decode_ktx2_size(data: bytes) -> tuple[int, int] | None:
    """Ask the native KTX bridge for dimensions when the header is incomplete."""
    if data[:12] != _KTX2_ID:
        return None
    try:
        from io_scene_gltf2.io.imp.gltf2_io_ktx import KtxDecoder
    except Exception:
        return None
    import tempfile

    handle = tempfile.NamedTemporaryFile(suffix=".ktx2", delete=False)
    try:
        handle.write(data)
        handle.close()
        dummy = type("Gltf", (), {})()
        width, height, _pixels = KtxDecoder.decode_file(dummy, handle.name)
        if width > 0 and height > 0:
            return int(width), int(height)
    except Exception:
        return None
    finally:
        Path(handle.name).unlink(missing_ok=True)
    return None


def _ktx2_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 28 or data[:12] != _KTX2_ID:
        return None
    width, height = struct.unpack_from("<II", data, 20)
    if width <= 0 or height <= 0:
        return None
    return int(width), int(height)


def image_info(data: bytes, mime: str | None = None) -> dict[str, Any]:
    sniffed = None
    size = None
    if data.startswith(_PNG_ID):
        sniffed, size = "image/png", _png_size(data)
    elif data[:2] == b"\xff\xd8":
        sniffed, size = "image/jpeg", _jpeg_size(data)
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        sniffed, size = "image/webp", _webp_size(data)
    elif data[:12] == _KTX2_ID:
        sniffed, size = "image/ktx2", _ktx2_size(data)
    width = height = None
    if size is not None:
        width, height = size
    return {
        "mime": mime or sniffed,
        "sniffed": sniffed,
        "width": width,
        "height": height,
        "bytes": len(data),
    }


def _power_of_two(value: int) -> bool:
    return value > 0 and (value & (value - 1)) == 0


def _read_uri(directory: Path, uri: str) -> bytes:
    if uri.startswith("data:"):
        header, _, payload = uri.partition(",")
        raw = unquote_to_bytes(payload)
        if ";base64" in header:
            import base64
            raw = base64.b64decode(raw)
        return raw
    parts = urlsplit(uri)
    rel = unquote(parts.path)
    if parts.scheme or parts.netloc or "\\" in rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError(f"URI {uri!r} is not a local package file")
    path = (directory / rel).resolve()
    if not path.is_relative_to(directory.resolve()) or not path.is_file():
        raise ValueError(f"Missing resource {uri!r}")
    return path.read_bytes()


def load_gltf(path: Path) -> tuple[dict[str, Any], list[bytes | None], Path]:
    data = path.read_bytes()
    directory = path.parent
    if path.suffix.lower() == ".gltf":
        doc = json.loads(data.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"{path.name} is not a glTF JSON object")
        buffers: list[bytes | None] = []
        for spec in doc.get("buffers") or []:
            uri = spec.get("uri") if isinstance(spec, dict) else None
            buffers.append(_read_uri(directory, uri) if isinstance(uri, str) else None)
        return doc, buffers, directory
    if data[:4] != b"glTF" or len(data) < 12:
        raise ValueError(f"{path.name} is not a GLB file")
    offset = 12
    doc = None
    binary = None
    while offset + 8 <= len(data):
        length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset:offset + length]
        offset += length
        if chunk_type == _JSON_CHUNK and doc is None:
            doc = json.loads(chunk.decode("utf-8"))
        elif chunk_type == _BIN_CHUNK and binary is None:
            binary = chunk
    if not isinstance(doc, dict):
        raise ValueError(f"{path.name} has no glTF JSON chunk")
    buffers = []
    for index, spec in enumerate(doc.get("buffers") or []):
        uri = spec.get("uri") if isinstance(spec, dict) else None
        if isinstance(uri, str):
            buffers.append(_read_uri(directory, uri))
        elif index == 0:
            buffers.append(binary)
        else:
            buffers.append(None)
    return doc, buffers, directory


def _accessor_bytes(doc: dict[str, Any], buffers: list[bytes | None], accessor_index: int) -> tuple[bytes, dict[str, Any], int]:
    accessors = doc.get("accessors") or []
    views = doc.get("bufferViews") or []
    if not isinstance(accessor_index, int) or accessor_index < 0 or accessor_index >= len(accessors):
        raise ValueError("accessor index is out of range")
    accessor = accessors[accessor_index]
    if not isinstance(accessor, dict):
        raise ValueError("accessor is not an object")
    view_index = accessor.get("bufferView")
    if not isinstance(view_index, int) or view_index < 0 or view_index >= len(views):
        raise ValueError("accessor bufferView is missing")
    view = views[view_index]
    buffer_index = view.get("buffer", 0)
    if not isinstance(buffer_index, int) or buffer_index < 0 or buffer_index >= len(buffers) or buffers[buffer_index] is None:
        raise ValueError("buffer is missing")
    blob = buffers[buffer_index]
    view_offset = int(view.get("byteOffset") or 0)
    accessor_offset = int(accessor.get("byteOffset") or 0)
    component = accessor.get("componentType")
    kind = accessor.get("type")
    count = int(accessor.get("count") or 0)
    if component not in _COMPONENTS or kind not in _TYPE_WIDTH or count < 0:
        raise ValueError("accessor layout is unusable")
    fmt, width = _COMPONENTS[component]
    stride = int(view.get("byteStride") or (width * _TYPE_WIDTH[kind]))
    start = view_offset + accessor_offset
    return blob, {"fmt": fmt, "width": width, "count": count, "stride": stride, "kind": kind, "start": start, "component": component}, stride


def read_accessor(doc: dict[str, Any], buffers: list[bytes | None], accessor_index: int) -> list[tuple[float, ...]]:
    blob, info, stride = _accessor_bytes(doc, buffers, accessor_index)
    values = []
    unpack = "<" + (info["fmt"] * _TYPE_WIDTH[info["kind"]])
    size = struct.calcsize(unpack)
    for index in range(info["count"]):
        start = info["start"] + index * stride
        if start + size > len(blob):
            raise ValueError("accessor exceeds buffer length")
        values.append(struct.unpack_from(unpack, blob, start))
    return values


def _image_payload(doc: dict[str, Any], buffers: list[bytes | None], directory: Path, image: dict[str, Any]) -> tuple[bytes | None, str | None]:
    mime = image.get("mimeType") if isinstance(image.get("mimeType"), str) else None
    uri = image.get("uri")
    if isinstance(uri, str):
        return _read_uri(directory, uri), mime
    view_index = image.get("bufferView")
    views = doc.get("bufferViews") or []
    if not isinstance(view_index, int) or view_index < 0 or view_index >= len(views):
        return None, mime
    view = views[view_index]
    buffer_index = view.get("buffer", 0)
    if not isinstance(buffer_index, int) or buffer_index >= len(buffers) or buffers[buffer_index] is None:
        return None, mime
    start = int(view.get("byteOffset") or 0)
    length = int(view.get("byteLength") or 0)
    return buffers[buffer_index][start:start + length], mime


def _primitive_triangles(doc: dict[str, Any], primitive: dict[str, Any]) -> int | None:
    mode = int(primitive.get("mode", 4))
    try:
        if "indices" in primitive:
            accessor = (doc.get("accessors") or [])[primitive["indices"]]
            count = int(accessor.get("count") or 0)
        else:
            position = (primitive.get("attributes") or {}).get("POSITION")
            accessor = (doc.get("accessors") or [])[position]
            count = int(accessor.get("count") or 0)
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if mode == 4:
        return count // 3
    if mode in {5, 6}:
        return max(count - 2, 0)
    return 0


def _decoded_triangle_count(path: Path) -> int | None:
    """Decode Draco/meshopt through the native bridges when they are installed."""
    try:
        from .gltf_data import open_asset
    except Exception:
        return None
    try:
        triangles = 0
        with open_asset(str(path)) as asset:
            doc = asset.doc
            for mesh in doc.get("meshes") or []:
                for primitive in mesh.get("primitives") or []:
                    if int(primitive.get("mode", 4)) != 4:
                        counted = _primitive_triangles(doc, primitive)
                        if counted is None:
                            return None
                        triangles += counted
                        continue
                    if "indices" in primitive:
                        count = asset.accessor(primitive["indices"], primitive).count
                    else:
                        position = (primitive.get("attributes") or {}).get("POSITION")
                        count = asset.accessor(position, primitive).count
                    triangles += count // 3
        return triangles
    except Exception:
        return None


def _has_draco(doc: dict[str, Any]) -> bool:
    used = doc.get("extensionsUsed") or []
    required = doc.get("extensionsRequired") or []
    if "KHR_draco_mesh_compression" in used or "KHR_draco_mesh_compression" in required:
        return True
    for mesh in doc.get("meshes") or []:
        for primitive in mesh.get("primitives") or []:
            if "KHR_draco_mesh_compression" in (primitive.get("extensions") or {}):
                return True
    return False


def _node_matrix(node: dict[str, Any]) -> list[float]:
    if isinstance(node.get("matrix"), list) and len(node["matrix"]) == 16:
        return [float(value) for value in node["matrix"]]
    tx, ty, tz = (node.get("translation") or [0, 0, 0])[:3]
    qx, qy, qz, qw = (node.get("rotation") or [0, 0, 0, 1])[:4]
    sx, sy, sz = (node.get("scale") or [1, 1, 1])[:3]
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    rot = [
        1 - 2 * (yy + zz), 2 * (xy + wz), 2 * (xz - wy),
        2 * (xy - wz), 1 - 2 * (xx + zz), 2 * (yz + wx),
        2 * (xz + wy), 2 * (yz - wx), 1 - 2 * (xx + yy),
    ]
    return [
        rot[0] * sx, rot[1] * sx, rot[2] * sx, 0.0,
        rot[3] * sy, rot[4] * sy, rot[5] * sy, 0.0,
        rot[6] * sz, rot[7] * sz, rot[8] * sz, 0.0,
        float(tx), float(ty), float(tz), 1.0,
    ]


def _matmul(a: list[float], b: list[float]) -> list[float]:
    out = [0.0] * 16
    for col in range(4):
        for row in range(4):
            out[col * 4 + row] = sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
    return out


def _det3(matrix: list[float]) -> float:
    m00, m10, m20 = matrix[0], matrix[1], matrix[2]
    m01, m11, m21 = matrix[4], matrix[5], matrix[6]
    m02, m12, m22 = matrix[8], matrix[9], matrix[10]
    return (
        m00 * (m11 * m22 - m12 * m21)
        - m01 * (m10 * m22 - m12 * m20)
        + m02 * (m10 * m21 - m11 * m20)
    )


def _transform_point(matrix: list[float], point: tuple[float, ...]) -> tuple[float, float, float]:
    x, y, z = float(point[0]), float(point[1]), float(point[2])
    return (
        matrix[0] * x + matrix[4] * y + matrix[8] * z + matrix[12],
        matrix[1] * x + matrix[5] * y + matrix[9] * z + matrix[13],
        matrix[2] * x + matrix[6] * y + matrix[10] * z + matrix[14],
    )


def _walk_nodes(doc: dict[str, Any]) -> list[tuple[int, dict[str, Any], list[float]]]:
    nodes = doc.get("nodes") or []
    scenes = doc.get("scenes") or []
    scene_index = doc.get("scene", 0) if scenes else None
    roots = []
    if isinstance(scene_index, int) and 0 <= scene_index < len(scenes):
        roots = list(scenes[scene_index].get("nodes") or [])
    elif nodes:
        roots = list(range(len(nodes)))
    walked = []
    stack = [(index, [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]) for index in roots]
    seen = set()
    while stack:
        index, parent = stack.pop()
        if not isinstance(index, int) or index < 0 or index >= len(nodes) or index in seen:
            continue
        seen.add(index)
        node = nodes[index]
        world = _matmul(parent, _node_matrix(node if isinstance(node, dict) else {}))
        walked.append((index, node if isinstance(node, dict) else {}, world))
        for child in (node.get("children") or []) if isinstance(node, dict) else []:
            stack.append((child, world))
    return walked


def gltf_triangles(path: Path) -> tuple[Any, Any]:
    import numpy as np

    try:
        from .gltf_data import open_asset

        positions = []
        triangles = []
        with open_asset(str(path)) as asset:
            doc = asset.doc
            for _index, node, world in _walk_nodes(doc):
                mesh_index = node.get("mesh")
                if not isinstance(mesh_index, int):
                    continue
                mesh = (doc.get("meshes") or [])[mesh_index]
                for primitive in mesh.get("primitives") or []:
                    if int(primitive.get("mode", 4)) != 4:
                        continue
                    attrs = primitive.get("attributes") or {}
                    if "POSITION" not in attrs:
                        continue
                    accessor = asset.accessor(attrs["POSITION"], primitive)
                    local = accessor.read(0, accessor.count)
                    base = len(positions)
                    for row in local:
                        positions.append(_transform_point(world, row))
                    if "indices" in primitive:
                        indices = asset.accessor(primitive["indices"], primitive).read(0, asset.accessor(primitive["indices"], primitive).count)
                        flat = [int(value[0]) for value in indices]
                    else:
                        flat = list(range(len(local)))
                    for start in range(0, len(flat) - 2, 3):
                        triangles.append((base + flat[start], base + flat[start + 1], base + flat[start + 2]))
        return np.asarray(positions, dtype=np.float64), np.asarray(triangles, dtype=np.int64)
    except Exception:
        doc, buffers, _directory = load_gltf(path)
        positions = []
        triangles = []
        for _index, node, world in _walk_nodes(doc):
            mesh_index = node.get("mesh")
            if not isinstance(mesh_index, int):
                continue
            mesh = (doc.get("meshes") or [])[mesh_index]
            for primitive in mesh.get("primitives") or []:
                if int(primitive.get("mode", 4)) != 4:
                    continue
                attrs = primitive.get("attributes") or {}
                if "POSITION" not in attrs:
                    continue
                local = read_accessor(doc, buffers, attrs["POSITION"])
                base = len(positions)
                for row in local:
                    positions.append(_transform_point(world, row))
                if "indices" in primitive:
                    flat = [int(value[0]) for value in read_accessor(doc, buffers, primitive["indices"])]
                else:
                    flat = list(range(len(local)))
                for start in range(0, len(flat) - 2, 3):
                    triangles.append((base + flat[start], base + flat[start + 1], base + flat[start + 2]))
        return np.asarray(positions, dtype=np.float64).reshape(-1, 3), np.asarray(triangles, dtype=np.int64).reshape(-1, 3)


def load_stl(path: Path) -> tuple[Any, Any]:
    import numpy as np

    data = path.read_bytes()
    positions = []
    triangles = []
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if 84 + count * 50 == len(data):
            for index in range(count):
                offset = 84 + index * 50 + 12
                verts = struct.unpack_from("<9f", data, offset)
                base = len(positions)
                positions.extend([(verts[0], verts[1], verts[2]), (verts[3], verts[4], verts[5]), (verts[6], verts[7], verts[8])])
                triangles.append((base, base + 1, base + 2))
            return np.asarray(positions, dtype=np.float64), np.asarray(triangles, dtype=np.int64)
    text = data.decode("utf-8", errors="replace")
    verts = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == "vertex":
            verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            if len(verts) == 3:
                base = len(positions)
                positions.extend(verts)
                triangles.append((base, base + 1, base + 2))
                verts = []
    return np.asarray(positions, dtype=np.float64).reshape(-1, 3), np.asarray(triangles, dtype=np.int64).reshape(-1, 3)


def load_3mf(path: Path) -> tuple[Any, Any, str]:
    """Read the first mesh from a 3MF package with the stdlib zip and XML parsers.

    3MF is a ZIP of OPC parts. This reader extracts ``3D/*.model`` vertices and
    triangles only. It does not tessellate beams, slices, or production
    extensions. Coordinates stay in the model unit, defaulting to millimetres.
    """
    import xml.etree.ElementTree as ET
    import zipfile

    import numpy as np

    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{path.name} is not a readable 3MF zip") from exc
    with archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".model")]
        if not names:
            raise ValueError(f"{path.name} has no 3MF model part")
        preferred = next((name for name in names if name.replace("\\", "/").lower().endswith("3d/3dmodel.model")), names[0])
        raw = archive.read(preferred)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"{path.name} model XML is not readable") from exc
    unit = (root.attrib.get("unit") or "millimeter").strip().lower()
    positions = []
    triangles = []
    for mesh in root.iter():
        if not mesh.tag.endswith("mesh"):
            continue
        local = []
        for child in mesh:
            if child.tag.endswith("vertices"):
                for vertex in child:
                    if vertex.tag.endswith("vertex"):
                        local.append((
                            float(vertex.attrib.get("x", "0")),
                            float(vertex.attrib.get("y", "0")),
                            float(vertex.attrib.get("z", "0")),
                        ))
            elif child.tag.endswith("triangles"):
                base = len(positions)
                for triangle in child:
                    if triangle.tag.endswith("triangle"):
                        triangles.append((
                            base + int(triangle.attrib["v1"]),
                            base + int(triangle.attrib["v2"]),
                            base + int(triangle.attrib["v3"]),
                        ))
        positions.extend(local)
        if triangles:
            break
    if not positions or not triangles:
        raise ValueError(f"{path.name} has no triangle mesh")
    return np.asarray(positions, dtype=np.float64).reshape(-1, 3), np.asarray(triangles, dtype=np.int64).reshape(-1, 3), unit


def load_obj(path: Path) -> tuple[Any, Any]:
    import numpy as np

    positions = []
    triangles = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v" and len(parts) >= 4:
            positions.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif parts[0] == "f" and len(parts) >= 4:
            ids = []
            for item in parts[1:]:
                index = int(item.split("/")[0])
                ids.append(index - 1 if index > 0 else len(positions) + index)
            for corner in range(1, len(ids) - 1):
                triangles.append((ids[0], ids[corner], ids[corner + 1]))
    return np.asarray(positions, dtype=np.float64).reshape(-1, 3), np.asarray(triangles, dtype=np.int64).reshape(-1, 3)


def load_usd_triangles(path: Path) -> tuple[Any, Any, dict[str, Any]]:
    import numpy as np
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.Open(str(path))
    if not stage:
        raise ValueError(f"{path.name} did not open as USD")
    meters = float(UsdGeom.GetStageMetersPerUnit(stage))
    up_axis = str(UsdGeom.GetStageUpAxis(stage))
    positions = []
    triangles = []
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        points = mesh.GetPointsAttr().Get() or []
        counts = mesh.GetFaceVertexCountsAttr().Get() or []
        indices = mesh.GetFaceVertexIndicesAttr().Get() or []
        xform = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        base = len(positions)
        for point in points:
            world = xform.Transform(point)
            positions.append((float(world[0]), float(world[1]), float(world[2])))
        cursor = 0
        for count in counts:
            face = [base + int(indices[cursor + i]) for i in range(int(count))]
            cursor += int(count)
            for corner in range(1, len(face) - 1):
                triangles.append((face[0], face[corner], face[corner + 1]))
    meta = {"metersPerUnit": meters, "upAxis": up_axis}
    return np.asarray(positions, dtype=np.float64).reshape(-1, 3), np.asarray(triangles, dtype=np.int64).reshape(-1, 3), meta


def _weld(positions, triangles, decimals: int = 7):
    import numpy as np

    if len(positions) == 0:
        return positions, triangles
    keys = np.round(positions, decimals)
    mapping = {}
    welded = []
    remap = np.empty(len(positions), dtype=np.int64)
    for index, key in enumerate(map(tuple, keys)):
        if key not in mapping:
            mapping[key] = len(welded)
            welded.append(positions[index])
        remap[index] = mapping[key]
    faces = remap[triangles] if len(triangles) else triangles
    return np.asarray(welded, dtype=np.float64), np.asarray(faces, dtype=np.int64)


def mesh_topology(positions, triangles) -> dict[str, Any]:
    import numpy as np

    positions, triangles = _weld(positions, triangles)
    edge_faces: dict[tuple[int, int], int] = {}
    directed: dict[tuple[int, int], int] = {}
    degenerate = 0
    areas = []
    normals = []
    for tri in triangles:
        a, b, c = positions[tri[0]], positions[tri[1]], positions[tri[2]]
        cross = np.cross(b - a, c - a)
        area = 0.5 * float(np.linalg.norm(cross))
        areas.append(area)
        if area <= 1e-18 or len({int(tri[0]), int(tri[1]), int(tri[2])}) < 3:
            degenerate += 1
            normals.append((0.0, 0.0, 0.0))
        else:
            normals.append(tuple((cross / (2.0 * area)).tolist()))
        for start, end in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            key = (int(min(start, end)), int(max(start, end)))
            edge_faces[key] = edge_faces.get(key, 0) + 1
            directed[(int(start), int(end))] = directed.get((int(start), int(end)), 0) + 1
    boundary = sum(1 for count in edge_faces.values() if count == 1)
    nonmanifold = sum(1 for count in edge_faces.values() if count > 2)
    volume = 0.0
    if len(triangles):
        a = positions[triangles[:, 0]]
        b = positions[triangles[:, 1]]
        c = positions[triangles[:, 2]]
        volume = float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6.0)
    if len(positions):
        mins = positions.min(axis=0)
        maxs = positions.max(axis=0)
        extent = (maxs - mins).tolist()
    else:
        extent = [0.0, 0.0, 0.0]
    inconsistent = 0
    for (start, end), count in directed.items():
        if count and directed.get((end, start), 0) == 0 and edge_faces.get((min(start, end), max(start, end)), 0) == 2:
            inconsistent += 1
    return {
        "positions": positions,
        "triangles": triangles,
        "areas": areas,
        "normals": normals,
        "boundary_edges": boundary,
        "non_manifold_edges": nonmanifold,
        "degenerate_triangles": degenerate,
        "signed_volume": volume,
        "extent": extent,
        "inconsistent_edges": inconsistent,
        "surface_area": float(sum(areas)),
    }


def _ray_triangle(origin, direction, a, b, c) -> float | None:
    import numpy as np

    edge1 = b - a
    edge2 = c - a
    pvec = np.cross(direction, edge2)
    det = float(np.dot(edge1, pvec))
    if abs(det) < 1e-18:
        return None
    inv = 1.0 / det
    tvec = origin - a
    u = float(np.dot(tvec, pvec)) * inv
    if u < 0.0 or u > 1.0:
        return None
    qvec = np.cross(tvec, edge1)
    v = float(np.dot(direction, qvec)) * inv
    if v < 0.0 or u + v > 1.0:
        return None
    distance = float(np.dot(edge2, qvec)) * inv
    return distance if distance > 1e-9 else None


def _min_wall_mm(topology: dict[str, Any], scale_to_mm: float) -> float | None:
    """Inward ray from each triangle centroid. Returns the shortest opposite hit in millimetres."""
    import numpy as np

    positions = np.asarray(topology["positions"], dtype=np.float64) * float(scale_to_mm)
    triangles = topology["triangles"]
    if len(triangles) == 0:
        return None
    shortest = None
    for index, tri in enumerate(triangles):
        normal = np.asarray(topology["normals"][index], dtype=np.float64)
        if float(np.linalg.norm(normal)) <= 0:
            continue
        origin = positions[tri].mean(axis=0) - normal * 1e-6
        direction = -normal
        hit = None
        for other, face in enumerate(triangles):
            if other == index:
                continue
            distance = _ray_triangle(origin, direction, positions[face[0]], positions[face[1]], positions[face[2]])
            if distance is None:
                continue
            if hit is None or distance < hit:
                hit = distance
        if hit is None:
            continue
        shortest = hit if shortest is None else min(shortest, hit)
    return shortest


def _overhang_ratio(topology: dict[str, Any], threshold_degrees: float) -> float:
    total = topology["surface_area"]
    if total <= 0:
        return 0.0
    limit = math.sin(math.radians(threshold_degrees))
    overhang = 0.0
    for area, normal in zip(topology["areas"], topology["normals"]):
        if area <= 0:
            continue
        # +Z build axis. Downward faces with tilt from vertical above the threshold.
        if normal[2] < 0 and abs(normal[2]) > limit:
            overhang += area
    return overhang / total


def _blank_report(profile: str, directory: Path, limits: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": False,
        "profile": profile,
        "directory": str(directory),
        "limits": limits,
        "errors": [],
        "warnings": [],
        "files": [],
        "counts": {},
    }


def _finish_report(report: dict[str, Any]) -> dict[str, Any]:
    report["ok"] = not report["errors"]
    return report


def _file_size(path: Path) -> int:
    return path.stat().st_size if path.is_file() else 0


def _check_webgl_asset(path: Path, limits: dict[str, Any], errors: list, warnings: list) -> dict[str, Any]:
    doc, buffers, directory = load_gltf(path)
    size = _file_size(path)
    draws = 0
    triangles = 0
    triangles_known = True
    textures = []
    compressed = _has_draco(doc) or any(
        name in (doc.get("extensionsUsed") or []) or name in (doc.get("extensionsRequired") or [])
        for name in ("EXT_meshopt_compression", "KHR_meshopt_compression")
    )
    decoded = _decoded_triangle_count(path) if compressed else None
    for mesh in doc.get("meshes") or []:
        for primitive in mesh.get("primitives") or []:
            draws += 1
            counted = _primitive_triangles(doc, primitive)
            if counted is None:
                triangles_known = False
            else:
                triangles += counted
    if decoded is not None:
        triangles = decoded
        triangles_known = True
    elif compressed and not triangles_known:
        triangles = None
    if size > limits["max_file_bytes"]:
        _issue(errors, "file_size", f"{path.name} is {size} bytes, above {int(limits['max_file_bytes'])}",
               "Reduce textures, geometry, or packing so the delivered file fits the WebGL budget.", path.name)
    elif size > limits["warn_file_bytes"]:
        _issue(warnings, "file_size", f"{path.name} is {size} bytes, above the {int(limits['warn_file_bytes'])} advisory",
               "Keep WebGL deliveries near 15 MB when possible.", path.name)
    if draws > limits["max_draws"]:
        _issue(errors, "draw_calls", f"{path.name} has {draws} primitives, above {int(limits['max_draws'])}",
               "Merge primitives or materials so draw calls fit the WebGL budget.", path.name)
    if triangles is None:
        _issue(warnings, "triangles", f"{path.name} triangle count is unavailable until compressed geometry decodes",
               "Install the Draco or meshopt bridge, or deliver an uncompressed fallback.", path.name)
    elif triangles > limits["max_triangles"]:
        _issue(errors, "triangles", f"{path.name} has {triangles} triangles, above {int(limits['max_triangles'])}",
               "Decimate the mesh so the triangle count fits the WebGL budget.", path.name)
    for index, image in enumerate(doc.get("images") or []):
        if not isinstance(image, dict):
            continue
        payload, mime = _image_payload(doc, buffers, directory, image)
        info = image_info(payload or b"", mime)
        textures.append(info)
        label = image.get("uri") or f"images[{index}]"
        declared = (mime or info["sniffed"] or "").lower()
        if declared == "image/jpg":
            declared = "image/jpeg"
        if declared not in WEBGL_MIME:
            _issue(errors, "texture_format", f"{label} uses unsupported MIME {declared or 'unknown'}",
                   "Encode WebGL textures as PNG, JPEG, WebP, or KTX2.", path.name)
        if info["width"] is None or info["height"] is None:
            decoded_size = _decode_ktx2_size(payload or b"")
            if decoded_size is not None:
                info["width"], info["height"] = decoded_size
            else:
                _issue(errors, "texture_format", f"Could not read dimensions for {label}",
                       "Replace the texture with a readable PNG, JPEG, WebP, or KTX2 image.", path.name)
                continue
        longest = max(info["width"], info["height"])
        if longest > limits["max_texture_resolution"]:
            _issue(errors, "texture_resolution",
                   f"{label} is {info['width']}x{info['height']}, above {int(limits['max_texture_resolution'])}",
                   f"Downscale the texture to at most {int(limits['max_texture_resolution'])} pixels on the long edge.",
                   path.name)
        if not _power_of_two(info["width"]) or not _power_of_two(info["height"]):
            _issue(warnings, "texture_pot", f"{label} is {info['width']}x{info['height']}, not power-of-two",
                   "Prefer power-of-two texture dimensions for mipmapping on older WebGL devices.", path.name)
    draco = _has_draco(doc)
    if triangles is not None and triangles > limits["draco_triangle_threshold"] and not draco:
        _issue(warnings, "draco", f"{path.name} has {triangles} triangles without Draco compression",
               "Consider KHR_draco_mesh_compression when a mesh exceeds 20k triangles.", path.name)
    return {
        "file": path.name, "bytes": size, "draws": draws, "triangles": triangles,
        "textures": textures, "draco": draco, "decoded": decoded is not None or not compressed,
    }


def _pbr_bound(doc: dict[str, Any], primitive: dict[str, Any]) -> bool:
    materials = doc.get("materials") or []
    index = primitive.get("material")
    if index is None:
        return False
    if not isinstance(index, int) or index < 0 or index >= len(materials):
        return False
    material = materials[index]
    if not isinstance(material, dict):
        return False
    pbr = material.get("pbrMetallicRoughness")
    return isinstance(pbr, dict) or "extensions" in material


def _check_unreal_gltf(path: Path, limits: dict[str, Any], errors: list, warnings: list) -> dict[str, Any]:
    doc, buffers, _directory = load_gltf(path)
    triangles = 0
    triangles_known = True
    missing_uv = 0
    primitives = 0
    compressed = _has_draco(doc) or any(
        name in (doc.get("extensionsUsed") or []) or name in (doc.get("extensionsRequired") or [])
        for name in ("EXT_meshopt_compression", "KHR_meshopt_compression")
    )
    decoded = _decoded_triangle_count(path) if compressed else None
    for mesh_index, mesh in enumerate(doc.get("meshes") or []):
        for prim_index, primitive in enumerate(mesh.get("primitives") or []):
            primitives += 1
            counted = _primitive_triangles(doc, primitive)
            if counted is None:
                triangles_known = False
            else:
                triangles += counted
            attrs = primitive.get("attributes") or {}
            if "TEXCOORD_0" not in attrs:
                missing_uv += 1
                _issue(errors, "uv", f"{path.name} mesh {mesh_index} primitive {prim_index} has no TEXCOORD_0",
                       "Author UV0 on every mesh primitive before Unreal import.", path.name)
            if not _pbr_bound(doc, primitive):
                _issue(errors, "material_binding",
                       f"{path.name} mesh {mesh_index} primitive {prim_index} has no PBR material binding",
                       "Bind a glTF PBR material with pbrMetallicRoughness.", path.name)
    inverted = 0
    for index, node, world in _walk_nodes(doc):
        scale = node.get("scale")
        if isinstance(scale, list) and any(float(value) < 0 for value in scale[:3]):
            inverted += 1
            _issue(errors, "negative_scale", f"{path.name} node {index} has a negative scale {scale}",
                   "Bake inverted scales so every axis stays positive.", path.name)
        if _det3(world) < 0:
            inverted += 1
            _issue(errors, "negative_scale", f"{path.name} node {index} has a negative transform determinant",
                   "Remove mirrored scales before Unreal import.", path.name)
    positions, faces = gltf_triangles(path)
    extent = [0.0, 0.0, 0.0]
    if len(positions):
        extent = (positions.max(axis=0) - positions.min(axis=0)).tolist()
    longest = max(extent) if extent else 0.0
    if longest < limits["min_extent_m"] or longest > limits["max_extent_m"]:
        _issue(errors, "bounds",
               f"{path.name} meter extent {longest:g} is outside {limits['min_extent_m']}–{limits['max_extent_m']}",
               "Author glTF in meters with a reasonable scene extent.", path.name)
    if decoded is not None:
        triangles = decoded
        triangles_known = True
    elif compressed and not triangles_known:
        triangles = None
        _issue(warnings, "triangles", f"{path.name} triangle count is unavailable until compressed geometry decodes",
               "Install the Draco or meshopt bridge, or deliver an uncompressed fallback.", path.name)
    if triangles is not None and triangles > limits["max_triangles"]:
        _issue(errors, "triangles", f"{path.name} has {triangles} triangles, above {int(limits['max_triangles'])}",
               "Reduce triangle count or author LODs before Unreal import.", path.name)
    lod_ready = triangles is None or triangles <= limits["lod_triangle_threshold"] or len(doc.get("meshes") or []) > 1
    if triangles is not None and not lod_ready:
        _issue(warnings, "lod", f"{path.name} has {triangles} triangles and no extra LOD meshes",
               "Author LOD meshes or keep Nanite-ready density intentional.", path.name)
    return {
        "file": path.name, "triangles": triangles, "primitives": primitives, "missing_uv": missing_uv,
        "extent_m": extent, "inverted_nodes": inverted, "lod_ready": lod_ready, "units": "meters",
    }


def _usd_meshes(path: Path):
    from pxr import Usd, UsdGeom, UsdShade

    stage = Usd.Stage.Open(str(path))
    if not stage:
        raise ValueError(f"{path.name} did not open as USD")
    return stage, Usd, UsdGeom, UsdShade


def _usd_has_uv(mesh) -> bool:
    from pxr import UsdGeom

    for name in ("st", "st0", "UVMap", "uv", "map1"):
        primvar = UsdGeom.PrimvarsAPI(mesh).GetPrimvar(name)
        if primvar and primvar.HasValue():
            return True
    for primvar in UsdGeom.PrimvarsAPI(mesh).GetPrimvars():
        if primvar.GetTypeName() in {"texCoord2f[]", "texCoord2f"} and primvar.HasValue():
            return True
    return False


def _check_unreal_usd(path: Path, limits: dict[str, Any], errors: list, warnings: list) -> dict[str, Any]:
    stage, Usd, UsdGeom, UsdShade = _usd_meshes(path)
    meters = float(UsdGeom.GetStageMetersPerUnit(stage))
    if abs(meters - 1.0) > 1e-6 and abs(meters - 0.01) > 1e-6:
        _issue(errors, "units", f"{path.name} metersPerUnit is {meters}, expected meters or centimeters",
               "Author metersPerUnit = 1 or 0.01 for Unreal.", path.name)
    triangles = 0
    missing_uv = 0
    inverted = 0
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Xformable):
            xform = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
            if xform.GetDeterminant3() < 0:
                inverted += 1
                _issue(errors, "negative_scale", f"{path.name} prim {prim.GetPath()} has a negative determinant",
                       "Remove mirrored scales before Unreal import.", str(prim.GetPath()))
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        counts = mesh.GetFaceVertexCountsAttr().Get() or []
        triangles += sum(max(int(count) - 2, 0) for count in counts)
        if not _usd_has_uv(mesh):
            missing_uv += 1
            _issue(errors, "uv", f"{path.name} mesh {prim.GetPath()} has no UV primvar",
                   "Author primvars:st on every mesh.", str(prim.GetPath()))
        binding = UsdShade.MaterialBindingAPI(prim)
        bound = binding.ComputeBoundMaterial()
        material = bound[0] if isinstance(bound, tuple) else bound
        if not material or not material.GetPrim().IsValid():
            _issue(errors, "material_binding", f"{path.name} mesh {prim.GetPath()} has no material binding",
                   "Bind a UsdPreviewSurface or MaterialX material.", str(prim.GetPath()))
    positions, _faces, _meta = load_usd_triangles(path)
    extent_m = [0.0, 0.0, 0.0]
    if len(positions):
        extent_m = ((positions.max(axis=0) - positions.min(axis=0)) * meters).tolist()
    longest = max(extent_m) if extent_m else 0.0
    if longest < limits["min_extent_m"] or longest > limits["max_extent_m"]:
        _issue(errors, "bounds",
               f"{path.name} meter extent {longest:g} is outside {limits['min_extent_m']}–{limits['max_extent_m']}",
               "Keep the composed stage within a reasonable meter extent.", path.name)
    if triangles > limits["max_triangles"]:
        _issue(errors, "triangles", f"{path.name} has {triangles} triangles, above {int(limits['max_triangles'])}",
               "Reduce triangle count or author LODs before Unreal import.", path.name)
    return {
        "file": path.name, "triangles": triangles, "missing_uv": missing_uv, "extent_m": extent_m,
        "inverted_nodes": inverted, "metersPerUnit": meters, "units": "meters" if abs(meters - 1) < 1e-6 else "centimeters",
    }


def _skin_influences(doc: dict[str, Any], buffers: list[bytes | None], primitive: dict[str, Any]) -> int:
    attrs = primitive.get("attributes") or {}
    sets = []
    set_index = 0
    while f"WEIGHTS_{set_index}" in attrs:
        sets.append(read_accessor(doc, buffers, attrs[f"WEIGHTS_{set_index}"]))
        set_index += 1
    if not sets:
        return 0
    vertex_count = len(sets[0])
    totals = [0] * vertex_count
    for weights in sets:
        for vertex, weight_row in enumerate(weights):
            totals[vertex] += sum(1 for weight in weight_row if abs(float(weight)) > 1e-6)
    return max(totals) if totals else 0


def _check_unity_gltf(path: Path, limits: dict[str, Any], errors: list, warnings: list) -> dict[str, Any]:
    doc, buffers, directory = load_gltf(path)
    max_bones = 0
    max_influences = 0
    missing_uv0 = 0
    missing_uv1 = 0
    for skin_index, skin in enumerate(doc.get("skins") or []):
        joints = skin.get("joints") or []
        max_bones = max(max_bones, len(joints))
        if len(joints) > limits["max_bones"]:
            _issue(errors, "bone_count", f"{path.name} skin {skin_index} has {len(joints)} bones, above {int(limits['max_bones'])}",
                   f"Reduce the skin to at most {int(limits['max_bones'])} bones.", path.name)
    for mesh_index, mesh in enumerate(doc.get("meshes") or []):
        for prim_index, primitive in enumerate(mesh.get("primitives") or []):
            attrs = primitive.get("attributes") or {}
            if "TEXCOORD_0" not in attrs:
                missing_uv0 += 1
                _issue(errors, "uv", f"{path.name} mesh {mesh_index} primitive {prim_index} has no TEXCOORD_0",
                       "Author UV0 on every mesh primitive.", path.name)
            if "TEXCOORD_1" not in attrs:
                missing_uv1 += 1
                _issue(warnings, "uv1", f"{path.name} mesh {mesh_index} primitive {prim_index} has no TEXCOORD_1",
                       "Author UV1 when the mesh needs a Unity lightmap chart.", path.name)
            influences = _skin_influences(doc, buffers, primitive)
            max_influences = max(max_influences, influences)
            if influences > limits["max_influences"]:
                _issue(errors, "skin_influences",
                       f"{path.name} mesh {mesh_index} primitive {prim_index} uses {influences} influences per vertex",
                       "Limit each vertex to the 4 strongest bone weights.", path.name)
            material_index = primitive.get("material")
            materials = doc.get("materials") or []
            if material_index is None:
                _issue(errors, "material_name", f"{path.name} mesh {mesh_index} primitive {prim_index} has no material slot",
                       "Bind a named material slot.", path.name)
            elif not isinstance(material_index, int) or material_index < 0 or material_index >= len(materials):
                _issue(errors, "material_name", f"{path.name} material index {material_index} is out of range",
                       "Bind a valid named material.", path.name)
            else:
                name = materials[material_index].get("name") if isinstance(materials[material_index], dict) else None
                if not isinstance(name, str) or not name.strip():
                    _issue(errors, "material_name", f"{path.name} material {material_index} has an empty name",
                           "Give every Unity material slot a non-empty name.", path.name)
    for index, node, world in _walk_nodes(doc):
        scale = node.get("scale") or [1, 1, 1]
        if any(float(value) <= 0 for value in scale[:3]) or _det3(world) <= 0:
            _issue(errors, "scale", f"{path.name} node {index} has a non-positive scale",
                   "Keep every node scale positive and non-zero.", path.name)
    textures = []
    for image_index, image in enumerate(doc.get("images") or []):
        payload, mime = _image_payload(doc, buffers, directory, image if isinstance(image, dict) else {})
        info = image_info(payload or b"", mime)
        textures.append(info)
        if info["width"] and info["height"] and max(info["width"], info["height"]) > limits["max_texture_resolution"]:
            _issue(errors, "texture_resolution",
                   f"images[{image_index}] is {info['width']}x{info['height']}, above {int(limits['max_texture_resolution'])}",
                   f"Downscale the texture to at most {int(limits['max_texture_resolution'])} pixels.", path.name)
    return {
        "file": path.name, "max_bones": max_bones, "max_influences": max_influences,
        "missing_uv0": missing_uv0, "missing_uv1": missing_uv1, "textures": textures,
    }


def _check_unity_usd(path: Path, limits: dict[str, Any], errors: list, warnings: list) -> dict[str, Any]:
    from pxr import UsdSkel

    stage, Usd, UsdGeom, UsdShade = _usd_meshes(path)
    max_bones = 0
    max_influences = 0
    for prim in stage.Traverse():
        if prim.IsA(UsdSkel.Skeleton):
            joints = UsdSkel.Skeleton(prim).GetJointsAttr().Get() or []
            max_bones = max(max_bones, len(joints))
            if len(joints) > limits["max_bones"]:
                _issue(errors, "bone_count", f"{path.name} skeleton {prim.GetPath()} has {len(joints)} bones",
                       f"Reduce the skeleton to at most {int(limits['max_bones'])} bones.", str(prim.GetPath()))
        if prim.IsA(UsdGeom.Xformable):
            xform = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
            if xform.GetDeterminant3() <= 0:
                _issue(errors, "scale", f"{path.name} prim {prim.GetPath()} has a non-positive scale",
                       "Keep every prim scale positive and non-zero.", str(prim.GetPath()))
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        if not _usd_has_uv(mesh):
            _issue(errors, "uv", f"{path.name} mesh {prim.GetPath()} has no UV0 primvar",
                   "Author primvars:st on every mesh.", str(prim.GetPath()))
        st1 = UsdGeom.PrimvarsAPI(mesh).GetPrimvar("st1")
        if not st1 or not st1.HasValue():
            _issue(warnings, "uv1", f"{path.name} mesh {prim.GetPath()} has no UV1 primvar",
                   "Author a lightmap UV set when Unity needs UV1.", str(prim.GetPath()))
        binding = UsdShade.MaterialBindingAPI(prim)
        bound = binding.ComputeBoundMaterial()
        material = bound[0] if isinstance(bound, tuple) else bound
        if not material or not material.GetPrim().IsValid() or not material.GetPrim().GetName():
            _issue(errors, "material_name", f"{path.name} mesh {prim.GetPath()} has no named material slot",
                   "Bind a named material.", str(prim.GetPath()))
        if prim.HasAPI(UsdSkel.BindingAPI):
            weights = UsdSkel.BindingAPI(prim).GetJointWeightsPrimvar()
            if weights and weights.HasValue():
                values = weights.Get()
                width = int(weights.GetElementSize() or 1)
                if values is not None and width > 0:
                    for start in range(0, len(values), width):
                        active = sum(1 for weight in values[start:start + width] if abs(float(weight)) > 1e-6)
                        max_influences = max(max_influences, active)
            if max_influences > limits["max_influences"]:
                _issue(errors, "skin_influences",
                       f"{path.name} mesh {prim.GetPath()} uses more than {int(limits['max_influences'])} influences",
                       "Limit each vertex to 4 bone weights.", str(prim.GetPath()))
    return {"file": path.name, "max_bones": max_bones, "max_influences": max_influences}


def _millimeters(path: Path, extent: list[float], meters_per_unit: float | None) -> list[float]:
    suffix = path.suffix.lower()
    if suffix in {".stl", ".obj"}:
        longest = max(extent) if extent else 0.0
        scale = 1.0 if longest > 2.0 else 1000.0
        return [value * scale for value in extent]
    if suffix == ".3mf":
        unit = (meters_per_unit if isinstance(meters_per_unit, str) else None) or "millimeter"
        scale = {
            "micron": 0.001, "millimeter": 1.0, "centimeter": 10.0,
            "inch": 25.4, "foot": 304.8, "meter": 1000.0,
        }.get(str(unit).lower(), 1.0)
        return [value * scale for value in extent]
    if suffix in USD_SUFFIXES:
        scale = (meters_per_unit or 1.0) * 1000.0
        return [value * scale for value in extent]
    return [value * 1000.0 for value in extent]


def _load_print_mesh(path: Path):
    suffix = path.suffix.lower()
    meters = None
    if suffix in GLTF_SUFFIXES:
        positions, triangles = gltf_triangles(path)
    elif suffix == ".stl":
        positions, triangles = load_stl(path)
    elif suffix == ".obj":
        positions, triangles = load_obj(path)
    elif suffix == ".3mf":
        positions, triangles, meters = load_3mf(path)
    elif suffix in USD_SUFFIXES:
        positions, triangles, meta = load_usd_triangles(path)
        meters = meta["metersPerUnit"]
    else:
        raise ValueError(f"{path.name} is not a printable mesh")
    return positions, triangles, meters


def _check_print_asset(path: Path, limits: dict[str, Any], errors: list, warnings: list) -> dict[str, Any]:
    positions, triangles, meters = _load_print_mesh(path)
    topology = mesh_topology(positions, triangles)
    extent_mm = _millimeters(path, topology["extent"], meters)
    if topology["boundary_edges"]:
        _issue(errors, "boundary_edges",
               f"{path.name} has {topology['boundary_edges']} boundary edges and is not watertight",
               "Close every boundary so the mesh is a closed manifold.", path.name)
    if topology["non_manifold_edges"]:
        _issue(errors, "non_manifold",
               f"{path.name} has {topology['non_manifold_edges']} non-manifold edges with more than two faces",
               "Split or repair edges shared by more than two faces.", path.name)
    if topology["boundary_edges"] or topology["non_manifold_edges"]:
        _issue(errors, "watertight", f"{path.name} is not a closed manifold",
               "Repair holes and non-manifold edges before printing.", path.name)
    if topology["degenerate_triangles"]:
        _issue(errors, "degenerate",
               f"{path.name} has {topology['degenerate_triangles']} zero-area triangles",
               "Remove degenerate faces before printing.", path.name)
    if topology["signed_volume"] <= 0:
        _issue(errors, "winding",
               f"{path.name} signed volume is {topology['signed_volume']}, expected a positive outward volume",
               "Flip inverted faces so winding is consistently outward.", path.name)
    if not extent_mm or min(extent_mm) <= 0:
        _issue(errors, "bounds", f"{path.name} has a zero bounding-box dimension",
               "Give the solid a non-zero size on every axis.", path.name)
    elif min(extent_mm) < limits["min_dimension_mm"]:
        _issue(errors, "bounds",
               f"{path.name} minimum dimension is {min(extent_mm):g} mm, below {limits['min_dimension_mm']} mm",
               "Scale the model so every axis is thicker than 1 mm.", path.name)
    elif max(extent_mm) > limits["max_build_mm"]:
        _issue(errors, "bounds",
               f"{path.name} maximum dimension is {max(extent_mm):g} mm, above the {limits['max_build_mm']} mm build plate",
               "Scale or split the model to fit the build volume.", path.name)
    overhang = _overhang_ratio(topology, float(limits["overhang_degrees"]))
    if overhang > float(limits["max_overhang_ratio"]):
        _issue(warnings, "overhang_ratio",
               f"{path.name} overhang ratio is {overhang:.3f}, above {limits['max_overhang_ratio']}",
               "Reorient the part, add supports, or reduce faces steeper than the overhang angle.", path.name)
    longest = max(extent_mm) if extent_mm else 0.0
    source_longest = max(topology["extent"]) if topology["extent"] else 0.0
    scale_to_mm = (longest / source_longest) if source_longest > 0 else 1.0
    wall = _min_wall_mm(topology, scale_to_mm)
    if wall is None:
        _issue(warnings, "wall_thickness", f"{path.name} wall thickness could not be measured",
               "Use a closed manifold so inward rays can hit the opposite wall.", path.name)
    elif wall < float(limits["min_wall_mm"]):
        _issue(errors, "wall_thickness",
               f"{path.name} minimum wall is {wall:g} mm, below {limits['min_wall_mm']} mm",
               f"Thicken walls to at least {limits['min_wall_mm']} mm.", path.name)
    return {
        "file": path.name,
        "boundary_edges": topology["boundary_edges"],
        "non_manifold_edges": topology["non_manifold_edges"],
        "degenerate_triangles": topology["degenerate_triangles"],
        "signed_volume": topology["signed_volume"],
        "extent_mm": extent_mm,
        "overhang_ratio": overhang,
        "overhang_degrees": float(limits["overhang_degrees"]),
        "min_wall_mm": wall,
        "triangles": int(len(topology["triangles"])),
        "watertight": topology["boundary_edges"] == 0 and topology["non_manifold_edges"] == 0,
    }


def validate_profile_directory(directory: str | Path, profile: str, limits: dict[str, Any] | None = None) -> dict[str, Any]:
    canonical = resolve_profile(profile)
    if canonical == PROFILE_REALITYKIT:
        raise ValueError("Use realitykit_profile.validate_realitykit_usdz for the RealityKit profile")
    if canonical not in PROFILE_SUFFIXES:
        raise ValueError(f"Unknown delivery profile {profile!r}")
    root = Path(directory)
    resolved = normalize_limits(canonical, limits)
    report = _blank_report(canonical, root, resolved)
    if root.is_symlink() or not root.is_dir():
        _issue(report["errors"], "directory", "delivery directory is missing or not a directory",
               "Pass a readable delivery directory.")
        return _finish_report(report)
    assets = find_profile_assets(root, canonical)
    if not assets:
        expected = ", ".join(sorted(PROFILE_SUFFIXES[canonical]))
        _issue(report["errors"], "asset", f"No {canonical} assets found ({expected})",
               f"Write a delivered {expected} file into the directory.")
        return _finish_report(report)
    checkers = {
        PROFILE_WEBGL: lambda path: _check_webgl_asset(path, resolved, report["errors"], report["warnings"]),
        PROFILE_UNREAL: lambda path: (
            _check_unreal_gltf(path, resolved, report["errors"], report["warnings"])
            if path.suffix.lower() in GLTF_SUFFIXES
            else _check_unreal_usd(path, resolved, report["errors"], report["warnings"])
        ),
        PROFILE_UNITY: lambda path: (
            _check_unity_gltf(path, resolved, report["errors"], report["warnings"])
            if path.suffix.lower() in GLTF_SUFFIXES
            else _check_unity_usd(path, resolved, report["errors"], report["warnings"])
        ),
        PROFILE_PRINT3D: lambda path: _check_print_asset(path, resolved, report["errors"], report["warnings"]),
    }
    files = []
    for asset in assets:
        try:
            files.append(checkers[canonical](asset))
        except Exception as exc:
            _issue(report["errors"], "asset", f"Could not inspect {asset.name}: {exc}",
                   "Rewrite a readable delivered asset and retry.", asset.name)
    report["files"] = [path.name for path in assets]
    report["counts"] = {"assets": len(assets), "files": files}
    if canonical == PROFILE_PRINT3D and files:
        report["counts"]["overhang_ratio"] = max(item.get("overhang_ratio", 0.0) for item in files)
        walls = [item.get("min_wall_mm") for item in files if item.get("min_wall_mm") is not None]
        report["counts"]["min_wall_mm"] = min(walls) if walls else None
        report["counts"]["boundary_edges"] = sum(item.get("boundary_edges", 0) for item in files)
        report["counts"]["non_manifold_edges"] = sum(item.get("non_manifold_edges", 0) for item in files)
    return _finish_report(report)
