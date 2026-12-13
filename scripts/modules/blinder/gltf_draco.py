# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Draco triangle streams for document queries; no scene or datablock creation."""

import ctypes as ct
from functools import cache

import numpy as np

from .gltf_data import _uint, item


def visible_triangles(asset, primitive):
    """Count indexed, non-degenerate triangles using the actual decoded coordinates."""
    draco = primitive["extensions"]["KHR_draco_mesh_compression"]
    if "indices" not in primitive or "POSITION" not in draco["attributes"]:
        raise ValueError("Expected indexed Draco positions")
    positions = asset.accessor(primitive["attributes"]["POSITION"], primitive)
    indices = asset.accessor(primitive["indices"], primitive)
    if positions.kind != "VEC3" or indices.count % 3:
        raise ValueError("Invalid Draco triangle layout")
    points = positions.read(0, positions.count)
    visible = 0
    # Bound the temporary cross products even for heavily indexed meshes.
    for start in range(0, indices.count, 3 * 8192):
        faces = indices.read(start, min(3 * 8192, indices.count - start)).reshape(-1, 3)
        if faces.max() >= positions.count:
            raise ValueError("Invalid Draco vertex index")
        triangles = points[faces].astype(np.float64, copy=False)
        a, b, c = triangles.transpose(1, 0, 2)
        visible += int(np.count_nonzero(np.any(np.cross(b - a, c - a) != 0, axis=1)))
    return visible


@cache
def _library():
    from io_scene_gltf2.blender.imp.draco_compression_extension import decoder_library

    dll = decoder_library()
    ptr, uint = ct.c_void_p, ct.c_uint32
    try:
        dll.decoderReadAttributeRange.argtypes = [
            ptr, uint, ct.c_size_t, ct.c_char_p, uint, uint, ptr, ct.c_size_t,
        ]
        dll.decoderReadAttributeRange.restype = ct.c_bool
        dll.decoderReadIndexRange.argtypes = [ptr, uint, uint, ptr]
        dll.decoderReadIndexRange.restype = ct.c_bool
    except AttributeError as exc:
        raise RuntimeError("The installed Draco bridge does not support range reads") from exc
    return dll


def _decode(asset, view_index):
    """Keep just one native mesh per compressed view for the duration of a query."""
    if view_index in asset.draco_meshes:
        return asset.draco_meshes[view_index]
    view = item(asset.doc, "bufferViews", view_index)
    if "byteStride" in view or any(name in view.get("extensions", {}) for name in
                                   ("KHR_meshopt_compression", "EXT_meshopt_compression")):
        raise ValueError("Expected a contiguous Draco buffer view")
    base = _uint(view.get("byteOffset", 0), "Draco offset")
    size = _uint(view.get("byteLength"), "Draco length", 1)
    handle, origin, length = asset.buffer(view.get("buffer"))
    if base + size > length or size > asset.decode_budget:
        raise ValueError("Draco stream out of bounds or exceeds decode budget")
    handle.seek(origin + base)
    data = handle.read(size)
    if len(data) != size:
        raise ValueError("Truncated Draco stream")
    dll = _library()
    decoder = dll.decoderCreate()
    if not decoder:
        raise RuntimeError("Cannot create Draco decoder")
    asset.stack.callback(dll.decoderRelease, decoder)
    if not dll.decoderDecode(decoder, data, size):
        raise ValueError("Invalid Draco triangle mesh")
    asset.decode_budget -= size
    asset.draco_meshes[view_index] = decoder
    return decoder


class DracoStream:
    def __init__(self, asset, accessor, binding):
        view, self.attribute, mode = binding
        self.component = accessor.component
        self.dtype = accessor.dtype
        self.kind = accessor.kind.encode()
        self.width = accessor.width
        self.stride = self.width * self.dtype.itemsize
        if mode != 4:
            raise ValueError("Direct Draco reads require TRIANGLES")
        if self.attribute is None:
            if accessor.kind != "SCALAR" or self.component not in (5121, 5123, 5125) or accessor.normalized:
                raise ValueError("Invalid Draco index layout")
        elif accessor.kind.startswith("MAT"):
            raise ValueError("Expected a scalar or vector Draco attribute")
        decoded_size = self.stride * accessor.count
        if decoded_size > asset.decode_budget:
            raise ValueError("Draco accessor exceeds decode budget")
        self.decoder = _decode(asset, view)
        self.dll = _library()
        count = (self.dll.decoderGetIndexCount(self.decoder) if self.attribute is None
                 else self.dll.decoderGetVertexCount(self.decoder))
        if count != accessor.count or decoded_size > asset.decode_budget:
            raise ValueError("Draco stream count differs from accessor or exceeds decode budget")
        asset.decode_budget -= decoded_size

    def read(self, start, count):
        if self.attribute is None:
            # Don't narrow until after checking representability in the declared layout.
            result = np.empty((count, 1), dtype=np.uint32)
            if not self.dll.decoderReadIndexRange(self.decoder, start, count, result.ctypes.data):
                raise ValueError("Cannot read Draco indices")
            if result.max() >= np.iinfo(self.dtype).max:
                raise ValueError("Draco index exceeds declared index range")
            return result.astype(self.dtype, copy=False)
        result = np.empty((count, self.width), dtype=self.dtype)
        if not self.dll.decoderReadAttributeRange(self.decoder, self.attribute, self.component, self.kind,
                                                 start, count, result.ctypes.data, result.nbytes):
            raise ValueError(f"Cannot read Draco attribute {self.attribute} with declared layout")
        return result
