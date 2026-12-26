# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pure Python glTF 2.0 / GLB runtime budget report.

``analyze`` reads one ``.gltf`` or ``.glb`` and returns a JSON-serializable
document. It uses the standard library only. Counts come from the active
scene graph, accessor counts, and image headers. They do not ask Blender to
import the file.

Exact, or null when the file does not carry the count:

* active-scene mesh nodes and ``EXT_mesh_gpu_instancing`` copies
* submitted triangles, lines, and points, and primitive draws by mode
* visible triangles after index-degenerate and exact zero-area rejection,
  when the raw index and position bytes can be read
* joint-array lengths, unique joint nodes, and ``JOINTS_n`` influence slots
* encoded image payload bytes

Estimates, from an explicit pixel format or requested Basis target:

* resident mip memory, as tightly packed texel blocks. Driver row pitch,
  tiling, KTX mip padding, and RGB-to-RGBA expansion are not included.
  JPEG, WebP, indexed or sub-byte PNG, and unsized KTX2 without a
  supported Basis target do not receive a resident number.

``ok`` is false when ``errors`` or ``budget_errors`` is non-empty. ``missing``
lists data this module cannot see; it does not by itself clear ``ok``. A
budget whose metric is null becomes a ``missing_metric`` budget error.
"""

from __future__ import annotations

import base64
import os
import struct
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote, unquote_to_bytes, urlsplit

SCHEMA = "blinder.realtime.v1"

BUDGET_KEYS = frozenset(
    {
        "max_triangles",
        "max_visible_triangles",
        "max_draws",
        "max_instances",
        "max_mesh_nodes",
        "max_joints",
        "max_joints_per_skin",
        "max_influences",
        "max_resident_bytes",
        "max_encoded_bytes",
        "max_textures",
        "max_file_bytes",
    }
)

_MODE_NAMES = {
    0: "POINTS",
    1: "LINES",
    2: "LINE_LOOP",
    3: "LINE_STRIP",
    4: "TRIANGLES",
    5: "TRIANGLE_STRIP",
    6: "TRIANGLE_FAN",
}
_COMPONENTS = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}
_COMPONENT_LAYOUT = {
    5120: ("b", 1),
    5121: ("B", 1),
    5122: ("h", 2),
    5123: ("H", 2),
    5125: ("I", 4),
    5126: ("f", 4),
}
_INDEX_TYPES = frozenset({5121, 5123, 5125})
_RESTART = {5121: 255, 5123: 65535, 5125: 4294967295}
_INSTANCE_TYPES = {
    "TRANSLATION": ("VEC3", frozenset({5126})),
    "ROTATION": ("VEC4", frozenset({5126, 5120, 5122})),
    "SCALE": ("VEC3", frozenset({5126})),
}
_TEXTURE_SOURCE_EXTENSIONS = ("KHR_texture_basisu", "EXT_texture_webp")
_MESHOPT = ("EXT_meshopt_compression", "KHR_meshopt_compression")
_DECLARED_EXTENSIONS = frozenset(
    {
        "EXT_mesh_gpu_instancing",
        "KHR_draco_mesh_compression",
        *_MESHOPT,
        "KHR_texture_basisu",
        "EXT_texture_webp",
    }
)
_JSON_CHUNK = 0x4E4F534A
_BIN_CHUNK = 0x004E4942
_KTX2_ID = bytes((0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A))
_PNG_ID = b"\x89PNG\r\n\x1a\n"
_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)
_SUPERCOMPRESSION = {0: None, 1: "BasisLZ", 2: "Zstandard", 3: "ZLIB"}

_MEASUREMENT = {
    "triangles": "exact_submitted_or_unavailable",
    "visible_triangles": "exact_nondegenerate_or_unavailable",
    "draws": "exact_or_unavailable",
    "instances": "exact_or_unavailable",
    "joints": "exact_or_unavailable",
    "encoded_bytes": "exact_or_unavailable",
    "resident_bytes": "tight_texel_estimate_or_unavailable",
}
_LIMITS = {
    "resident_packing": "tight_texel_blocks",
    "driver_alignment": False,
    "rgb_expanded_to_rgba": False,
    "mip_padding_between_levels": False,
    "frustum_culling": False,
    "lod_visibility": False,
    "inactive_scenes_counted": False,
    "texture_source_precedence": list(_TEXTURE_SOURCE_EXTENSIONS),
    "undecoded": [
        "KHR_draco_mesh_compression",
        *_MESHOPT,
        "KHR_texture_basisu transcode (vkFormat 0)",
        "image/jpeg",
        "image/webp",
        "indexed and sub-byte PNG",
    ],
}
_NOTES = (
    "max_influences counts strictly positive weights per vertex across all WEIGHTS_n streams. "
    "max_influence_slots counts the four encoded lanes per JOINTS_n, including zero-weight padding.",
    "triangles counts submitted primitives in the active scene, multiplied by EXT_mesh_gpu_instancing, and includes degenerates. It is null when any instance multiplier or element count is missing. triangles_known adds only the primitives that could be multiplied.",
    "visible_triangles removes index-degenerate triangles and triangles whose promoted positions have an exact zero cross product. It is null, not a guessed count, when Draco, meshopt, a primitive-restart index, or unreadable positions block that test.",
    "draws is one draw per primitive per active-scene mesh node. GPU instancing multiplies instance_count and triangles, not draws. An instance count of 0 draws nothing, including the non-instanced mesh.",
    "resident_bytes estimates tightly packed texel blocks, excluding driver alignment, tiling, KTX mipPadding and RGB-to-RGBA expansion. JPEG, WebP, indexed PNG and sub-byte PNG have no resident number. Basis requires an explicit basis_target; header estimates do not guarantee successful transcoding or device support.",
    "A PNG or other single image contributes a generated mip pyramid only when generate_mips is true. KTX2 levelCount 0 does the same unless the format is block-compressed. KTX2 levelCount 1 stays at the base level because the file says no other levels are meant to exist.",
    "encoded_bytes is the exact payload length of images selected for textures the active scene uses. Declared KHR_texture_basisu wins over EXT_texture_webp. An undeclared extension object is ignored and reported. The total is null if any selected payload is missing.",
    "Nodes outside the active scene are not counted. A node listed twice is counted twice and reported as an error. LOD extensions do not hide a mesh the scene graph still reaches.",
)


def _vk_formats() -> dict[int, tuple[str, int, int, int, int]]:
    """Map Vulkan format enums to (name, block_w, block_h, block_d, block_bytes)."""
    formats: dict[int, tuple[str, int, int, int, int]] = {
        1: ("R4G4_UNORM_PACK8", 1, 1, 1, 1),
        2: ("R4G4B4A4_UNORM_PACK16", 1, 1, 1, 2),
        3: ("B4G4R4A4_UNORM_PACK16", 1, 1, 1, 2),
        4: ("R5G6B5_UNORM_PACK16", 1, 1, 1, 2),
        5: ("B5G6R5_UNORM_PACK16", 1, 1, 1, 2),
        6: ("R5G5B5A1_UNORM_PACK16", 1, 1, 1, 2),
        7: ("B5G5R5A1_UNORM_PACK16", 1, 1, 1, 2),
        8: ("A1R5G5B5_UNORM_PACK16", 1, 1, 1, 2),
    }
    names_8 = ("UNORM", "SNORM", "USCALED", "SSCALED", "UINT", "SINT", "SRGB")
    families_8 = (
        ("R8", 1),
        ("R8G8", 2),
        ("R8G8B8", 3),
        ("B8G8R8", 3),
        ("R8G8B8A8", 4),
        ("B8G8R8A8", 4),
    )
    enum = 9
    for prefix, channels in families_8:
        for suffix in names_8:
            formats[enum] = (f"{prefix}_{suffix}", 1, 1, 1, channels)
            enum += 1
    for suffix_i, suffix in enumerate(names_8):
        formats[51 + suffix_i] = (f"A8B8G8R8_{suffix}_PACK32", 1, 1, 1, 4)
    names_10 = ("UNORM", "SNORM", "USCALED", "SSCALED", "UINT", "SINT")
    for suffix_i, suffix in enumerate(names_10):
        formats[58 + suffix_i] = (f"A2R10G10B10_{suffix}_PACK32", 1, 1, 1, 4)
        formats[64 + suffix_i] = (f"A2B10G10R10_{suffix}_PACK32", 1, 1, 1, 4)
    names_16 = ("UNORM", "SNORM", "USCALED", "SSCALED", "UINT", "SINT", "SFLOAT")
    families_16 = (("R16", 2), ("R16G16", 4), ("R16G16B16", 6), ("R16G16B16A16", 8))
    enum = 70
    for prefix, nbytes in families_16:
        for suffix in names_16:
            formats[enum] = (f"{prefix}_{suffix}", 1, 1, 1, nbytes)
            enum += 1
    names_32 = ("UINT", "SINT", "SFLOAT")
    families_32 = (
        ("R32", 4),
        ("R32G32", 8),
        ("R32G32B32", 12),
        ("R32G32B32A32", 16),
    )
    enum = 98
    for prefix, nbytes in families_32:
        for suffix in names_32:
            formats[enum] = (f"{prefix}_{suffix}", 1, 1, 1, nbytes)
            enum += 1
    families_64 = (
        ("R64", 8),
        ("R64G64", 16),
        ("R64G64B64", 24),
        ("R64G64B64A64", 32),
    )
    enum = 110
    for prefix, nbytes in families_64:
        for suffix in names_32:
            formats[enum] = (f"{prefix}_{suffix}", 1, 1, 1, nbytes)
            enum += 1
    formats[122] = ("B10G11R11_UFLOAT_PACK32", 1, 1, 1, 4)
    formats[123] = ("E5B9G9R9_UFLOAT_PACK32", 1, 1, 1, 4)
    formats[124] = ("D16_UNORM", 1, 1, 1, 2)
    formats[125] = ("X8_D24_UNORM_PACK32", 1, 1, 1, 4)
    formats[126] = ("D32_SFLOAT", 1, 1, 1, 4)
    formats[127] = ("S8_UINT", 1, 1, 1, 1)
    formats[128] = ("D16_UNORM_S8_UINT", 1, 1, 1, 3)
    formats[129] = ("D24_UNORM_S8_UINT", 1, 1, 1, 4)
    formats[130] = ("D32_SFLOAT_S8_UINT", 1, 1, 1, 8)
    for enum, name, block_bytes in (
        (131, "BC1_RGB_UNORM_BLOCK", 8),
        (132, "BC1_RGB_SRGB_BLOCK", 8),
        (133, "BC1_RGBA_UNORM_BLOCK", 8),
        (134, "BC1_RGBA_SRGB_BLOCK", 8),
        (135, "BC2_UNORM_BLOCK", 16),
        (136, "BC2_SRGB_BLOCK", 16),
        (137, "BC3_UNORM_BLOCK", 16),
        (138, "BC3_SRGB_BLOCK", 16),
        (139, "BC4_UNORM_BLOCK", 8),
        (140, "BC4_SNORM_BLOCK", 8),
        (141, "BC5_UNORM_BLOCK", 16),
        (142, "BC5_SNORM_BLOCK", 16),
        (143, "BC6H_UFLOAT_BLOCK", 16),
        (144, "BC6H_SFLOAT_BLOCK", 16),
        (145, "BC7_UNORM_BLOCK", 16),
        (146, "BC7_SRGB_BLOCK", 16),
        (147, "ETC2_R8G8B8_UNORM_BLOCK", 8),
        (148, "ETC2_R8G8B8_SRGB_BLOCK", 8),
        (149, "ETC2_R8G8B8A1_UNORM_BLOCK", 8),
        (150, "ETC2_R8G8B8A1_SRGB_BLOCK", 8),
        (151, "ETC2_R8G8B8A8_UNORM_BLOCK", 16),
        (152, "ETC2_R8G8B8A8_SRGB_BLOCK", 16),
        (153, "EAC_R11_UNORM_BLOCK", 8),
        (154, "EAC_R11_SNORM_BLOCK", 8),
        (155, "EAC_R11G11_UNORM_BLOCK", 16),
        (156, "EAC_R11G11_SNORM_BLOCK", 16),
    ):
        formats[enum] = (name, 4, 4, 1, block_bytes)
    astc = (
        (4, 4),
        (5, 4),
        (5, 5),
        (6, 5),
        (6, 6),
        (8, 5),
        (8, 6),
        (8, 8),
        (10, 5),
        (10, 6),
        (10, 8),
        (10, 10),
        (12, 10),
        (12, 12),
    )
    enum = 157
    for block_w, block_h in astc:
        label = f"{block_w}x{block_h}"
        formats[enum] = (f"ASTC_{label}_UNORM_BLOCK", block_w, block_h, 1, 16)
        formats[enum + 1] = (f"ASTC_{label}_SRGB_BLOCK", block_w, block_h, 1, 16)
        enum += 2
    return formats


_VK_FORMATS = _vk_formats()
# Vulkan UNORM and sRGB format IDs. Use RGBA targets even on opaque
# sources: an engine may keep alpha storage regardless of image content.
BASIS_TARGETS = {"bc7_rgba": (145, 146), "etc2_rgba": (151, 152), "astc_4x4_rgba": (157, 158), "rgba8": (37, 43)}


def validate_basis_target(target: str | None) -> None:
    if target is not None and (not isinstance(target, str) or target not in BASIS_TARGETS):
        raise ValueError(f"basis_target must be one of {', '.join(BASIS_TARGETS)}")


class _Issues:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.missing: list[dict[str, Any]] = []

    def error(self, code: str, path: str, detail: str, **extra: Any) -> None:
        item: dict[str, Any] = {"code": code, "path": path, "detail": detail}
        item.update(extra)
        self.errors.append(item)

    def miss(self, code: str, path: str, detail: str, **extra: Any) -> None:
        item: dict[str, Any] = {"code": code, "path": path, "detail": detail}
        item.update(extra)
        self.missing.append(item)


class _Tally:
    def __init__(self) -> None:
        self.draws = 0
        self.draws_known = True
        self.instances = 0
        self.instances_known = True
        self.triangles = 0
        self.triangles_known = True
        self.visible = 0
        self.visible_known = True
        self.lines = 0
        self.lines_known = True
        self.points = 0
        self.points_known = True

    def add(
        self,
        *,
        draws: int | None,
        instances: int | None,
        triangles: int | None,
        visible: int | None,
        lines: int | None,
        points: int | None,
    ) -> None:
        if draws is None:
            self.draws_known = False
        else:
            self.draws += draws
        if instances is None:
            self.instances_known = False
        else:
            self.instances += instances
        if triangles is None:
            self.triangles_known = False
        else:
            self.triangles += triangles
        if visible is None:
            self.visible_known = False
        else:
            self.visible += visible
        if lines is None:
            self.lines_known = False
        else:
            self.lines += lines
        if points is None:
            self.points_known = False
        else:
            self.points += points

    def as_mode(self) -> dict[str, Any]:
        return {
            "draws": self.draws if self.draws_known else None,
            "instances": self.instances if self.instances_known else None,
            "triangles": self.triangles if self.triangles_known else None,
            "visible_triangles": self.visible if self.visible_known else None,
            "lines": self.lines if self.lines_known else None,
            "points": self.points if self.points_known else None,
        }


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _gltf2_version(version: str) -> bool:
    return version == "2" or version.startswith("2.")


def _validate_call(
    filepath: str | os.PathLike[str],
    budgets: Mapping[str, Any] | None,
    scene: int | None,
    generate_mips: bool,
) -> tuple[Path, dict[str, int] | None, list[dict[str, Any]]]:
    if not isinstance(generate_mips, bool):
        raise TypeError("generate_mips must be a bool")
    if scene is not None and not _is_int(scene):
        raise TypeError("scene must be an int or None")
    if isinstance(filepath, (str, os.PathLike)):
        path = Path(os.fspath(filepath))
    else:
        raise TypeError("filepath must be a path")
    if not path.exists():
        raise FileNotFoundError(path)
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    if budgets is None:
        return path, None, []
    if not isinstance(budgets, Mapping):
        raise TypeError("budgets must be a mapping of limits or None")
    echo: dict[str, int] = {}
    problems: list[dict[str, Any]] = []
    for key, value in budgets.items():
        metric = key if isinstance(key, str) else str(key)
        if not isinstance(key, str):
            problems.append(
                {
                    "code": "invalid_budget",
                    "metric": metric,
                    "limit": None,
                    "actual": None,
                    "estimate": False,
                    "detail": "budget names must be strings",
                }
            )
            continue
        if not _is_int(value):
            problems.append(
                {
                    "code": "invalid_budget",
                    "metric": metric,
                    "limit": None,
                    "actual": None,
                    "estimate": False,
                    "detail": "budget limits must be non-negative integers",
                }
            )
            continue
        if value < 0:
            problems.append(
                {
                    "code": "invalid_budget",
                    "metric": metric,
                    "limit": value,
                    "actual": None,
                    "estimate": False,
                    "detail": "budget limits must be non-negative integers",
                }
            )
            continue
        if key not in BUDGET_KEYS:
            problems.append(
                {
                    "code": "unknown_budget",
                    "metric": metric,
                    "limit": value,
                    "actual": None,
                    "estimate": False,
                    "detail": f"{key} is not a realtime budget",
                }
            )
            continue
        echo[key] = value
    return path, echo, problems


def _parse_container(data: bytes, path: Path) -> tuple[dict[str, Any], str, bytes | None]:
    if data.startswith(b"glTF"):
        return _parse_glb(data, path)
    payload = data
    if payload.startswith(b"\xef\xbb\xbf"):
        payload = payload[3:]
    stripped = payload.lstrip()
    if stripped.startswith(b"{") or stripped.startswith(b"\xef\xbb\xbf{"):
        import json

        if stripped.startswith(b"\xef\xbb\xbf"):
            stripped = stripped[3:]
        try:
            doc = json.loads(stripped.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path} is not valid glTF JSON") from exc
        if not isinstance(doc, dict):
            raise ValueError(f"{path} glTF JSON root is not an object")
        return doc, "gltf", None
    raise ValueError(f"{path} is not a glTF or GLB file")


def _parse_glb(data: bytes, path: Path) -> tuple[dict[str, Any], str, bytes | None]:
    import json

    if len(data) < 12:
        raise ValueError(f"{path} is truncated GLB")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise ValueError(f"{path} is not a GLB file")
    if version != 2:
        raise ValueError(f"{path} GLB version {version} is not 2")
    if length != len(data):
        raise ValueError(f"{path} GLB length {length} does not match {len(data)} bytes")
    offset = 12
    doc: dict[str, Any] | None = None
    binary: bytes | None = None
    while offset + 8 <= len(data):
        chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        if chunk_length < 0 or offset + chunk_length > len(data):
            raise ValueError(f"{path} GLB chunk overruns the file")
        chunk = data[offset : offset + chunk_length]
        offset += chunk_length
        if chunk_type == _JSON_CHUNK and doc is None:
            text = chunk
            if text.startswith(b"\xef\xbb\xbf"):
                text = text[3:]
            try:
                parsed = json.loads(text.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"{path} GLB JSON chunk is not valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ValueError(f"{path} GLB JSON chunk is not an object")
            doc = parsed
        elif chunk_type == _BIN_CHUNK and binary is None:
            binary = chunk
    if doc is None:
        raise ValueError(f"{path} GLB has no JSON chunk")
    return doc, "glb", binary


def _new_report(path: Path, data: bytes, doc: dict[str, Any], kind: str) -> dict[str, Any]:
    asset = doc.get("asset") if isinstance(doc.get("asset"), dict) else {}
    version = asset.get("version") if isinstance(asset, dict) else None
    generator = asset.get("generator") if isinstance(asset, dict) else None
    return {
        "schema": SCHEMA,
        "file": {
            "path": str(path),
            "kind": kind,
            "bytes": len(data),
            "version": version if isinstance(version, str) else None,
            "generator": generator if isinstance(generator, str) else None,
        },
        "scene": {
            "index": None,
            "source": None,
            "nodes": None,
            "mesh_nodes": None,
            "instance_count": None,
            "instance_count_known": 0,
            "instances": [],
        },
        "geometry": {
            "draws": None,
            "draws_known": 0,
            "triangles": None,
            "triangles_known": 0,
            "visible_triangles": None,
            "visible_triangles_known": 0,
            "by_mode": {},
        },
        "instancing": {
            "nodes": 0,
            "gpu_instances": None,
            "gpu_instances_known": 0,
            "mismatches": [],
        },
        "joints": {
            "skins": 0,
            "defined": 0,
            "unique_joints": None,
            "unique_joints_known": 0,
            "max_per_skin": None,
            "max_per_skin_known": 0,
            "max_influences": None,
            "per_skin": [],
        },
        "textures": {
            "used": None,
            "images_used": None,
            "encoded_bytes": None,
            "encoded_bytes_known": 0,
            "resident_bytes": None,
            "resident_bytes_known": 0,
            "resident_estimate": False,
            "fallback_encoded_bytes": None,
            "fallback_encoded_bytes_known": 0,
            "fallback_resident_bytes": None,
            "fallback_resident_bytes_known": 0,
            "fallback_resident_estimate": False,
            "images": [],
        },
        "measurement": dict(_MEASUREMENT),
        "limits": {
            "resident_packing": _LIMITS["resident_packing"],
            "driver_alignment": False,
            "rgb_expanded_to_rgba": False,
            "mip_padding_between_levels": False,
            "frustum_culling": False,
            "lod_visibility": False,
            "inactive_scenes_counted": False,
            "texture_source_precedence": list(_TEXTURE_SOURCE_EXTENSIONS),
            "undecoded": list(_LIMITS["undecoded"]),
        },
        "notes": list(_NOTES),
        "missing": [],
        "errors": [],
        "budget_errors": [],
        "budgets": None,
        "ok": True,
    }


def _list_of(doc: dict[str, Any], key: str, issues: _Issues) -> list[Any]:
    value = doc.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        issues.error("type", f"/{key}", f"{key} must be an array")
        return []
    return value


def _declared_extensions(doc: dict[str, Any], issues: _Issues) -> set[str]:
    used = doc.get("extensionsUsed")
    required = doc.get("extensionsRequired")
    used_set = set()
    required_set = set()
    if used is not None:
        if not isinstance(used, list) or not all(isinstance(item, str) for item in used):
            issues.error("type", "/extensionsUsed", "extensionsUsed must be an array of strings")
        else:
            used_set = set(used)
    if required is not None:
        if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
            issues.error("type", "/extensionsRequired", "extensionsRequired must be an array of strings")
        else:
            required_set = set(required)
            missing = sorted(required_set - used_set)
            if missing:
                issues.error(
                    "extension_required_not_used",
                    "/extensionsRequired",
                    "extensionsRequired entries must also appear in extensionsUsed",
                    extensions=missing,
                )
    return used_set | required_set


def _note_undeclared(present: set[str], declared: set[str], issues: _Issues, path: str) -> None:
    silent = sorted(name for name in present if name in _DECLARED_EXTENSIONS and name not in declared)
    if silent:
        issues.error(
            "extension_undeclared",
            path,
            "extension object is present but the extension is not declared",
            extensions=silent,
        )


def _uri_kind(uri: str) -> tuple[str, str]:
    if uri.startswith("data:"):
        return "data", uri
    parts = urlsplit(uri)
    if parts.scheme:
        return "remote", parts.scheme
    path = unquote(parts.path)
    if "\\" in path:
        return "invalid", path
    if path.startswith("/") or (len(path) > 2 and path[1] == ":"):
        return "absolute", path
    return "relative", path


def _decode_data_uri(uri: str) -> tuple[str | None, bytes] | None:
    header, sep, payload = uri.partition(",")
    if sep != "," or not header.startswith("data:"):
        return None
    meta = header[5:]
    mime = meta.split(";", 1)[0] or None
    params = [part.strip().lower() for part in meta.split(";")[1:]]
    try:
        if "base64" in params:
            data = base64.b64decode("".join(payload.split()), validate=False)
        else:
            data = unquote_to_bytes(payload)
    except (ValueError, base64.binascii.Error):
        return None
    return mime, data


def _load_bytes(uri: str, base_dir: Path, cache: dict[str, bytes | None], issues: _Issues, pointer: str) -> bytes | None:
    kind, detail = _uri_kind(uri)
    if kind == "data":
        decoded = _decode_data_uri(uri)
        if decoded is None:
            issues.error("data_uri", pointer, "data URI could not be decoded")
            return None
        return decoded[1]
    if kind == "remote":
        issues.miss("remote_uri", pointer, "remote URIs are not fetched", scheme=detail)
        return None
    if kind == "absolute":
        issues.miss("non_relative_uri", pointer, "glTF URIs must be relative")
        return None
    if kind == "invalid":
        issues.error("invalid_uri", pointer, "URI contains a backslash")
        return None
    full = os.path.normpath(os.path.join(str(base_dir), detail))
    if full in cache:
        if cache[full] is None:
            issues.miss("external_unavailable", pointer, "relative URI could not be read", uri=detail)
        return cache[full]
    if not os.path.isfile(full):
        cache[full] = None
        issues.miss("external_unavailable", pointer, "relative URI is not a file", uri=detail)
        return None
    try:
        with open(full, "rb") as handle:
            payload = handle.read()
    except OSError:
        cache[full] = None
        issues.miss("external_unavailable", pointer, "relative URI could not be read", uri=detail)
        return None
    cache[full] = payload
    return payload


def _load_buffers(
    doc: dict[str, Any],
    binary: bytes | None,
    base_dir: Path,
    cache: dict[str, bytes | None],
    issues: _Issues,
) -> list[bytes | None]:
    loaded: list[bytes | None] = []
    for index, buffer in enumerate(_list_of(doc, "buffers", issues)):
        pointer = f"/buffers/{index}"
        if not isinstance(buffer, dict):
            issues.error("type", pointer, "buffer must be an object")
            loaded.append(None)
            continue
        byte_length = buffer.get("byteLength")
        if not _is_int(byte_length) or byte_length < 0:
            issues.error("buffer_length", pointer, "buffer.byteLength must be a non-negative integer")
            loaded.append(None)
            continue
        uri = buffer.get("uri")
        payload: bytes | None
        if isinstance(uri, str):
            payload = _load_bytes(uri, base_dir, cache, issues, pointer)
        elif uri is None:
            if index == 0 and binary is not None:
                payload = binary
            else:
                issues.miss("buffer_unavailable", pointer, "buffer has no URI and is not the GLB BIN chunk")
                payload = None
        else:
            issues.error("type", pointer, "buffer.uri must be a string")
            payload = None
        if payload is None:
            loaded.append(None)
            continue
        if len(payload) < byte_length:
            issues.error("buffer_truncated", pointer, "buffer payload is shorter than byteLength")
            loaded.append(None)
            continue
        loaded.append(payload[:byte_length])
    return loaded


def _buffer_slice(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    view_index: Any,
    byte_offset: int,
    length: int,
    issues: _Issues,
    pointer: str,
) -> tuple[bytes, int] | None:
    views = doc.get("bufferViews")
    if not isinstance(views, list) or not _is_int(view_index) or view_index < 0 or view_index >= len(views):
        issues.error("buffer_view", pointer, "bufferView index is out of range")
        return None
    view = views[view_index]
    if not isinstance(view, dict):
        issues.error("type", f"/bufferViews/{view_index}", "bufferView must be an object")
        return None
    if _view_meshopt(doc, view_index):
        return None
    buffer_index = view.get("buffer")
    if not _is_int(buffer_index) or buffer_index < 0 or buffer_index >= len(buffers):
        issues.error("buffer_view", f"/bufferViews/{view_index}", "bufferView.buffer is out of range")
        return None
    blob = buffers[buffer_index]
    if blob is None:
        return None
    view_offset = view.get("byteOffset", 0)
    view_length = view.get("byteLength")
    if not _is_int(view_offset) or view_offset < 0 or not _is_int(view_length) or view_length < 0:
        issues.error("buffer_view", f"/bufferViews/{view_index}", "bufferView range is invalid")
        return None
    start = view_offset + byte_offset
    end = start + length
    if byte_offset < 0 or end > view_offset + view_length or end > len(blob):
        issues.error("accessor_range", pointer, "accessor range does not fit the bufferView")
        return None
    stride = view.get("byteStride")
    if stride is None:
        return blob[start:end], 0
    if not _is_int(stride) or stride <= 0:
        issues.error("buffer_view", f"/bufferViews/{view_index}", "byteStride must be a positive integer")
        return None
    return blob[start:end], stride


def _normalize(value: int, component_type: int) -> float:
    if component_type == 5120:
        return max(value / 127.0, -1.0)
    if component_type == 5121:
        return value / 255.0
    if component_type == 5122:
        return max(value / 32767.0, -1.0)
    if component_type == 5123:
        return value / 65535.0
    return float(value)


def _read_tight(
    blob: bytes,
    offset: int,
    count: int,
    component_type: int,
    components: int,
    stride: int,
    normalized: bool,
) -> list[tuple[float, ...]] | None:
    layout = _COMPONENT_LAYOUT.get(component_type)
    if layout is None or count < 0:
        return None
    code, size = layout
    element = size * components
    step = stride or element
    if step < element:
        return None
    if count == 0:
        return []
    need = offset + (count - 1) * step + element
    if offset < 0 or need > len(blob):
        return None
    unpack = struct.Struct("<" + (code * components))
    values: list[tuple[float, ...]] = []
    for index in range(count):
        start = offset + index * step
        raw = unpack.unpack_from(blob, start)
        if normalized and component_type != 5126:
            values.append(tuple(_normalize(int(item), component_type) for item in raw))
        else:
            values.append(tuple(float(item) for item in raw))
    return values


def _read_ints(blob: bytes, offset: int, count: int, component_type: int, stride: int) -> list[int] | None:
    layout = _COMPONENT_LAYOUT.get(component_type)
    if layout is None or count < 0:
        return None
    code, size = layout
    step = stride or size
    if step < size:
        return None
    if count == 0:
        return []
    need = offset + (count - 1) * step + size
    if offset < 0 or need > len(blob):
        return None
    unpack = struct.Struct("<" + code)
    return [int(unpack.unpack_from(blob, offset + index * step)[0]) for index in range(count)]


def _accessor(doc: dict[str, Any], index: Any, issues: _Issues, pointer: str) -> dict[str, Any] | None:
    accessors = doc.get("accessors")
    if not isinstance(accessors, list) or not _is_int(index) or index < 0 or index >= len(accessors):
        issues.error("accessor", pointer, "accessor index is out of range")
        return None
    accessor = accessors[index]
    if not isinstance(accessor, dict):
        issues.error("type", f"/accessors/{index}", "accessor must be an object")
        return None
    return accessor


def _accessor_count(accessor: dict[str, Any], issues: _Issues, pointer: str) -> int | None:
    count = accessor.get("count")
    if not _is_int(count) or count < 0:
        issues.error("accessor_count", pointer, "accessor.count must be a non-negative integer")
        return None
    return count


def _read_accessor_vectors(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    index: Any,
    issues: _Issues,
    pointer: str,
    *,
    expect_components: int | None = None,
) -> list[tuple[float, ...]] | None:
    accessor = _accessor(doc, index, issues, pointer)
    if accessor is None:
        return None
    count = _accessor_count(accessor, issues, pointer)
    component_type = accessor.get("componentType")
    type_name = accessor.get("type")
    if count is None or not _is_int(component_type) or not isinstance(type_name, str):
        issues.error("accessor", pointer, "accessor type information is incomplete")
        return None
    components = _COMPONENTS.get(type_name)
    if components is None:
        issues.error("accessor", pointer, f"accessor type {type_name} is not a glTF type")
        return None
    if expect_components is not None and components != expect_components:
        issues.error("accessor", pointer, f"expected {expect_components} components, found {type_name}")
        return None
    normalized = bool(accessor.get("normalized", False))
    values: list[tuple[float, ...]] | None
    if "bufferView" in accessor and accessor.get("bufferView") is not None:
        layout = _COMPONENT_LAYOUT.get(component_type)
        if layout is None:
            issues.error("accessor", pointer, "accessor.componentType is not a glTF component type")
            return None
        element = layout[1] * components
        view_index = accessor.get("bufferView")
        byte_offset = accessor.get("byteOffset", 0)
        if not _is_int(byte_offset):
            issues.error("accessor", pointer, "accessor.byteOffset must be an integer")
            return None
        # The stride lives on the bufferView. Pull a window large enough for every element.
        views = doc.get("bufferViews")
        stride = 0
        if isinstance(views, list) and _is_int(view_index) and 0 <= view_index < len(views):
            view = views[view_index]
            if isinstance(view, dict) and _is_int(view.get("byteStride")):
                stride = int(view["byteStride"])
        step = stride or element
        window = element if count == 0 else (count - 1) * step + element
        sliced = _buffer_slice(doc, buffers, view_index, byte_offset, window, issues, pointer)
        if sliced is None:
            return None
        blob, found_stride = sliced
        values = _read_tight(blob, 0, count, component_type, components, found_stride or stride, normalized)
        if values is None:
            issues.error("accessor_range", pointer, "accessor values do not fit the buffer")
            return None
    else:
        values = None
    sparse = accessor.get("sparse")
    if sparse is None:
        if values is None:
            issues.error("accessor", pointer, "accessor has neither bufferView nor sparse data")
        return values
    if not isinstance(sparse, dict):
        issues.error("sparse", pointer, "accessor.sparse must be an object")
        return None
    sparse_count = sparse.get("count")
    indices_desc = sparse.get("indices")
    values_desc = sparse.get("values")
    if not _is_int(sparse_count) or not isinstance(indices_desc, dict) or not isinstance(values_desc, dict):
        issues.error("sparse", pointer, "accessor.sparse is incomplete")
        return None
    if not 1 <= sparse_count <= count or indices_desc.get("componentType") not in _INDEX_TYPES:
        issues.error("sparse", pointer, "invalid sparse count or index type")
        return None
    if values is None:
        values = [(0.0,) * components for _ in range(count)]
    index_offset = indices_desc.get("byteOffset", 0)
    value_offset = values_desc.get("byteOffset", 0)
    index_type = indices_desc.get("componentType")
    if not _is_int(index_offset) or not _is_int(value_offset) or not _is_int(index_type):
        issues.error("sparse", pointer, "sparse offsets or componentType are invalid")
        return None
    index_size = _COMPONENT_LAYOUT.get(index_type, (None, 0))[1]
    index_blob = _buffer_slice(
        doc,
        buffers,
        indices_desc.get("bufferView"),
        index_offset,
        sparse_count * index_size,
        issues,
        pointer + "/sparse/indices",
    )
    value_layout = _COMPONENT_LAYOUT.get(component_type)
    if index_blob is None or value_layout is None:
        return None
    value_bytes = sparse_count * value_layout[1] * components
    value_blob = _buffer_slice(
        doc,
        buffers,
        values_desc.get("bufferView"),
        value_offset,
        value_bytes,
        issues,
        pointer + "/sparse/values",
    )
    if value_blob is None:
        return None
    sparse_indices = _read_ints(index_blob[0], 0, sparse_count, index_type, 0)
    sparse_values = _read_tight(value_blob[0], 0, sparse_count, component_type, components, 0, normalized)
    if sparse_indices is None or sparse_values is None:
        issues.error("sparse", pointer, "sparse indices or values do not fit their bufferViews")
        return None
    previous = -1
    for slot, replacement in zip(sparse_indices, sparse_values):
        if not previous < slot < count:
            issues.error("sparse", pointer, "sparse indices must be strictly increasing and in range")
            return None
        values[slot] = replacement
        previous = slot
    return values


def _extension_declared(doc: dict[str, Any], name: str) -> bool:
    used = doc.get("extensionsUsed") if isinstance(doc.get("extensionsUsed"), list) else []
    required = doc.get("extensionsRequired") if isinstance(doc.get("extensionsRequired"), list) else []
    return name in used or name in required


def _view_meshopt(doc: dict[str, Any], view_index: Any) -> str | None:
    views = doc.get("bufferViews")
    if not isinstance(views, list) or not _is_int(view_index) or view_index < 0 or view_index >= len(views):
        return None
    view = views[view_index]
    if not isinstance(view, dict):
        return None
    extensions = view.get("extensions")
    if isinstance(extensions, dict):
        return next((name for name in _MESHOPT if name in extensions), None)
    return None


def _primitive_compression(doc: dict[str, Any], primitive: dict[str, Any]) -> str | None:
    extensions = primitive.get("extensions")
    if (
        isinstance(extensions, dict)
        and "KHR_draco_mesh_compression" in extensions
        and _extension_declared(doc, "KHR_draco_mesh_compression")
    ):
        return "KHR_draco_mesh_compression"
    refs: list[Any] = []
    if "indices" in primitive:
        accessor = _peek_accessor(doc, primitive.get("indices"))
        if accessor is not None:
            refs.append(accessor.get("bufferView"))
    attributes = primitive.get("attributes")
    if isinstance(attributes, dict):
        for value in attributes.values():
            accessor = _peek_accessor(doc, value)
            if accessor is not None:
                refs.append(accessor.get("bufferView"))
    for view in refs:
        codec = _view_meshopt(doc, view)
        if codec:
            return codec
    return None


def _peek_accessor(doc: dict[str, Any], index: Any) -> dict[str, Any] | None:
    accessors = doc.get("accessors")
    if not isinstance(accessors, list) or not _is_int(index) or index < 0 or index >= len(accessors):
        return None
    accessor = accessors[index]
    return accessor if isinstance(accessor, dict) else None


def _element_count(doc: dict[str, Any], primitive: dict[str, Any], issues: _Issues, pointer: str) -> int | None:
    if "indices" in primitive and primitive.get("indices") is not None:
        accessor = _accessor(doc, primitive.get("indices"), issues, pointer + "/indices")
        if accessor is None:
            return None
        return _accessor_count(accessor, issues, pointer + "/indices")
    attributes = primitive.get("attributes")
    if not isinstance(attributes, dict) or "POSITION" not in attributes:
        issues.error("missing_vertex_count", pointer, "primitive has no indices and no POSITION accessor")
        return None
    accessor = _accessor(doc, attributes.get("POSITION"), issues, pointer + "/attributes/POSITION")
    if accessor is None:
        return None
    return _accessor_count(accessor, issues, pointer + "/attributes/POSITION")


def _submitted(mode: int, count: int) -> tuple[int, int, int]:
    if mode == 0:
        return 0, 0, count
    if mode == 1:
        return 0, count // 2, 0
    if mode == 2:
        return 0, count if count >= 2 else 0, 0
    if mode == 3:
        return 0, max(count - 1, 0), 0
    if mode == 4:
        return count // 3, 0, 0
    if mode in (5, 6):
        return max(count - 2, 0), 0, 0
    return 0, 0, 0


def _topology_valid(mode: int, count: int) -> bool:
    if mode == 0:
        return count > 0
    if mode in (2, 3):
        return count >= 2
    if mode in (5, 6):
        return count >= 3
    if mode == 1:
        return count > 0 and count % 2 == 0
    if mode == 4:
        return count > 0 and count % 3 == 0
    return False


def _zero_area(a: tuple[float, ...], b: tuple[float, ...], c: tuple[float, ...]) -> bool:
    ax, ay, az = a[:3]
    bx, by, bz = b[:3]
    cx, cy, cz = c[:3]
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    cross_x = uy * vz - uz * vy
    cross_y = uz * vx - ux * vz
    cross_z = ux * vy - uy * vx
    return cross_x == 0.0 and cross_y == 0.0 and cross_z == 0.0


def _triangle_indices(mode: int, indices: list[int]) -> list[tuple[int, int, int]]:
    count = len(indices)
    if mode == 4:
        return [(indices[i], indices[i + 1], indices[i + 2]) for i in range(0, count - 2, 3)]
    if mode == 5:
        return [(indices[i], indices[i + 1], indices[i + 2]) for i in range(max(count - 2, 0))]
    if mode == 6:
        return [(indices[0], indices[i], indices[i + 1]) for i in range(1, max(count - 1, 1))]
    return []


def _visible_triangles(
    mode: int,
    indices: list[int],
    positions: list[tuple[float, ...]] | None,
) -> int | None:
    if mode not in (4, 5, 6):
        return 0
    if positions is None:
        return None
    visible = 0
    for a, b, c in _triangle_indices(mode, indices):
        if a == b or b == c or a == c:
            continue
        if a < 0 or b < 0 or c < 0 or a >= len(positions) or b >= len(positions) or c >= len(positions):
            return None
        pa, pb, pc = positions[a], positions[b], positions[c]
        if len(pa) < 3 or len(pb) < 3 or len(pc) < 3:
            return None
        if _zero_area(pa, pb, pc):
            continue
        visible += 1
    return visible


def _read_index_list(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    primitive: dict[str, Any],
    count: int,
    issues: _Issues,
    pointer: str,
) -> list[int] | None:
    if "indices" not in primitive or primitive.get("indices") is None:
        return list(range(count))
    accessor = _accessor(doc, primitive.get("indices"), issues, pointer + "/indices")
    if accessor is None:
        return None
    component_type = accessor.get("componentType")
    if not _is_int(component_type) or component_type not in _INDEX_TYPES:
        issues.error("index_component_type", pointer + "/indices", "index componentType must be unsigned byte, short, or int")
        return None
    if _view_meshopt(doc, accessor.get("bufferView")):
        return None
    vectors = _read_accessor_vectors(doc, buffers, primitive.get("indices"), issues, pointer + "/indices", expect_components=1)
    if vectors is None:
        return None
    indices = [int(item[0]) for item in vectors]
    sentinel = _RESTART[component_type]
    if any(item == sentinel for item in indices):
        issues.error(
            "primitive_restart_index",
            pointer + "/indices",
            "index buffer contains the primitive-restart sentinel",
        )
        return None
    return indices


def _read_positions(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    primitive: dict[str, Any],
    issues: _Issues,
    pointer: str,
) -> list[tuple[float, ...]] | None:
    attributes = primitive.get("attributes")
    if not isinstance(attributes, dict) or "POSITION" not in attributes:
        return None
    accessor = _peek_accessor(doc, attributes.get("POSITION"))
    if accessor is not None and _view_meshopt(doc, accessor.get("bufferView")):
        return None
    return _read_accessor_vectors(
        doc,
        buffers,
        attributes.get("POSITION"),
        issues,
        pointer + "/attributes/POSITION",
        expect_components=3,
    )


def _instance_count(
    doc: dict[str, Any],
    node: dict[str, Any],
    node_index: int,
    declared: set[str],
    issues: _Issues,
) -> tuple[int | None, bool]:
    extensions = node.get("extensions")
    if not isinstance(extensions, dict) or "EXT_mesh_gpu_instancing" not in extensions:
        return 1, False
    pointer = f"/nodes/{node_index}/extensions/EXT_mesh_gpu_instancing"
    _note_undeclared({"EXT_mesh_gpu_instancing"}, declared, issues, pointer)
    if "EXT_mesh_gpu_instancing" not in declared:
        return 1, False
    if "mesh" not in node:
        issues.error("instancing_without_mesh", pointer, "EXT_mesh_gpu_instancing is on a node with no mesh")
        return 1, False
    extension = extensions.get("EXT_mesh_gpu_instancing")
    if not isinstance(extension, dict):
        issues.error("type", pointer, "EXT_mesh_gpu_instancing must be an object")
        return None, True
    attributes = extension.get("attributes")
    if not isinstance(attributes, dict) or not attributes:
        issues.error("instance_attributes_missing", pointer, "EXT_mesh_gpu_instancing has no attributes")
        return None, True
    counts: dict[str, int] = {}
    failed = False
    for name, accessor_index in attributes.items():
        if not isinstance(name, str):
            failed = True
            continue
        accessor = _accessor(doc, accessor_index, issues, pointer + "/attributes/" + name)
        if accessor is None:
            failed = True
            continue
        count = _accessor_count(accessor, issues, pointer + "/attributes/" + name)
        if count is None:
            failed = True
            continue
        counts[name] = count
        expected = _INSTANCE_TYPES.get(name)
        if expected is not None:
            type_name, component_types = expected
            component = accessor.get("componentType")
            normalized = bool(accessor.get("normalized", False))
            if accessor.get("type") != type_name or component not in component_types:
                issues.error(
                    "instance_attribute_type",
                    pointer + "/attributes/" + name,
                    f"{name} accessor type does not match EXT_mesh_gpu_instancing",
                )
            if name == "ROTATION" and component != 5126 and not normalized:
                issues.error(
                    "instance_attribute_type",
                    pointer + "/attributes/" + name,
                    "quantized ROTATION accessors must be normalized",
                )
    if failed or not counts:
        return None, True
    unique = set(counts.values())
    if len(unique) != 1:
        issues.error(
            "instance_count_mismatch",
            pointer,
            "EXT_mesh_gpu_instancing attributes must share one accessor count",
            counts=counts,
        )
        return None, True
    return next(iter(unique)), True


def _walk_nodes(doc: dict[str, Any], scene_index: int, issues: _Issues) -> list[int]:
    scenes = _list_of(doc, "scenes", issues)
    scene = scenes[scene_index]
    if not isinstance(scene, dict):
        issues.error("type", f"/scenes/{scene_index}", "scene must be an object")
        return []
    nodes = _list_of(doc, "nodes", issues)
    roots = scene.get("nodes") or []
    if not isinstance(roots, list):
        issues.error("type", f"/scenes/{scene_index}/nodes", "scene.nodes must be an array")
        return []
    order: list[int] = []
    stack: list[tuple[int, tuple[int, ...]]] = []
    for root in reversed(roots):
        if not _is_int(root):
            issues.error("node", f"/scenes/{scene_index}/nodes", "scene node index must be an integer")
            continue
        stack.append((root, ()))
    while stack:
        index, ancestors = stack.pop()
        pointer = f"/nodes/{index}"
        if index < 0 or index >= len(nodes):
            issues.error("node", pointer, "node index is out of range")
            continue
        if index in ancestors:
            issues.error("cycle", pointer, "node hierarchy contains a cycle")
            continue
        node = nodes[index]
        order.append(index)
        if not isinstance(node, dict):
            issues.error("type", pointer, "node must be an object")
            continue
        children = node.get("children") or []
        if not isinstance(children, list):
            issues.error("type", pointer + "/children", "node.children must be an array")
            continue
        parent = ancestors + (index,)
        for child in reversed(children):
            if not _is_int(child):
                issues.error("node", pointer + "/children", "child index must be an integer")
                continue
            stack.append((child, parent))
    seen: set[int] = set()
    for index in order:
        if index in seen:
            issues.error("node_reused", f"/nodes/{index}", "node is reachable more than once in the active scene")
        seen.add(index)
    return order


def _resolve_scene(
    doc: dict[str, Any],
    scene_override: int | None,
    issues: _Issues,
) -> tuple[int | None, str | None]:
    scenes = doc.get("scenes")
    count = len(scenes) if isinstance(scenes, list) else 0
    if scene_override is not None:
        if scene_override < 0 or scene_override >= count:
            raise ValueError(f"scene index {scene_override} is outside 0..{max(count - 1, 0)}")
        return scene_override, "argument"
    if not isinstance(scenes, list) or count == 0:
        issues.miss("no_scene", "/scenes", "glTF has no scenes")
        return None, None
    if "scene" not in doc or doc.get("scene") is None:
        issues.miss(
            "active_scene_unspecified",
            "/scene",
            "asset.scene is omitted; clients may display scene 0, and this report does",
        )
        return 0, "default"
    scene_index = doc.get("scene")
    if not _is_int(scene_index) or scene_index < 0 or scene_index >= count:
        issues.error("scene_index", "/scene", "scene index is out of range")
        return None, "asset"
    return scene_index, "asset"


def _collect_texture_indices(value: Any, found: set[int]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "extras":
                continue
            if isinstance(child, dict) and (key == "texture" or key.endswith("Texture")) and "index" in child:
                index = child.get("index")
                if _is_int(index):
                    found.add(index)
                extensions = child.get("extensions")
                if isinstance(extensions, dict):
                    _collect_texture_indices(extensions, found)
                continue
            _collect_texture_indices(child, found)
    elif isinstance(value, list):
        for item in value:
            _collect_texture_indices(item, found)


def _select_texture(
    doc: dict[str, Any],
    texture_index: int,
    declared: set[str],
    issues: _Issues,
) -> tuple[int | None, int | None, str | None]:
    textures = doc.get("textures")
    pointer = f"/textures/{texture_index}"
    if not isinstance(textures, list) or texture_index >= len(textures):
        issues.error("texture", pointer, "texture index is out of range")
        return None, None, None
    texture = textures[texture_index]
    if not isinstance(texture, dict):
        issues.error("type", pointer, "texture must be an object")
        return None, None, None
    fallback = texture.get("source")
    if fallback is not None and not _is_int(fallback):
        issues.error("texture_source", pointer + "/source", "texture.source must be an integer")
        fallback = None
    extensions = texture.get("extensions") if isinstance(texture.get("extensions"), dict) else {}
    present = {name for name in _TEXTURE_SOURCE_EXTENSIONS if isinstance(extensions, dict) and name in extensions}
    _note_undeclared(present, declared, issues, pointer)
    for name in _TEXTURE_SOURCE_EXTENSIONS:
        if name not in declared or not isinstance(extensions, dict) or name not in extensions:
            continue
        extension = extensions.get(name)
        if not isinstance(extension, dict) or not _is_int(extension.get("source")):
            issues.error("texture_source", pointer + "/extensions/" + name, f"{name}.source must be an integer")
            continue
        selected = int(extension["source"])
        fallback_index = fallback if isinstance(fallback, int) and fallback != selected else None
        return selected, fallback_index, name
    if not _is_int(fallback):
        issues.error("texture_missing_source", pointer, "texture has no source image")
        return None, None, None
    return int(fallback), None, None


def _png_format(color_type: int, bit_depth: int, trns: bool, srgb: bool) -> tuple[str, str] | None:
    if bit_depth not in (8, 16):
        return None
    if color_type == 3:
        return None
    channels = {
        0: "GA" if trns else "G",
        2: "RGBA" if trns else "RGB",
        4: "GA",
        6: "RGBA",
    }.get(color_type)
    if channels is None:
        return None
    suffix = "SRGB" if srgb and bit_depth == 8 else "UNORM"
    names = {
        (8, "G"): f"R8_{suffix}",
        (8, "GA"): f"R8G8_{suffix}",
        (8, "RGB"): f"R8G8B8_{suffix}",
        (8, "RGBA"): f"R8G8B8A8_{suffix}",
        (16, "G"): "R16_UNORM",
        (16, "GA"): "R16G16_UNORM",
        (16, "RGB"): "R16G16B16_UNORM",
        (16, "RGBA"): "R16G16B16A16_UNORM",
    }
    name = names.get((bit_depth, channels))
    if name is None:
        return None
    source = "png_ihdr_trns" if trns and color_type in (0, 2) else "png_ihdr"
    return name, source


def _parse_png(data: bytes) -> dict[str, Any] | None:
    if not data.startswith(_PNG_ID):
        return None
    offset = 8
    width = height = bit_depth = color_type = None
    trns = False
    srgb = False
    while offset + 8 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        tag = data[offset + 4 : offset + 8]
        start = offset + 8
        if length < 0 or start + length + 4 > len(data):
            break
        chunk = data[start : start + length]
        if tag == b"IHDR" and len(chunk) >= 13:
            width, height, bit_depth, color_type = struct.unpack_from(">IIBB", chunk)
        elif tag == b"tRNS":
            trns = True
        elif tag == b"sRGB":
            srgb = True
        elif tag == b"IEND":
            break
        offset = start + length + 4
    if width is None or height is None or bit_depth is None or color_type is None:
        return {"container": "png", "incomplete": True}
    info: dict[str, Any] = {
        "container": "png",
        "width": width,
        "height": height,
        "depth": 1,
        "faces": 1,
        "layers": 1,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "trns": trns,
        "srgb": srgb,
    }
    if width <= 0 or height <= 0:
        info["bad_dimension"] = True
        return info
    if color_type == 3:
        info["indexed"] = True
        return info
    if bit_depth not in (8, 16):
        info["subbyte"] = bit_depth < 8
        return info
    parsed = _png_format(color_type, bit_depth, trns, srgb)
    if parsed is None:
        return info
    name, source = parsed
    info["pixel_format"] = name
    info["pixel_format_source"] = source
    info["explicit"] = True
    block = _format_block(name)
    if block is not None:
        info["block"] = block
    return info


def _format_block(name: str) -> tuple[int, int, int, int] | None:
    for _enum, (fmt_name, bw, bh, bd, nbytes) in _VK_FORMATS.items():
        if fmt_name == name:
            return bw, bh, bd, nbytes
    return None


def _parse_jpeg(data: bytes) -> dict[str, Any] | None:
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        return None
    info: dict[str, Any] = {"container": "jpeg", "explicit": False}
    index = 2
    while index + 1 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        while index < len(data) and data[index] == 0xFF:
            index += 1
        if index >= len(data):
            break
        marker = data[index]
        index += 1
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xD9:
            break
        if index + 2 > len(data):
            break
        segment = struct.unpack_from(">H", data, index)[0]
        if segment < 2 or index + segment > len(data):
            break
        if marker in _SOF_MARKERS and segment >= 7:
            height, width, components = struct.unpack_from(">HHB", data, index + 3)
            info["width"] = width
            info["height"] = height
            info["depth"] = 1
            info["faces"] = 1
            info["layers"] = 1
            info["components"] = components
            return info
        index += segment
    return info


def _parse_webp(data: bytes) -> dict[str, Any] | None:
    if len(data) < 16 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    info: dict[str, Any] = {"container": "webp", "explicit": False, "depth": 1, "faces": 1, "layers": 1}
    tag = data[12:16]
    if tag == b"VP8X" and len(data) >= 30:
        info["width"] = 1 + int.from_bytes(data[24:27], "little")
        info["height"] = 1 + int.from_bytes(data[27:30], "little")
        return info
    if tag == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        info["width"] = (bits & 0x3FFF) + 1
        info["height"] = ((bits >> 14) & 0x3FFF) + 1
        return info
    if tag == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        info["width"] = int.from_bytes(data[26:28], "little") & 0x3FFF
        info["height"] = int.from_bytes(data[28:30], "little") & 0x3FFF
        return info
    return info


def _parse_ktx2(data: bytes) -> dict[str, Any] | None:
    if not data.startswith(_KTX2_ID):
        return None
    if len(data) < 80:
        return {"container": "ktx2", "incomplete": True}
    (
        vk_format,
        type_size,
        pixel_width,
        pixel_height,
        pixel_depth,
        layer_count,
        face_count,
        level_count,
        supercompression,
    ) = struct.unpack_from("<9I", data, 12)
    info: dict[str, Any] = {
        "container": "ktx2",
        "vk_format": vk_format,
        "type_size": type_size,
        "pixel_width": pixel_width,
        "pixel_height": pixel_height,
        "pixel_depth": pixel_depth,
        "layer_count": layer_count,
        "face_count": face_count,
        "level_count": level_count,
        "supercompression": _SUPERCOMPRESSION.get(supercompression, f"scheme_{supercompression}"),
    }
    if pixel_width <= 0 or face_count not in (1, 6):
        info["bad_dimension"] = True
        return info
    if face_count == 6 and pixel_height != pixel_width:
        info["bad_cubemap"] = True
    fmt = _VK_FORMATS.get(vk_format)
    if vk_format == 0 or fmt is None:
        info["explicit"] = False
        info["width"] = pixel_width
        info["height"] = pixel_height or 1
        info["depth"] = pixel_depth or 1
        info["faces"] = face_count
        info["layers"] = layer_count or 1
        return info
    name, bw, bh, bd, nbytes = fmt
    info.update(
        {
            "explicit": True,
            "pixel_format": name,
            "pixel_format_source": "ktx2_vk_format",
            "width": pixel_width,
            "height": pixel_height or 1,
            "depth": pixel_depth or 1,
            "faces": face_count,
            "layers": layer_count or 1,
            "block": (bw, bh, bd, nbytes),
            "block_compressed": bw > 1 or bh > 1 or bd > 1,
        }
    )
    return info


def _basis_layout(data: bytes, info: dict[str, Any], target: str) -> None:
    """Size only indexed 2D ETC1S/UASTC payloads, not arbitrary vkFormat 0 files."""
    if info.get("vk_format") != 0 or info["type_size"] != 1:
        return
    if info["face_count"] != 1 or info["layer_count"] or info["pixel_depth"]:
        return
    width, height, levels = info["pixel_width"], info["pixel_height"], info["level_count"]
    if not width or not height or width % 4 or height % 4 or not 1 <= levels <= max(width, height).bit_length():
        return
    # KTX2 header, level index, then the basic data format descriptor.
    dfd, size, kvd, kv_size, sgd, sg_size = struct.unpack_from("<4I2Q", data, 48)
    if dfd != 80 + 24 * levels or size < 44 or dfd + size > len(data):
        return
    total, vendor_type, version, block_size = struct.unpack_from("<IIHH", data, dfd)
    if total != size or vendor_type or version != 2 or not 40 <= block_size <= size - 4 or (block_size - 24) % 16:
        return
    model, _, transfer, flags = data[dfd + 12:dfd + 16]
    if transfer not in (1, 2) or flags or data[dfd + 16:dfd + 20] != b"\x03\x03\0\0":
        return
    scheme = info["supercompression"]
    if model == 163 and scheme == "BasisLZ" and sg_size >= 20 + 20 * levels:
        codec = "ETC1S"
    elif model == 166 and scheme in (None, "Zstandard") and not sg_size:
        codec = "UASTC"
    else:
        return
    end = dfd + size
    for offset, length in ((kvd, kv_size), (sgd, sg_size)):
        if length:
            if offset < end or offset + length > len(data):
                return
            end = offset + length
    # Levels are stored smallest first, indexed largest first. Never
    # grant a budget based on an absent, overlapping or truncated level.
    for level in reversed(range(levels)):
        offset, length, unpacked = struct.unpack_from("<3Q", data, 80 + 24 * level)
        if not length or offset < end or offset + length > len(data):
            return
        if codec == "ETC1S":
            if unpacked != 0:
                return
        else:
            expected = _level_bytes(max(1, width >> level), max(1, height >> level), 1, 1, 1, (4, 4, 1, 16))
            if unpacked != expected or (scheme is None and (length != expected or offset % 16)):
                return
        end = offset + length
    name, *block = _VK_FORMATS[BASIS_TARGETS[target][transfer - 1]]
    info.update(basis_codec=codec, pixel_format=name, pixel_format_source="basis_target", block=tuple(block))


def _sniff_image(data: bytes) -> dict[str, Any]:
    for parser in (_parse_ktx2, _parse_png, _parse_jpeg, _parse_webp):
        parsed = parser(data)
        if parsed is not None:
            return parsed
    return {"container": "unknown", "explicit": False}


def _full_chain(width: int, height: int, depth: int) -> int:
    levels = 1
    while width > 1 or height > 1 or depth > 1:
        width = max(1, width // 2)
        height = max(1, height // 2)
        depth = max(1, depth // 2)
        levels += 1
    return levels


def _level_bytes(
    width: int,
    height: int,
    depth: int,
    faces: int,
    layers: int,
    block: tuple[int, int, int, int],
) -> int:
    bw, bh, bd, nbytes = block
    blocks_x = max(1, (width + bw - 1) // bw)
    blocks_y = max(1, (height + bh - 1) // bh)
    blocks_z = max(1, (depth + bd - 1) // bd)
    return blocks_x * blocks_y * blocks_z * nbytes * faces * layers


def _resident_mips(
    info: dict[str, Any],
    generate_mips: bool,
    issues: _Issues,
    pointer: str,
) -> tuple[int | None, int | None, int | None, bool]:
    block = info.get("block")
    if not isinstance(block, tuple):
        return None, None, None, False
    width = info.get("width")
    height = info.get("height")
    depth = info.get("depth")
    faces = info.get("faces")
    layers = info.get("layers")
    if not all(_is_int(item) and item > 0 for item in (width, height, depth, faces, layers)):
        return None, None, None, False
    pyramid = _full_chain(width, height, depth)
    container = info.get("container")
    generated = False
    if container == "ktx2":
        level_count = info.get("level_count")
        if not _is_int(level_count) or level_count < 0:
            issues.error("mip_level_count", pointer, "KTX2 levelCount is invalid")
            return None, None, None, False
        block_compressed = bool(info.get("block_compressed"))
        if level_count == 0 and block_compressed:
            issues.error("mip_level_count", pointer, "KTX2 levelCount 0 is not valid for a block-compressed format")
            levels = 1
        elif level_count == 0:
            levels = pyramid if generate_mips else 1
            generated = generate_mips and pyramid > 1
        elif level_count == 1:
            levels = 1
        else:
            if level_count > pyramid:
                issues.error("mip_level_count", pointer, "KTX2 levelCount exceeds the mip pyramid")
            levels = min(level_count, pyramid)
    else:
        levels = pyramid if generate_mips else 1
        generated = generate_mips and pyramid > 1
    total = 0
    level_width, level_height, level_depth = width, height, depth
    for _ in range(levels):
        total += _level_bytes(level_width, level_height, level_depth, faces, layers, block)
        level_width = max(1, level_width // 2)
        level_height = max(1, level_height // 2)
        level_depth = max(1, level_depth // 2)
    base = _level_bytes(width, height, depth, faces, layers, block)
    return base, total, levels, generated


def _image_payload(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    image: dict[str, Any],
    base_dir: Path,
    cache: dict[str, bytes | None],
    issues: _Issues,
    pointer: str,
) -> tuple[bytes | None, str | None, str | None]:
    uri = image.get("uri")
    view = image.get("bufferView")
    mime = image.get("mimeType") if isinstance(image.get("mimeType"), str) else None
    if isinstance(uri, str) and view is not None:
        issues.error("image_source", pointer, "image declares both uri and bufferView")
    if isinstance(uri, str):
        payload = _load_bytes(uri, base_dir, cache, issues, pointer)
        label = "data:" if uri.startswith("data:") else uri[:1024]
        if payload is not None and mime is None and uri.startswith("data:"):
            decoded = _decode_data_uri(uri)
            if decoded is not None:
                mime = decoded[0]
        return payload, label, mime
    if view is not None:
        views = doc.get("bufferViews")
        if not isinstance(views, list) or not _is_int(view) or view < 0 or view >= len(views):
            issues.error("buffer_view", pointer, "image bufferView is out of range")
            return None, None, mime
        view_obj = views[view]
        if not isinstance(view_obj, dict):
            return None, None, mime
        length = view_obj.get("byteLength")
        if not _is_int(length) or not _is_int(view_obj.get("byteOffset", 0)):
            issues.error("buffer_view", f"/bufferViews/{view}", "image bufferView range is invalid")
            return None, None, mime
        sliced = _buffer_slice(doc, buffers, view, 0, length, issues, pointer)
        if sliced is None:
            return None, None, mime
        blob, _stride = sliced
        return blob[:length], None, mime
    issues.error("image_source", pointer, "image has neither uri nor bufferView")
    return None, None, mime


def _analyze_images(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    base_dir: Path,
    cache: dict[str, bytes | None],
    selected: dict[int, list[int]],
    fallback: dict[int, list[int]],
    basis_images: set[int],
    basis_target: str | None,
    generate_mips: bool,
    issues: _Issues,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index, image in enumerate(_list_of(doc, "images", issues)):
        pointer = f"/images/{index}"
        if not isinstance(image, dict):
            issues.error("type", pointer, "image must be an object")
            continue
        payload, uri_label, mime = _image_payload(doc, buffers, image, base_dir, cache, issues, pointer)
        sniffed: dict[str, Any]
        if payload is None:
            sniffed = {"container": "unknown", "explicit": False}
            issues.miss("image_payload_unavailable", pointer, "image payload could not be read")
        else:
            sniffed = _sniff_image(payload)
            if basis_target and index in basis_images:
                _basis_layout(payload, sniffed, basis_target)
                if not sniffed.get("basis_codec"):
                    issues.error("basis_layout", pointer, "Expected a supported 2D ETC1S or UASTC KTX2 layout")
                    sniffed.pop("block", None)
            if sniffed.get("container") == "ktx2" and sniffed.get("vk_format") == 0:
                decoded = _decode_ktx2(payload)
                if decoded is not None:
                    sniffed["width"], sniffed["height"] = decoded
                    sniffed["decoded"] = True
            container = sniffed.get("container")
            if mime == "image/png" and container not in (None, "png"):
                issues.error("mime_magic_mismatch", pointer, "mimeType image/png does not match the payload")
            elif mime == "image/jpeg" and container != "jpeg":
                issues.error("mime_magic_mismatch", pointer, "mimeType image/jpeg does not match the payload")
            elif mime == "image/webp" and container != "webp":
                issues.error("mime_magic_mismatch", pointer, "mimeType image/webp does not match the payload")
            elif mime == "image/ktx2" and container != "ktx2":
                issues.error("mime_magic_mismatch", pointer, "mimeType image/ktx2 does not match the payload")
        if sniffed.get("incomplete"):
            issues.error("truncated_image", pointer, "image header is truncated")
        if sniffed.get("bad_dimension"):
            issues.error("image_dimension", pointer, "image dimensions are not positive")
        if sniffed.get("bad_cubemap"):
            issues.error("image_dimension", pointer, "KTX2 cubemap pixelHeight must equal pixelWidth")
        base_bytes, mip_bytes, levels, generated = _resident_mips(sniffed, generate_mips, issues, pointer)
        roles: list[str] = []
        if index in selected:
            roles.append("selected")
        if index in fallback:
            roles.append("fallback")
        if not roles:
            roles.append("unreferenced")
        ktx2 = None
        if sniffed.get("container") == "ktx2" and "vk_format" in sniffed:
            ktx2 = {
                "vk_format": sniffed.get("vk_format"),
                "level_count": sniffed.get("level_count"),
                "pixel_width": sniffed.get("pixel_width"),
                "pixel_height": sniffed.get("pixel_height"),
                "pixel_depth": sniffed.get("pixel_depth"),
                "face_count": sniffed.get("face_count"),
                "layer_count": sniffed.get("layer_count"),
                "supercompression": sniffed.get("supercompression"),
            }
            if sniffed.get("basis_codec"):
                ktx2.update(basis_codec=sniffed["basis_codec"], basis_target=basis_target)
        record = {
            "index": index,
            "container": sniffed.get("container", "unknown"),
            "mime_type": mime,
            "uri": uri_label,
            "encoded_bytes": len(payload) if payload is not None else None,
            "width": sniffed.get("width"),
            "height": sniffed.get("height"),
            "depth": sniffed.get("depth"),
            "faces": sniffed.get("faces"),
            "layers": sniffed.get("layers"),
            "pixel_format": sniffed.get("pixel_format"),
            "pixel_format_explicit": bool(sniffed.get("explicit")),
            "pixel_format_source": sniffed.get("pixel_format_source"),
            "resident_base_bytes": base_bytes,
            "resident_mip_bytes": mip_bytes,
            "resident_estimate": mip_bytes is not None,
            "mip_levels": levels,
            "mips_generated": generated,
            "roles": roles,
            "textures": selected.get(index, []),
            "ktx2": ktx2,
            "decoded": bool(sniffed.get("decoded")),
        }
        if index in selected and mip_bytes is None:
            if sniffed.get("indexed"):
                code, detail = "indexed_pixel_format", "indexed PNG has no single GPU texel format"
            elif sniffed.get("subbyte"):
                code, detail = "subbyte_pixel_format", "sub-byte PNG is not an explicit GPU texel format"
            elif basis_target and index in basis_images:
                code, detail = "basis_layout", "Basis target cannot be sized from this payload"
            elif sniffed.get("container") == "ktx2" and sniffed.get("vk_format") == 0:
                code, detail = "pixel_format_not_explicit", "KTX2 vkFormat 0 needs a transcoder target before residency is known"
            elif sniffed.get("container") == "ktx2" and sniffed.get("vk_format") not in (None, 0):
                code, detail = "unknown_pixel_format", "KTX2 vkFormat is not a sized format this report knows"
            elif sniffed.get("container") in ("jpeg", "webp"):
                code, detail = "pixel_format_not_explicit", f"{sniffed.get('container')} does not declare a GPU texel format"
            elif payload is None or sniffed.get("incomplete") or sniffed.get("bad_dimension"):
                code, detail = "pixel_format_not_explicit", "image payload does not yield an explicit pixel format"
            else:
                code, detail = "pixel_format_not_explicit", "image does not declare an explicit GPU texel format"
            issues.miss(code, pointer, detail)
        records.append(record)
    return records


def _sum_role(
    records: list[dict[str, Any]],
    role: str,
    field: str,
) -> tuple[int | None, int, bool]:
    chosen = [record for record in records if role in record["roles"] and "unreferenced" not in record["roles"]]
    if role == "fallback":
        chosen = [record for record in records if "fallback" in record["roles"] and "selected" not in record["roles"]]
    if role == "selected":
        chosen = [record for record in records if "selected" in record["roles"]]
    known = 0
    complete = True
    estimate = False
    for record in chosen:
        value = record.get(field)
        if value is None:
            complete = False
            continue
        known += int(value)
        if field.startswith("resident") and record.get("resident_estimate"):
            estimate = True
    if not chosen:
        return 0, 0, False
    return (known if complete else None), known, estimate


def _finish(
    report: dict[str, Any],
    issues: _Issues,
    budget_problems: list[dict[str, Any]],
    budgets: dict[str, int] | None,
) -> dict[str, Any]:
    report["missing"] = issues.missing
    report["errors"] = issues.errors
    report["budgets"] = budgets
    report["budget_errors"] = list(budget_problems)
    metrics = {
        "max_triangles": report["geometry"]["triangles"],
        "max_visible_triangles": report["geometry"]["visible_triangles"],
        "max_draws": report["geometry"]["draws"],
        "max_instances": report["scene"]["instance_count"],
        "max_mesh_nodes": report["scene"]["mesh_nodes"],
        "max_joints": report["joints"]["unique_joints"],
        "max_joints_per_skin": report["joints"]["max_per_skin"],
        "max_influences": report["joints"]["max_influences"],
        "max_resident_bytes": report["textures"]["resident_bytes"],
        "max_encoded_bytes": report["textures"]["encoded_bytes"],
        "max_textures": report["textures"]["used"],
        "max_file_bytes": report["file"]["bytes"],
    }
    if budgets:
        for key, limit in budgets.items():
            actual = metrics[key]
            estimate = bool(key == "max_resident_bytes" and report["textures"]["resident_estimate"] and actual is not None)
            if actual is None:
                report["budget_errors"].append(
                    {
                        "code": "missing_metric",
                        "metric": key,
                        "limit": limit,
                        "actual": None,
                        "estimate": False,
                        "detail": f"{key} cannot be compared because the measurement is unavailable",
                    }
                )
                continue
            if actual > limit:
                report["budget_errors"].append(
                    {
                        "code": "over_budget",
                        "metric": key,
                        "limit": limit,
                        "actual": actual,
                        "estimate": estimate,
                        "detail": f"{key} is {actual}, above {limit}",
                    }
                )
    report["ok"] = not report["errors"] and not report["budget_errors"]
    return report


def _weight_count(doc, buffers, attributes, compressed, issues, pointer):
    joints = {key[7:] for key in attributes if key.startswith("JOINTS_") and key[7:].isdigit()}
    weights = {key[8:] for key in attributes if key.startswith("WEIGHTS_") and key[8:].isdigit()}
    if not joints or weights != joints:
        issues.error("skin_attributes", pointer, "Each JOINTS_n needs a matching WEIGHTS_n stream")
        return None
    if compressed:
        issues.miss("compressed_weights", pointer, "Cannot measure nonzero weights without decoding")
        return None
    positions = _peek_accessor(doc, attributes.get("POSITION"))
    counts = None
    for suffix in sorted(weights):
        key = "WEIGHTS_" + suffix
        values = _read_accessor_vectors(doc, buffers, attributes[key], issues, pointer + "/attributes/" + key,
                                        expect_components=4)
        if values is None:
            return None
        if not positions or len(values) != positions.get("count"):
            issues.error("weight_count", pointer, "Weights must cover every position")
            return None
        if counts is None:
            counts = [0] * len(values)
        for i, components in enumerate(values):
            if not all(0 <= w <= 1 for w in components):
                issues.error("weight_range", pointer, "Skin weights must be finite and in [0, 1]")
                return None
            counts[i] += sum(w > 0 for w in components)
    if not all(counts):
        issues.error("unweighted_vertex", pointer, "Skinned primitive contains an unweighted vertex")
    return max(counts, default=0)


def _measure_primitive(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    primitive: dict[str, Any],
    instances: int | None,
    issues: _Issues,
    pointer: str,
    decoded_visible: int | None = None,
) -> dict[str, Any]:
    mode = primitive.get("mode", 4)
    if not _is_int(mode) or mode not in _MODE_NAMES:
        issues.error("invalid_mode", pointer, "primitive.mode is not a glTF topology")
        return {
            "mode": None,
            "draws": None,
            "instances": None,
            "triangles": None,
            "visible": None,
            "lines": None,
            "points": None,
            "material": primitive.get("material") if _is_int(primitive.get("material")) else None,
            "influences": None,
            "compressed": None,
        }
    count = _element_count(doc, primitive, issues, pointer)
    compression = _primitive_compression(doc, primitive)
    if compression is not None and decoded_visible is None:
        issues.miss(
            "compressed_geometry",
            pointer,
            "compressed primitive counts use accessor.count; degeneracy is not decoded",
            extension=compression,
        )
    if count is None:
        submitted = (None, None, None)
        visible: int | None = None
    else:
        if not _topology_valid(mode, count):
            issues.error("topology_count", pointer, "vertex index count is not valid for the primitive mode")
        triangles, lines, points = _submitted(mode, count)
        submitted = (triangles, lines, points)
        if decoded_visible is not None:
            visible = decoded_visible
        elif compression is not None or mode not in (4, 5, 6):
            visible = 0 if mode not in (4, 5, 6) else None
        else:
            indices = _read_index_list(doc, buffers, primitive, count, issues, pointer)
            positions = _read_positions(doc, buffers, primitive, issues, pointer) if indices is not None else None
            if indices is None or positions is None:
                if compression is None:
                    issues.miss(
                        "positions_unreadable",
                        pointer,
                        "raw indices and positions were not both readable, so visible triangles were not classified",
                    )
                visible = None
            else:
                visible = _visible_triangles(mode, indices, positions)
                if visible is None:
                    issues.error("index_out_of_range", pointer, "index does not reference a position")
    attributes = primitive.get("attributes") if isinstance(primitive.get("attributes"), dict) else {}
    joint_sets = [key for key in attributes if isinstance(key, str) and key.startswith("JOINTS_") and key[7:].isdigit()]
    influences = 4 * len(joint_sets) if joint_sets else 0
    if instances == 0 or count == 0:
        draws: int | None = 0
        scaled_instances: int | None = 0
        triangles_out = lines_out = points_out = visible_out = 0
    elif instances is None or count is None:
        draws = None if count is None or instances is None else (1 if count else 0)
        scaled_instances = None
        triangles_out = lines_out = points_out = visible_out = None
    else:
        draws = 1 if count > 0 else 0
        scaled_instances = instances if count > 0 else 0
        tri, lines, points = submitted
        triangles_out = None if tri is None else tri * instances
        lines_out = None if lines is None else lines * instances
        points_out = None if points is None else points * instances
        visible_out = None if visible is None else visible * instances
    material = primitive.get("material")
    return {
        "mode": _MODE_NAMES.get(mode),
        "draws": draws,
        "instances": scaled_instances,
        "triangles": triangles_out,
        "visible": visible_out,
        "lines": lines_out,
        "points": points_out,
        "material": material if _is_int(material) else None,
        "influences": influences,
        "compressed": compression,
        "count": count,
    }


def _decode_ktx2(payload: bytes) -> tuple[int, int] | None:
    """Decode Basis KTX2 through the native bridge when it is installed."""
    if not __package__ or not payload:
        return None
    try:
        from io_scene_gltf2.io.imp.gltf2_io_ktx import KtxDecoder
    except Exception:
        return None
    import tempfile

    handle = tempfile.NamedTemporaryFile(suffix=".ktx2", delete=False)
    try:
        handle.write(payload)
        handle.close()
        dummy = type("Gltf", (), {})()
        width, height, _pixels = KtxDecoder.decode_file(dummy, handle.name)
        if width > 0 and height > 0:
            return int(width), int(height)
    except Exception:
        return None
    finally:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
    return None


def _decode_meshopt(doc, buffers, report, issues):
    """Use the installed bridge when present; standalone reports keep unavailable counts null."""
    if not __package__ or not isinstance(doc.get("bufferViews"), list):
        return doc
    from contextlib import ExitStack
    from io import BytesIO
    from .gltf_data import Asset, _uint

    views = list(doc["bufferViews"])
    decoded = set()
    unavailable = set()
    with ExitStack() as stack:
        asset = Asset(doc, None, stack, None)
        for i, view in enumerate(views):
            codec = _view_meshopt(doc, i)
            if not codec:
                continue
            try:
                source = _uint(view["extensions"][codec]["buffer"], "compressed buffer index")
                if source >= len(doc["buffers"]) or buffers[source] is None:
                    raise ValueError("Missing compressed buffer")
                if source not in asset.buffers:
                    asset.buffers[source] = BytesIO(buffers[source]), 0, len(buffers[source])
                base = _uint(view.get("byteOffset", 0), "logical offset")
                length = _uint(view.get("byteLength"), "logical length", 1)
                handle, _, _ = asset.view_buffer(i, view, base, length)
            except (ValueError, KeyError, TypeError, RuntimeError, ImportError, OSError, AttributeError) as exc:
                unavailable.add(codec)
                issues.miss("meshopt_decode", f"/bufferViews/{i}", str(exc))
                continue
            decoded.add(codec)
            views[i] = {**view, "byteOffset": 0, "buffer": len(buffers)}
            del views[i]["extensions"]
            buffers.append(handle.getvalue())
    for codec in decoded - unavailable:
        report["limits"]["undecoded"].remove(codec)
    return {**doc, "bufferViews": views}


def _draco_counts(doc, buffers, report, issues, mesh_ids):
    """Measure each referenced mesh once, without modifying fallback accessors."""
    from contextlib import ExitStack
    from io import BytesIO
    from .gltf_data import Asset
    from .gltf_draco import visible_triangles

    counts = {}
    complete = True
    codec = "KHR_draco_mesh_compression"
    with ExitStack() as stack:
        asset = Asset(doc, None, stack, None)
        for i, data in enumerate(buffers):
            if data is not None:
                asset.buffers[i] = BytesIO(data), 0, len(data)
        for mesh_id in sorted(mesh_ids):
            mesh = doc["meshes"][mesh_id]
            if not isinstance(mesh, dict) or not isinstance(mesh.get("primitives"), list):
                continue
            for j, primitive in enumerate(mesh["primitives"]):
                if not isinstance(primitive, dict) or _primitive_compression(doc, primitive) != codec:
                    continue
                pointer = f"/meshes/{mesh_id}/primitives/{j}"
                try:
                    counts[pointer] = visible_triangles(asset, primitive)
                except (ValueError, KeyError, TypeError, RuntimeError, ImportError, OSError, AttributeError) as exc:
                    issues.miss("draco_decode", pointer, str(exc))
                    complete = False
    if complete and counts:
        report["limits"]["undecoded"].remove(codec)
    return counts


def _analyze_measured(
    doc: dict[str, Any],
    report: dict[str, Any],
    binary: bytes | None,
    base_dir: Path,
    scene_index: int,
    scene_source: str,
    generate_mips: bool,
    issues: _Issues,
) -> None:
    declared = _declared_extensions(doc, issues)
    cache: dict[str, bytes | None] = {}
    buffers = _load_buffers(doc, binary, base_dir, cache, issues)
    if declared.intersection(_MESHOPT):
        doc = _decode_meshopt(doc, buffers, report, issues)
    order = _walk_nodes(doc, scene_index, issues)
    nodes = _list_of(doc, "nodes", issues)
    meshes = _list_of(doc, "meshes", issues)
    draco_counts = {}
    required = doc.get("extensionsRequired", [])
    used = doc.get("extensionsUsed", [])
    declared_draco = (
        (isinstance(required, list) and "KHR_draco_mesh_compression" in required)
        or (isinstance(used, list) and "KHR_draco_mesh_compression" in used)
    )
    if __package__ and declared_draco:
        mesh_ids = {nodes[i].get("mesh") for i in order if 0 <= i < len(nodes)
                    and isinstance(nodes[i], dict) and _is_int(nodes[i].get("mesh"))
                    and 0 <= nodes[i]["mesh"] < len(meshes)}
        draco_counts = _draco_counts(doc, buffers, report, issues, mesh_ids)
    report["scene"]["index"] = scene_index
    report["scene"]["source"] = scene_source
    report["scene"]["nodes"] = len(order)
    instances: list[dict[str, Any]] = []
    tallies: dict[str, _Tally] = {}
    total = _Tally()
    texture_ids: set[int] = set()
    skin_nodes: dict[int, list[int]] = {}
    influence_values: list[int | None] = []
    slots = 0
    gpu_known = 0
    gpu_complete = True
    gpu_nodes = 0
    mismatches: list[dict[str, Any]] = []
    for node_index in order:
        if node_index < 0 or node_index >= len(nodes) or not isinstance(nodes[node_index], dict):
            continue
        node = nodes[node_index]
        gpu_instances, instanced = _instance_count(doc, node, node_index, declared, issues)
        if instanced:
            gpu_nodes += 1
            if gpu_instances is None:
                gpu_complete = False
                extension = (node.get("extensions") or {}).get("EXT_mesh_gpu_instancing")
                counts = {}
                attributes = extension.get("attributes") if isinstance(extension, dict) else None
                if isinstance(attributes, dict):
                    for name, accessor_index in attributes.items():
                        accessor = _peek_accessor(doc, accessor_index)
                        if accessor is not None and _is_int(accessor.get("count")):
                            counts[str(name)] = accessor["count"]
                if len(set(counts.values())) > 1:
                    mismatches.append({"node": node_index, "counts": counts})
            else:
                gpu_known += gpu_instances
        if "mesh" not in node:
            continue
        mesh_index = node.get("mesh")
        if not _is_int(mesh_index) or mesh_index < 0 or mesh_index >= len(meshes) or not isinstance(meshes[mesh_index], dict):
            issues.error("mesh", f"/nodes/{node_index}/mesh", "mesh index is out of range")
            total.add(draws=None, instances=None, triangles=None, visible=None, lines=None, points=None)
            continue
        skin = node.get("skin")
        skin_index = skin if _is_int(skin) else None
        if skin is not None and skin_index is None:
            issues.error("skin", f"/nodes/{node_index}/skin", "skin index must be an integer")
        instances.append(
            {
                "node": node_index,
                "mesh": mesh_index,
                "skin": skin_index,
                "gpu_instances": gpu_instances,
                "instanced": instanced,
            }
        )
        if skin_index is not None and gpu_instances != 0:
            skin_nodes.setdefault(skin_index, []).append(node_index)
        primitives = meshes[mesh_index].get("primitives") or []
        if not isinstance(primitives, list):
            issues.error("type", f"/meshes/{mesh_index}/primitives", "mesh.primitives must be an array")
            total.add(draws=None, instances=None, triangles=None, visible=None, lines=None, points=None)
            continue
        for primitive_index, primitive in enumerate(primitives):
            pointer = f"/meshes/{mesh_index}/primitives/{primitive_index}"
            if not isinstance(primitive, dict):
                issues.error("type", pointer, "primitive must be an object")
                total.add(draws=None, instances=None, triangles=None, visible=None, lines=None, points=None)
                continue
            measured = _measure_primitive(doc, buffers, primitive, gpu_instances, issues, pointer,
                                          draco_counts.get(pointer))
            mode_name = measured["mode"] or "INVALID"
            tally = tallies.setdefault(mode_name, _Tally())
            payload = dict(
                draws=measured["draws"],
                instances=measured["instances"],
                triangles=measured["triangles"],
                visible=measured["visible"],
                lines=measured["lines"],
                points=measured["points"],
            )
            tally.add(**payload)
            total.add(**payload)
            if gpu_instances != 0 and measured["material"] is not None:
                _collect_material_textures(doc, measured["material"], texture_ids, issues)
            if skin_index is not None and gpu_instances != 0:
                attributes = primitive.get("attributes") if isinstance(primitive.get("attributes"), dict) else {}
                if not any(isinstance(key, str) and key.startswith("JOINTS_") for key in attributes):
                    issues.error("missing_joints_attribute", pointer, "skinned primitive has no JOINTS_n attribute")
                slots = max(slots, int(measured["influences"] or 0))
                influence_values.append(_weight_count(doc, buffers, attributes, measured["compressed"], issues, pointer))
            if isinstance(primitive.get("extensions"), dict):
                _note_undeclared(set(primitive["extensions"]), declared, issues, pointer)
    report["scene"]["mesh_nodes"] = len(instances)
    report["scene"]["instances"] = instances
    instance_values = [item["gpu_instances"] for item in instances]
    if instances and all(_is_int(value) for value in instance_values):
        report["scene"]["instance_count"] = sum(instance_values)
        report["scene"]["instance_count_known"] = sum(instance_values)
    elif not instances:
        report["scene"]["instance_count"] = 0
        report["scene"]["instance_count_known"] = 0
    else:
        report["scene"]["instance_count"] = None
        report["scene"]["instance_count_known"] = sum(value for value in instance_values if _is_int(value))
    report["geometry"]["draws"] = total.draws if total.draws_known else None
    report["geometry"]["draws_known"] = total.draws
    report["geometry"]["triangles"] = total.triangles if total.triangles_known else None
    report["geometry"]["triangles_known"] = total.triangles
    report["geometry"]["visible_triangles"] = total.visible if total.visible_known else None
    report["geometry"]["visible_triangles_known"] = total.visible
    report["geometry"]["by_mode"] = {name: tally.as_mode() for name, tally in tallies.items() if name != "INVALID"}
    report["instancing"]["nodes"] = gpu_nodes
    report["instancing"]["gpu_instances"] = gpu_known if gpu_complete else None
    report["instancing"]["gpu_instances_known"] = gpu_known
    report["instancing"]["mismatches"] = mismatches
    _analyze_joints(doc, skin_nodes, influence_values, report, issues)
    report["joints"]["max_influence_slots"] = slots
    _analyze_textures(
        doc,
        buffers,
        base_dir,
        cache,
        texture_ids,
        declared,
        generate_mips,
        report,
        issues,
    )


def _collect_material_textures(doc: dict[str, Any], material_index: int, found: set[int], issues: _Issues) -> None:
    materials = doc.get("materials")
    pointer = f"/materials/{material_index}"
    if not isinstance(materials, list) or material_index < 0 or material_index >= len(materials):
        issues.error("material", pointer, "material index is out of range")
        return
    material = materials[material_index]
    if not isinstance(material, dict):
        issues.error("type", pointer, "material must be an object")
        return
    _collect_texture_indices(material, found)


def _analyze_joints(
    doc: dict[str, Any],
    skin_nodes: dict[int, list[int]],
    influence_values: list[int | None],
    report: dict[str, Any],
    issues: _Issues,
) -> None:
    skins = _list_of(doc, "skins", issues)
    nodes = _list_of(doc, "nodes", issues)
    report["joints"]["defined"] = len(skins)
    report["joints"]["skins"] = len(skin_nodes)
    report["joints"]["max_influences"] = None if None in influence_values else max(influence_values, default=0)
    if not skin_nodes:
        report["joints"]["unique_joints"] = 0
        report["joints"]["unique_joints_known"] = 0
        report["joints"]["max_per_skin"] = 0
        report["joints"]["max_per_skin_known"] = 0
        return
    unique: set[int] = set()
    unique_complete = True
    lengths: list[int] = []
    lengths_complete = True
    per_skin: list[dict[str, Any]] = []
    for skin_index in sorted(skin_nodes):
        pointer = f"/skins/{skin_index}"
        if skin_index < 0 or skin_index >= len(skins) or not isinstance(skins[skin_index], dict):
            issues.error("skin", pointer, "skin index is out of range")
            unique_complete = False
            lengths_complete = False
            continue
        skin = skins[skin_index]
        joint_list = skin.get("joints")
        if not isinstance(joint_list, list) or not joint_list:
            issues.error("joints", pointer + "/joints", "skin.joints must be a non-empty array")
            unique_complete = False
            lengths_complete = False
            continue
        if not all(_is_int(item) for item in joint_list):
            issues.error("joints", pointer + "/joints", "skin.joints entries must be integers")
            unique_complete = False
            lengths_complete = False
            continue
        lengths.append(len(joint_list))
        if len(set(joint_list)) != len(joint_list):
            issues.error("duplicate_joints", pointer + "/joints", "skin.joints entries must be unique")
        bad = [item for item in joint_list if item < 0 or item >= len(nodes)]
        if bad:
            issues.error("joint_node", pointer + "/joints", "skin joint does not reference a node")
            unique_complete = False
        else:
            unique.update(int(item) for item in joint_list)
        inverse = skin.get("inverseBindMatrices")
        inverse_count: int | None = None
        if inverse is not None:
            accessor = _accessor(doc, inverse, issues, pointer + "/inverseBindMatrices")
            if accessor is None:
                inverse_count = None
            else:
                inverse_count = _accessor_count(accessor, issues, pointer + "/inverseBindMatrices")
                if inverse_count is not None and inverse_count < len(joint_list):
                    issues.error(
                        "inverse_bind_count",
                        pointer + "/inverseBindMatrices",
                        "inverseBindMatrices accessor.count must be at least the joint count",
                    )
        per_skin.append(
            {
                "index": skin_index,
                "joints": len(joint_list),
                "inverse_bind_matrices": inverse_count,
                "nodes": list(skin_nodes[skin_index]),
            }
        )
    report["joints"]["per_skin"] = per_skin
    report["joints"]["unique_joints_known"] = len(unique)
    report["joints"]["unique_joints"] = len(unique) if unique_complete else None
    report["joints"]["max_per_skin_known"] = max(lengths) if lengths else 0
    report["joints"]["max_per_skin"] = max(lengths) if lengths_complete and lengths else None


def _analyze_textures(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    base_dir: Path,
    cache: dict[str, bytes | None],
    texture_ids: set[int],
    declared: set[str],
    generate_mips: bool,
    report: dict[str, Any],
    issues: _Issues,
) -> None:
    selected: dict[int, list[int]] = {}
    fallback: dict[int, list[int]] = {}
    basis_images: set[int] = set()
    image_count = len(_list_of(doc, "images", issues))
    selected_complete = True
    fallback_complete = True
    for texture_index in sorted(texture_ids):
        image_index, fallback_index, extension = _select_texture(doc, texture_index, declared, issues)
        if image_index is not None:
            if image_index < 0 or image_index >= image_count:
                issues.error("image_index", f"/textures/{texture_index}", "texture source image is out of range")
                selected_complete = False
            else:
                selected.setdefault(image_index, []).append(texture_index)
                if extension == "KHR_texture_basisu":
                    basis_images.add(image_index)
        else:
            selected_complete = False
        if fallback_index is not None:
            if fallback_index < 0 or fallback_index >= image_count:
                issues.error("image_index", f"/textures/{texture_index}", "texture fallback image is out of range")
                fallback_complete = False
            else:
                fallback.setdefault(fallback_index, []).append(texture_index)
    records = _analyze_images(doc, buffers, base_dir, cache, selected, fallback, basis_images,
                              report["textures"]["basis_target"], generate_mips, issues)
    report["textures"]["images"] = records
    basis_vk0 = [record for record in records if (record.get("ktx2") or {}).get("vk_format") == 0]
    if basis_vk0 and all(record.get("decoded") for record in basis_vk0):
        marker = "KHR_texture_basisu transcode (vkFormat 0)"
        if marker in report["limits"]["undecoded"]:
            report["limits"]["undecoded"].remove(marker)
    report["textures"]["used"] = len(texture_ids)
    report["textures"]["images_used"] = len(selected)
    encoded, encoded_known, _encoded_estimate = _sum_role(records, "selected", "encoded_bytes")
    resident, resident_known, resident_estimate = _sum_role(records, "selected", "resident_mip_bytes")
    fall_encoded, fall_encoded_known, _fall_encoded_estimate = _sum_role(records, "fallback", "encoded_bytes")
    fall_resident, fall_resident_known, fall_estimate = _sum_role(records, "fallback", "resident_mip_bytes")
    report["textures"]["encoded_bytes"] = encoded if selected_complete else None
    report["textures"]["encoded_bytes_known"] = encoded_known
    report["textures"]["resident_bytes"] = resident if selected_complete else None
    report["textures"]["resident_bytes_known"] = resident_known
    report["textures"]["resident_estimate"] = bool(selected_complete and resident is not None and resident_estimate)
    report["textures"]["fallback_encoded_bytes"] = fall_encoded if fallback_complete else None
    report["textures"]["fallback_encoded_bytes_known"] = fall_encoded_known
    report["textures"]["fallback_resident_bytes"] = fall_resident if fallback_complete else None
    report["textures"]["fallback_resident_bytes_known"] = fall_resident_known
    report["textures"]["fallback_resident_estimate"] = bool(
        fallback_complete and fall_resident is not None and fall_estimate
    )


def analyze(
    filepath: str | os.PathLike[str],
    *,
    budgets: Mapping[str, Any] | None = None,
    scene: int | None = None,
    generate_mips: bool = True,
    basis_target: str | None = None,
) -> dict[str, Any]:
    """Return a JSON-serializable runtime budget for one glTF or GLB file.

    ``budgets`` maps the names in ``BUDGET_KEYS`` to inclusive integer limits.
    Unknown names, booleans, and negative values become ``budget_errors`` and
    do not raise. ``scene`` selects a scene index; the default is the asset's
    active scene, or scene 0 when the asset leaves it unspecified. ``generate_mips``
    adds a full mip pyramid for single-image payloads and for KTX2 ``levelCount``
    0 when the texel format is not block-compressed. ``basis_target`` selects
    the engine transcode layout for KHR_texture_basisu images only.

    Raises ``FileNotFoundError`` when the path is missing, ``ValueError`` when
    the bytes are not glTF 2.0 / GLB 2 or ``scene`` is outside the file, and
    ``TypeError`` when an argument has the wrong type. Problems inside an
    otherwise readable asset stay in ``errors`` and ``missing``.
    """
    validate_basis_target(basis_target)
    path, budget_echo, budget_problems = _validate_call(filepath, budgets, scene, generate_mips)
    data = path.read_bytes()
    doc, kind, binary = _parse_container(data, path)
    issues = _Issues()
    report = _new_report(path.resolve(), data, doc, kind)
    report["textures"]["basis_target"] = basis_target
    version = report["file"]["version"]
    asset = doc.get("asset")
    if not isinstance(asset, dict):
        issues.error("missing_asset", "/asset", "asset is required")
    if version is None:
        issues.error("missing_version", "/asset/version", "asset.version is required")
    elif not _gltf2_version(version):
        issues.error("unsupported_version", "/asset/version", f"asset.version {version} is not glTF 2.x")
        return _finish(report, issues, budget_problems, budget_echo)
    try:
        scene_index, scene_source = _resolve_scene(doc, scene, issues)
    except ValueError:
        raise
    if scene_index is None or scene_source is None:
        report["scene"]["nodes"] = 0
        report["scene"]["mesh_nodes"] = 0
        report["scene"]["instance_count"] = 0
        report["joints"]["max_influences"] = 0
        report["joints"]["unique_joints"] = 0
        report["joints"]["max_per_skin"] = 0
        report["textures"]["used"] = 0
        report["textures"]["images_used"] = 0
        report["textures"]["encoded_bytes"] = 0
        report["textures"]["resident_bytes"] = 0
        report["geometry"]["draws"] = 0
        report["geometry"]["triangles"] = 0
        report["geometry"]["visible_triangles"] = 0
        report["instancing"]["gpu_instances"] = 0
        return _finish(report, issues, budget_problems, budget_echo)
    if scene_source == "asset" and doc.get("scene") is not None and not _is_int(doc.get("scene")):
        return _finish(report, issues, budget_problems, budget_echo)
    _analyze_measured(
        doc,
        report,
        binary,
        path.resolve().parent,
        scene_index,
        scene_source,
        generate_mips,
        issues,
    )
    return _finish(report, issues, budget_problems, budget_echo)
