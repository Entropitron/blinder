# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drape a cloth mesh onto a collider and bake the motion.

The mass-spring solver is stubbed in this build, so the drape is geometric:
each cloth vertex drops along world -Z until it meets the collider, or the
collider's lowest point when the ray misses. The drop is stored as one shape
key per frame. Those keys are keyed from frame 1 so a USD export with
``export_animation`` writes blend-shape weight time samples.
"""

from __future__ import annotations

from typing import Any

import blinder
from mathutils import Vector

from . import api

_PROP = "blinder_cloth_drape"


def cloth_drape(
    collider: str,
    *,
    cloth: str | None = None,
    frames: int = 6,
    resolution: int = 8,
) -> dict[str, Any]:
    """Drape ``cloth`` onto ``collider``. When ``cloth`` is omitted, a grid is built above it."""
    if isinstance(frames, bool) or not isinstance(frames, int) or not 2 <= frames <= 32:
        raise ValueError("'frames' must be an integer from 2 to 32")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 2 <= resolution <= 32:
        raise ValueError("'resolution' must be an integer from 2 to 32")
    collider_obj = api.get_object(collider)
    collider_mesh = api._require_mesh(collider_obj)
    if len(collider_mesh.polygons) == 0:
        raise ValueError(f"{collider_obj.name!r} has no faces")
    if cloth is None:
        cloth_obj = _grid_above(collider_obj, resolution)
    else:
        if not isinstance(cloth, str) or not cloth.strip():
            raise ValueError("'cloth' must be a mesh name")
        cloth_obj = api.get_object(cloth)
        api._require_mesh(cloth_obj)
        if len(cloth_obj.data.polygons) == 0:
            raise ValueError(f"{cloth_obj.name!r} has no faces")
    targets = _rest_positions(cloth_obj, collider_obj)
    basis = [Vector(vert.co) for vert in cloth_obj.data.vertices]
    if cloth_obj.data.shape_keys is None:
        cloth_obj.shape_key_add(name="Basis", from_mix=False)
    names: list[str] = []
    for index in range(1, frames + 1):
        blend = index / frames
        key_name = f"Drape_{index:02d}"
        key = cloth_obj.shape_key_add(name=key_name, from_mix=False)
        for item, start, end in zip(key.data, basis, targets):
            item.co = start.lerp(end, blend)
        names.append(key.name)
    _keyframe_keys(cloth_obj, names, frames)
    cloth_obj[_PROP] = collider_obj.name
    moved = sum((end - start).length for start, end in zip(basis, targets)) / max(len(basis), 1)
    return {
        "cloth": cloth_obj.name,
        "collider": collider_obj.name,
        "frames": frames,
        "frame_start": 1,
        "frame_end": frames,
        "shape_keys": ["Basis", *names],
        "mean_travel": round(moved, 6),
    }


def _grid_above(collider: blinder.types.Object, resolution: int) -> blinder.types.Object:
    world = [collider.matrix_world @ vert.co for vert in collider.data.vertices]
    low = Vector((min(co.x for co in world), min(co.y for co in world), min(co.z for co in world)))
    high = Vector((max(co.x for co in world), max(co.y for co in world), max(co.z for co in world)))
    span = high - low
    pad = max(span.x, span.y, 0.1) * 0.05
    z = high.z + max(span.z, 0.1) * 0.35
    verts = []
    for row in range(resolution):
        y = low.y - pad + (span.y + 2 * pad) * row / (resolution - 1)
        for col in range(resolution):
            x = low.x - pad + (span.x + 2 * pad) * col / (resolution - 1)
            verts.append((x, y, z))
    faces = []
    for row in range(resolution - 1):
        for col in range(resolution - 1):
            a = row * resolution + col
            faces.append((a, a + 1, a + resolution + 1, a + resolution))
    mesh = blinder.data.meshes.new(f"{collider.name}_Cloth_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(f"{collider.name}_Cloth", mesh)
    collection = collider.users_collection[0] if collider.users_collection else blinder.context.scene.collection
    collection.objects.link(obj)
    return obj


def _rest_positions(cloth: blinder.types.Object, collider: blinder.types.Object) -> list[Vector]:
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    world = [collider.matrix_world @ vert.co for vert in collider.data.vertices]
    floor = min(co.z for co in world)
    ceiling = max(co.z for co in world) + 1.0
    inverse = cloth.matrix_world.inverted()
    down = Vector((0.0, 0.0, -1.0))
    targets: list[Vector] = []
    for vert in cloth.data.vertices:
        point = cloth.matrix_world @ vert.co
        origin = Vector((point.x, point.y, ceiling))
        hit, location, _normal, _index = collider.ray_cast(origin, down, depsgraph=depsgraph)
        landed = Vector(location) if hit else Vector((point.x, point.y, floor))
        landed.z += 0.002
        targets.append(inverse @ landed)
    return targets


def _keyframe_keys(cloth: blinder.types.Object, names: list[str], frames: int) -> None:
    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = frames
    keys = cloth.data.shape_keys.key_blocks
    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        for index, name in enumerate(names, start=1):
            keys[name].value = 1.0 if index == frame else 0.0
            keys[name].keyframe_insert("value", frame=frame)
    scene.frame_set(1)
