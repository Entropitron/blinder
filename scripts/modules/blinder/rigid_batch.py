# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pack a staged game GLB's rigid assembly into one single-influence skin.

The existing pivot nodes become joints. Neither the animation targets nor
the engine's socket paths need to be retargeted. This is deliberately not
a general-purpose rewriter of arbitrary third-party GLB extensions.
"""

from collections import defaultdict
import json
import struct

from mathutils import Matrix, Quaternion, Vector
import numpy as np


_COMPONENTS = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class _Buffer:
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
            raise ValueError("Batching requires a single embedded buffer")
        self.data = bytearray()
        self.views = []
        self.accessors = []

    def view(self, index):
        view = self.doc["bufferViews"][index]
        if view["buffer"] or "extensions" in view or "byteStride" in view:
            raise ValueError("Batching requires uncompressed, tightly packed streams")
        offset = view.get("byteOffset", 0)
        return self.src[offset:offset + view["byteLength"]]

    def read(self, index):
        acc = self.doc["accessors"][index]
        if "sparse" in acc or "extensions" in acc:
            raise ValueError("Batching does not support sparse or extended accessors")
        shape = (acc["count"], _WIDTHS[acc["type"]])
        return np.ndarray(shape, dtype=_COMPONENTS[acc["componentType"]],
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
                raise ValueError("Rigid batching requires four-byte aligned vertex attributes")
            self.views[-1]["byteStride"] = stride
        if bounds:
            acc.update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        if normalized:
            acc["normalized"] = True
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def write(self, path):
        # Named takes can share time accessors and overlapping output views.
        remap = {}
        views = {}
        for clip in self.doc.get("animations", []):
            for sampler in clip["samplers"]:
                for key in ("input", "output"):
                    idx = sampler[key]
                    if idx not in remap:
                        acc = self.doc["accessors"][idx]
                        view = acc["bufferView"]
                        if view not in views:
                            views[view] = self.put(self.view(view))
                        remap[idx] = len(self.accessors)
                        self.accessors.append(dict(acc, bufferView=views[view]))
                    sampler[key] = remap[idx]
        for image in self.doc.get("images", []):
            if "bufferView" in image:
                image["bufferView"] = self.put(self.view(image["bufferView"]))
        self.doc.update(accessors=self.accessors, bufferViews=self.views, buffers=[{"byteLength": len(self.data)}])
        text = json.dumps(self.doc, separators=(",", ":"), allow_nan=False).encode()
        text += b" " * (-len(text) % 4)
        self.data.extend(b"\0" * (-len(self.data) % 4))
        with path.open("wb") as out:
            out.write(struct.pack("<4sIII4s", b"glTF", 2, 28+len(text)+len(self.data), len(text), b"JSON"))
            out.write(text)
            out.write(struct.pack("<I4s", len(self.data), b"BIN\0"))
            out.write(self.data)


def _bind_transforms(nodes, roots):
    stack = [(idx, Matrix.Identity(4)) for idx in roots]
    transforms = {}
    while stack:
        idx, parent = stack.pop()
        node = nodes[idx]
        if idx in transforms:
            raise ValueError("Expected a tree of rigid nodes")
        if "matrix" in node:
            local = Matrix(np.reshape(node["matrix"], (4, 4)).T)
        else:
            x, y, z, w = node.get("rotation", (0, 0, 0, 1))
            local = Matrix.LocRotScale(Vector(node.get("translation", (0, 0, 0))),
                                       Quaternion((w, x, y, z)), Vector(node.get("scale", (1, 1, 1))))
        world = parent @ local
        transforms[idx] = np.array(world, dtype=np.float64)
        stack.extend((child, world) for child in node.get("children", []))
    return transforms


def _primitive(buffer, parts, transforms):
    """Bake bind-space geometry, preserving the original triangle/material order within each part."""
    attributes = defaultdict(list)
    indices = []
    offset = 0
    formats = {}
    for joint, node, prim in parts:
        world = transforms[node]
        basis = world[:3, :3]
        if np.linalg.det(basis) <= 0:
            raise ValueError("Batching requires positive, nonsingular bind transforms")
        count = buffer.doc["accessors"][prim["attributes"]["POSITION"]]["count"]
        for semantic, idx in prim["attributes"].items():
            acc = buffer.doc["accessors"][idx]
            fmt = (acc["componentType"], acc["type"], acc.get("normalized", False))
            if formats.setdefault(semantic, fmt) != fmt:
                raise ValueError(f"Inconsistent {semantic} encoding across rigid parts")
            data = buffer.read(idx)
            if semantic == "POSITION":
                data = data @ basis.T + world[:3, 3]
            elif semantic in {"NORMAL", "TANGENT"}:
                direction = data[:, :3] @ (np.linalg.inv(basis) if semantic == "NORMAL" else basis.T)
                direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-30)
                data = np.hstack((direction, data[:, 3:]))
            elif not semantic.startswith(("TEXCOORD_", "COLOR_")):
                raise ValueError(f"Unsupported rigid vertex attribute {semantic}")
            attributes[semantic].append(data)
        ids = np.zeros((count, 4), dtype="<u2")
        ids[:, 0] = joint
        attributes["JOINTS_0"].append(ids)
        local = buffer.read(prim["indices"]).reshape(-1) if "indices" in prim else np.arange(count)
        indices.append(local.astype(np.uint32) + offset)
        offset += count
    formats["JOINTS_0"] = (5121 if len(transforms) <= 256 else 5123, "VEC4", False)
    output = {}
    for name, streams in attributes.items():
        component, kind, normalized = formats[name]
        output[name] = buffer.add(np.concatenate(streams), component, kind, 34962,
                                  normalized=normalized, bounds=name == "POSITION")
    weights = np.zeros((offset, 4), dtype=np.uint8)
    weights[:, 0] = 255
    output["WEIGHTS_0"] = buffer.add(weights, 5121, "VEC4", 34962, normalized=True)
    result = {"attributes": output, "indices": buffer.add(np.concatenate(indices), 5123 if offset < 65536 else 5125,
                                                         "SCALAR", 34963)}
    if "material" in parts[0][2]:
        result["material"] = parts[0][2]["material"]
    return result


def pack(path):
    buffer = _Buffer(path)
    doc = buffer.doc
    if doc.get("skins") or len(doc["scenes"]) != 1 or not doc.get("meshes"):
        raise ValueError("Rigid batching requires one scene with meshes and no existing skins")
    if any(not ext.startswith(("KHR_materials_", "KHR_texture_", "KHR_lights_punctual"))
           for ext in doc.get("extensionsUsed", ())):
        raise ValueError("Rigid batching cannot remap this scene's extensions")
    if any("KHR_materials_transmission" in mat.get("extensions", {}) for mat in doc.get("materials", ())):
        raise ValueError("Rigid batching cannot preserve per-part transmission sorting")
    nodes = doc["nodes"]
    roots = doc["scenes"][0]["nodes"]
    transforms = _bind_transforms(nodes, roots)
    joints = [i for i, node in enumerate(nodes) if "mesh" in node]
    if not 1 <= len(joints) <= 65535:
        raise ValueError("Expected 1 to 65535 mesh nodes")
    groups = defaultdict(list)
    for joint, idx in enumerate(joints):
        mesh = doc["meshes"][nodes[idx].pop("mesh")]
        if set(mesh) - {"name", "primitives"}:
            raise ValueError("Rigid batching cannot preserve mesh properties or morph weights")
        for prim in mesh["primitives"]:
            if prim.get("mode", 4) != 4 or set(prim) - {"attributes", "indices", "material", "mode"}:
                raise ValueError("Rigid batching only accepts triangle primitives without morphs or extensions")
            material = prim.get("material")
            if material is not None and doc["materials"][material].get("alphaMode", "OPAQUE") == "BLEND":
                raise ValueError("Cannot batch alpha-blended parts that require independent sorting")
            groups[material, tuple(sorted(prim["attributes"]))].append((joint, idx, prim))

    primitives = [_primitive(buffer, parts, transforms) for parts in groups.values()]
    inverse = [np.linalg.inv(transforms[i]).T for i in joints]
    doc["skins"] = [{"joints": joints, "inverseBindMatrices": buffer.add(inverse, 5126, "MAT4")}]
    doc["meshes"] = [{"name": "RigidBatch", "primitives": primitives}]
    if len(roots) > 1:
        nodes.append({"children": roots[:]})
        roots[:] = [len(nodes) - 1]
    roots.append(len(nodes))
    nodes.append({"mesh": 0, "skin": 0})
    buffer.write(path)
    return {"joint_nodes": joints, "primitives_before": sum(map(len, groups.values())),
            "primitives_after": len(primitives)}
