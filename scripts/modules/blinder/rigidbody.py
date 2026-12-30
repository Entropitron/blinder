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
A default box floor does the same. With that default, neighbouring shards
overlapped by several centimetres and pieces sank into the floor. A multi-body
bake therefore sets an explicit collision margin of 0.002 m on every body and
collider. The overlap tolerance follows that margin. The solver can still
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
    restitution: float | None = None,
    substeps_per_frame: int | None = None,
    solver_iterations: int | None = None,
) -> dict[str, Any]:
    """Simulate active bodies and bake the motion that plays."""
    if not blinder.app.build_options.bullet:
        raise RuntimeError("This build does not include Bullet (WITH_BULLET is off)")
    if overlap not in ("report", "stop", "off"):
        raise ValueError("'overlap' must be report, stop, or off")
    if restitution is not None:
        restitution = float(restitution)
        if not 0.0 <= restitution <= 1.0:
            raise ValueError("'restitution' must be between 0 and 1")
    if substeps_per_frame is not None:
        if isinstance(substeps_per_frame, bool) or not isinstance(substeps_per_frame, int) or not 1 <= substeps_per_frame <= 1000:
            raise ValueError("'substeps_per_frame' must be an integer from 1 to 1000")
    if solver_iterations is not None:
        if isinstance(solver_iterations, bool) or not isinstance(solver_iterations, int) or not 1 <= solver_iterations <= 1000:
            raise ValueError("'solver_iterations' must be an integer from 1 to 1000")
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
    created_world = False
    added: list[blinder.types.Object] = []
    simulated: list[blinder.types.Object] = []
    touched = active + passive
    object_state = [_snapshot_object(obj) for obj in touched]
    baked = False
    overlap_seconds = 0.0
    try:
        scene.frame_set(start)
        if scene.rigidbody_world is None:
            blinder.ops.rigidbody.world_add()
            created_world = True
        elif not legacy and _world_is_only(scene, []):
            blinder.ops.rigidbody.world_remove()
            blinder.ops.rigidbody.world_add()
            created_world = True
        world = scene.rigidbody_world
        saved["substeps"] = world.substeps_per_frame
        saved["iterations"] = world.solver_iterations
        if substeps_per_frame is not None:
            world.substeps_per_frame = substeps_per_frame
        elif not legacy:
            # Ten substeps let a landing shard sink about 2 cm into the floor.
            # Twelve keeps that penetration under a centimetre and still lets a
            # piece released on the first frame drop on that frame.
            world.substeps_per_frame = max(world.substeps_per_frame, 12)
        if solver_iterations is not None:
            world.solver_iterations = solver_iterations
        elif not legacy:
            world.solver_iterations = max(world.solver_iterations, 20)
        world.point_cache.frame_start = start
        world.point_cache.frame_end = end

        for obj in active:
            _ensure_body(obj, "ACTIVE", shape_of[obj.name], added, contact_margin=None if legacy else _HULL_MARGIN)
            simulated.append(obj)
            release = release_of.get(obj.name)
            if release is not None:
                _key_kinematic(obj, start, release)
            elif obj.rigid_body is not None and (obj.parent is not None or obj.animation_data is not None):
                obj.rigid_body.kinematic = True
        for obj in passive:
            _ensure_body(obj, "PASSIVE", shape_of[obj.name], added, contact_margin=None if legacy else _HULL_MARGIN)
            simulated.append(obj)
            obj.rigid_body.kinematic = True
        if restitution is not None:
            for obj in active + passive:
                if obj.rigid_body is not None:
                    obj.rigid_body.restitution = restitution
                if shape_of.get(obj.name) == "COMPOUND":
                    for child in obj.children:
                        if child.rigid_body is not None:
                            child.rigid_body.restitution = restitution
        for obj in active:
            if shape_of[obj.name] == "COMPOUND":
                for child in obj.children:
                    if child.type == "MESH" and all(item["name"] != child.name for item in object_state):
                        object_state.append(_snapshot_object(child))
                        touched.append(child)
                _prepare_compound_children(obj, added, contact_margin=None if legacy else _HULL_MARGIN)

        overlap_frames = []
        shape_cache: dict[str, Any] = {}
        if overlap != "off":
            overlap_started = __import__("time").perf_counter()
            report = overlap_report(
                [obj.name for obj in active + passive],
                shapes=shape_of,
                cache=shape_cache,
            )
            overlap_seconds += __import__("time").perf_counter() - overlap_started
            overlap_frames.append({"frame": start, "pairs": report["pairs"], "tolerance": report["tolerance"]})
            if overlap == "stop" and report["pairs"]:
                raise RuntimeError(_overlap_message(report))

        poses: dict[str, list] = {obj.name: [] for obj in active}
        parent_poses: list[dict[str, Any]] = []
        release_frames = sorted({frame for frame in release_of.values() if start <= frame <= end})
        for frame in range(start, end + 1):
            _check_cancel()
            releasing = {name for name, release in release_of.items() if release == frame}
            if releasing:
                scene.frame_set(frame)
                api.sync(scene)
                for obj in active:
                    if obj.name in releasing:
                        _release_from_parent(obj)
                scene.frame_set(frame)
                api.sync(scene)
            if releasing and overlap != "off":
                overlap_started = __import__("time").perf_counter()
                report = overlap_report(
                    [obj.name for obj in active + passive],
                    focus=sorted(releasing),
                    shapes=shape_of,
                    cache=shape_cache,
                )
                overlap_seconds += __import__("time").perf_counter() - overlap_started
                pairs = [
                    pair for pair in report["pairs"]
                    if pair["a"] in releasing or pair["b"] in releasing
                ]
                overlap_frames.append({"frame": frame, "pairs": pairs, "tolerance": report["tolerance"]})
                if overlap == "stop" and pairs:
                    raise RuntimeError(_overlap_message({"pairs": pairs}))
            scene.frame_set(frame)
            api.sync(scene)
            parents = {}
            for obj in active:
                poses[obj.name].append(obj.matrix_world.copy())
                if obj.parent is not None:
                    parents[obj.name] = obj.parent.matrix_world.copy()
            parent_poses.append(parents)
            done = frame - start + 1
            if done == 1 or done == span or done % 10 == 0:
                print(f"rigidbody_bake progress {done}/{span} frame {frame}")

        for obj in active:
            if obj.parent is not None and obj.name in release_of:
                world_matrix = poses[obj.name][-1].copy()
                obj.parent = None
                obj.matrix_world = world_matrix
        _remove_bodies(simulated)
        for obj in active:
            if shape_of.get(obj.name) == "COMPOUND":
                _remove_bodies(list(obj.children))
        _clear_kinematic_keys(active)
        tracks = {}
        for obj in active:
            tracks[obj.name] = _write_keys(obj, poses[obj.name], start, legacy=legacy, parents=parent_poses)
        baked = True
    finally:
        if not baked:
            _restore_objects(object_state, added)
        else:
            _discard_action_copies(object_state)
            if created_world and scene.rigidbody_world is not None:
                blinder.ops.rigidbody.world_remove()
        if baked and built_floor and floor is not None and not keep_floor:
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
            "overlap_seconds": round(overlap_seconds, 6),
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
        "overlap_seconds": round(overlap_seconds, 6),
        "motion": summary,
        "tracks": tracks,
    }


def overlap_report(
    names: list[str],
    *,
    tolerance: float | None = None,
    focus: list[str] | None = None,
    shapes: dict | None = None,
    cache: dict | None = None,
) -> dict[str, Any]:
    """Return collider pairs whose penetration is deeper than the tolerance."""
    if not isinstance(names, list) or len(names) < 2:
        raise ValueError("'names' must list at least two meshes")
    objects = [_mesh(item) for item in names]
    built = [
        _cached_shape(obj, None if shapes is None else shapes.get(obj.name), cache)
        for obj in objects
    ]
    focus_names = set(focus) if focus else None
    pairs = []
    used = []
    for index, left in enumerate(built):
        for right in built[index + 1 :]:
            if focus_names is not None and left["name"] not in focus_names and right["name"] not in focus_names:
                continue
            if not _aabb_overlap(left["low"], left["high"], right["low"], right["high"]):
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


def _ensure_body(obj, kind: str, shape: str, added: list, *, contact_margin: float | None = None) -> None:
    if obj.rigid_body is None:
        _activate(obj)
        blinder.ops.rigidbody.object_add(type=kind)
        added.append(obj)
    else:
        obj.rigid_body.type = kind
    obj.rigid_body.collision_shape = shape
    if contact_margin is not None:
        obj.rigid_body.use_margin = True
        obj.rigid_body.collision_margin = contact_margin
    if kind == "ACTIVE" and obj.rigid_body.mass <= 0.0:
        obj.rigid_body.mass = 1.0


def _prepare_compound_children(parent, added: list, *, contact_margin: float | None = None) -> None:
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
        if contact_margin is not None:
            child.rigid_body.use_margin = True
            child.rigid_body.collision_margin = contact_margin


def _release_from_parent(obj) -> None:
    """Drop the parent at release so Bullet simulates the world pose."""
    if obj.parent is None:
        return
    from .animation import _action_fcurves

    world = obj.matrix_world.copy()
    obj.parent = None
    for curve in _action_fcurves(obj):
        if curve.data_path in ("location", "rotation_quaternion", "rotation_euler", "scale"):
            curve.keyframe_points.clear()
    obj.matrix_world = world


def _pose_stamp(obj) -> tuple:
    values = []
    stack = [obj]
    if obj.rigid_body is not None and obj.rigid_body.collision_shape == "COMPOUND":
        stack.extend(child for child in obj.children if child.type == "MESH")
    for item in stack:
        matrix = item.matrix_world
        values.extend(matrix[row][col] for row in range(4) for col in range(4))
    return tuple(values)


def _cached_shape(obj, requested, cache):
    if cache is None:
        return _shape(obj, requested)
    stamp = _pose_stamp(obj)
    hit = cache.get(obj.name)
    if hit is not None and hit[0] == stamp and hit[1] == requested:
        return hit[2]
    shape = _shape(obj, requested)
    cache[obj.name] = (stamp, requested, shape)
    return shape


def _key_kinematic(obj, start: int, release: int) -> None:
    body = obj.rigid_body
    body.kinematic = True
    body.keyframe_insert("kinematic", frame=start)
    if release > start:
        body.kinematic = True
        body.keyframe_insert("kinematic", frame=release - 1)
    body.kinematic = False
    body.keyframe_insert("kinematic", frame=release)


def _write_keys(obj, poses, start: int, *, legacy: bool, parents: list | None = None) -> list[dict[str, Any]]:
    track = []
    mode = obj.rotation_mode
    if not legacy:
        obj.rotation_mode = "QUATERNION"
    for offset, world in enumerate(poses):
        frame = start + offset
        matrix = world
        parent_matrix = None if parents is None else parents[offset].get(obj.name)
        if obj.parent is not None and parent_matrix is not None:
            matrix = parent_matrix.inverted() @ world
        elif obj.parent is not None:
            matrix = obj.parent.matrix_world.inverted() @ world
        location = matrix.to_translation()
        obj.location = location
        if legacy:
            obj.rotation_euler = matrix.to_euler(obj.rotation_mode, obj.rotation_euler)
            obj.keyframe_insert("location", frame=frame)
            obj.keyframe_insert("rotation_euler", frame=frame)
            quat = world.to_quaternion()
        else:
            obj.rotation_quaternion = matrix.to_quaternion()
            obj.keyframe_insert("location", frame=frame)
            obj.keyframe_insert("rotation_quaternion", frame=frame)
            quat = world.to_quaternion()
        track.append({
            "frame": frame,
            "location": [float(v) for v in world.to_translation()],
            "quaternion": [float(v) for v in quat],
        })
    if legacy:
        obj.rotation_mode = mode
    return track


def _snapshot_object(obj) -> dict[str, Any]:
    from .animation import _action_fcurves

    body = None
    if obj.rigid_body is not None:
        body = {
            "type": obj.rigid_body.type,
            "shape": obj.rigid_body.collision_shape,
            "margin": float(obj.rigid_body.collision_margin),
            "use_margin": bool(obj.rigid_body.use_margin),
            "kinematic": bool(obj.rigid_body.kinematic),
            "mass": float(obj.rigid_body.mass),
            "restitution": float(obj.rigid_body.restitution),
        }
    action_copy = None
    action_name = None
    slot = None
    drivers = []
    nla = []
    if obj.animation_data is not None:
        if obj.animation_data.action is not None:
            action_copy = obj.animation_data.action.copy()
            action_name = obj.animation_data.action.name
            slot = getattr(obj.animation_data, "action_slot", None)
            slot = None if slot is None else slot.identifier
        for driver in obj.animation_data.drivers:
            drivers.append({
                "path": driver.data_path,
                "index": driver.array_index,
                "expression": driver.driver.expression,
            })
        for track in obj.animation_data.nla_tracks:
            nla.append({
                "name": track.name,
                "strips": [
                    {
                        "name": strip.name,
                        "start": float(strip.frame_start),
                        "action": None if strip.action is None else strip.action.name,
                    }
                    for strip in track.strips
                ],
            })
    return {
        "name": obj.name,
        "body": body,
        "action_copy": action_copy,
        "action_name": action_name,
        "action_slot": slot,
        "drivers": drivers,
        "nla": nla,
        "had_action": bool(obj.animation_data and obj.animation_data.action),
        "parent": None if obj.parent is None else obj.parent.name,
        "parent_inverse": obj.matrix_parent_inverse.copy(),
        "matrix": obj.matrix_basis.copy(),
        "rotation_mode": obj.rotation_mode,
    }


def _restore_objects(states: list[dict[str, Any]], added: list) -> None:
    from .animation import _action_fcurves

    added_names = {obj.name for obj in added}
    for state in states:
        obj = blinder.data.objects.get(state["name"])
        if obj is None:
            continue
        if obj.name in added_names and obj.rigid_body is not None:
            _activate(obj)
            blinder.ops.rigidbody.object_remove()
        elif state["body"] is not None and obj.rigid_body is not None:
            saved = state["body"]
            obj.rigid_body.type = saved["type"]
            obj.rigid_body.collision_shape = saved["shape"]
            obj.rigid_body.use_margin = saved["use_margin"]
            obj.rigid_body.collision_margin = saved["margin"]
            obj.rigid_body.kinematic = saved["kinematic"]
            obj.rigid_body.mass = saved["mass"]
            if "restitution" in saved:
                obj.rigid_body.restitution = saved["restitution"]
        _restore_animation(obj, state)
        parent = None if state["parent"] is None else blinder.data.objects.get(state["parent"])
        obj.parent = parent
        obj.matrix_parent_inverse = state["parent_inverse"]
        obj.rotation_mode = state["rotation_mode"]
        obj.matrix_basis = state["matrix"]


def _restore_animation(obj, state: dict[str, Any]) -> None:
    """Put back the action copy, drivers, and NLA strips saved before the bake."""
    copy = state.get("action_copy")
    if copy is not None:
        obj.animation_data_create()
        current = obj.animation_data.action
        obj.animation_data.action = copy
        slot_id = state.get("action_slot")
        if slot_id and hasattr(copy, "slots"):
            slot = next((item for item in copy.slots if item.identifier == slot_id), None)
            if slot is not None:
                obj.animation_data.action_slot = slot
        if current is not None and current != copy and current.users == 0:
            blinder.data.actions.remove(current)
        saved_name = state.get("action_name")
        if saved_name and copy.name != saved_name and blinder.data.actions.get(saved_name) is None:
            copy.name = saved_name
    elif not state["had_action"] and obj.animation_data is not None:
        obj.animation_data.action = None
    if state.get("drivers") and obj.animation_data is not None:
        have = {(driver.data_path, driver.array_index) for driver in obj.animation_data.drivers}
        for saved in state["drivers"]:
            key = (saved["path"], saved["index"])
            if key in have:
                continue
            try:
                curve = obj.driver_add(saved["path"], saved["index"])
            except Exception:
                continue
            curve.driver.expression = saved["expression"]
    if state.get("nla") is not None and obj.animation_data is not None:
        have = {track.name for track in obj.animation_data.nla_tracks}
        for saved in state["nla"]:
            if saved["name"] in have:
                continue
            track = obj.animation_data.nla_tracks.new()
            track.name = saved["name"]
            for strip in saved["strips"]:
                action = None if strip["action"] is None else blinder.data.actions.get(strip["action"])
                if action is None:
                    continue
                track.strips.new(strip["name"], int(strip["start"]), action)


def _discard_action_copies(states: list[dict[str, Any]]) -> None:
    for state in states:
        copy = state.get("action_copy")
        if copy is not None and copy.users == 0 and copy.name in blinder.data.actions:
            blinder.data.actions.remove(copy)
        state["action_copy"] = None


def _clear_kinematic_keys(objects) -> None:
    from .animation import _action_fcurves

    for obj in objects:
        for curve in _action_fcurves(obj):
            if curve.data_path == "rigid_body.kinematic":
                curve.keyframe_points.clear()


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


def _world_is_only(scene, allowed: list) -> bool:
    world = scene.rigidbody_world
    if world is None or world.collection is None:
        return True
    allowed_names = {obj.name for obj in allowed}
    return all(obj.name in allowed_names for obj in world.collection.objects)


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


def _unique(vectors: list[Vector]) -> list[Vector]:
    found = []
    seen = set()
    for vector in vectors:
        if vector.length <= 1e-8:
            continue
        axis = vector.normalized()
        key = (round(axis.x, 4), round(axis.y, 4), round(axis.z, 4))
        flipped = (-key[0], -key[1], -key[2])
        if key in seen or flipped in seen:
            continue
        seen.add(key)
        found.append(axis)
    return found


def _bounds(points: list[Vector]) -> tuple[Vector, Vector]:
    if not points:
        zero = Vector((0.0, 0.0, 0.0))
        return zero, zero
    return (
        Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points))),
        Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points))),
    )


def _aabb_overlap(low_a, high_a, low_b, high_b) -> bool:
    return not (
        high_a.x < low_b.x or high_b.x < low_a.x
        or high_a.y < low_b.y or high_b.y < low_a.y
        or high_a.z < low_b.z or high_b.z < low_a.z
    )


def _mesh_is_convex(obj) -> bool:
    mesh = obj.data
    vertices = [vert.co for vert in mesh.vertices]
    for poly in mesh.polygons:
        normal = poly.normal
        if normal.length <= 1e-8:
            continue
        offset = normal.dot(mesh.vertices[poly.vertices[0]].co)
        for co in vertices:
            if normal.dot(co) - offset > 1e-4:
                return False
    return True


def _convex_part(obj) -> dict[str, Any]:
    points = [obj.matrix_world @ vert.co for vert in obj.data.vertices]
    normal_matrix = obj.matrix_world.to_3x3()
    normals = []
    edges = []
    mesh = obj.data
    for poly in mesh.polygons:
        axis = normal_matrix @ poly.normal
        if axis.length > 1e-8:
            normals.append(axis)
    for edge in mesh.edges:
        a = obj.matrix_world @ mesh.vertices[edge.vertices[0]].co
        b = obj.matrix_world @ mesh.vertices[edge.vertices[1]].co
        edges.append(b - a)
    low, high = _bounds(points)
    return {
        "kind": "convex",
        "points": points,
        "normals": _unique(normals),
        "edges": _unique(edges),
        "low": low,
        "high": high,
    }


def _mesh_part(obj) -> dict[str, Any]:
    mesh = obj.data
    mesh.calc_loop_triangles()
    triangles = []
    points = []
    for tri in mesh.loop_triangles:
        corners = [obj.matrix_world @ mesh.vertices[index].co for index in tri.vertices]
        low, high = _bounds(corners)
        triangles.append({"points": corners, "low": low, "high": high})
        points.extend(corners)
    low, high = _bounds(points)
    return {"kind": "mesh", "triangles": triangles, "low": low, "high": high, "points": points}


def _shape(obj, requested: str | None = None) -> dict[str, Any]:
    parts = []
    children = _collision_objects(obj)
    compound = len(children) > 1 or (
        obj.rigid_body is not None and obj.rigid_body.collision_shape == "COMPOUND"
    )
    if compound:
        parts = [_convex_part(child) for child in children]
    elif requested == "MESH" or (
        requested is None
        and (
            (obj.rigid_body is not None and obj.rigid_body.collision_shape == "MESH")
            or not _mesh_is_convex(obj)
        )
    ):
        parts = [_mesh_part(obj)]
    else:
        parts = [_convex_part(obj)]
    points = [point for part in parts for point in part.get("points", [])]
    low, high = _bounds(points)
    return {"name": obj.name, "parts": parts, "low": low, "high": high, "margin": _margin(obj)}


def _penetration_shapes(left, right) -> float:
    deepest = 0.0
    for part_a in left["parts"]:
        for part_b in right["parts"]:
            if not _aabb_overlap(part_a["low"], part_a["high"], part_b["low"], part_b["high"]):
                continue
            deepest = max(deepest, _part_depth(part_a, part_b))
    return deepest


def _part_depth(left, right) -> float:
    if left["kind"] == "convex" and right["kind"] == "convex":
        return _convex_depth(left["points"], left["normals"], left["edges"], right["points"], right["normals"], right["edges"])
    if left["kind"] == "mesh" and right["kind"] == "convex":
        return _mesh_convex_depth(left, right)
    if left["kind"] == "convex" and right["kind"] == "mesh":
        return _mesh_convex_depth(right, left)
    deepest = 0.0
    for tri_a in left["triangles"]:
        for tri_b in right["triangles"]:
            if not _aabb_overlap(tri_a["low"], tri_a["high"], tri_b["low"], tri_b["high"]):
                continue
            deepest = max(deepest, _triangle_depth(tri_a["points"], tri_b["points"]))
    return deepest


def _mesh_convex_depth(mesh, convex) -> float:
    deepest = 0.0
    for tri in mesh["triangles"]:
        if not _aabb_overlap(tri["low"], tri["high"], convex["low"], convex["high"]):
            continue
        deepest = max(deepest, _triangle_convex_depth(tri["points"], convex))
    return deepest


def _triangle_convex_depth(triangle, convex) -> float:
    normal = (triangle[1] - triangle[0]).cross(triangle[2] - triangle[0])
    edges = [triangle[1] - triangle[0], triangle[2] - triangle[1], triangle[0] - triangle[2]]
    return _convex_depth(triangle, _unique([normal]), _unique(edges), convex["points"], convex["normals"], convex["edges"])


def _triangle_depth(left, right) -> float:
    normal_a = (left[1] - left[0]).cross(left[2] - left[0])
    normal_b = (right[1] - right[0]).cross(right[2] - right[0])
    edges_a = _unique([left[1] - left[0], left[2] - left[1], left[0] - left[2]])
    edges_b = _unique([right[1] - right[0], right[2] - right[1], right[0] - right[2]])
    return _convex_depth(left, _unique([normal_a]), edges_a, right, _unique([normal_b]), edges_b)


def _convex_depth(points_a, normals_a, edges_a, points_b, normals_b, edges_b) -> float:
    del normals_a, edges_a, normals_b, edges_b
    if not points_a or not points_b:
        return 0.0
    return _gjk_depth(points_a, points_b)


def _support(points, direction: Vector) -> Vector:
    best = points[0]
    best_dot = best.dot(direction)
    for point in points[1:]:
        value = point.dot(direction)
        if value > best_dot:
            best = point
            best_dot = value
    return best


def _minkowski(points_a, points_b, direction: Vector) -> Vector:
    return _support(points_a, direction) - _support(points_b, -direction)


def _gjk_depth(points_a, points_b) -> float:
    direction = Vector((1.0, 0.0, 0.0))
    simplex = [_minkowski(points_a, points_b, direction)]
    direction = -simplex[0]
    hit = False
    for _ in range(48):
        if direction.length_squared <= 1e-16:
            hit = True
            break
        point = _minkowski(points_a, points_b, direction)
        if point.dot(direction) < -1e-8:
            return 0.0
        if any((point - old).length_squared <= 1e-16 for old in simplex):
            return 0.0
        simplex.append(point)
        hit, direction, simplex = _simplex_step(simplex)
        if hit:
            break
    if not hit or len(simplex) < 4:
        return 0.0
    return _epa_depth(points_a, points_b, simplex)


def _simplex_step(simplex: list[Vector]) -> tuple[bool, Vector, list[Vector]]:
    if len(simplex) == 2:
        b, a = simplex[0], simplex[1]
        ab = b - a
        ao = -a
        if ab.dot(ao) > 0.0:
            direction = ab.cross(ao).cross(ab)
            if direction.length_squared <= 1e-16:
                direction = Vector((ab.y, -ab.x, 0.0))
            return False, direction, simplex
        return False, ao, [a]
    if len(simplex) == 3:
        c, b, a = simplex[0], simplex[1], simplex[2]
        ab = b - a
        ac = c - a
        ao = -a
        abc = ab.cross(ac)
        if abc.cross(ac).dot(ao) > 0.0:
            if ac.dot(ao) > 0.0:
                return False, ac.cross(ao).cross(ac), [c, a]
            if ab.dot(ao) > 0.0:
                return False, ab.cross(ao).cross(ab), [b, a]
            return False, ao, [a]
        if ab.cross(abc).dot(ao) > 0.0:
            if ab.dot(ao) > 0.0:
                return False, ab.cross(ao).cross(ab), [b, a]
            return False, ao, [a]
        if abc.dot(ao) > 0.0:
            return False, abc, simplex
        return False, -abc, [b, c, a]
    d, c, b, a = simplex[0], simplex[1], simplex[2], simplex[3]
    ao = -a
    faces = ((a, b, c, d), (a, c, d, b), (a, d, b, c))
    for p, q, r, opposite in faces:
        normal = (q - p).cross(r - p)
        if normal.dot(opposite - p) > 0.0:
            normal = -normal
        if normal.dot(ao) > 0.0:
            return False, normal, [r, q, p]
    return True, Vector((0.0, 0.0, 0.0)), simplex


def _epa_depth(points_a, points_b, simplex: list[Vector]) -> float:
    faces = [
        (simplex[0], simplex[1], simplex[2]),
        (simplex[0], simplex[2], simplex[3]),
        (simplex[0], simplex[3], simplex[1]),
        (simplex[1], simplex[3], simplex[2]),
    ]
    centroid = (simplex[0] + simplex[1] + simplex[2] + simplex[3]) * 0.25
    oriented = []
    for a, b, c in faces:
        normal = (b - a).cross(c - a)
        if normal.length_squared <= 1e-16:
            continue
        if normal.dot(centroid - a) > 0.0:
            a, b, c = a, c, b
            normal = -normal
        oriented.append((a, b, c, normal.normalized()))
    for _ in range(48):
        if not oriented:
            return 0.0
        closest = min(oriented, key=lambda face: face[0].dot(face[3]))
        distance = closest[0].dot(closest[3])
        point = _minkowski(points_a, points_b, closest[3])
        advance = point.dot(closest[3]) - distance
        if advance <= 1e-6:
            return max(distance, 0.0)
        kept = []
        edges = []
        for face in oriented:
            if face[3].dot(point - face[0]) > 1e-8:
                edges.extend(((face[0], face[1]), (face[1], face[2]), (face[2], face[0])))
            else:
                kept.append(face)
        boundary = []
        for edge in edges:
            reverse = (edge[1], edge[0])
            if reverse in edges:
                continue
            boundary.append(edge)
        for start, end in boundary:
            normal = (end - start).cross(point - start)
            if normal.length_squared <= 1e-16:
                continue
            if normal.dot(centroid - start) > 0.0:
                normal = -normal
            kept.append((start, end, point, normal.normalized()))
        oriented = kept
    if not oriented:
        return 0.0
    return max(min(face[0].dot(face[3]) for face in oriented), 0.0)


def _axis_overlap(points_a, points_b, axis) -> float:
    proj_a = [point.dot(axis) for point in points_a]
    proj_b = [point.dot(axis) for point in points_b]
    return min(max(proj_a), max(proj_b)) - max(min(proj_a), min(proj_b))
