# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a payload-based USD stage and matching runtime cells from paired assets.

Static GLB prototypes contribute one tight prototype-space AABB. Each instance
box is the image of that AABB's eight corners under uniform scale, yaw about
+Y, then translation, matching the cell's USD xform ops. The corner transform
is conservative once a placement rotates the box. Cells store the union, so a
mesh can extend into neighbouring cells. Animated, skinned, and otherwise
unmeasurable prototypes stay resident instead of publishing a box that would
cull them.
"""

from collections import defaultdict
import base64
import binascii
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import tempfile

from . import export, gltf_document


_JSON_CHUNK = 0x4E4F534A
_BIN_CHUNK = 0x004E4942
_WINDOW_BYTES = 65536
_COMPONENT_SIZE = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
_COMPONENT_CODE = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_IDENTITY = (
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)


class _Unknown(Exception):
    def __init__(self, reason):
        self.reason = reason


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _stage(path, name):
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/" + name).GetPrim())
    return stage


def _assets(root, prototypes):
    from pxr import Usd, UsdGeom

    assets = {}
    for name, pair in prototypes.items():
        asset = {}
        for ext in ("glb", "usdz"):
            path = Path(pair[ext])
            if path.suffix.lower() != "." + ext:
                raise ValueError(f"Expected a .{ext} file for {name}")
            digest = export._sha256_file(path)
            dest = root / f"{digest}.{ext}"
            if not dest.exists():
                shutil.copyfile(path, dest)
                if export._sha256_file(dest) != digest:
                    raise ValueError(f"Asset changed while copying: {name}")
            asset[ext] = dest.name
        doc = gltf_document._read(root / asset["glb"])
        for key in ("images", "buffers"):
            if any("uri" in entry and not entry["uri"].startswith("data:") for entry in doc.get(key, [])):
                raise ValueError(f"{name}: external {key} are not portable in a world package")
        stage = Usd.Stage.Open(str(root / asset["usdz"]))
        if (not stage.GetDefaultPrim() or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.y
                or UsdGeom.GetStageMetersPerUnit(stage) != 1):
            raise ValueError(f"{name}: USDZ needs a default prim and Y-up metre coordinates")
        assets[name] = asset
    return assets


def _write_cell(path, entries, assets):
    from pxr import Gf, UsdGeom

    stage = _stage(path, "Cell")
    for item in entries:
        # Instance ID stays independent of array order and USD identifier restrictions.
        name = "i_" + item["id"].encode().hex()
        placement = UsdGeom.Xform.Define(stage, "/Cell/" + name)
        placement.GetPrim().SetCustomDataByKey("blinder:id", item["id"])
        placement.AddTranslateOp().Set(Gf.Vec3d(*item["position"]))
        placement.AddRotateYOp().Set(item.get("yaw_degrees", 0))
        placement.AddScaleOp().Set(Gf.Vec3f(item.get("scale", 1)))
        child = stage.OverridePrim(placement.GetPath().AppendChild("Asset"))
        child.GetReferences().AddReference("./" + assets[item["prototype"]]["usdz"])
        child.SetInstanceable(True)
        if not child.IsInstance():
            raise ValueError(f"Could not instantiate {item['id']}")
    stage.GetRootLayer().Save()


def _reuse(previous, path, key):
    if previous is None:
        return False
    entry = previous["index"].get(key)
    if not entry:
        return False
    source = previous["root"] / path.name
    if not source.is_file() or export._sha256_file(source) != entry["usd_sha256"]:
        return False
    shutil.copyfile(source, path)
    return True


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _point3(value):
    return isinstance(value, (list, tuple)) and len(value) == 3 and all(_finite_number(item) for item in value)


def _mul(left, right):
    return tuple(
        tuple(
            left[row][0] * right[0][col] + left[row][1] * right[1][col]
            + left[row][2] * right[2][col] + left[row][3] * right[3][col]
            for col in range(4)
        )
        for row in range(4)
    )


def _apply(matrix, x, y, z):
    return (
        matrix[0][0] * x + matrix[0][1] * y + matrix[0][2] * z + matrix[0][3],
        matrix[1][0] * x + matrix[1][1] * y + matrix[1][2] * z + matrix[1][3],
        matrix[2][0] * x + matrix[2][1] * y + matrix[2][2] * z + matrix[2][3],
    )


def _translation(offset):
    return (
        (1.0, 0.0, 0.0, float(offset[0])),
        (0.0, 1.0, 0.0, float(offset[1])),
        (0.0, 0.0, 1.0, float(offset[2])),
        (0.0, 0.0, 0.0, 1.0),
    )


def _scale(factor):
    return (
        (float(factor[0]), 0.0, 0.0, 0.0),
        (0.0, float(factor[1]), 0.0, 0.0),
        (0.0, 0.0, float(factor[2]), 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def _rotation(quaternion):
    x, y, z, w = (float(part) for part in quaternion)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return (
        (1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy), 0.0),
        (2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx), 0.0),
        (2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy), 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def _vec(value, size):
    return (
        isinstance(value, (list, tuple)) and len(value) == size
        and all(_finite_number(item) for item in value)
    )


def _node_matrix(node):
    if "matrix" in node:
        values = node["matrix"]
        if not _vec(values, 16):
            raise _Unknown("unreadable")
        # glTF matrices are column-major.
        return tuple(tuple(float(values[row + 4 * col]) for col in range(4)) for row in range(4))
    translation = node.get("translation", (0.0, 0.0, 0.0))
    rotation = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    scale = node.get("scale", (1.0, 1.0, 1.0))
    if not (_vec(translation, 3) and _vec(rotation, 4) and _vec(scale, 3)):
        raise _Unknown("unreadable")
    return _mul(_translation(translation), _mul(_rotation(rotation), _scale(scale)))


def _document_blocker(document):
    required = document.get("extensionsRequired") or []
    if not isinstance(required, list):
        return "unreadable"
    if "EXT_mesh_gpu_instancing" in required:
        return "instancing"
    if "KHR_draco_mesh_compression" in required or "EXT_meshopt_compression" in required:
        return "compression"
    animations = document.get("animations") or []
    if not isinstance(animations, list):
        return "unreadable"
    if animations:
        return "animation"
    skins = document.get("skins") or []
    if not isinstance(skins, list):
        return "unreadable"
    if skins:
        return "skin"
    return None


def _scene_roots(document):
    scenes = document.get("scenes") or []
    index = document.get("scene", 0)
    if not isinstance(scenes, list) or not isinstance(index, int) or not 0 <= index < len(scenes):
        raise _Unknown("unreadable")
    scene = scenes[index]
    if not isinstance(scene, dict):
        raise _Unknown("unreadable")
    roots = scene.get("nodes") or []
    if not isinstance(roots, list):
        raise _Unknown("unreadable")
    return roots


def _position_accessor(document, index):
    accessors = document.get("accessors") or []
    if not isinstance(accessors, list) or not isinstance(index, int) or not 0 <= index < len(accessors):
        raise _Unknown("unreadable")
    accessor = accessors[index]
    if not isinstance(accessor, dict) or accessor.get("type") != "VEC3":
        raise _Unknown("unreadable")
    if accessor.get("sparse") is not None:
        raise _Unknown("sparse")
    if accessor.get("componentType") not in _COMPONENT_SIZE:
        raise _Unknown("unreadable")
    count = accessor.get("count")
    if not isinstance(count, int) or count < 0:
        raise _Unknown("unreadable")
    view_index = accessor.get("bufferView")
    views = document.get("bufferViews") or []
    if not isinstance(views, list) or not isinstance(view_index, int) or not 0 <= view_index < len(views):
        raise _Unknown("unreadable")
    view = views[view_index]
    if not isinstance(view, dict):
        raise _Unknown("unreadable")
    extensions = view.get("extensions") or {}
    if isinstance(extensions, dict) and "EXT_meshopt_compression" in extensions:
        raise _Unknown("compression")
    return accessor


def _mesh_draws(document, meshes, index, world):
    if not isinstance(index, int) or not 0 <= index < len(meshes):
        raise _Unknown("unreadable")
    mesh = meshes[index]
    if not isinstance(mesh, dict):
        raise _Unknown("unreadable")
    if mesh.get("weights"):
        raise _Unknown("morph")
    primitives = mesh.get("primitives") or []
    if not isinstance(primitives, list):
        raise _Unknown("unreadable")
    draws = []
    for primitive in primitives:
        if not isinstance(primitive, dict):
            raise _Unknown("unreadable")
        if primitive.get("targets"):
            raise _Unknown("morph")
        extensions = primitive.get("extensions") or {}
        if isinstance(extensions, dict) and (
            "KHR_draco_mesh_compression" in extensions or "EXT_meshopt_compression" in extensions
        ):
            raise _Unknown("compression")
        attributes = primitive.get("attributes") or {}
        if not isinstance(attributes, dict) or "POSITION" not in attributes:
            continue
        _position_accessor(document, attributes["POSITION"])
        draws.append((world, attributes["POSITION"]))
    return draws


def _scene_draws(document):
    nodes = document.get("nodes") or []
    meshes = document.get("meshes") or []
    if not isinstance(nodes, list) or not isinstance(meshes, list):
        raise _Unknown("unreadable")
    draws = []
    stack = set()

    def walk(index, parent):
        if not isinstance(index, int) or not 0 <= index < len(nodes) or index in stack:
            raise _Unknown("unreadable")
        node = nodes[index]
        if not isinstance(node, dict):
            raise _Unknown("unreadable")
        if "skin" in node:
            raise _Unknown("skin")
        extensions = node.get("extensions") or {}
        if isinstance(extensions, dict) and "EXT_mesh_gpu_instancing" in extensions:
            raise _Unknown("instancing")
        world = _mul(parent, _node_matrix(node))
        if "mesh" in node:
            draws.extend(_mesh_draws(document, meshes, node["mesh"], world))
        children = node.get("children") or []
        if not isinstance(children, list):
            raise _Unknown("unreadable")
        stack.add(index)
        for child in children:
            walk(child, world)
        stack.remove(index)

    for root in _scene_roots(document):
        walk(root, _IDENTITY)
    return draws


def _glb_parts(path):
    with open(path, "rb") as handle:
        header = handle.read(12)
        if len(header) < 12 or header[:4] != b"glTF":
            raise _Unknown("unreadable")
        _, version, total = struct.unpack("<4sII", header)
        if version != 2:
            raise _Unknown("unreadable")
        document = None
        bin_offset = None
        bin_length = 0
        while handle.tell() + 8 <= total:
            chunk_header = handle.read(8)
            if len(chunk_header) < 8:
                break
            length, chunk_type = struct.unpack("<II", chunk_header)
            start = handle.tell()
            if chunk_type == _JSON_CHUNK and document is None:
                document = json.loads(handle.read(length))
            elif chunk_type == _BIN_CHUNK and bin_offset is None:
                bin_offset = start
                bin_length = length
                handle.seek(length, 1)
            else:
                handle.seek(length, 1)
    if not isinstance(document, dict):
        raise _Unknown("unreadable")
    return document, bin_offset, bin_length


def _decode_data_uri(uri):
    header, _, payload = uri.partition(",")
    if not header.startswith("data:") or ";base64" not in header:
        raise _Unknown("unreadable")
    try:
        return base64.b64decode(payload, validate=False)
    except (ValueError, binascii.Error) as exc:
        raise _Unknown("unreadable") from exc


class _FileSpan:
    def __init__(self, handle, origin, length):
        self.handle = handle
        self.origin = origin
        self.length = length

    def read(self, start, size):
        if start < 0 or size < 0 or start + size > self.length:
            raise _Unknown("unreadable")
        self.handle.seek(self.origin + start)
        data = self.handle.read(size)
        if len(data) != size:
            raise _Unknown("unreadable")
        return data


class _MemorySpan:
    def __init__(self, data):
        self.data = data
        self.length = len(data)

    def read(self, start, size):
        if start < 0 or size < 0 or start + size > self.length:
            raise _Unknown("unreadable")
        return self.data[start:start + size]


class _Buffers:
    """Stream position bytes. GLB BIN ranges stay on disk; one data URI is decoded at a time."""

    def __init__(self, handle, document, bin_offset, bin_length):
        self.handle = handle
        self.document = document
        self.bin_offset = bin_offset
        self.bin_length = bin_length
        self._uri = None
        self._uri_index = None

    def span(self, index):
        buffers = self.document.get("buffers") or []
        if not isinstance(buffers, list) or not isinstance(index, int) or not 0 <= index < len(buffers):
            raise _Unknown("unreadable")
        buffer = buffers[index]
        if not isinstance(buffer, dict):
            raise _Unknown("unreadable")
        length = buffer.get("byteLength")
        if not isinstance(length, int) or length < 0:
            raise _Unknown("unreadable")
        uri = buffer.get("uri")
        if uri is None:
            if index != 0 or self.bin_offset is None or length > self.bin_length:
                raise _Unknown("unreadable")
            return _FileSpan(self.handle, self.bin_offset, length)
        if not isinstance(uri, str) or not uri.startswith("data:"):
            raise _Unknown("unreadable")
        if self._uri_index != index:
            self._uri = _decode_data_uri(uri)
            self._uri_index = index
        if length > len(self._uri):
            raise _Unknown("unreadable")
        return _MemorySpan(self._uri[:length])


def _normalize(component_type, value):
    if component_type == 5120:
        return max(value / 127.0, -1.0)
    if component_type == 5122:
        return max(value / 32767.0, -1.0)
    if component_type == 5121:
        return value / 255.0
    if component_type == 5123:
        return value / 65535.0
    if component_type == 5125:
        return value / 4294967295.0
    raise _Unknown("unreadable")


def _iter_vec3(span, start, count, component_type, stride, normalized):
    if count == 0:
        return
    element = _COMPONENT_SIZE[component_type] * 3
    unpack = struct.Struct("<" + (_COMPONENT_CODE[component_type] * 3))
    step = max(1, _WINDOW_BYTES // stride)
    index = 0
    while index < count:
        take = min(step, count - index)
        blob = span.read(start + index * stride, (take - 1) * stride + element)
        for item in range(take):
            raw = unpack.unpack_from(blob, item * stride)
            if component_type == 5126:
                values = raw
            elif normalized:
                values = tuple(_normalize(component_type, part) for part in raw)
            else:
                values = tuple(float(part) for part in raw)
            if not all(math.isfinite(part) for part in values):
                raise _Unknown("unreadable")
            yield values
        index += take


def _accessor_vectors(buffers, accessor_index):
    accessor = _position_accessor(buffers.document, accessor_index)
    view_index = accessor["bufferView"]
    view = buffers.document["bufferViews"][view_index]
    buffer_index = view.get("buffer")
    view_offset = view.get("byteOffset", 0)
    view_length = view.get("byteLength")
    accessor_offset = accessor.get("byteOffset", 0)
    if not all(isinstance(value, int) and value >= 0 for value in (view_offset, view_length, accessor_offset)):
        raise _Unknown("unreadable")
    element = _COMPONENT_SIZE[accessor["componentType"]] * 3
    stride = view["byteStride"] if "byteStride" in view else element
    if not isinstance(stride, int) or stride < element:
        raise _Unknown("unreadable")
    count = accessor["count"]
    start = view_offset + accessor_offset
    end = start if count == 0 else start + (count - 1) * stride + element
    if end > view_offset + view_length:
        raise _Unknown("unreadable")
    span = buffers.span(buffer_index)
    if end > span.length:
        raise _Unknown("unreadable")
    return _iter_vec3(
        span, start, count, accessor["componentType"], stride, bool(accessor.get("normalized", False)),
    )


def _fresh_box():
    return [[math.inf, math.inf, math.inf], [-math.inf, -math.inf, -math.inf], 0]


def _add_box(box, x, y, z):
    low, high, count = box
    if x < low[0]:
        low[0] = x
    if y < low[1]:
        low[1] = y
    if z < low[2]:
        low[2] = z
    if x > high[0]:
        high[0] = x
    if y > high[1]:
        high[1] = y
    if z > high[2]:
        high[2] = z
    box[2] = count + 1


def _box_lists(box):
    if box[2] <= 0:
        return None
    return [float(value) for value in box[0]], [float(value) for value in box[1]]


def _place(x, y, z, item):
    # Match USD xform order: scale, then yaw about +Y, then translation.
    scale = float(item.get("scale", 1))
    yaw = math.radians(float(item.get("yaw_degrees", 0)))
    position = item["position"]
    x *= scale
    y *= scale
    z *= scale
    cosine = math.cos(yaw)
    sine = math.sin(yaw)
    return (
        cosine * x + sine * z + float(position[0]),
        y + float(position[1]),
        -sine * x + cosine * z + float(position[2]),
    )


def _blank_record(reason, cache_hit):
    return {"known": False, "reason": reason, "min": None, "max": None, "cache_hit": cache_hit}


def _measure_file(path):
    """Tight prototype-space AABB. Placements are applied later, to the eight corners."""
    try:
        document, bin_offset, bin_length = _glb_parts(path)
        blocker = _document_blocker(document)
        if blocker:
            raise _Unknown(blocker)
        draws = _scene_draws(document)
        if not draws:
            raise _Unknown("empty")
        prototype = _fresh_box()
        with open(path, "rb") as handle:
            buffers = _Buffers(handle, document, bin_offset, bin_length)
            for matrix, accessor_index in draws:
                for x, y, z in _accessor_vectors(buffers, accessor_index):
                    px, py, pz = _apply(matrix, x, y, z)
                    if not all(math.isfinite(value) for value in (px, py, pz)):
                        raise _Unknown("unreadable")
                    _add_box(prototype, px, py, pz)
        bounds = _box_lists(prototype)
        if bounds is None:
            raise _Unknown("empty")
        return {
            "known": True, "reason": None, "min": bounds[0], "max": bounds[1], "cache_hit": False,
        }
    except _Unknown as exc:
        return _blank_record(exc.reason, False)
    except (OSError, UnicodeError, json.JSONDecodeError, struct.error, ValueError):
        return _blank_record("unreadable", False)


def _placed_bounds(low, high, item):
    box = _fresh_box()
    for x in (low[0], high[0]):
        for y in (low[1], high[1]):
            for z in (low[2], high[2]):
                _add_box(box, *_place(x, y, z, item))
    return _box_lists(box)


def _bind_instances(record, placements):
    if not record["known"]:
        record["instances"] = {
            item["id"]: {"known": False, "reason": record["reason"], "min": None, "max": None}
            for item in placements
        }
        return record
    instances = {}
    for item in placements:
        low, high = _placed_bounds(record["min"], record["max"], item)
        instances[item["id"]] = {"known": True, "reason": None, "min": low, "max": high}
    record["instances"] = instances
    return record


def _cache_body(digest, record):
    body = {
        "version": 1,
        "glb_sha256": digest,
        "known": bool(record["known"]),
        "reason": record["reason"],
    }
    if record["known"]:
        body["min"] = record["min"]
        body["max"] = record["max"]
    return body


def _write_cache(root, digest, record):
    body = _cache_body(digest, record)
    payload = dict(body)
    payload["signature"] = hashlib.sha256(_canonical(body)).hexdigest()
    (root / f"{digest}.bounds.json").write_bytes(_canonical(payload))


def _read_cache(root, digest):
    if root is None:
        return None
    path = root / f"{digest}.bounds.json"
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(record, dict) or not isinstance(record.get("signature"), str):
            return None
        body = {key: value for key, value in record.items() if key != "signature"}
        if record["signature"] != hashlib.sha256(_canonical(body)).hexdigest():
            return None
        if body.get("version") != 1 or body.get("glb_sha256") != digest:
            return None
        if body.get("known") is True:
            if not _point3(body.get("min")) or not _point3(body.get("max")):
                return None
            if any(body["min"][i] > body["max"][i] for i in range(3)):
                return None
            return body
        if body.get("known") is False and isinstance(body.get("reason"), str) and body["reason"]:
            return body
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return None


def _measure_prototypes(root, assets, instances, previous):
    grouped = defaultdict(list)
    for item in instances:
        grouped[item["prototype"]].append(item)
    measured = {}
    cached = 0
    previous_root = None if previous is None else previous["root"]
    for name, asset in assets.items():
        digest = asset["glb"][: -len(".glb")]
        placements = grouped.get(name, [])
        cache = _read_cache(previous_root, digest)
        if cache is not None and cache.get("known") is False:
            record = _blank_record(cache["reason"], True)
            cached += 1
        elif cache is not None and cache.get("known") is True:
            # The signed local box is enough. Do not read the GLB vertices again.
            record = {
                "known": True,
                "reason": None,
                "min": [float(value) for value in cache["min"]],
                "max": [float(value) for value in cache["max"]],
                "cache_hit": True,
            }
            cached += 1
        else:
            record = _measure_file(root / asset["glb"])
        _bind_instances(record, placements)
        _write_cache(root, digest, record)
        measured[name] = record
    return measured, cached


def _union(bounds, low, high):
    if bounds is None:
        return [list(low), list(high)]
    return [
        [min(bounds[0][axis], low[axis]) for axis in range(3)],
        [max(bounds[1][axis], high[axis]) for axis in range(3)],
    ]


def _cell_bounds(entries, measured):
    resident = False
    union = None
    rows = []
    for item in entries:
        info = measured[item["prototype"]]["instances"][item["id"]]
        row = {"id": item["id"], "known": info["known"]}
        if not info["known"]:
            resident = True
            row["reason"] = info["reason"]
        else:
            row["min"] = info["min"]
            row["max"] = info["max"]
            union = _union(union, info["min"], info["max"])
        rows.append(row)
    payload = {"always_resident": resident, "instances": rows}
    if resident or union is None:
        payload["always_resident"] = True
        payload["min"] = None
        payload["max"] = None
    else:
        payload["min"] = union[0]
        payload["max"] = union[1]
    return payload


def _load_manifest(world_dir):
    root = Path(world_dir)
    try:
        manifest = json.loads((root / "world.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Damaged world cache") from exc
    if not isinstance(manifest, dict) or "version" not in manifest or not isinstance(manifest.get("cells"), list):
        raise ValueError("Damaged world cache")
    if manifest["version"] != 1:
        raise ValueError("Incompatible world version")
    for entry in manifest["cells"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("key"), str):
            raise ValueError("Damaged world cache")
    return root, manifest


def _trusted_cell(root, entry):
    runtime_name = entry.get("runtime")
    usd_name = entry.get("usd")
    digest = entry.get("usd_sha256")
    if not isinstance(runtime_name, str) or not isinstance(usd_name, str) or not isinstance(digest, str):
        return False
    runtime = root / runtime_name
    usd = root / usd_name
    if not runtime.is_file() or not usd.is_file():
        return False
    return export._sha256_file(runtime) == entry["key"] and export._sha256_file(usd) == digest


def _usable_bounds(bounds):
    if not isinstance(bounds, dict) or not _point3(bounds.get("min")) or not _point3(bounds.get("max")):
        return False
    return all(bounds["min"][axis] <= bounds["max"][axis] for axis in range(3))


def _same_point(left, right):
    return [float(value) for value in left] == [float(value) for value in right]


def _published_bounds(root, entry):
    """Trust the index only when its box matches the hashed runtime payload."""
    if not _trusted_cell(root, entry):
        return None
    try:
        payload = json.loads((root / entry["runtime"]).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("bounds"), dict):
        return None
    hashed = payload["bounds"]
    if "always_resident" not in hashed:
        return None
    resident = bool(hashed.get("always_resident"))
    if resident != bool(entry.get("always_resident")):
        return None
    indexed = entry.get("bounds")
    if resident:
        if indexed is not None:
            return None
        return {"resident": True, "bounds": None}
    if not _usable_bounds(indexed) or not _usable_bounds(hashed):
        return None
    if not _same_point(indexed["min"], hashed["min"]) or not _same_point(indexed["max"], hashed["max"]):
        return None
    return {"resident": False, "bounds": indexed}


def _overlaps(load, bounds):
    return all(
        load[0][axis] <= bounds["max"][axis] and bounds["min"][axis] <= load[1][axis]
        for axis in range(3)
    )


def _load_box(load_aabb):
    if not isinstance(load_aabb, (list, tuple)) or len(load_aabb) != 2:
        raise ValueError("Expected a finite load AABB")
    box = []
    for corner in load_aabb:
        if not _point3(corner):
            raise ValueError("Expected a finite load AABB")
        box.append([float(value) for value in corner])
    if any(box[0][axis] > box[1][axis] for axis in range(3)):
        raise ValueError("Expected a finite load AABB")
    return box


def compile_world(output_dir, prototypes, instances, *, cell_size=32, previous_dir=None):
    """Use Y-up metre coordinates throughout. Partition by X/Z origin, not object extent.

    Runtime JSON and ``world.json`` record per-instance world AABBs and the
    conservative cell union. A signed prototype cache is reused without reading
    vertices. ``bounds_cached`` counts those hits. A damaged previous
    ``world.json`` raises ``ValueError``; a stale cell file is rebuilt.
    """
    from pxr import Usd

    destination = Path(output_dir).absolute()
    if destination.exists():
        raise ValueError("Choose a new output directory")
    if not math.isfinite(cell_size) or cell_size <= 0:
        raise ValueError("Expected positive cell_size in metres")
    previous = None
    if previous_dir:
        old, prior = _load_manifest(previous_dir)
        try:
            index = {entry["key"]: entry for entry in prior["cells"]}
        except (TypeError, KeyError) as exc:
            raise ValueError("Damaged world cache") from exc
        previous = {"root": old, "index": index}
    groups = defaultdict(list)
    seen = set()
    for item in instances:
        if not item["id"] or item["id"] in seen:
            raise ValueError(f"Missing or duplicate instance ID: {item['id']}")
        seen.add(item["id"])
        if item["prototype"] not in prototypes or item.get("scale", 1) <= 0:
            raise ValueError(f"Unknown prototype or invalid scale on {item['id']}")
        x, _, z = item["position"]
        groups[math.floor(x / cell_size), math.floor(z / cell_size)].append(item)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".world-") as tmp:
        root = Path(tmp)
        assets = _assets(root, prototypes)
        measured, bounds_cached = _measure_prototypes(root, assets, instances, previous)
        stage = _stage(root / "world.usda", "World")
        manifest = {"version": 1, "up": "Y", "units": "meters", "cell_size": cell_size, "cells": []}
        reused = 0
        resident = 0
        for coord, entries in sorted(groups.items()):
            entries.sort(key=lambda item: item["id"])
            cell_assets = {item["prototype"]: assets[item["prototype"]] for item in entries}
            bounds = _cell_bounds(entries, measured)
            data = _canonical({
                "version": 1,
                "instances": entries,
                "prototypes": cell_assets,
                "bounds": bounds,
            })
            key = hashlib.sha256(data).hexdigest()
            path = root / (key + ".usda")
            path.with_suffix(".json").write_bytes(data)
            if _reuse(previous, path, key):
                reused += 1
            else:
                _write_cell(path, entries, cell_assets)
            name = ("c_%d_%d" % coord).replace("-", "n")
            prim = stage.OverridePrim("/World/" + name)
            prim.GetPayloads().AddPayload("./" + path.name)
            if bounds["always_resident"]:
                resident += 1
            manifest["cells"].append({
                "coord": coord, "key": key, "count": len(entries), "prim": str(prim.GetPath()),
                "runtime": path.with_suffix(".json").name, "usd": path.name,
                "usd_sha256": export._sha256_file(path),
                "always_resident": bounds["always_resident"],
                "bounds": None if bounds["always_resident"] else {"min": bounds["min"], "max": bounds["max"]},
            })
        stage.GetRootLayer().Save()
        check = Usd.Stage.Open(str(root / "world.usda"))
        actual = [prim.GetCustomDataByKey("blinder:id") for prim in check.Traverse() if prim.GetName().startswith("i_")]
        if sorted(actual) != sorted(seen):
            raise ValueError("Composed USD instance IDs differ from the runtime index")
        (root / "world.json").write_bytes(_canonical(manifest))
        root.rename(destination)
    return {
        "output_dir": str(destination), "cells": len(groups), "reused": reused,
        "instances": len(seen), "prototypes": len(assets),
        "always_resident": resident, "bounds_cached": bounds_cached,
    }


def query_payloads(world_dir, load_aabb, prior_ids=()):
    """Return cell payload ids that overlap ``load_aabb`` and the residency delta.

    Payload ids are the content keys recorded in ``world.json``. Always-resident
    cells (unknown bounds) overlap every finite load box. A cell is stale, and
    kept resident, when its USD or runtime hash disagrees with the index, or
    when the indexed box disagrees with the bounds inside that hashed runtime
    payload. ``load`` and ``unload`` are set differences against ``prior_ids``.
    """
    root, manifest = _load_manifest(world_dir)
    load = _load_box(load_aabb)
    selected = set()
    always = []
    stale = []
    details = {}
    for entry in manifest["cells"]:
        ident = entry["key"]
        published = _published_bounds(root, entry)
        resident = bool(entry.get("always_resident"))
        if published is None:
            stale.append(ident)
            selected.add(ident)
            bounds = None
            if resident:
                always.append(ident)
        elif published["resident"]:
            always.append(ident)
            selected.add(ident)
            bounds = None
        else:
            bounds = published["bounds"]
            if _overlaps(load, bounds):
                selected.add(ident)
        details[ident] = {
            "id": ident,
            "prim": entry.get("prim"),
            "coord": entry.get("coord"),
            "always_resident": resident,
            "stale": published is None,
            "bounds": bounds,
        }
    prior = set(prior_ids)
    overlap = sorted(selected)
    return {
        "overlap": overlap,
        "load": sorted(selected - prior),
        "unload": sorted(prior - selected),
        "always_resident": sorted(always),
        "stale": sorted(stale),
        "payloads": [details[ident] for ident in overlap],
    }
