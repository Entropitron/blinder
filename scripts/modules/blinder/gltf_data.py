# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read glTF 2.0 streams without scene conversion or trusting accessor min/max."""

import base64
from contextlib import ExitStack, contextmanager
from io import BytesIO
import json
from pathlib import Path
import struct
from urllib.parse import unquote, unquote_to_bytes, urlsplit

import numpy as np


_COMPONENTS = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_SHAPES = {"SCALAR": (1, 1), "VEC2": (1, 2), "VEC3": (1, 3), "VEC4": (1, 4),
           "MAT2": (2, 2), "MAT3": (3, 3), "MAT4": (4, 4)}


def _uint(value, label, minimum=0):
    if type(value) is not int or not minimum <= value <= 0xffffffff:
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def item(doc, kind, index):
    table = doc.get(kind)
    if not isinstance(table, list) or _uint(index, kind) >= len(table) or not isinstance(table[index], dict):
        raise ValueError(f"Missing {kind}[{index}]")
    return table[index]


def local_resource(directory, uri):
    parts = urlsplit(uri)
    rel = unquote(parts.path)
    if (not directory or parts.scheme or parts.netloc or parts.query or parts.fragment
            or "\\" in rel or Path(rel).is_absolute()):
        raise ValueError("Only local, relative resource URIs are supported")
    path = (directory / rel).resolve()
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError(f"Missing resource or outside asset directory: {uri}")
    return path


def _container(source, handle):
    binary = None
    if source.suffix.lower() == ".gltf":
        doc = json.load(handle)
    elif source.suffix.lower() == ".glb":
        length = handle.seek(0, 2)
        handle.seek(0)
        if length < 20 or struct.unpack("<4sII", handle.read(12)) != (b"glTF", 2, length):
            raise ValueError("Invalid GLB header or file length")
        doc = None
        chunk = 0
        while handle.tell() < length:
            header = handle.read(8)
            if len(header) != 8:
                raise ValueError("Truncated GLB chunk header")
            size, tag = struct.unpack("<I4s", header)
            if size % 4 or size > length - handle.tell():
                raise ValueError("Misaligned or truncated GLB chunk")
            if tag == b"JSON" and chunk == 0:
                doc = json.loads(handle.read(size))
            else:
                if chunk == 0 or tag == b"JSON" or (tag == b"BIN\0" and chunk != 1):
                    raise ValueError("Invalid GLB chunk order")
                if tag == b"BIN\0":
                    binary = handle, handle.tell(), size
                handle.seek(size, 1)  # Preserve opaque chunks without interpreting them.
            chunk += 1
    else:
        raise ValueError("Expected .gltf or .glb")
    if not isinstance(doc, dict) or doc.get("asset", {}).get("version") != "2.0":
        raise ValueError("Expected glTF 2.0")
    return doc, binary


@contextmanager
def open_asset(path, *, external=True):
    """Keep a GLB and any lazy external resource handles open only for this operation."""
    source = Path(path)
    with ExitStack() as stack:
        handle = stack.enter_context(source.open("rb"))
        doc, binary = _container(source, handle)
        yield Asset(doc, binary, stack, source.parent.resolve() if external else None)


class Asset:
    def __init__(self, doc, binary, stack, directory):
        self.doc = doc
        self.binary = binary
        self.stack = stack
        self.directory = directory
        self.buffers = {}
        self.accessors = {}
        self.decoded = {}
        self.decode_budget = 256 * 1024 * 1024
        self.draco = None
        self.draco_meshes = {}

    def buffer(self, index):
        spec = item(self.doc, "buffers", index)
        if index not in self.buffers:
            uri = spec.get("uri")
            length = _uint(spec.get("byteLength"), "buffer length", 1)
            if uri is None:
                if index != 0 or not self.binary:
                    raise ValueError("Missing GLB binary chunk")
                handle, origin, size = self.binary
                if size - length > 3:
                    raise ValueError("Excess GLB binary padding")
            else:
                origin = 0
                if uri.startswith("data:"):
                    header, sep, encoded = uri.partition(",")
                    if not sep:
                        raise ValueError("Expected a data URI payload")
                    data = unquote_to_bytes(encoded)
                    if header.lower().endswith(";base64"):
                        data = base64.b64decode(data, validate=True)
                    handle, size = BytesIO(data), len(data)
                else:
                    path = local_resource(self.directory, uri)
                    handle = self.stack.enter_context(path.open("rb"))
                    size = handle.seek(0, 2)
            if size < length:
                raise ValueError(f"Truncated buffers[{index}]")
            self.buffers[index] = handle, origin, length
        return self.buffers[index]

    def view_buffer(self, index, view, base, length):
        extensions = view.get("extensions", {})
        codecs = set(extensions) & {"EXT_meshopt_compression", "KHR_meshopt_compression"}
        if not codecs:
            return self.buffer(view.get("buffer"))
        if len(codecs) > 1:
            raise ValueError("Conflicting compression extensions")
        if index not in self.decoded:
            from io_scene_gltf2.io.imp.gltf2_io_binary_meshopt import MeshoptDecoder

            descriptor = item(self.doc, "buffers", view.get("buffer"))
            if base + length > _uint(descriptor.get("byteLength"), "decoded buffer size", 1):
                raise ValueError("Decoded view exceeds logical buffer")
            codec = codecs.pop()
            ext = extensions[codec]
            if codec == "EXT_meshopt_compression" and ext.get("filter") == "COLOR":
                raise ValueError("COLOR filter requires KHR_meshopt_compression")
            if "byteStride" in view and view["byteStride"] != ext["byteStride"]:
                raise ValueError("Inconsistent decoded buffer view stride")
            handle, origin, size = self.buffer(ext["buffer"])
            offset = _uint(ext.get("byteOffset", 0), "compressed offset")
            n = _uint(ext["byteLength"], "compressed length", 1)
            if offset + n > size or max(n, length) > self.decode_budget:
                raise ValueError("Compressed range out of bounds or exceeds 256 MiB decode budget")
            self.decode_budget -= length
            handle.seek(origin + offset)
            data = MeshoptDecoder.decode(self, ext, handle.read(n), length)
            self.decoded[index] = BytesIO(data)
        # Translate offsets in the logical fallback buffer to this decoded range.
        return self.decoded[index], -base, base + length

    def _draco_bindings(self):
        bindings = {}
        for mesh in self.doc.get("meshes", []):
            for primitive in mesh["primitives"]:
                draco = primitive.get("extensions", {}).get("KHR_draco_mesh_compression")
                if draco is None:
                    continue
                view = _uint(draco.get("bufferView"), "Draco bufferView")
                attrs = draco.get("attributes")
                if not isinstance(attrs, dict) or not attrs or not attrs.keys() <= primitive["attributes"].keys():
                    raise ValueError("Invalid Draco attribute mapping")
                refs = [(primitive["attributes"][key], _uint(value, "Draco attribute ID"))
                        for key, value in attrs.items()]
                if "indices" in primitive:
                    refs.append((primitive["indices"], None))
                for index, attribute in refs:
                    _uint(index, "Draco accessor")
                    # Exporters may intern identical accessor descriptors even
                    # when each primitive stores its rows in a different stream.
                    binding = (view, attribute, _uint(primitive.get("mode", 4), "primitive mode"))
                    if bindings.setdefault(index, {}).setdefault(id(primitive), binding) != binding:
                        raise ValueError(f"Conflicting Draco bindings for accessor {index}")
        return bindings

    def accessor(self, index, primitive=None):
        _uint(index, "accessor")
        if self.draco is None:
            self.draco = self._draco_bindings()
        choices = self.draco.get(index, {})
        binding = choices.get(id(primitive))
        if primitive is None and choices:
            streams = set(choices.values())
            if len(streams) != 1:
                raise ValueError(f"Accessor {index} has multiple Draco streams; supply mesh and primitive")
            binding, = streams
        key = index, binding
        if key not in self.accessors:
            self.accessors[key] = Accessor(self, index, binding)
        return self.accessors[key]


class _Stream:
    """Array of scalar, vector or column-major matrix elements in one buffer view."""

    def __init__(self, asset, spec, count, dtype, shape, *, sparse=False):
        view = item(asset.doc, "bufferViews", spec.get("bufferView"))
        if sparse and ("target" in view or "byteStride" in view):
            raise ValueError("Sparse buffer views cannot have target or byteStride")
        base = _uint(view.get("byteOffset", 0), "view offset")
        length = _uint(view.get("byteLength"), "view length", 1)
        handle, origin, size = asset.view_buffer(spec["bufferView"], view, base, length)
        offset = _uint(spec.get("byteOffset", 0), "accessor offset")
        columns, rows = shape
        width = rows * dtype.itemsize
        # Matrix columns start on four-byte boundaries, even for u8 and u16.
        # Padding after the last column of the final element may be omitted.
        column = (width + 3) & ~3 if columns > 1 else width
        element = column * columns
        self.used = element - column + width
        self.stride = _uint(view.get("byteStride", element), "stride", element)
        if "byteStride" in view and (self.stride % 4 or self.stride > 252):
            raise ValueError("Invalid buffer view stride")
        if offset % dtype.itemsize or (base + offset) % (4 if columns > 1 else dtype.itemsize):
            raise ValueError("Misaligned accessor offset")
        if base + length > size or offset + (count - 1) * self.stride + self.used > length:
            raise ValueError("Accessor exceeds declared buffer bounds")
        self.handle = handle
        self.origin = origin + base + offset
        self.shape = shape
        self.dtype = dtype
        self.strides = (self.stride, column, dtype.itemsize)

    def read(self, start, count):
        self.handle.seek(self.origin + start * self.stride)
        size = (count - 1) * self.stride + self.used
        blob = self.handle.read(size)
        if len(blob) != size:
            raise ValueError("Truncated accessor stream")
        values = np.ndarray((count, *self.shape), self.dtype, buffer=blob, strides=self.strides)
        return values.reshape(count, -1)


class Accessor:
    """Decode only the requested rows. Sparse indices are checked once per accessor."""

    def __init__(self, asset, index, draco_binding=None):
        spec = item(asset.doc, "accessors", index)
        self.kind = spec.get("type")
        self.component = spec.get("componentType")
        self.count = _uint(spec.get("count"), "accessor count", 1)
        self.normalized = spec.get("normalized", False)
        if self.kind not in _SHAPES or self.component not in _COMPONENTS:
            raise ValueError(f"Unknown accessor layout at accessors[{index}]")
        if type(self.normalized) is not bool or (self.normalized and self.component in (5125, 5126)):
            raise ValueError("Invalid normalized accessor")
        self.dtype = np.dtype(_COMPONENTS[self.component])
        shape = _SHAPES[self.kind]
        self.width = shape[0] * shape[1]
        self.base = None
        if draco_binding is not None:
            from .gltf_draco import DracoStream

            self.base = DracoStream(asset, self, draco_binding)
        elif "bufferView" in spec:
            self.base = _Stream(asset, spec, self.count, self.dtype, shape)
        elif "byteOffset" in spec:
            raise ValueError("Accessor offset needs a buffer view")
        self.indices = None
        if "sparse" in spec:
            sparse = spec["sparse"]
            n = _uint(sparse.get("count"), "sparse count", 1)
            indices = sparse["indices"]
            code = indices["componentType"]
            if n > self.count or code not in (5121, 5123, 5125):
                raise ValueError("Invalid sparse count or index component type")
            stream = _Stream(asset, indices, n, np.dtype(_COMPONENTS[code]), (1, 1), sparse=True)
            self.indices = stream.read(0, n).ravel()
            if self.indices[-1] >= self.count or np.any(self.indices[1:] <= self.indices[:-1]):
                raise ValueError("Sparse indices must be strictly increasing and in range")
            self.values = _Stream(asset, sparse["values"], n, self.dtype, shape, sparse=True)

    def read(self, start, count, *, raw=False, allow_nonfinite=False):
        if not 0 <= start < start + count <= self.count:
            raise ValueError("Requested range is outside accessor bounds")
        if self.base:
            data = self.base.read(start, count)
        else:
            data = np.zeros((count, self.width), self.dtype)
        if self.indices is not None:
            a, b = np.searchsorted(self.indices, [start, start + count])
            if a < b:
                data = data.copy()
                data[self.indices[a:b].astype(np.int64) - start] = self.values.read(int(a), int(b - a))
        if self.normalized and not raw:
            return np.maximum(data / np.iinfo(self.dtype).max, -1)
        if self.dtype.kind == "f" and not allow_nonfinite and not np.isfinite(data).all():
            raise ValueError("Accessor contains non-finite values")
        return data

    def chunks(self):
        step = 65536 // (self.base.stride if self.base else self.width * self.dtype.itemsize)
        for start in range(0, self.count, step):
            yield self.read(start, min(step, self.count - start))


def triangle_chunks(asset, primitive, vertex_count):
    """Yield checked triangle lists, at most 8192 triangles per temporary array."""
    if primitive.get("mode", 4) != 4:
        raise ValueError("Expected TRIANGLES")
    indices = asset.accessor(primitive["indices"], primitive) if "indices" in primitive else None
    if indices and (indices.kind != "SCALAR" or indices.normalized or indices.component not in (5121, 5123, 5125)):
        raise ValueError("Expected unsigned triangle indices")
    count = indices.count if indices else vertex_count
    if count % 3:
        raise ValueError("Incomplete triangle list")
    for start in range(0, count, 3 * 8192):
        size = min(3 * 8192, count - start)
        if indices:
            values = indices.read(start, size, raw=True)
            maximum = values.max()
            if maximum >= vertex_count or maximum == np.iinfo(indices.dtype).max:
                raise ValueError("Triangle index out of range or reserved for primitive restart")
        else:
            values = np.arange(start, start + size)
        yield values.reshape(-1, 3)


def read_accessor(filepath, index, *, start=0, limit=64, raw=False, mesh=None, primitive=None):
    """Return rows in file order. Matrix rows here are flattened column-major elements."""
    _uint(start, "start")
    if not 1 <= _uint(limit, "limit") <= 1024:
        raise ValueError("Read between 1 and 1024 elements at a time")
    with open_asset(filepath) as asset:
        if (mesh is None) != (primitive is None):
            raise ValueError("Supply both mesh and primitive or neither")
        scope = None
        if mesh is not None:
            scope = item(item(asset.doc, "meshes", mesh), "primitives", primitive)
            if index != scope.get("indices") and index not in scope["attributes"].values():
                raise ValueError("Selected primitive does not reference this index or attribute accessor")
        accessor = asset.accessor(index, scope)
        end = min(start + limit, accessor.count)
        values = accessor.read(start, end - start, raw=raw)
        return {
            "index": index, "type": accessor.kind, "componentType": accessor.component,
            "count": accessor.count, "normalized": accessor.normalized, "raw": raw,
            "start": start, "next": end if end < accessor.count else None, "values": values.tolist(),
        }


class FloatStreams:
    """Append named groups of aligned float streams without disturbing existing resources."""

    def __init__(self, document):
        self.buffers = document.setdefault("buffers", [])
        self.views = document.setdefault("bufferViews", [])
        self.accessors = document.setdefault("accessors", [])
        self.blob = bytearray()

    def add(self, values, *, time=False):
        data = np.asarray(values, dtype="<f4")
        count, width = data.shape
        if not count or not 1 <= width <= 4 or not np.isfinite(data).all():
            raise ValueError("Expected finite glTF scalar or vector elements")
        spec = {"type": "SCALAR" if width == 1 else f"VEC{width}", "componentType": 5126,
                "count": count, "bufferView": len(self.views)}
        if time:
            spec.update(min=data[0].tolist(), max=data[-1].tolist())
        self.views.append({"buffer": len(self.buffers), "byteOffset": len(self.blob), "byteLength": data.nbytes})
        self.blob.extend(data.tobytes())
        self.accessors.append(spec)
        return len(self.accessors) - 1

    def finish(self):
        self.buffers.append({"byteLength": len(self.blob), "uri": "data:application/octet-stream;base64," +
                             base64.b64encode(self.blob).decode()})


def expand_sparse(asset):
    """Give sparse streams their own dense views without rewriting shared or opaque payloads."""
    doc = asset.doc
    vertices = set()
    for mesh in doc.get("meshes", []):
        for primitive in mesh["primitives"]:
            for attrs in [primitive["attributes"], *primitive.get("targets", [])]:
                vertices.update(attrs.values())
    expanded = []
    total = 0
    for index, spec in enumerate(doc.get("accessors", [])):
        if "sparse" not in spec:
            continue
        sparse = spec["sparse"]
        if any("extras" in obj or "extensions" in obj for obj in (sparse, sparse["indices"], sparse["values"])):
            raise ValueError("Cannot discard metadata on a sparse layout")
        reader = asset.accessor(index)
        columns, rows = _SHAPES[reader.kind]
        width = rows * reader.dtype.itemsize
        pitch = (width + 3) & ~3 if columns > 1 or index in vertices else width
        size = reader.count * columns * pitch
        total += size
        if total > 32 * 1024 * 1024:
            raise ValueError("Dense compatibility buffers would exceed 32 MiB")
        data = reader.read(0, reader.count, raw=True)
        if pitch != width:
            packed = np.zeros((reader.count, columns, pitch), np.uint8)
            packed[:, :, :width] = data.view(np.uint8).reshape(reader.count, columns, width)
            data = packed
        view = {"buffer": len(doc["buffers"]), "byteLength": size}
        if index in vertices:
            view["target"] = 34962
            if columns == 1 and pitch != width:
                view["byteStride"] = pitch
        uri = "data:application/octet-stream;base64," + base64.b64encode(data.tobytes()).decode()
        doc["buffers"].append({"uri": uri, "byteLength": size})
        del spec["sparse"]
        spec.pop("byteOffset", None)
        spec["bufferView"] = len(doc["bufferViews"])
        doc["bufferViews"].append(view)
        expanded.append(index)
    if not expanded:
        raise ValueError("No sparse accessors to expand")
    return expanded
