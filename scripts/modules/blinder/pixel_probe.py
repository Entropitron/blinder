# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Trace image-space feedback to the current evaluated surface and stored recipe."""

import numpy as np
from mathutils.bvhtree import BVHTree

import blinder
from . import api, scene_ir, spatial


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


def _hit(obj, points, triangle, position, normal):
    mesh = obj.data
    vertices = list(triangle.vertices)
    a, b, c = points[vertices]
    u, v = np.linalg.lstsq(np.column_stack((b - a, c - a)), np.asarray(position) - a, rcond=None)[0]
    bary = np.array([1 - u - v, u, v])
    uv_layer = mesh.uv_layers.active
    uv = None
    if uv_layer is not None:
        uv = (bary @ np.array([uv_layer.data[i].uv for i in triangle.loops])).tolist()
    face = mesh.polygons[triangle.polygon_index]
    slot = face.material_index
    material = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
    return {
        "object": obj.name, "id": obj.original.get(scene_ir._RUNTIME_ID),
        "location": list(position), "normal": list(normal), "face": face.index,
        "vertices": vertices, "barycentric": bary.tolist(),
        "uv": uv, "uv_layer": uv_layer.name if uv_layer else None,
        "material": material.name if material else None, "material_slot": slot,
    }


def _world_triangles(obj):
    mesh = obj.data
    points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", points.ravel())
    transform = np.asarray(obj.matrix_world)
    points = points @ transform[:3, :3].T + transform[:3, 3]
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    return points, triangles


def probe(pixels, projection, *, targets=None, direction=None):
    """Build one world-space triangle BVH per target, reused by every query."""
    if not 1 <= len(pixels) <= 256:
        raise ValueError("Supply 1–256 pixels")
    origins, rays = _rays(projection, pixels, direction)
    api.sync()
    graph = blinder.context.evaluated_depsgraph_get()
    hits = [None] * len(pixels)
    distances = np.full(len(pixels), np.inf)
    for source in spatial._resolve_mesh_targets(targets):
        obj = source.evaluated_get(graph)
        mesh = obj.data
        if not mesh.loop_triangles:
            continue
        points, triangles = _world_triangles(obj)
        bvh = BVHTree.FromPolygons(points, triangles, all_triangles=True)
        # For parallel rays start just outside each mesh and compare hits
        # using one common signed coordinate, not their local ray distances.
        start = 0 if direction is None else np.min(points @ rays[0]) - 1
        for i, (origin, ray) in enumerate(zip(origins, rays)):
            pos, normal, index, distance = bvh.ray_cast(origin + start * ray, ray)
            if pos is not None and distance + start < distances[i]:
                distances[i] = distance + start
                hits[i] = _hit(obj, points, mesh.loop_triangles[index], pos, normal)

    recipe = scene_ir._stored_scene_ir()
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
        "hits": hits, "frame": blinder.context.scene.frame_current,
        "revision": scene_ir._recipe_revision(recipe) if recipe else None,
        "limitations": "Nearest geometric surface among target meshes, ignoring transparency and instances. "
                       "Indices describe this evaluated frame, not source topology. Pointers reference the "
                       "stored recipe, not arbitrary subsequent edits or per-pixel shader contributions.",
    }
