# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Follow evaluated triangle corners. Visibility never chooses the attachment."""

from collections import defaultdict
from contextlib import contextmanager
import math

import numpy as np

import blinder
from . import api, pixel_probe, scene_ir


def _validate(anchors, frames):
    if len(anchors) * len(frames or [None]) > 4096:
        raise ValueError("Request at most 4096 anchor/frame pairs per call")
    for i, anchor in enumerate(anchors):
        weights = anchor["barycentric"]
        if min(weights) < 0 or max(weights) > 1 or abs(sum(weights) - 1) > 1e-6:
            raise ValueError(f"Anchor {i}: expected barycentric coordinates in [0,1] summing to one")


@contextmanager
def _timeline():
    api.sync()
    scene = blinder.context.scene
    old = scene.frame_current, scene.frame_subframe
    try:
        yield scene
    finally:
        if (scene.frame_current, scene.frame_subframe) != old:
            scene.frame_set(old[0], subframe=old[1])


def _seek(scene, frame):
    if frame is not None:
        base = math.floor(frame)
        scene.frame_set(base, subframe=frame - base)
    return scene.frame_current + scene.frame_subframe


def _point(obj, transform, anchor):
    triangles = obj.data.loop_triangles
    index = anchor["triangle"]
    if index >= len(triangles):
        return {"status": "lost", "reason": "missing triangle"}
    triangle = triangles[index]
    if (triangle.polygon_index != anchor["face"] or list(triangle.vertices) != anchor["vertices"]
            or list(triangle.loops) != anchor["loops"]):
        return {"status": "lost", "reason": "triangle corners changed"}
    # Read just three vertices for a pin, not a second copy of the entire
    # deformed surface. Evaluate the world-space normal after nonuniform scale.
    local = np.array([obj.data.vertices[i].co for i in anchor["vertices"]], dtype=float)
    vertices = local @ transform[:3, :3].T + transform[:3, 3]
    a, b, c = vertices
    cross = np.cross(b - a, c - a)
    length = np.linalg.norm(cross)
    if not np.isfinite(length) or length == 0:
        return {"status": "lost", "reason": "degenerate triangle"}
    bary = np.asarray(anchor["barycentric"], dtype=float)
    bary /= bary.sum()
    return {"status": "ok", **pixel_probe._surface(obj, triangle, bary @ vertices, cross / length, bary)}


def _resolve(anchors, scene_id):
    """Index once per evaluation and read each requested mesh once."""
    objects = defaultdict(list)
    for source in api.list_objects():
        key = source.get(scene_ir._RUNTIME_ID), pixel_probe._scope(source, scene_id)
        objects[key].append(source)
    groups = defaultdict(list)
    for i, anchor in enumerate(anchors):
        groups[anchor["id"], anchor["scope"]].append(i)
    graph = blinder.context.evaluated_depsgraph_get()
    results = [None] * len(anchors)
    for key, indices in groups.items():
        candidates = objects[key]
        if len(candidates) > 1:
            for i in indices:
                results[i] = {"status": "ambiguous", "reason": "duplicate runtime ID"}
            continue
        if not candidates or candidates[0].type != "MESH":
            for i in indices:
                results[i] = {"status": "lost", "reason": "mesh identity not found"}
            continue
        obj = candidates[0].evaluated_get(graph)
        topology = pixel_probe._topology(obj.data)
        transform = np.asarray(obj.matrix_world, dtype=float)
        for i in indices:
            if anchors[i]["topology"] != topology:
                results[i] = {"status": "lost", "reason": "evaluated topology changed"}
            else:
                results[i] = _point(obj, transform, anchors[i])
    return results


def _project(points, projection, direction):
    front = []
    for point in points:
        if point["status"] != "ok":
            continue
        q = projection @ [*point["location"], 1]
        if q[2] <= 0:
            point.update(pixel=None, visibility="behind_camera")
            continue
        point["pixel"] = (q[:2] / q[2]).tolist()
        front.append(point)
    if not front:
        return
    origins, rays = pixel_probe._rays(projection, [p["pixel"] for p in front], direction)
    names, depths = pixel_probe._cast(origins, rays, direction is not None, None, depth_only=True)
    for point, origin, ray, name, depth in zip(front, origins, rays, names, depths):
        expected = np.dot(point["location"] - origin, ray)
        # The BVH accepts float32 world coordinates and returns float32 distances.
        tolerance = 8 * np.finfo(np.float32).eps * max(1, abs(expected), np.linalg.norm(point["location"]))
        if depth < expected - tolerance:
            point.update(visibility="occluded", occluder=name)
        elif name == point["object"] and abs(depth - expected) <= tolerance:
            point["visibility"] = "visible"
        else:
            point["visibility"] = "unresolved"


def track(anchors, *, frames=None, projection=None, direction=None):
    _validate(anchors, frames)
    if projection is not None:
        projection = np.asarray(projection, dtype=float)
        pixel_probe._rays(projection, [[0, 0]], direction)  # Validate even when all anchors are lost.
    elif direction is not None:
        raise ValueError("A direction requires an orthographic projection")
    recipe = scene_ir._stored_scene_ir()
    scene_id = (recipe or {}).get("runtime", {}).get("scene", {}).get("id")
    samples = []
    with _timeline() as scene:
        for frame in frames or [None]:
            actual = _seek(scene, frame)
            points = _resolve(anchors, scene_id)
            if projection is not None:
                _project(points, projection, direction)
            samples.append({"frame": actual, "points": points})
    return {"samples": samples, "revision": scene_ir._recipe_revision(recipe) if recipe else None}


def _bind(anchors, target, scene_id, distance, degrees, ambiguity):
    from . import anchor_transfer

    source = api.get_object(target)
    api._require_mesh(source)
    sources = _resolve(anchors, scene_id)
    valid = [i for i, point in enumerate(sources) if point["status"] == "ok"]
    if not valid:
        return sources
    obj = source.evaluated_get(blinder.context.evaluated_depsgraph_get())
    topology = pixel_probe._topology(obj.data)
    points, triangles = pixel_probe._world_triangles(obj)
    matches = anchor_transfer.match(obj, points, triangles, [sources[i] for i in valid],
                                    distance, degrees, ambiguity)
    results = sources.copy()
    for i, match in zip(valid, matches, strict=True):
        if match["status"] != "ok":
            results[i] = match
            continue
        triangle = obj.data.loop_triangles[match["triangle"]]
        hit = pixel_probe._hit(obj, points, triangle, match["location"], match["normal"], topology, scene_id)
        results[i] = {"status": "ok", "anchor": hit["anchor"], "max_distance": 0., "max_normal_degrees": 0.}
    return results


def _difference(a, b):
    # Unit-vector chord length retains precision near zero rotation.
    chord = math.dist(a["normal"], b["normal"])
    return math.dist(a["location"], b["location"]), math.degrees(2 * math.asin(min(1, chord / 2)))


def lock_samples(anchors, frames):
    samples = track(anchors, frames=frames)["samples"]
    for sample in samples:
        for i, point in enumerate(sample["points"]):
            if point["status"] != "ok":
                raise ValueError(f"Surface lock {i} at frame {sample['frame']}: {point['reason']}")
    return samples


def check_lock(before, anchors, frames, max_distance, max_normal_degrees):
    after = lock_samples(anchors, frames)
    report = {"ok": True, "max_distance": 0., "max_normal_degrees": 0.}
    for a, b in zip(before, after, strict=True):
        for i, (p, q) in enumerate(zip(a["points"], b["points"], strict=True)):
            distance, degrees = _difference(p, q)
            report["max_distance"] = max(distance, report["max_distance"])
            report["max_normal_degrees"] = max(degrees, report["max_normal_degrees"])
            if report["ok"] and (distance > max_distance or degrees > max_normal_degrees):
                report.update(ok=False, first_violation={"index": i, "object": p["object"], "frame": a["frame"],
                                                        "distance": distance, "normal_degrees": degrees})
    return report


def _check_pairs(anchors, results, scene_id, frame, max_distance, max_normal_degrees):
    # Check the recovered barycentric point, including on the bind frame.
    # Searching for a new closest point every frame would hide sliding.
    indices = [i for i, result in enumerate(results) if result["status"] == "ok"]
    if not indices:
        return
    pairs = [a for i in indices for a in (anchors[i], results[i]["anchor"])]
    points = _resolve(pairs, scene_id)
    for i, a, b in zip(indices, points[::2], points[1::2]):
        if a["status"] != "ok" or b["status"] != "ok":
            results[i] = {**(a if a["status"] != "ok" else b), "failed_frame": frame}
            continue
        distance, degrees = _difference(a, b)
        result = results[i]
        result["max_distance"] = max(distance, result["max_distance"])
        result["max_normal_degrees"] = max(degrees, result["max_normal_degrees"])
        if distance > max_distance or degrees > max_normal_degrees:
            del result["anchor"]
            result.update(status="lost", reason="correspondence exceeded tolerance", failed_frame=frame)


def transfer(anchors, target, max_distance, *, max_normal_degrees=30, ambiguity_distance=1e-6,
             bind_frame=None, frames=None):
    _validate(anchors, frames)
    recipe = scene_ir._stored_scene_ir()
    scene_id = (recipe or {}).get("runtime", {}).get("scene", {}).get("id")
    with _timeline() as scene:
        bind = _seek(scene, bind_frame)
        results = _bind(anchors, target, scene_id, max_distance, max_normal_degrees, ambiguity_distance)
        _check_pairs(anchors, results, scene_id, bind, max_distance, max_normal_degrees)
        for frame in frames or []:
            if not any(r["status"] == "ok" for r in results):
                break
            actual = _seek(scene, frame)
            _check_pairs(anchors, results, scene_id, actual, max_distance, max_normal_degrees)
    return {"bind_frame": bind, "results": results, "revision": scene_ir._recipe_revision(recipe) if recipe else None}
