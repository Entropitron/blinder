# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake Bullet rigid-body motion onto keyframes.

A single-object call still drops one mesh. ``bodies`` simulates several active
meshes together. ``colliders`` are passive. Shapes are box, convex hull, mesh,
or compound. The bake keeps the requested start frame and the scene gravity.
Each simulated frame is stored as location and rotation keyframes, then the
rigid-body settings are removed so playback follows those keys.

Overlap is measured as convex penetration depth. Voronoi neighbours share
faces, so a depth at or below the tolerance counts as touching. The tolerance
is the smaller collision margin of the pair. Shared faces at rest measure
about 1e-7 m.

Blender's default convex hull embeds a 0.04 m margin by shrinking the hull.
With that default, neighbouring shards in a gravity crumble overlapped by up
to about 0.12 m. A multi-body bake therefore sets an explicit convex margin
of 0.002 m. The overlap tolerance follows that margin. The solver can still
leave a few millimetres of contact penetration during a pile, so a bake can
report those pairs or stop when the depth passes the margin.

Bullet's sequential-impulse solver in this tree does not read
``m_maxErrorReduction`` for rigid contacts, and Blender exposes no maximum
separation speed. Split impulse is already on the rigid-body world. This
bake does not add a separation-speed control that the solver would ignore.
"""

from __future__ import annotations

from typing import Any

import blinder
from mathutils import Vector

from . import api

_SHAPES = ("BOX", "SPHERE", "CAPSULE", "CONVEX_HULL", "MESH", "COMPOUND")
_DEFAULT_MARGIN = 0.04
_HULL_MARGIN = 0.002
_TOLERANCE_FRACTION = 1.0
_MAX_FRAMES = 100000
_RELEASE_PROP = "blinder_release_frame"


def rigidbody_bake(
    name: str | None = None,
    *,
    collider: str | None = None,
    frames: int = 16,
    shape: str = "BOX",
    bodies: list | None = None,
    colliders: list | None = None,
    frame_start: int | None = None,
    frame_end: int | None = None,
    shapes: dict | None = None,
    releases: dict | None = None,
    overlap: str = "report",
    keep_floor: bool = True,
) -> dict[str, Any]:
    """Simulate active bodies and bake the motion that plays."""
    if not blinder.app.build_options.bullet:
        raise RuntimeError("This build does not include Bullet (WITH_BULLET is off)")
    if overlap not in ("report", "stop", "off"):
        raise ValueError("'overlap' must be report, stop, or off")
    if shape not in _SHAPES:
        raise ValueError(f"'shape' must be one of {', '.join(_SHAPES)}")
    if shapes is not None and not isinstance(shapes, dict):
        raise ValueError("'shapes' must be an object of mesh name to shape")
    if releases is not None and not isinstance(releases, dict):
        raise ValueError("'releases' must be an object of mesh name to frame")

    legacy = bodies is None
    if legacy:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("'name' must be a mesh name")
        body_names = [name]
    else:
        if not isinstance(bodies, list) or not bodies or not all(isinstance(item, str) and item.strip() for item in bodies):
            raise ValueError("'bodies' must be a non-empty list of mesh names")
        body_names = list(bodies)
        if name:
            raise ValueError("pass either 'name' or 'bodies'")

    active = [_mesh(item) for item in body_names]
    if len({obj.name for obj in active}) != len(active):
        raise ValueError("'bodies' must not repeat a mesh")

    scene = blinder.context.scene
    start = scene.frame_start if frame_start is None else _frame(frame_start, "frame_start")
    if frame_end is not None:
        end = _frame(frame_end, "frame_end")
    else:
        if isinstance(frames, bool) or not isinstance(frames, int) or not 2 <= frames <= _MAX_FRAMES:
            raise ValueError(f"'frames' must be an integer from 2 to {_MAX_FRAMES}")
        end = start + frames - 1
    if end <= start:
        raise ValueError("'frame_end' must be after 'frame_start'")
    span = end - start + 1
    if span > _MAX_FRAMES:
        raise ValueError(f"bake can cover at most {_MAX_FRAMES} frames")

    passive: list[blinder.types.Object] = []
    built_floor = False
    floor = None
    if colliders is not None:
        if not isinstance(colliders, list) or not all(isinstance(item, str) and item.strip() for item in colliders):
            raise ValueError("'colliders' must be a list of mesh names")
        passive = [_mesh(item) for item in colliders]
    elif collider is not None:
        if not isinstance(collider, str) or not collider.strip():
            raise ValueError("'collider' must be a mesh name")
        passive = [_mesh(collider)]
    elif legacy or not passive:
        floor = _floor_under(active)
        passive = [floor]
        built_floor = True

    for obj in active + passive:
        if obj in active and obj in passive:
            raise ValueError(f"{obj.name!r} cannot be both a body and a collider")

    shape_of = {}
    for obj in active:
        chosen = shape
        if shapes and obj.name in shapes:
            chosen = shapes[obj.name]
        if chosen not in _SHAPES:
            raise ValueError(f"'shape' must be one of {', '.join(_SHAPES)}")
        if chosen == "MESH":
            raise ValueError(f"{obj.name!r} is an active body, so its shape cannot be MESH")
        shape_of[obj.name] = chosen
    for obj in passive:
        chosen = "MESH" if not legacy else "BOX"
        if shapes and obj.name in shapes:
            chosen = shapes[obj.name]
        if chosen not in _SHAPES:
            raise ValueError(f"'shape' must be one of {', '.join(_SHAPES)}")
        if chosen == "COMPOUND":
            raise ValueError(f"{obj.name!r} is a collider, so its shape cannot be COMPOUND")
        shape_of[obj.name] = chosen

    release_of = _release_map(active, releases, start, end)
    saved = _snapshot(scene)
    created_world = scene.rigidbody_world is None
    added: list[blinder.types.Object] = []
    simulated: list[blinder.types.Object] = []
    baked = False
    try:
        scene.frame_set(start)
        if (
            not legacy
            and scene.rigidbody_world is not None
            and not any(obj.rigid_body is not None for obj in active)
        ):
            blinder.ops.rigidbody.world_remove()
            created_world = True
        if scene.rigidbody_world is None:
            blinder.ops.rigidbody.world_add()
        world = scene.rigidbody_world
        saved["substeps"] = world.substeps_per_frame
        saved["iterations"] = world.solver_iterations
        if not legacy:
            world.substeps_per_frame = max(world.substeps_per_frame, 10)
            world.solver_iterations = max(world.solver_iterations, 20)
        world.point_cache.frame_start = start
        world.point_cache.frame_end = end

        for obj in active:
            _ensure_body(obj, "ACTIVE", shape_of[obj.name], added, hull_margin=None if legacy else _HULL_MARGIN)
            simulated.append(obj)
            release = release_of.get(obj.name)
            if release is not None:
                _key_kinematic(obj, start, release)
            elif obj.rigid_body is not None and (obj.parent is not None or obj.animation_data is not None):
                obj.rigid_body.kinematic = True
        for obj in passive:
            _ensure_body(obj, "PASSIVE", shape_of[obj.name], added, hull_margin=None if legacy else _HULL_MARGIN)
            simulated.append(obj)
            obj.rigid_body.kinematic = True
        for obj in active:
            if shape_of[obj.name] == "COMPOUND":
                _prepare_compound_children(obj, added, hull_margin=None if legacy else _HULL_MARGIN)

        overlap_frames = []
        if overlap != "off":
            report = overlap_report([obj.name for obj in active + passive])
            overlap_frames.append({"frame": start, "pairs": report["pairs"], "tolerance": report["tolerance"]})
            if overlap == "stop" and report["pairs"]:
                raise RuntimeError(_overlap_message(report))

        poses: dict[str, list] = {obj.name: [] for obj in active}
        release_frames = sorted({frame for frame in release_of.values() if start < frame <= end})
        for frame in range(start, end + 1):
            _check_cancel()
            if frame in release_frames and overlap != "off":
                scene.frame_set(frame)
                api.sync(scene)
                releasing = {name for name, release in release_of.items() if release == frame}
                report = overlap_report([obj.name for obj in active + passive], focus=sorted(releasing))
                pairs = [
                    pair for pair in report["pairs"]
                    if pair["a"] in releasing or pair["b"] in releasing
                ]
                overlap_frames.append({"frame": frame, "pairs": pairs, "tolerance": report["tolerance"]})
                if overlap == "stop" and pairs:
                    raise RuntimeError(_overlap_message({"pairs": pairs}))
            scene.frame_set(frame)
            api.sync(scene)
            for obj in active:
                poses[obj.name].append(obj.matrix_world.copy())
            done = frame - start + 1
            if done == 1 or done == span or done % 10 == 0:
                print(f"rigidbody_bake progress {done}/{span} frame {frame}")

        for obj in active:
            if obj.parent is not None and obj.name in release_of:
                world_matrix = poses[obj.name][-1].copy()
                obj.parent = None
                obj.matrix_world = world_matrix
        tracks = {}
        for obj in active:
            tracks[obj.name] = _write_keys(obj, poses[obj.name], start, legacy=legacy)
        baked = True
    finally:
        if baked:
            _remove_bodies(simulated)
            for obj in active:
                if shape_of.get(obj.name) == "COMPOUND":
                    _remove_bodies(list(obj.children))
        else:
            _remove_bodies(added)
        if not baked:
            _clear_keys(active, start, end)
            if built_floor and floor is not None:
                _delete_object(floor)
            if created_world and scene.rigidbody_world is not None:
                blinder.ops.rigidbody.world_remove()
        elif built_floor and floor is not None and not keep_floor:
            _delete_object(floor)
        _restore(scene, saved)

    if legacy:
        body = active[0]
        start_z = poses[body.name][0].to_translation().z
        end_z = poses[body.name][-1].to_translation().z
        return {
            "object": body.name,
            "collider": passive[0].name if passive else None,
            "built_floor": built_floor,
            "frames": span,
            "frame_start": start,
            "frame_end": end,
            "shape": shape_of[body.name],
            "start_z": round(start_z, 6),
            "end_z": round(end_z, 6),
            "drop": round(start_z - end_z, 6),
            "overlap": overlap_frames,
        }

    summary = {}
    for obj in active:
        first = poses[obj.name][0].to_translation()
        last = poses[obj.name][-1].to_translation()
        summary[obj.name] = {
            "start": [round(float(v), 6) for v in first],
            "end": [round(float(v), 6) for v in last],
            "release_frame": release_of.get(obj.name),
        }
    return {
        "bodies": [obj.name for obj in active],
        "colliders": [obj.name for obj in passive if not (built_floor and not keep_floor and floor is not None and obj == floor)],
        "built_floor": built_floor and keep_floor,
        "frames": span,
        "frame_start": start,
        "frame_end": end,
        "gravity": [float(v) for v in scene.gravity],
        "shapes": shape_of,
        "releases": release_of,
        "overlap": overlap_frames,
        "motion": summary,
        "tracks": tracks,
    }


def overlap_report(names: list[str], *, tolerance: float | None = None, focus: list[str] | None = None) -> dict[str, Any]:
    """Return collider pairs whose penetration is deeper than the tolerance."""
    if not isinstance(names, list) or len(names) < 2:
        raise ValueError("'names' must list at least two meshes")
    objects = [_mesh(item) for item in names]
    shapes = [_shape(obj) for obj in objects]
    focus_names = set(focus) if focus else None
    pairs = []
    used = []
    for index, left in enumerate(shapes):
        for right in shapes[index + 1 :]:
            if focus_names is not None and left["name"] not in focus_names and right["name"] not in focus_names:
                continue
            limit = min(left["margin"], right["margin"]) if tolerance is None else float(tolerance)
            used.append(limit)
            depth = _penetration_shapes(left, right)
            if depth > limit:
                pairs.append({
                    "a": left["name"],
                    "b": right["name"],
                    "depth": round(float(depth), 6),
                    "tolerance": round(float(limit), 6),
                })
    pairs.sort(key=lambda item: (-item["depth"], item["a"], item["b"]))
    return {
        "pairs": pairs,
        "tolerance": round(max(used) if used else _DEFAULT_MARGIN * _TOLERANCE_FRACTION, 6),
        "checked": len(objects),
    }


def _mesh(name: str) -> blinder.types.Object:
    obj = api.get_object(name)
    api._require_mesh(obj)
    if len(obj.data.polygons) == 0:
        raise ValueError(f"{obj.name!r} has no faces")
    return obj


def _frame(value: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{label}' must be an integer")
    return value


def _release_map(active, releases, start, end) -> dict[str, int]:
    found: dict[str, int] = {}
    for obj in active:
        stored = obj.get(_RELEASE_PROP)
        if isinstance(stored, int) and not isinstance(stored, bool):
            found[obj.name] = stored
    if releases:
        for key, value in releases.items():
            if not isinstance(key, str) or not key:
                raise ValueError("'releases' keys must be mesh names")
            found[key] = _frame(value, "release frame")
    names = {obj.name for obj in active}
    for key, frame in found.items():
        if key not in names:
            raise ValueError(f"release frame names unknown body {key!r}")
        if frame < start or frame > end:
            raise ValueError(f"release frame for {key!r} must be inside the bake")
    return found


def _ensure_body(obj, kind: str, shape: str, added: list, *, hull_margin: float | None = None) -> None:
    if obj.rigid_body is None:
        _activate(obj)
        blinder.ops.rigidbody.object_add(type=kind)
        added.append(obj)
    else:
        obj.rigid_body.type = kind
    obj.rigid_body.collision_shape = shape
    if hull_margin is not None and shape == "CONVEX_HULL":
        obj.rigid_body.use_margin = True
        obj.rigid_body.collision_margin = hull_margin
    if kind == "ACTIVE" and obj.rigid_body.mass <= 0.0:
        obj.rigid_body.mass = 1.0


def _prepare_compound_children(parent, added: list, *, hull_margin: float | None = None) -> None:
    children = [child for child in parent.children if child.type == "MESH"]
    if not children:
        raise ValueError(f"{parent.name!r} uses a compound shape but has no mesh children")
    for child in children:
        if child.rigid_body is None:
            _activate(child)
            blinder.ops.rigidbody.object_add(type="ACTIVE")
            added.append(child)
        kind = child.get("blinder_collision")
        child.rigid_body.collision_shape = "BOX" if kind == "box" else "CONVEX_HULL"
        if hull_margin is not None and child.rigid_body.collision_shape == "CONVEX_HULL":
            child.rigid_body.use_margin = True
            child.rigid_body.collision_margin = hull_margin


def _key_kinematic(obj, start: int, release: int) -> None:
    body = obj.rigid_body
    body.kinematic = True
    body.keyframe_insert("kinematic", frame=start)
    if release > start:
        body.kinematic = True
        body.keyframe_insert("kinematic", frame=release - 1)
    body.kinematic = False
    body.keyframe_insert("kinematic", frame=release)


def _write_keys(obj, poses, start: int, *, legacy: bool) -> list[dict[str, Any]]:
    track = []
    mode = obj.rotation_mode
    if not legacy:
        obj.rotation_mode = "QUATERNION"
    for offset, matrix in enumerate(poses):
        frame = start + offset
        location = matrix.to_translation()
        obj.location = location
        if legacy:
            obj.rotation_euler = matrix.to_euler(obj.rotation_mode, obj.rotation_euler)
            obj.keyframe_insert("location", frame=frame)
            obj.keyframe_insert("rotation_euler", frame=frame)
            quat = obj.rotation_euler.to_quaternion()
        else:
            obj.rotation_quaternion = matrix.to_quaternion()
            obj.keyframe_insert("location", frame=frame)
            obj.keyframe_insert("rotation_quaternion", frame=frame)
            quat = obj.rotation_quaternion
        track.append({
            "frame": frame,
            "location": [float(v) for v in location],
            "quaternion": [float(v) for v in quat],
        })
    if legacy:
        obj.rotation_mode = mode
    return track


def _clear_keys(objects, start: int, end: int) -> None:
    for obj in objects:
        from .animation import _action_fcurves

        for curve in _action_fcurves(obj):
            if curve.data_path.split(".")[-1] in {"location", "rotation_euler", "rotation_quaternion"} or curve.data_path in {
                "location", "rotation_euler", "rotation_quaternion",
            }:
                points = [point for point in curve.keyframe_points if start <= point.co.x <= end]
                for point in reversed(points):
                    curve.keyframe_points.remove(point)


def _snapshot(scene) -> dict[str, Any]:
    world = scene.rigidbody_world
    cache = None
    if world is not None:
        cache = (world.point_cache.frame_start, world.point_cache.frame_end)
    return {
        "frame": scene.frame_current,
        "frame_start": scene.frame_start,
        "frame_end": scene.frame_end,
        "gravity": tuple(scene.gravity),
        "cache": cache,
    }


def _restore(scene, saved: dict[str, Any]) -> None:
    scene.frame_start = saved["frame_start"]
    scene.frame_end = saved["frame_end"]
    scene.gravity = saved["gravity"]
    world = scene.rigidbody_world
    if world is not None and saved["cache"] is not None:
        world.point_cache.frame_start = saved["cache"][0]
        world.point_cache.frame_end = saved["cache"][1]
    if world is not None and "substeps" in saved:
        world.substeps_per_frame = saved["substeps"]
        world.solver_iterations = saved["iterations"]
    scene.frame_set(saved["frame"])


def _remove_bodies(objects) -> None:
    for obj in objects:
        if obj.name not in blinder.data.objects or obj.rigid_body is None:
            continue
        _activate(obj)
        blinder.ops.rigidbody.object_remove()


def _delete_object(obj) -> None:
    mesh = obj.data
    if obj.name in blinder.data.objects:
        blinder.data.objects.remove(obj, do_unlink=True)
    if mesh is not None and mesh.users == 0 and mesh.name in blinder.data.meshes:
        blinder.data.meshes.remove(mesh)


def _activate(obj: blinder.types.Object) -> None:
    view_layer = blinder.context.view_layer
    for other in list(view_layer.objects):
        if other.select_get():
            other.select_set(False)
    obj.select_set(True)
    view_layer.objects.active = obj


def _floor_under(bodies: list[blinder.types.Object]) -> blinder.types.Object:
    lows = []
    xs = []
    ys = []
    for body in bodies:
        world = [body.matrix_world @ vert.co for vert in body.data.vertices]
        lows.append(min(co.z for co in world))
        xs.extend(co.x for co in world)
        ys.extend(co.y for co in world)
    low_z = min(lows)
    pad = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    center_x = 0.5 * (min(xs) + max(xs))
    center_y = 0.5 * (min(ys) + max(ys))
    label = bodies[0].name if len(bodies) == 1 else "RigidBody"
    return api.create_cube(
        f"{label}_Floor",
        size=1.0,
        location=(center_x, center_y, low_z - pad * 0.5 - 0.05),
        scale=(pad * 2.0, pad * 2.0, 0.1),
    )


def _check_cancel() -> None:
    from .worker import check_request_timeout, request_cancelled

    check_request_timeout()
    if request_cancelled():
        raise RuntimeError("rigid-body bake was cancelled")


def _margin(obj) -> float:
    if obj.rigid_body is not None:
        return float(obj.rigid_body.collision_margin)
    return _DEFAULT_MARGIN


def _pair_tolerance(left, right) -> float:
    return max(min(_margin(left), _margin(right)) * _TOLERANCE_FRACTION, 1e-6)


def _overlap_message(report: dict[str, Any]) -> str:
    first = report["pairs"][0]
    return (
        f"colliders overlap: {first['a']} and {first['b']} "
        f"by {first['depth']} (tolerance {first['tolerance']})"
    )


def _collision_objects(obj) -> list:
    if obj.rigid_body is not None and obj.rigid_body.collision_shape == "COMPOUND":
        children = [child for child in obj.children if child.type == "MESH" and child.data.polygons]
        if children:
            return children
    stored = [
        child for child in obj.children
        if child.type == "MESH" and child.get("blinder_collision") and child.data.polygons
    ]
    return stored or [obj]


def _world_points(obj) -> list[Vector]:
    points = []
    for item in _collision_objects(obj):
        points.extend(item.matrix_world @ vert.co for vert in item.data.vertices)
    return points


def _axes(obj):
    axes = []
    edges = []
    for item in _collision_objects(obj):
        normal_matrix = item.matrix_world.to_3x3()
        mesh = item.data
        for poly in mesh.polygons:
            axis = normal_matrix @ poly.normal
            if axis.length > 1e-8:
                axes.append(axis.normalized())
        for edge in mesh.edges:
            a = item.matrix_world @ mesh.vertices[edge.vertices[0]].co
            b = item.matrix_world @ mesh.vertices[edge.vertices[1]].co
            direction = b - a
            if direction.length > 1e-8:
                edges.append(direction.normalized())
    return axes, edges


def _shape(obj) -> dict[str, Any]:
    points = _world_points(obj)
    normals, edges = _axes(obj)
    if points:
        low = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
        high = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    else:
        low = high = Vector((0.0, 0.0, 0.0))
    return {
        "name": obj.name,
        "points": points,
        "normals": normals,
        "edges": edges,
        "low": low,
        "high": high,
        "margin": _margin(obj),
    }


def _penetration(left, right) -> float:
    return _penetration_shapes(_shape(left), _shape(right))


def _penetration_shapes(left, right) -> float:
    points_a = left["points"]
    points_b = right["points"]
    if not points_a or not points_b:
        return 0.0
    if (
        left["high"].x < right["low"].x or right["high"].x < left["low"].x
        or left["high"].y < right["low"].y or right["high"].y < left["low"].y
        or left["high"].z < right["low"].z or right["high"].z < left["low"].z
    ):
        return 0.0
    depth = None
    for axis in left["normals"] + right["normals"]:
        overlap = _axis_overlap(points_a, points_b, axis)
        if overlap <= 0.0:
            return 0.0
        depth = overlap if depth is None else min(depth, overlap)
    for edge_a in left["edges"]:
        for edge_b in right["edges"]:
            axis = edge_a.cross(edge_b)
            if axis.length <= 1e-8:
                continue
            overlap = _axis_overlap(points_a, points_b, axis.normalized())
            if overlap <= 0.0:
                return 0.0
            depth = overlap if depth is None else min(depth, overlap)
    return 0.0 if depth is None else float(depth)


def _axis_overlap(points_a, points_b, axis) -> float:
    proj_a = [point.dot(axis) for point in points_a]
    proj_b = [point.dot(axis) for point in points_b]
    return min(max(proj_a), max(proj_b)) - max(min(proj_a), min(proj_b))
