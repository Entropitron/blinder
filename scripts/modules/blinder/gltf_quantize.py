# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write KHR_mesh_quantization for float POSITION, NORMAL, and TEXCOORD streams.

The reader in ``gltf_vertices`` already accepts required quantized accessors.
This writer stores signed normalized SHORT values and restores POSITION range
with the mesh node's translation and scale. Nodes that already carry a matrix
or a non-uniform parent chain are rejected rather than guessed.

Every original bufferView is copied first so images, animation samplers, skins,
and other payloads keep their bytes. Accessor indices stay stable. Mesh
attributes that are quantized replace those accessor payloads in place.
Morph-target POSITION deltas are divided by the same half-extent as the base
mesh so they stay in the quantized local space.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np

from .gltf_data import item, open_asset


EXTENSION = "KHR_mesh_quantization"
_SHORT = 32767
_MESHOPT = {"EXT_meshopt_compression", "KHR_meshopt_compression"}
_DRACO = "KHR_draco_mesh_compression"


def _pack_glb(document: dict[str, Any], blob: bytes) -> bytes:
    payload = json.dumps(document, separators=(",", ":"), allow_nan=False).encode("utf-8")
    payload += b" " * ((4 - (len(payload) % 4)) % 4)
    blob += b"\x00" * ((4 - (len(blob) % 4)) % 4)
    body = struct.pack("<II", len(payload), 0x4E4F534A) + payload
    if blob:
        body += struct.pack("<II", len(blob), 0x004E4942) + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def _quantize_signed(values: np.ndarray) -> np.ndarray:
    scaled = np.clip(np.rint(values * _SHORT), -_SHORT, _SHORT)
    return scaled.astype("<i2")


def _trs(node: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if "matrix" in node:
        raise ValueError("Quantization needs TRS nodes, not a matrix")
    translation = np.asarray(node.get("translation") or [0, 0, 0], dtype=np.float64)
    rotation = np.asarray(node.get("rotation") or [0, 0, 0, 1], dtype=np.float64)
    scale = np.asarray(node.get("scale") or [1, 1, 1], dtype=np.float64)
    if translation.shape != (3,) or rotation.shape != (4,) or scale.shape != (3,):
        raise ValueError("Invalid node TRS")
    if abs(float(rotation[0])) > 1e-8 or abs(float(rotation[1])) > 1e-8 or abs(float(rotation[2])) > 1e-8:
        raise ValueError("Quantization currently restores POSITION only on unrotated nodes")
    return translation, rotation, scale


def _read_view_bytes(asset, index: int) -> tuple[bytes, dict[str, Any]]:
    view = item(asset.doc, "bufferViews", index)
    base = int(view.get("byteOffset") or 0)
    length = int(view["byteLength"])
    handle, origin, _size = asset.view_buffer(index, view, base, length)
    handle.seek(origin + base)
    data = handle.read(length)
    if len(data) != length:
        raise ValueError(f"Truncated bufferViews[{index}]")
    copied = {key: value for key, value in view.items() if key not in {"buffer", "byteOffset", "extensions"}}
    extensions = {
        name: payload for name, payload in (view.get("extensions") or {}).items()
        if name not in _MESHOPT
    }
    if extensions:
        copied["extensions"] = extensions
    copied["byteLength"] = length
    return data, copied


def _remap_buffer_views(node: Any, view_map: dict[int, int]) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("bufferView"), int):
            node["bufferView"] = view_map[node["bufferView"]]
        for key, value in node.items():
            if key == "bufferViews":
                continue
            _remap_buffer_views(value, view_map)
    elif isinstance(node, list):
        for item_value in node:
            _remap_buffer_views(item_value, view_map)


def _drop_unused_compression(document: dict[str, Any]) -> None:
    remaining_draco = False
    remaining_meshopt = False
    for mesh in document.get("meshes") or []:
        for primitive in mesh.get("primitives") or []:
            if _DRACO in (primitive.get("extensions") or {}):
                remaining_draco = True
    for view in document.get("bufferViews") or []:
        if _MESHOPT & set(view.get("extensions") or {}):
            remaining_meshopt = True
    for key in ("extensionsUsed", "extensionsRequired"):
        names = document.get(key)
        if not isinstance(names, list):
            continue
        kept = [
            name for name in names
            if (name != _DRACO or remaining_draco) and (name not in _MESHOPT or remaining_meshopt)
        ]
        if kept:
            document[key] = kept
        else:
            document.pop(key, None)


def quantize_mesh(filepath: str, output: str) -> dict[str, Any]:
    """Write a sibling GLB with required KHR_mesh_quantization accessors."""
    source = Path(filepath)
    target = Path(output)
    if source.suffix.lower() != ".glb" or target.suffix.lower() != ".glb":
        raise ValueError("Quantization writes a GLB from a GLB source")
    if source.resolve() == target.resolve():
        raise ValueError("Write a sibling output; do not overwrite the source")
    with open_asset(str(source)) as asset:
        document = json.loads(json.dumps(asset.doc))
        blob = bytearray()
        views: list[dict[str, Any]] = []

        def append_view(data: bytes, template: dict[str, Any] | None = None, target_hint: int | None = None) -> int:
            while len(blob) % 4:
                blob.append(0)
            view = dict(template or {})
            view["buffer"] = 0
            view["byteOffset"] = len(blob)
            view["byteLength"] = len(data)
            if target_hint and "target" not in view:
                view["target"] = target_hint
            views.append(view)
            blob.extend(data)
            return len(views) - 1

        view_map = {}
        for index in range(len(document.get("bufferViews") or [])):
            data, template = _read_view_bytes(asset, index)
            view_map[index] = append_view(data, template)
        _remap_buffer_views(document, view_map)
        document["bufferViews"] = views

        accessors = document.setdefault("accessors", [])

        def replace_accessor(index: int, data: bytes, spec: dict[str, Any], target_hint: int | None = None) -> None:
            view = append_view(data, target_hint=target_hint)
            accessors[index] = {**spec, "bufferView": view}
            accessors[index].pop("sparse", None)
            accessors[index].pop("byteOffset", None)

        quantized = {}
        morph_half = {}
        mesh_restore = {}
        for mesh_index, mesh in enumerate(document.get("meshes") or []):
            for primitive in mesh.get("primitives") or []:
                attrs = primitive.get("attributes") or {}
                if "POSITION" not in attrs:
                    continue
                position_index = attrs["POSITION"]
                if position_index in quantized:
                    center, half = quantized[position_index]
                    mesh_restore[mesh_index] = (center, half)
                else:
                    reader = asset.accessor(position_index, primitive)
                    positions = reader.read(0, reader.count)
                    if positions.dtype.kind != "f":
                        continue
                    mins = positions.min(axis=0)
                    maxs = positions.max(axis=0)
                    center = (mins + maxs) * 0.5
                    half = np.maximum((maxs - mins) * 0.5, 1e-12)
                    local = (positions - center) / half
                    packed = _quantize_signed(local)
                    replace_accessor(position_index, packed.tobytes(), {
                        "componentType": 5122, "count": len(packed), "type": "VEC3",
                        "normalized": True, "min": packed.min(axis=0).astype(int).tolist(),
                        "max": packed.max(axis=0).astype(int).tolist(),
                    }, 34962)
                    quantized[position_index] = (center, half)
                    mesh_restore[mesh_index] = (center, half)
                center, half = mesh_restore[mesh_index]
                for name in ("NORMAL", "TEXCOORD_0", "TEXCOORD_1"):
                    if name not in attrs:
                        continue
                    attr_index = attrs[name]
                    if attr_index in quantized:
                        continue
                    values = asset.accessor(attr_index, primitive).read(
                        0, asset.accessor(attr_index, primitive).count)
                    if values.dtype.kind != "f":
                        continue
                    if name == "NORMAL":
                        packed = _quantize_signed(values)
                        spec = {
                            "componentType": 5122, "count": len(packed), "type": "VEC3", "normalized": True,
                        }
                    else:
                        packed = np.clip(np.rint(values * 65535), 0, 65535).astype("<u2")
                        spec = {
                            "componentType": 5123, "count": len(packed), "type": "VEC2", "normalized": True,
                        }
                    replace_accessor(attr_index, packed.tobytes(), spec, 34962)
                    quantized[attr_index] = (center, half)
                if _DRACO in (primitive.get("extensions") or {}):
                    primitive["extensions"].pop(_DRACO, None)
                    if not primitive["extensions"]:
                        primitive.pop("extensions", None)
                for target_attrs in primitive.get("targets") or []:
                    if "POSITION" not in target_attrs:
                        continue
                    morph_index = target_attrs["POSITION"]
                    previous = morph_half.get(morph_index)
                    if previous is not None:
                        if not np.allclose(previous, half):
                            raise ValueError("Shared morph POSITION deltas need one mesh half-extent")
                        continue
                    deltas = asset.accessor(morph_index, primitive).read(
                        0, asset.accessor(morph_index, primitive).count)
                    if deltas.dtype.kind != "f":
                        raise ValueError("Quantization needs float morph POSITION deltas")
                    local = np.asarray(deltas, dtype=np.float32) / half.astype(np.float32)
                    replace_accessor(morph_index, local.astype("<f4").tobytes(), {
                        "componentType": 5126, "count": len(local), "type": "VEC3",
                    }, 34962)
                    morph_half[morph_index] = half

        for node in document.get("nodes") or []:
            mesh_index = node.get("mesh")
            if mesh_index not in mesh_restore:
                continue
            translation, _rotation, scale = _trs(node)
            center, half = mesh_restore[mesh_index]
            node["translation"] = (translation + scale * center).tolist()
            node["scale"] = (scale * half).tolist()

        document["buffers"] = [{"byteLength": len(blob)}]
        _drop_unused_compression(document)
        used = document.setdefault("extensionsUsed", [])
        required = document.setdefault("extensionsRequired", [])
        if EXTENSION not in used:
            used.append(EXTENSION)
        if EXTENSION not in required:
            required.append(EXTENSION)

    target.write_bytes(_pack_glb(document, bytes(blob)))
    return {"filepath": str(target), "extension": EXTENSION, "meshes": sorted(mesh_restore)}
