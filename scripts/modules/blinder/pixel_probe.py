# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Trace image-space feedback to the current evaluated surface and stored recipe."""

import hashlib
import secrets
import struct

import numpy as np
from mathutils.bvhtree import BVHTree

import blinder
from . import api, scene_ir, spatial

_SESSION = secrets.token_hex(16)


def _rays(matrix, pixels, direction):
    p = np.asarray(matrix, dtype=float)
    uv = np.column_stack((pixels, np.ones(len(pixels))))
    if not np.isfinite(p).all() or not np.isfinite(uv).all() or np.linalg.matrix_rank(p) != 3:
        raise ValueError("Expected finite image points and a rank-three camera")
    if np.any(p[2, :3]):
        if direction is not None or np.linalg.matrix_rank(p[:, :3]) != 3:
            raise ValueError("Expected a finite pinhole camera with no direction override")
        origin = np.linalg.solve(p[:, :3], -p[:, 3])
        directions = np.linalg.solve(p[:, :3], uv.T).T
        directions /= np.linalg.norm(directions, axis=1)[:, None]
        return np.broadcast_to(origin, directions.shape), directions
    if direction is None or p[2, 3] <= 0:
        raise ValueError("Orthographic projections require a world-space viewing direction and positive depth")
    axis = np.asarray(direction, dtype=float)
    if not np.isfinite(axis).all() or np.linalg.norm(axis) < 1e-12:
        raise ValueError("Invalid viewing direction")
    axis /= np.linalg.norm(axis)
    basis = p[:2, :3] / p[2, 3]
    if np.any(abs(basis @ axis) > 1e-7 * np.linalg.norm(basis, axis=1)):
        raise ValueError("Viewing direction must lie in the null space of the orthographic projection")
    origins = (uv[:, :2] - p[:2, 3] / p[2, 3]) @ np.linalg.pinv(basis).T
    return origins, np.broadcast_to(axis, origins.shape)


def _topology(mesh):
    """Hash polygon boundaries and ordered vertex references, not animated positions."""
    digest = hashlib.sha256(struct.pack("<III", len(mesh.vertices), len(mesh.polygons), len(mesh.loops)))
    for collection, key in ((mesh.polygons, "loop_start"), (mesh.loops, "vertex_index")):
        indices = np.empty(len(collection), dtype=np.int32)
        collection.foreach_get(key, indices)
        digest.update(indices.astype("<i4", copy=False))
    return digest.hexdigest()


def _scope(source, scene_id):
    # Names are not identity. Without a recipe ID, a replacement with the
    # same name and connectivity must not inherit an old observation.
    if scene_id and source.get(scene_ir._RUNTIME_ID):
        return "scene:" + scene_id
    return f"session:{_SESSION}:{source.session_uid}"


def _surface(obj, triangle, position, normal, bary):
    mesh = obj.data
    uv_layer = mesh.uv_layers.active
    uv = None
    if uv_layer is not None:
        uv = (bary @ np.array([uv_layer.data[i].uv for i in triangle.loops])).tolist()
    face = mesh.polygons[triangle.polygon_index]
    slot = face.material_index
    material = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
    return {
        "object": obj.name, "id": obj.original.get(scene_ir._RUNTIME_ID),
        "location": list(map(float, position)), "normal": list(map(float, normal)), "face": face.index,
        "vertices": list(triangle.vertices), "barycentric": bary.tolist(),
        "uv": uv, "uv_layer": uv_layer.name if uv_layer else None,
        "material": material.name if material else None, "material_slot": slot,
    }


def _hit(obj, points, triangle, position, normal, topology, scene_id):
    a, b, c = points[list(triangle.vertices)]
    u, v = np.linalg.lstsq(np.column_stack((b - a, c - a)), np.asarray(position) - a, rcond=None)[0]
    # BVH intersections are float32 and can stray just outside an edge.
    bary = np.clip([1 - u - v, u, v], 0, 1)
    hit = _surface(obj, triangle, position, normal, bary / bary.sum())
    hit["anchor"] = {
        "version": 1, "scope": _scope(obj.original, scene_id), "topology": topology,
        "triangle": triangle.index, "loops": list(triangle.loops),
        **{key: hit[key] for key in ("object", "id", "face", "vertices", "barycentric")},
    }
    return hit


def _world_triangles(obj):
    mesh = obj.data
    points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", points.ravel())
    transform = np.asarray(obj.matrix_world)
    points = points @ transform[:3, :3].T + transform[:3, 3]
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    return points, triangles


def _cast(origins, rays, parallel, targets, *, scene_id=None, depth_only=False):
    """Build one world-space triangle BVH per target, reused by every query."""
    graph = blinder.context.evaluated_depsgraph_get()
    hits = [None] * len(rays)
    distances = np.full(len(rays), np.inf)
    for source in spatial._resolve_mesh_targets(targets):
        obj = source.evaluated_get(graph)
        mesh = obj.data
        if not mesh.loop_triangles:
            continue
        points, triangles = _world_triangles(obj)
        bvh = BVHTree.FromPolygons(points, triangles, all_triangles=True)
        # For parallel rays start just outside each mesh and compare hits
        # using one common signed coordinate, not their local ray distances.
        start = np.min(points @ rays[0]) - 1 if parallel else 0
        topology = None
        for i, (origin, ray) in enumerate(zip(origins, rays)):
            pos, normal, index, distance = bvh.ray_cast(origin + start * ray, ray)
            if pos is not None and distance + start < distances[i]:
                distances[i] = distance + start
                if depth_only:
                    hits[i] = obj.name
                else:
                    if topology is None:
                        topology = _topology(mesh)
                    hits[i] = _hit(obj, points, mesh.loop_triangles[index], pos, normal, topology, scene_id)
    return hits, distances


def probe(pixels, projection, *, targets=None, direction=None):
    if not 1 <= len(pixels) <= 256:
        raise ValueError("Supply 1–256 pixels")
    origins, rays = _rays(projection, pixels, direction)
    api.sync()
    recipe = scene_ir._stored_scene_ir()
    scene_id = (recipe or {}).get("runtime", {}).get("scene", {}).get("id")
    hits, _ = _cast(origins, rays, direction is not None, targets, scene_id=scene_id)
    if recipe:
        ids = {node["id"]: node["name"] for node in recipe.get("runtime", {}).get("nodes", [])}
        objects = {o["name"]: (i, o) for i, o in enumerate(recipe["objects"])}
        for hit in hits:
            if not hit:
                continue
            label = ids.get(hit["id"]) if hit["id"] else hit["object"]
            if label in objects:
                index, obj = objects[label]
                hit["recipe"] = {"pointer": f"/objects/{index}", "kind": obj["kind"],
                                 "match": "runtime_id" if hit["id"] else "name"}
            material = hit["material"]
            if material in recipe.get("materials", {}):
                definition = recipe["materials"][material]
                key = material.replace("~", "~0").replace("/", "~1")
                hit["finish"] = {"pointer": f"/materials/{key}", "layers": sorted(definition),
                                 "pbr_channels": sorted(definition.get("pbr", {}))}
    return {
        "hits": hits, "frame": blinder.context.scene.frame_current + blinder.context.scene.frame_subframe,
        "revision": scene_ir._recipe_revision(recipe) if recipe else None,
        "limitations": "Nearest geometric surface among target meshes, ignoring transparency and instances. "
                       "Indices describe this evaluated frame, not source topology. Pointers reference the "
                       "stored recipe, not arbitrary subsequent edits or per-pixel shader contributions.",
    }
