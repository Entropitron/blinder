# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Derive a sibling skinned recipe using sampled deformations as collapse costs."""

import ctypes
from functools import cache
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np

import blinder
from . import api, scene_ir


@cache
def _simplifier():
    from io_scene_gltf2.io.imp.gltf2_io_binary_meshopt import MeshoptDecoder

    lib = ctypes.CDLL(MeshoptDecoder.find_library())
    if not hasattr(lib, "simplifyDeform"):
        raise RuntimeError("Rebuild the native meshoptimizer bridge with simplifyDeform")
    fn = lib.simplifyDeform
    size, ptr, number = ctypes.c_size_t, ctypes.c_void_p, ctypes.c_float
    fn.restype = size
    fn.argtypes = [ptr, ptr, size, ptr, size, ptr, ptr, size, ptr, size, number, ctypes.POINTER(number)]
    return fn


def _positions(mesh):
    result = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", result.ravel())
    if not np.isfinite(result).all():
        raise ValueError("Nonfinite mesh coordinates")
    return result


def _motion(obj, positions, frames):
    scene = blinder.context.scene
    old = scene.frame_current, scene.frame_subframe
    span = np.ptp(positions, axis=0).max()
    if not span > 0:
        raise ValueError("Expected nonzero mesh extent")
    attributes = []
    try:
        for frame in frames:
            scene.frame_set(frame)
            mesh = obj.evaluated_get(blinder.context.evaluated_depsgraph_get()).data
            if len(mesh.vertices) != len(positions):
                raise ValueError("Evaluated mesh changed vertex count")
            attributes.append((_positions(mesh) - positions) / span)
    finally:
        scene.frame_set(old[0], subframe=old[1])
    return np.column_stack(attributes)


def _islands(faces):
    """Separate disconnected geometry so small parts get their own budget."""
    vertices, inverse = np.unique(faces, return_inverse=True)
    ids = inverse.reshape(-1, 3)
    parent = np.arange(len(vertices))
    while True:
        roots = parent[ids]
        low = roots.min(axis=1)
        if (roots == low[:, None]).all():
            break
        np.minimum.at(parent, roots, low[:, None])
        parent = parent[parent]
    order = np.argsort(low, kind="stable")
    for group in np.split(order, np.flatnonzero(np.diff(low[order])) + 1):
        yield np.ascontiguousarray(faces[group], dtype=np.uint32)


def _deviations(source, reduced, posed, tolerance):
    """Pin regions whose vertices or triangle centers miss the opposite surface."""
    from mathutils.bvhtree import BVHTree

    pins = set()
    for a, b in ((source, reduced), (reduced, source)):
        vertices, inverse = np.unique(b, return_inverse=True)
        missing = np.setdiff1d(a, vertices)
        for points in posed:
            tree = BVHTree.FromPolygons(points[vertices], inverse.reshape(-1, 3), all_triangles=True)
            for index in missing:
                if tree.find_nearest(points[index], tolerance)[0] is None:
                    pins.add(index)
            for face, center in zip(a, points[a].mean(axis=1)):
                if tree.find_nearest(center, tolerance)[0] is None:
                    pins.update(face)
    return pins


def _regions(mesh, groups):
    """Partition at material and named face-group boundaries before simplification."""
    tags = [[] for _ in mesh.polygons]
    for name, indices in groups.items():
        for index in set(indices):
            tags[index].append(name)
    regions = {}
    ids = np.empty(len(mesh.polygons), dtype=np.int32)
    for face, names in zip(mesh.polygons, tags):
        key = face.material_index, tuple(names)
        ids[face.index] = regions.setdefault(key, len(regions))
    faces = np.empty(len(mesh.loop_triangles), dtype=np.int32)
    mesh.loop_triangles.foreach_get("polygon_index", faces)
    return ids[faces], list(regions)


def _reduce(mesh, positions, motion, ratio, locked, preserve_uv, error_limit, max_deviation, groups):
    fn = _simplifier()
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    # Loose anchors have no triangle to lock. Restore those indices in the
    # recipe without allowing a formerly connected lock to become detached.
    loose = locked.copy()
    loose[triangles] = False
    ids, regions = _regions(mesh, groups)
    # Split the index stream at every layer's UV seams, leaving shared
    # position indices available to rebuild each per-corner representation.
    uvs = None
    poses = motion.reshape(len(positions), -1, 3).transpose(1, 0, 2)
    posed = positions + poses * np.ptp(positions, axis=0).max() if max_deviation else None
    if preserve_uv:
        loops = np.empty_like(triangles)
        mesh.loop_triangles.foreach_get("loops", loops.ravel())
        charts = [_loop_uv(layer, len(mesh.loops)) for layer in mesh.uv_layers]
        if not charts:
            raise ValueError("expected complete UV data")
        stacked = np.column_stack([chart[loops.ravel()] for chart in charts])
        unique, split = np.unique(np.column_stack((triangles.ravel(), stacked)),
                                  axis=0, return_inverse=True)
        original = unique[:, 0].astype(np.int32)
        # A lock on the vertex alone does not stop its last face on a
        # particular island disappearing. Preserve the seam's one-ring.
        seam = np.bincount(original, minlength=len(positions)) > 1
        locked[triangles[seam[triangles].any(axis=1)]] = True
        triangles = split.reshape(-1, 3)
        uvs = unique[:, 1:]
        motion = np.column_stack((motion[original], uvs))
    else:
        original = np.arange(len(positions))
    attributes = np.ascontiguousarray(motion, dtype=np.float32)
    coords = np.ascontiguousarray(positions[original], dtype=np.float32)
    if max_deviation:
        posed = posed[:, original]
    locks = np.ascontiguousarray(locked[original], dtype=np.uint8)
    weights = np.full(attributes.shape[1], 1 / math.sqrt(attributes.shape[1] / 3), dtype=np.float32)
    if preserve_uv:
        weights[-uvs.shape[1]:] = .2
    if not np.isfinite(attributes).all() or not 1 <= len(weights) <= 32:
        if preserve_uv and attributes.shape[1] > 32:
            raise ValueError("UV layers exceed the simplification attribute limit")
        raise ValueError("Invalid simplification attributes")

    batches, labels, errors = [], [], {}
    remapped = {name: [] for name in groups}
    order = np.argsort(ids, kind="stable")
    partitions = np.split(order, np.flatnonzero(np.diff(ids[order])) + 1)
    parts = ((regions[ids[p[0]]], source) for p in partitions for source in _islands(triangles[p]))
    for (slot, tags), source in parts:
        if not len(source) or source.max() >= len(coords):
            raise ValueError("Invalid triangle indices")
        # A thin protrusion can be cheap to remove despite a large silhouette change.
        points = source.ravel()
        region = coords[points]
        locks[points[region.argmax(axis=0)]] = 1
        locks[points[region.argmin(axis=0)]] = 1
        target = max(1, math.ceil(len(source) * ratio))
        output = np.empty_like(source)
        error = ctypes.c_float()
        for attempt in range(4):
            size = fn(output.ctypes.data, source.ctypes.data, source.size, coords.ctypes.data, len(coords),
                      attributes.ctypes.data, weights.ctypes.data, len(weights), locks.ctypes.data,
                      3 * target, error_limit, ctypes.byref(error))
            if size == 0 or size > source.size or size % 3:
                raise ValueError(f"Simplification would remove material slot {slot}")
            if not max_deviation or size == source.size:
                break
            pins = _deviations(source, output[:size // 3], posed, max_deviation)
            if not pins:
                break
            locks[list(pins)] = 1
        else:
            # The sampled surface bound takes priority over the target ratio.
            output, size, error.value = source, source.size, 0
        errors[str(slot)] = max(errors.get(str(slot), 0), error.value)
        batches.append(output[:size // 3])
        for tag in tags:
            remapped[tag].extend(range(len(labels), len(labels) + size // 3))
        labels.extend([int(slot)] * (size // 3))
    faces = np.vstack(batches)
    if preserve_uv and not np.all(np.isin(np.flatnonzero(seam[original]), faces)):
        raise ValueError("A UV seam disappeared; refusing LOD")
    kept, compact = np.unique(original[faces], return_inverse=True)
    if loose.any():
        merged = np.union1d(kept, np.flatnonzero(loose))
        compact = np.searchsorted(merged, kept)[compact]
        kept = merged
    if not np.all(np.isin(np.flatnonzero(locked), kept)):
        raise ValueError("A protected vertex disappeared; refusing LOD")
    corner = None
    if preserve_uv:
        flat = uvs[faces.ravel()]
        corner = [flat[:, index:index + 2] for index in range(0, flat.shape[1], 2)]
        if len(corner) != len(mesh.uv_layers):
            raise ValueError("A UV layer disappeared; refusing LOD")
    return kept, compact.reshape(-1, 3), labels, corner, errors, remapped


def _source(filepath, output, frames):
    src, dst = Path(filepath).absolute(), Path(output).absolute()
    if src.parent != dst.parent or not dst.name.endswith(".blinder.json") or dst.exists():
        raise ValueError("Choose a new sibling .blinder.json to retain relative dependencies")
    if (not 1 <= len(set(frames)) == len(frames) <= 10
            or any(type(frame) is not int for frame in frames)):
        raise ValueError("Expected 1–10 distinct integer pose frames")
    raw = src.read_bytes()
    spec = json.loads(raw)
    if scene_ir.validate_scene_ir(spec) != scene_ir._stored_scene_ir():
        raise ValueError("Load this exact recipe before deriving an LOD")
    return src, dst, raw, spec


def _publish(src, dst, raw, spec):
    """Never publish a partial reduction, overwrite a sibling, or replace a changed source."""
    scene_ir.validate_scene_ir(spec)
    encoded = json.dumps(spec, allow_nan=False, separators=(",", ":")).encode()
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        staged = Path(tmp) / dst.name
        staged.write_bytes(encoded)
        if src.read_bytes() != raw:
            raise ValueError("Source changed during reduction")
        os.link(staged, dst)
    return {"filepath": str(dst), "sha256": hashlib.sha256(encoded).hexdigest()}


def _loop_uv(layer, count):
    current = np.empty((count, 2), dtype=np.float32)
    if count:
        layer.data.foreach_get("uv", current.ravel())
    return current


def _choice(layers, flag):
    """First explicit true flag, otherwise the first layer."""
    chosen = [index for index, layer in enumerate(layers) if layer.get(flag)]
    if len(chosen) > 1:
        raise ValueError(f"multiple UV layers marked {flag}")
    return chosen[0] if chosen else 0


def _live_choice(layers, flag):
    chosen = [index for index, layer in enumerate(layers) if getattr(layer, flag)]
    if len(chosen) != 1:
        raise ValueError("live UV selection differs from source")
    return chosen[0]


def _recipe_uvs(name, part):
    """Authored layers. Legacy `uvs` is the single UVMap layer."""
    if "uv_layers" in part:
        if "uvs" in part or part.get("uv_project"):
            raise ValueError(f"{name}: use uv_layers instead of uvs or uv_project")
        return part["uv_layers"]
    if part.get("uvs"):
        return [{"name": "UVMap", "uvs": part["uvs"]}]
    return None


def _mesh_inputs(obj, part, materials):
    mesh = obj.data
    positions = _positions(mesh)
    if (not mesh.loop_triangles or not np.array_equal(positions, np.asarray(part["verts"], dtype=np.float32))
            or [list(p.vertices) for p in mesh.polygons] != part["faces"]):
        raise ValueError(f"{obj.name}: live topology differs from source")
    slots = [slot.name for slot in obj.material_slots]
    expected = part.get("material_slots", [part["material"]] if part.get("material") else [])
    if slots != expected or [f.material_index for f in mesh.polygons] != part.get("face_materials", [0] * len(mesh.polygons)):
        raise ValueError(f"{obj.name}: live materials differ from source")
    # Preserve authored UVs and generated UVs on textured materials. Untextured
    # automatic charts may be regenerated on the reduced mesh.
    textured = any(any(k.endswith("_image") for k in materials.get(name, {}).get("pbr", {}))
                   or "graph" in materials.get(name, {}) for name in slots)
    layers = _recipe_uvs(obj.name, part)
    preserve_uv = layers is not None or textured
    live = list(mesh.uv_layers)
    if layers is not None:
        if len(live) != len(layers) or [layer.name for layer in live] != [item["name"] for item in layers]:
            raise ValueError(f"{obj.name}: live UV layers differ from source")
        for layer, item in zip(live, layers):
            if len(item["uvs"]) != len(mesh.loops):
                raise ValueError(f"{obj.name}: expected complete UV data")
            expected = np.asarray(item["uvs"], dtype=np.float32)
            if expected.shape != (len(mesh.loops), 2) or not np.array_equal(_loop_uv(layer, len(mesh.loops)), expected):
                raise ValueError(f"{obj.name}: live UVs differ from source")
        if live and (_choice(layers, "active") != _live_choice(live, "active")
                     or _choice(layers, "active_render") != _live_choice(live, "active_render")):
            raise ValueError(f"{obj.name}: live UV layers differ from source")
    elif preserve_uv and len(live) != 1:
        raise ValueError(f"{obj.name}: live UV layers differ from source" if live
                         else f"{obj.name}: expected complete UV data")
    return positions, slots, preserve_uv


def _write_mesh(part, kept, faces, labels, uvs, groups):
    """Apply the retained source indices consistently across indexed mesh domains."""
    part["verts"] = [part["verts"][i] for i in kept]
    part["faces"] = faces.tolist()
    if "face_materials" in part:
        part["face_materials"] = labels
    if groups:
        part["groups"] = groups
    if sharp := part.get("sharp_edges"):
        edges = {tuple(sorted((a, b))) for face in faces for a, b in zip(face, np.roll(face, 1))}
        mapped = np.searchsorted(kept, sharp).tolist()
        if any(tuple(sorted(pair)) not in edges for pair in mapped):
            raise ValueError("A sharp edge disappeared; refusing LOD")
        part["sharp_edges"] = mapped
    if uvs is None:
        if "uv_layers" in part or part.get("uvs"):
            raise ValueError("A UV layer disappeared; refusing LOD")
        return
    if "uv_layers" in part:
        if len(uvs) != len(part["uv_layers"]):
            raise ValueError("A UV layer disappeared; refusing LOD")
        for layer, coords in zip(part["uv_layers"], uvs):
            layer["uvs"] = coords.tolist()
        return
    if len(uvs) != 1:
        raise ValueError("A UV layer disappeared; refusing LOD")
    part["uvs"] = uvs[0].tolist()


def derive(filepath, output, target, frames, *, ratio=.5, protect_materials=(), error_limit=.02,
           max_deviation=None):
    if not 0 < ratio < 1 or not 0 < error_limit <= 1:
        raise ValueError("Expected a reduction ratio and positive error limit")
    src, dst, raw, spec = _source(filepath, output, frames)
    part = next((o for o in spec["objects"] if o["name"] == target), None)
    bindings = [(r, b) for r in spec.get("rigs", []) for b in r.get("bindings", []) if b["mesh"] == target]
    if not part or part["kind"] != "mesh" or len(bindings) != 1:
        raise ValueError("Expected one skinned raw mesh binding")
    rig, binding = bindings[0]
    obj = api.get_object(target)
    if (obj.type != "MESH" or obj.data.shape_keys or [m.type for m in obj.modifiers] != ["ARMATURE"]
            or obj.modifiers[0].object.name != rig["name"]
            or any(part.get(k) for k in ("optimize", "remesh", "geometry_nodes", "modifiers", "morph_targets",
                                         "uv_project", "apply_scale", "edges"))
            or any(b["target"] == target for b in spec.get("booleans", []))):
        raise ValueError("Expected unmodified topology, no morphs and one live armature")
    mesh = obj.data
    positions, slots, preserve_uv = _mesh_inputs(obj, part, spec.get("materials", {}))
    if set(protect_materials) - set(slots):
        raise ValueError("Unknown protected material")
    locked = np.zeros(len(positions), dtype=bool)
    sharp = part.get("sharp_edges")
    if sharp:
        locked[np.asarray(sharp)] = True
    for face in mesh.polygons:
        if slots and slots[face.material_index] in protect_materials:
            locked[list(face.vertices)] = True
    motion = _motion(obj, positions, frames)
    kept, faces, labels, uvs, errors, groups = _reduce(
        mesh, positions, motion, ratio, locked, preserve_uv, error_limit, max_deviation, part.get("groups", {}))
    if len(faces) >= len(mesh.loop_triangles):
        raise ValueError("No reduction within material, seam and error constraints")
    _write_mesh(part, kept, faces, labels, uvs, groups)
    groups = [g.name for g in obj.vertex_groups]
    bones = {b["name"] for b in rig["bones"]}
    rows = {}
    for index, vertex in enumerate(kept):
        row = tuple((groups[g.group], g.weight) for g in mesh.vertices[int(vertex)].groups
                    if groups[g.group] in bones and g.weight > 0)
        rows.setdefault(row, []).append(index)
    binding["weight_locks"] = [{"vertices": indices, "weights": dict(row)} for row, indices in rows.items()]
    return {**_publish(src, dst, raw, spec),
            "source_triangles": len(mesh.loop_triangles), "triangles": len(faces), "vertices": len(kept),
            "retained_weights": len(kept), "protected_vertices": int(locked.sum()), "frames": frames,
            "uv_policy": "preserved" if preserve_uv else "automatic" if mesh.uv_layers else "none",
            "slot_errors": errors, "max_deviation": max_deviation,
            "target_met": len(faces) <= math.ceil(ratio * len(mesh.loop_triangles)),
            "limitations": "Meshoptimizer errors include pose attributes, not a bound on world-space drift. "
                           "Recheck exported motion. Protected material and chart borders can limit reduction."}
