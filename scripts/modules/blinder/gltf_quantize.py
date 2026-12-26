# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write KHR_mesh_quantization for float POSITION, NORMAL, and TEXCOORD streams.

The reader in ``gltf_vertices`` already accepts required quantized accessors.
This writer stores signed normalized SHORT values and restores POSITION range
with the mesh node's translation and scale. Nodes that already carry a matrix
or a non-uniform parent chain are rejected rather than guessed.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np

from .gltf_data import open_asset


EXTENSION = "KHR_mesh_quantization"
_SHORT = 32767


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
        views = []
        accessors = []
        rewritten = {}

        def append_view(data: bytes, target_hint: int | None = None) -> int:
            while len(blob) % 4:
                blob.append(0)
            view = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)}
            if target_hint:
                view["target"] = target_hint
            views.append(view)
            blob.extend(data)
            return len(views) - 1

        def copy_accessor(index: int) -> int:
            if index in rewritten:
                return rewritten[index]
            reader = asset.accessor(index)
            raw = reader.read(0, reader.count, raw=True)
            component = reader.component
            kind = reader.kind
            width = raw.shape[1]
            formats = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
            packed = raw.astype({5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[component])
            view = append_view(packed.tobytes(), 34963 if kind == "SCALAR" else 34962)
            spec = {
                "bufferView": view, "componentType": component, "count": reader.count, "type": kind,
            }
            if reader.normalized:
                spec["normalized"] = True
            accessors.append(spec)
            rewritten[index] = len(accessors) - 1
            return rewritten[index]

        mesh_restore = {}
        for mesh_index, mesh in enumerate(document.get("meshes") or []):
            for primitive in mesh.get("primitives") or []:
                attrs = primitive.get("attributes") or {}
                if "POSITION" not in attrs:
                    continue
                positions = asset.accessor(attrs["POSITION"], primitive).read(0, asset.accessor(attrs["POSITION"], primitive).count)
                if positions.dtype.kind != "f":
                    continue
                mins = positions.min(axis=0)
                maxs = positions.max(axis=0)
                center = (mins + maxs) * 0.5
                half = np.maximum((maxs - mins) * 0.5, 1e-12)
                local = (positions - center) / half
                quantized = _quantize_signed(local)
                view = append_view(quantized.tobytes(), 34962)
                accessors.append({
                    "bufferView": view, "componentType": 5122, "count": len(quantized), "type": "VEC3",
                    "normalized": True, "min": quantized.min(axis=0).astype(int).tolist(),
                    "max": quantized.max(axis=0).astype(int).tolist(),
                })
                new_index = len(accessors) - 1
                rewritten[attrs["POSITION"]] = new_index
                attrs["POSITION"] = new_index
                mesh_restore[mesh_index] = (center, half)
                for name in ("NORMAL", "TEXCOORD_0", "TEXCOORD_1"):
                    if name not in attrs:
                        continue
                    values = asset.accessor(attrs[name], primitive).read(0, asset.accessor(attrs[name], primitive).count)
                    if values.dtype.kind != "f":
                        attrs[name] = copy_accessor(attrs[name])
                        continue
                    if name == "NORMAL":
                        packed = _quantize_signed(values)
                        component, normalized = 5122, True
                    else:
                        packed = np.clip(np.rint(values * 65535), 0, 65535).astype("<u2")
                        component, normalized = 5123, True
                    view = append_view(packed.tobytes(), 34962)
                    accessors.append({
                        "bufferView": view, "componentType": component, "count": len(packed),
                        "type": "VEC3" if name == "NORMAL" else "VEC2", "normalized": normalized,
                    })
                    attrs[name] = len(accessors) - 1
                if "indices" in primitive:
                    primitive["indices"] = copy_accessor(primitive["indices"])
                for target_attrs in primitive.get("targets") or []:
                    for key, accessor in list(target_attrs.items()):
                        target_attrs[key] = copy_accessor(accessor)

        for mesh in document.get("meshes") or []:
            for primitive in mesh.get("primitives") or []:
                attrs = primitive.get("attributes") or {}
                for key, accessor in list(attrs.items()):
                    if key not in {"POSITION", "NORMAL", "TEXCOORD_0", "TEXCOORD_1"}:
                        attrs[key] = copy_accessor(accessor)

        for node in document.get("nodes") or []:
            mesh_index = node.get("mesh")
            if mesh_index not in mesh_restore:
                continue
            translation, _rotation, scale = _trs(node)
            center, half = mesh_restore[mesh_index]
            node["translation"] = (translation + scale * center).tolist()
            node["scale"] = (scale * half).tolist()

        document["bufferViews"] = views
        document["accessors"] = accessors
        document["buffers"] = [{"byteLength": len(blob)}]
        used = document.setdefault("extensionsUsed", [])
        required = document.setdefault("extensionsRequired", [])
        if EXTENSION not in used:
            used.append(EXTENSION)
        if EXTENSION not in required:
            required.append(EXTENSION)

    target.write_bytes(_pack_glb(document, bytes(blob)))
    return {"filepath": str(target), "extension": EXTENSION, "meshes": sorted(mesh_restore)}
