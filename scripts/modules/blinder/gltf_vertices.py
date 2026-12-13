# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Targeted glTF world-space probes without constructing the scene or expanding the mesh."""

import numpy as np

from . import gltf_animation, gltf_instances
from .gltf_data import item, open_asset


def _rows(stream, indices):
    """Coalesce adjacent rows, preserving duplicates and order in the result."""
    unique, order = np.unique(indices, return_inverse=True)
    groups = np.split(unique, np.flatnonzero(np.diff(unique) > 1) + 1)
    return np.concatenate([stream.read(int(group[0]), len(group)) for group in groups])[order]


def _positions(asset, index, vertices, count, primitive=None):
    stream = asset.accessor(index, primitive)
    quantized = "KHR_mesh_quantization" in asset.doc.get("extensionsRequired", [])
    if (stream.kind != "VEC3" or stream.count != count or
            not (stream.component == 5126 or quantized and stream.component in (5120, 5121, 5122, 5123))):
        raise ValueError("Invalid POSITION accessor")
    return _rows(stream, vertices).astype(float)


def _influences(asset, skin, primitive, vertices, count):
    """Collect every influence set, but retain matrices only for contributing joints."""
    attributes = primitive["attributes"]
    names = {key for key in attributes if key.startswith(("JOINTS_", "WEIGHTS_"))}
    sets = len(names) // 2
    if not sets or names != {f"{key}_{i}" for i in range(sets) for key in ("JOINTS", "WEIGHTS")}:
        raise ValueError("Expected consecutive paired JOINTS_n and WEIGHTS_n attributes")
    if sets * len(vertices) > 65536:
        raise ValueError("Select fewer vertices for this many influence sets")
    joints, weights = [], []
    for i in range(sets):
        ids = asset.accessor(attributes[f"JOINTS_{i}"], primitive)
        values = asset.accessor(attributes[f"WEIGHTS_{i}"], primitive)
        if (ids.kind != "VEC4" or ids.count != count or ids.normalized or ids.component not in (5121, 5123)
                or values.kind != "VEC4" or values.count != count or not (
                    values.component == 5126 or values.normalized and values.component in (5121, 5123))):
            raise ValueError("Invalid skin attribute layout")
        joints.append(_rows(ids, vertices))
        weights.append(_rows(values, vertices))
    ids = np.concatenate(joints, axis=1)
    weights = np.concatenate(weights, axis=1).astype(float)
    total = weights.sum(axis=1, keepdims=True)
    if np.any(ids >= len(skin["joints"])) or np.any(weights < 0) or np.any(total <= 0):
        raise ValueError("Invalid joint index or skin weights")
    # Normalize across sets, not each VEC4. Ignore padding indices with zero weight.
    rows, columns = np.nonzero(weights)
    used, slots = np.unique(ids[rows, columns], return_inverse=True)
    nodes = [skin["joints"][i] for i in used]
    for joint in nodes:
        item(asset.doc, "nodes", joint)
    inverse = np.eye(4)
    if "inverseBindMatrices" in skin:
        stream = asset.accessor(skin["inverseBindMatrices"])
        if stream.kind != "MAT4" or stream.component != 5126 or stream.count < len(skin["joints"]):
            raise ValueError("Invalid inverse bind accessor")
        inverse = _rows(stream, used).reshape(-1, 4, 4).transpose(0, 2, 1)
        if np.any(inverse[:, 3] != [0, 0, 0, 1]):
            raise ValueError("Non-affine inverse bind matrix")
    return nodes, inverse, rows, slots, (weights / total)[rows, columns]


def _hierarchy(doc, leaves, samples):
    """Topological order restricted to contributing nodes and their ancestors."""
    parents = {}
    for index, node in enumerate(doc["nodes"]):
        for child in node.get("children", []):
            item(doc, "nodes", child)
            if child in parents:
                raise ValueError("Ambiguous glTF parent")
            parents[child] = index
    order = {}
    for leaf in leaves:
        chain = {}
        index = leaf
        while index is not None and index not in order:
            if index in chain:
                raise ValueError("Cycle in glTF hierarchy")
            if (len(order) + len(chain) + 1) * samples > 262144:
                raise ValueError("Select fewer times or vertices for this hierarchy")
            item(doc, "nodes", index)
            chain[index] = parents.get(index)
            index = parents.get(index)
        order.update(reversed(chain.items()))
    return order


def _tracks(asset, animation, seconds, hierarchy, node):
    if animation is None:
        return {}
    paths = set()
    for channel in item(asset.doc, "animations", animation)["channels"]:
        path = gltf_animation.target_path(channel["target"])
        match = gltf_animation._NODE.fullmatch(path or "")
        if not match:
            continue
        target = int(match[1])
        if match[2] == "weights" and node is not None:
            if target != node:
                continue
        elif target not in hierarchy:
            continue
        paths.add(path)
    # Unrelated tracks (including unsupported material pointers) need no decoding.
    return gltf_animation.sample(None, animation, seconds, paths=paths, asset=asset)["channels"]


def _world(doc, hierarchy, tracks, samples):
    matrices = {}
    for index, parent in hierarchy.items():
        node = doc["nodes"][index]
        if "matrix" in node:
            if any(name in node for name in ("translation", "rotation", "scale")):
                raise ValueError("Cannot combine matrix with TRS")
            local = np.asarray(node["matrix"], dtype=float).reshape(4, 4).T
            if np.any(local[3] != [0, 0, 0, 1]):
                raise ValueError("Non-affine node transform")
        else:
            trs = {}
            for name, width in (("translation", 3), ("rotation", 4), ("scale", 3)):
                path = f"/nodes/{index}/{name}"
                if path in tracks:
                    trs[name] = tracks[path]
                elif name in node:
                    if np.shape(node[name]) != (width,):
                        raise ValueError(f"Invalid {path}")
                    trs[name] = np.asarray(node[name], dtype=float)
            local = gltf_instances.transforms(samples, **trs)
        matrices[index] = matrices[parent] @ local if parent is not None else np.broadcast_to(local, (samples, 4, 4))
    return matrices


def _morph(asset, mesh, prim, node, tracks, vertices, count, samples):
    base = _positions(asset, prim["attributes"]["POSITION"], vertices, count, prim)
    points = np.broadcast_to(base, (samples, *base.shape)).copy()
    targets = prim.get("targets", [])
    if len(targets) * max(len(vertices), samples) > 262144:
        raise ValueError("Select fewer vertices or times for this many morph targets")
    weights = tracks.get(f"/nodes/{node}/weights", asset.doc["nodes"][node].get("weights", mesh.get("weights")))
    if weights is not None:
        weights = np.asarray(weights, dtype=float)
        if weights.shape not in ((len(targets),), (samples, len(targets))):
            raise ValueError("Expected one weight per morph target")
        weights = np.broadcast_to(weights, (samples, len(targets)))
        for i, target in enumerate(targets):
            if "POSITION" in target and weights[:, i].any():
                delta = _positions(asset, target["POSITION"], vertices, count)
                points += weights[:, i, None, None] * delta
    return points


def _skin_matrices(world, leaves, inverse, rows, slots, weights, count, samples):
    # Joint matrices already include the world transform. Applying the
    # mesh node a second time would double-transform a shared parent.
    palette = np.stack([world[i] for i in leaves], axis=1) @ inverse
    blended = np.zeros((count, samples, 3, 4))
    np.add.at(blended, rows, palette[:, slots, :3].swapaxes(0, 1) * weights[:, None, None, None])
    return blended.swapaxes(0, 1)


def scene_poses(asset, roots, animation, times):
    """Decode scene channels once for the requested times, then yield one pose at a time."""
    nodes = {}
    pending = list(roots)
    while pending:
        index = pending.pop()
        obj = item(asset.doc, "nodes", index)
        if index in nodes:
            raise ValueError("Repeated or cyclic node in the glTF scene")
        nodes[index] = obj
        pending.extend(obj.get("children", []))
    hierarchy = _hierarchy(asset.doc, nodes, len(times))
    if hierarchy.keys() != nodes.keys():
        raise ValueError("Scene root has a parent outside the scene")
    tracks = _tracks(asset, animation, times, hierarchy, None)
    world = _world(asset.doc, hierarchy, tracks, len(times))
    for i in range(len(times)):
        yield ({key: values[i:i + 1] for key, values in tracks.items()},
               {index: values[i:i + 1] for index, values in world.items()})


def posed_points(asset, pose, node, primitive, count):
    """Morph before skinning; rigid primitives keep their node transform separate."""
    from .worker import check_request_timeout

    tracks, world = pose
    obj = asset.doc["nodes"][node]
    skin = item(asset.doc, "skins", obj["skin"]) if "skin" in obj else None
    mesh = item(asset.doc, "meshes", obj["mesh"])
    if skin is None and not primitive.get("targets"):
        return asset.accessor(primitive["attributes"]["POSITION"], primitive).read(0, count)
    sets = sum(name.startswith("JOINTS_") for name in primitive["attributes"])
    block = min(16384, 65536 // max(1, sets), 262144 // max(1, len(primitive.get("targets", []))))
    if not block:
        raise ValueError("Too many influences or morph targets")
    result = np.empty((count, 3))
    for start in range(0, count, block):
        check_request_timeout()
        vertices = np.arange(start, min(start + block, count))
        points = _morph(asset, mesh, primitive, node, tracks, vertices, count, 1)[0]
        if skin is not None:
            bindings = _influences(asset, skin, primitive, vertices, count)
            if any(joint not in world for joint in bindings[0]):
                raise ValueError("Skin joint outside the selected scene")
            matrices = _skin_matrices(world, *bindings, len(vertices), 1)[0]
            points = (matrices[..., :3] @ points[..., None])[..., 0] + matrices[..., 3]
        result[start:start + block] = points
    return result


def sample(filepath, node, vertices, seconds, *, primitive=0, animation=None, instance=None):
    """Probe POSITION rows, not indices in the triangle stream. Output is [time, vertex, xyz]."""
    samples = len(seconds)
    if len(vertices) * samples > 16384 or not np.isfinite(seconds).all():
        raise ValueError("Expected finite times and at most 16384 vertex-time pairs")
    with open_asset(filepath) as asset:
        doc = asset.doc
        obj = item(doc, "nodes", node)
        mesh = item(doc, "meshes", obj.get("mesh"))
        prim = item(mesh, "primitives", primitive)
        attrs = prim["attributes"]
        count = asset.accessor(attrs["POSITION"], prim).count
        if min(vertices) < 0 or max(vertices) >= count:
            raise ValueError("Vertex outside POSITION accessor")
        copies = obj.get("extensions", {}).get(gltf_instances.EXTENSION)
        if copies is not None and "skin" in obj:
            raise ValueError("GPU-instanced skinning is not supported")
        if (copies is not None) != (instance is not None):
            raise ValueError("An instance index is required for GPU-instanced nodes only")
        if "skin" in obj:
            skin = item(doc, "skins", obj["skin"])
            leaves, inverse, rows, slots, weights = _influences(asset, skin, prim, vertices, count)
            if len(rows) * samples > 262144:
                raise ValueError("Select fewer samples for this many joint influences")
        else:
            leaves = [node]
        hierarchy = _hierarchy(doc, leaves, samples)
        tracks = _tracks(asset, animation, seconds, hierarchy, node)
        world = _world(doc, hierarchy, tracks, samples)
        points = _morph(asset, mesh, prim, node, tracks, vertices, count, samples)
        if "skin" in obj:
            matrices = _skin_matrices(world, leaves, inverse, rows, slots, weights, len(vertices), samples)
        else:
            transform = world[node]
            if copies is not None:
                transform = transform @ gltf_instances.instance_matrix(asset, copies["attributes"], instance)
            matrices = transform[:, None, :3]
        result = (matrices[..., :3] @ points[..., None])[..., 0] + matrices[..., 3]
        if not np.isfinite(result).all():
            raise ValueError("Non-finite world position")
        return {"node": node, "mesh": obj["mesh"], "primitive": primitive, "instance": instance,
                "animation": animation, "seconds": seconds, "vertices": vertices, "positions": result.tolist(),
                "space": "gltf_world", "up_axis": "Y", "unit": "m"}
