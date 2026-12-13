# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tightly packed streams for Blinder's own staged game GLBs."""

import json
import struct

import numpy as np


_COMPONENTS = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class GameBuffer:
    """Rebuild tightly packed streams; do not ship the original mesh twice."""

    def __init__(self, path):
        raw = path.read_bytes()
        magic, version, size, length, tag = struct.unpack_from("<4sIII4s", raw)
        if (magic, version, size, tag) != (b"glTF", 2, len(raw), b"JSON"):
            raise ValueError("Expected glTF 2.0 binary")
        self.doc = json.loads(raw[20:20+length])
        n, tag = struct.unpack_from("<I4s", raw, 20+length)
        self.src = memoryview(raw)[28+length:]
        if tag != b"BIN\0" or n != len(self.src) or len(self.doc["buffers"]) != 1:
            raise ValueError("Game export requires a single embedded buffer")
        self.data = bytearray()
        self.views = []
        self.accessors = []

    def view(self, index):
        view = self.doc["bufferViews"][index]
        if view["buffer"] or "extensions" in view:
            raise ValueError("Game export requires uncompressed, embedded streams")
        offset = view.get("byteOffset", 0)
        return self.src[offset:offset + view["byteLength"]]

    def read(self, index):
        acc = self.doc["accessors"][index]
        if "sparse" in acc or "extensions" in acc:
            raise ValueError("Game export does not support sparse or extended accessors")
        shape = (acc["count"], _WIDTHS[acc["type"]])
        dtype = np.dtype(_COMPONENTS[acc["componentType"]])
        row_bytes = shape[1] * dtype.itemsize
        stride = self.doc["bufferViews"][acc["bufferView"]].get("byteStride", row_bytes)
        if stride < row_bytes or stride % dtype.itemsize:
            raise ValueError("Invalid GLB accessor stride")
        return np.ndarray(shape, dtype=dtype, strides=(stride, dtype.itemsize),
                          buffer=self.view(acc["bufferView"]), offset=acc.get("byteOffset", 0))

    def put(self, data, target=None):
        self.data.extend(b"\0" * (-len(self.data) % 4))
        view = {"buffer": 0, "byteOffset": len(self.data), "byteLength": len(data)}
        if target:
            view["target"] = target
        self.views.append(view)
        self.data.extend(data)
        return len(self.views) - 1

    def add(self, values, component, kind, target=None, *, bounds=False, normalized=False):
        values = np.asarray(values, dtype=_COMPONENTS[component]).reshape(-1, _WIDTHS[kind])
        acc = {"componentType": component, "type": kind, "count": len(values),
               "bufferView": self.put(values.tobytes(), target)}
        if target == 34962:
            stride = values.itemsize * _WIDTHS[kind]
            if stride % 4:
                raise ValueError("Game export requires four-byte aligned vertex attributes")
            self.views[-1]["byteStride"] = stride
        if bounds:
            acc.update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        if normalized:
            acc["normalized"] = True
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def finish_batch(self, path, retained_meshes=(), *, rebuilt_motion=False, new_skin=None):
        # Morph meshes and existing skins keep their original streams. Named takes can share
        # time accessors and use overlapping spans of the same buffer view.
        remap = {}
        views = {}

        def retain_view(index):
            if index not in views:
                old = self.doc["bufferViews"][index]
                views[index] = self.put(self.view(index), old.get("target"))
                if "byteStride" in old:
                    self.views[-1]["byteStride"] = old["byteStride"]
            return views[index]

        def retain(index):
            if index not in remap:
                acc = dict(self.doc["accessors"][index])
                if "bufferView" in acc:
                    acc["bufferView"] = retain_view(acc["bufferView"])
                if "sparse" in acc:
                    for field in ("indices", "values"):
                        span = acc["sparse"][field]
                        span["bufferView"] = retain_view(span["bufferView"])
                remap[index] = len(self.accessors)
                self.accessors.append(acc)
            return remap[index]

        for mesh in retained_meshes:
            for prim in mesh["primitives"]:
                if "indices" in prim:
                    prim["indices"] = retain(prim["indices"])
                for attrs in [prim["attributes"], *prim.get("targets", ())]:
                    for name, index in attrs.items():
                        attrs[name] = retain(index)
        for skin in self.doc.get("skins", []):
            if "inverseBindMatrices" in skin:
                skin["inverseBindMatrices"] = retain(skin["inverseBindMatrices"])
        if new_skin is not None:
            # Only the appended skin already refers to the rebuilt accessors.
            self.doc.setdefault("skins", []).append(new_skin)
        if not rebuilt_motion:
            for clip in self.doc.get("animations", []):
                for sampler in clip["samplers"]:
                    for key in ("input", "output"):
                        sampler[key] = retain(sampler[key])
        for image in self.doc.get("images", []):
            if "bufferView" in image:
                image["bufferView"] = retain_view(image["bufferView"])
        self.write(path)

    def retain_streams(self):
        """Append new streams while preserving all original indices and binary data."""
        self.data.extend(self.src[:self.doc["buffers"][0]["byteLength"]])
        self.views = list(self.doc["bufferViews"])
        self.accessors = list(self.doc["accessors"])

    def write(self, path):
        self.doc.update(accessors=self.accessors, bufferViews=self.views, buffers=[{"byteLength": len(self.data)}])
        text = json.dumps(self.doc, separators=(",", ":"), allow_nan=False).encode()
        text += b" " * (-len(text) % 4)
        self.data.extend(b"\0" * (-len(self.data) % 4))
        with path.open("wb") as out:
            out.write(struct.pack("<4sIII4s", b"glTF", 2, 28+len(text)+len(self.data), len(text), b"JSON"))
            out.write(text)
            out.write(struct.pack("<I4s", len(self.data), b"BIN\0"))
            out.write(self.data)
