# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake a Bullet rigid-body drop onto keyframes.

The named mesh is an active body. ``collider`` is a passive body. When
``collider`` is omitted, a thin floor is built under the mesh. Each frame
from 1 through ``frames`` is simulated and stored as location and rotation
keyframes. The rigid-body settings are removed afterward so playback follows
those keys.
"""

from __future__ import annotations

from typing import Any

import blinder

from . import api

_SHAPES = ("BOX", "SPHERE", "CAPSULE", "CONVEX_HULL")


def rigidbody_bake(
    name: str,
    *,
    collider: str | None = None,
    frames: int = 16,
    shape: str = "BOX",
) -> dict[str, Any]:
    """Drop ``name`` under gravity and bake the rigid-body motion."""
    if not blinder.app.build_options.bullet:
        raise RuntimeError("This build does not include Bullet (WITH_BULLET is off)")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a mesh name")
    if isinstance(frames, bool) or not isinstance(frames, int) or not 2 <= frames <= 48:
        raise ValueError("'frames' must be an integer from 2 to 48")
    if shape not in _SHAPES:
        raise ValueError(f"'shape' must be one of {', '.join(_SHAPES)}")
    body = api.get_object(name)
    api._require_mesh(body)
    if len(body.data.polygons) == 0:
        raise ValueError(f"{body.name!r} has no faces")
    built_floor = False
    if collider is None:
        floor = _floor_under(body)
        built_floor = True
    else:
        if not isinstance(collider, str) or not collider.strip():
            raise ValueError("'collider' must be a mesh name")
        floor = api.get_object(collider)
        api._require_mesh(floor)
        if len(floor.data.polygons) == 0:
            raise ValueError(f"{floor.name!r} has no faces")
        if floor == body:
            raise ValueError("'collider' must be a different mesh")

    scene = blinder.context.scene
    scene.gravity = (0.0, 0.0, -9.81)
    scene.frame_start = 1
    scene.frame_end = frames
    scene.frame_set(1)
    if scene.rigidbody_world is None:
        blinder.ops.rigidbody.world_add()

    _activate(body)
    blinder.ops.rigidbody.object_add(type="ACTIVE")
    body.rigid_body.collision_shape = shape
    body.rigid_body.mass = 1.0
    _activate(floor)
    blinder.ops.rigidbody.object_add(type="PASSIVE")
    floor.rigid_body.collision_shape = "BOX"
    api.sync(scene)

    # Bullet writes the simulated pose onto the evaluated object. The
    # original location stays put, so record world matrices first and
    # copy them onto the object before inserting keys.
    poses = []
    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        poses.append(body.matrix_world.copy())
    start = poses[0].to_translation()
    end = poses[-1].to_translation()

    for frame, mat in enumerate(poses, start=1):
        scene.frame_set(frame)
        body.location = mat.to_translation()
        body.rotation_euler = mat.to_euler(body.rotation_mode, body.rotation_euler)
        body.keyframe_insert(data_path="location", frame=frame)
        body.keyframe_insert(data_path="rotation_euler", frame=frame)

    _activate(body)
    blinder.ops.rigidbody.objects_remove()
    _activate(floor)
    blinder.ops.rigidbody.objects_remove()
    scene.frame_set(frames)

    return {
        "object": body.name,
        "collider": floor.name,
        "built_floor": built_floor,
        "frames": frames,
        "frame_start": 1,
        "frame_end": frames,
        "shape": shape,
        "start_z": round(start.z, 6),
        "end_z": round(end.z, 6),
        "drop": round(start.z - end.z, 6),
    }


def _activate(obj: blinder.types.Object) -> None:
    view_layer = blinder.context.view_layer
    for other in list(view_layer.objects):
        if other.select_get():
            other.select_set(False)
    obj.select_set(True)
    view_layer.objects.active = obj


def _floor_under(body: blinder.types.Object) -> blinder.types.Object:
    world = [body.matrix_world @ vert.co for vert in body.data.vertices]
    low_z = min(co.z for co in world)
    span_x = max(co.x for co in world) - min(co.x for co in world)
    span_y = max(co.y for co in world) - min(co.y for co in world)
    pad = max(span_x, span_y, 1.0)
    center = body.matrix_world.translation
    return api.create_cube(
        f"{body.name}_Floor",
        size=1.0,
        location=(center.x, center.y, low_z - pad * 0.5 - 0.05),
        scale=(pad * 2.0, pad * 2.0, 0.1),
    )
