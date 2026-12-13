# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pack a staged game GLB's rigid assembly into one single-influence skin.

The existing pivot nodes become joints. Neither the animation targets nor
the engine's socket paths need to be retargeted. This is deliberately not
a general-purpose rewriter of arbitrary third-party GLB extensions.
"""

from collections import defaultdict

from mathutils import Matrix, Quaternion, Vector
import numpy as np

from .game_buffer import GameBuffer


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
    buffer = GameBuffer(path)
    doc = buffer.doc
    if len(doc["scenes"]) != 1 or not doc.get("meshes"):
        raise ValueError("Rigid batching requires one scene with meshes")
    if any(not ext.startswith(("KHR_materials_", "KHR_texture_", "KHR_lights_punctual"))
           for ext in doc.get("extensionsUsed", ())):
        raise ValueError("Rigid batching cannot remap this scene's extensions")
    if any("KHR_materials_transmission" in mat.get("extensions", {}) for mat in doc.get("materials", ())):
        raise ValueError("Rigid batching cannot preserve per-part transmission sorting")
    nodes = doc["nodes"]
    roots = doc["scenes"][0]["nodes"]
    transforms = _bind_transforms(nodes, roots)
    # Keep expressions attached to their original nodes. Padding a full body
    # with zero deltas for every facial target wastes storage and morph work.
    morphs = {i for i, mesh in enumerate(doc["meshes"]) if any(p.get("targets") for p in mesh["primitives"])}
    skinned = [i for i, node in enumerate(nodes) if "skin" in node]
    expressions = [i for i, node in enumerate(nodes) if node.get("mesh") in morphs]
    separate = set(skinned) | set(expressions)
    joints = [i for i, node in enumerate(nodes) if "mesh" in node and i not in separate]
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
    skin = {"joints": joints, "inverseBindMatrices": buffer.add(inverse, 5126, "MAT4")}
    keep = {nodes[i]["mesh"] for i in separate}
    remap = {old: new for new, old in enumerate(sorted(keep), start=1)}
    retained = [doc["meshes"][i] for i in remap]
    for idx in separate:
        nodes[idx]["mesh"] = remap[nodes[idx]["mesh"]]
    doc["meshes"] = [{"name": "RigidBatch", "primitives": primitives}, *retained]
    # A glTF skin needs a common ancestor. Do not reparent unrelated rigs
    # or turn a root-level skinned mesh into a child of the new skeleton.
    parents = {child: i for i, node in enumerate(nodes) for child in node.get("children", [])}
    ancestors = set(joints)
    for index in joints:
        while index in parents and parents[index] not in ancestors:
            index = parents[index]
            ancestors.add(index)
    if any(ancestors.intersection(existing["joints"]) for existing in doc.get("skins", ())):
        raise ValueError("Rigid parts cannot descend from joints of an existing skin")
    grouped = [i for i in roots if i in ancestors]
    if len(grouped) > 1:
        nodes.append({"children": grouped})
        roots[:] = [i for i in roots if i not in ancestors] + [len(nodes) - 1]
    roots.append(len(nodes))
    nodes.append({"mesh": 0, "skin": len(doc.get("skins", []))})
    buffer.finish_batch(path, retained, new_skin=skin)
    extra = sum(len(doc["meshes"][nodes[i]["mesh"]]["primitives"]) for i in separate)
    return {"joint_nodes": joints, "morph_nodes": expressions, "skinned_nodes": skinned,
            "primitives_before": sum(map(len, groups.values())) + extra,
            "primitives_after": len(primitives) + extra}
