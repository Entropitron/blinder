# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Warp a locomotion clip onto a 3D path.

The root follows the spline, yaw tracks the tangent, bank follows curvature,
and pitch follows terrain slope. A world directory can supply the path through
``world_route.plan``, and ``world_path.analyze`` can score the same load.
"""

from __future__ import annotations

import math

import numpy as np


def follow(
    armature: str,
    path: list | None = None,
    *,
    clip: str = "walk",
    speed: float = 1.0,
    fps: float = 24.0,
    stride: float = 0.45,
    bank: float = 0.35,
    terrain: str | None = None,
    world_dir: str | None = None,
    start: list | None = None,
    goal: list | None = None,
    size: list | None = None,
    bounds: list | None = None,
    spacing: float = 0.5,
    load_aabbs: list | None = None,
) -> dict:
    """Bake a locomotion clip that follows ``path`` and return adherence metrics."""
    import blinder
    from .anim_synth import synthesize

    arm = _armature(armature)
    speed = _positive(speed, "speed")
    fps = _positive(fps, "fps")
    stride = _positive(stride, "stride")
    bank = float(bank)
    if not math.isfinite(bank) or bank < 0.0:
        raise ValueError("bank must be a nonnegative number")
    points, route = _path_points(path, world_dir, start, goal, size, bounds, spacing)
    samples = _resample(points, max(stride / max(speed, 0.25), 0.05))
    if len(samples) < 2:
        raise ValueError("path must span at least two samples")

    cycle = synthesize(arm.name, clip if clip in ("walk", "run", "trot", "gallop") else "walk", fps=fps, cycles=1, in_place=True)
    poses = _sample_action(arm, cycle["frames"][0], cycle["frames"][1])
    cycle_len = max(len(poses) - 1, 1)

    if arm.animation_data is None:
        arm.animation_data_create()
    action = blinder.data.actions.new(f"{arm.name}_path")
    arm.animation_data.action = action
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = len(samples)

    root = _root_name(arm)
    rest = _rest_root(arm, root)
    errors = []
    pitches = []
    banks = []
    for index, point in enumerate(samples):
        pose = poses[index % cycle_len]
        _apply_pose(arm, pose)
        tangent, slope, curve = _frame_axes(samples, index)
        height = _terrain_height(terrain, point)
        target = np.array([point[0], point[1], rest[2] + (height - samples[0][2])], dtype=np.float64)
        _place_root(arm, root, rest, target, tangent, slope, curve * bank)
        blinder.context.view_layer.update()
        world = np.array(arm.matrix_world @ arm.pose.bones[root].head, dtype=np.float64)
        errors.append(float(np.linalg.norm(world[:2] - target[:2])))
        pitches.append(float(slope))
        banks.append(float(curve * bank))
        for bone in arm.pose.bones:
            bone.rotation_mode = "QUATERNION"
            bone.keyframe_insert("rotation_quaternion", frame=index + 1)
            bone.keyframe_insert("location", frame=index + 1)

    world_cost = None
    if world_dir and load_aabbs is not None:
        from .world_path import analyze

        world_cost = analyze(world_dir, load_aabbs)

    return {
        "ok": True,
        "armature": arm.name,
        "clip": clip,
        "frames": [1, len(samples)],
        "fps": fps,
        "path_length_m": float(_length(points)),
        "max_path_error_m": max(errors) if errors else 0.0,
        "mean_path_error_m": float(sum(errors) / max(len(errors), 1)),
        "max_slope_rad": max((abs(value) for value in pitches), default=0.0),
        "max_bank_rad": max((abs(value) for value in banks), default=0.0),
        "route": route,
        "world_cost": None if world_cost is None else {"cells": world_cost.get("cells")},
    }


def _armature(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("armature must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"armature {name!r} was not found")
    return obj


def _positive(value, label: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{label} must be a positive number")
    return number


def _path_points(path, world_dir, start, goal, size, bounds, spacing):
    route = None
    if path is None:
        if not world_dir or start is None or goal is None or size is None or bounds is None:
            raise ValueError("path or world_dir with start, goal, size, and bounds is required")
        from .world_route import plan

        route = plan(world_dir, start, goal, size, bounds, spacing)
        if not route.get("found"):
            raise ValueError(f"world route was not found: {route.get('reason')}")
        # world_route stores Y-up feet; the scene is Z-up.
        path = [[foot[0], foot[2], foot[1]] for foot in route["feet"]]
    if not isinstance(path, list) or len(path) < 2:
        raise ValueError("path must contain at least two points")
    points = []
    for index, item in enumerate(path):
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ValueError(f"path[{index}] must be three numbers")
        point = [float(item[0]), float(item[1]), float(item[2])]
        if not all(math.isfinite(value) for value in point):
            raise ValueError(f"path[{index}] must be finite")
        points.append(point)
    return points, route


def _resample(points: list, step: float) -> list:
    length = _length(points)
    count = max(2, int(math.ceil(length / step)) + 1)
    samples = []
    for index in range(count):
        samples.append(_at_distance(points, length * index / (count - 1)))
    return samples


def _length(points: list) -> float:
    total = 0.0
    for left, right in zip(points, points[1:]):
        total += math.dist(left, right)
    return total


def _at_distance(points: list, distance: float) -> list:
    remaining = max(distance, 0.0)
    for left, right in zip(points, points[1:]):
        span = math.dist(left, right)
        if span < 1e-9:
            continue
        if remaining <= span:
            t = remaining / span
            return [left[axis] + (right[axis] - left[axis]) * t for axis in range(3)]
        remaining -= span
    return list(points[-1])


def _frame_axes(samples: list, index: int) -> tuple:
    prev = samples[max(index - 1, 0)]
    nxt = samples[min(index + 1, len(samples) - 1)]
    delta = [nxt[axis] - prev[axis] for axis in range(3)]
    horiz = math.hypot(delta[0], delta[1])
    yaw = math.atan2(delta[0], delta[1]) if horiz > 1e-8 else 0.0
    slope = math.atan2(delta[2], max(horiz, 1e-8))
    curve = 0.0
    if 0 < index < len(samples) - 1:
        a = samples[index - 1]
        b = samples[index]
        c = samples[index + 1]
        v1 = (b[0] - a[0], b[1] - a[1])
        v2 = (c[0] - b[0], c[1] - b[1])
        n1 = math.hypot(*v1)
        n2 = math.hypot(*v2)
        if n1 > 1e-8 and n2 > 1e-8:
            cross = v1[0] * v2[1] - v1[1] * v2[0]
            dot = v1[0] * v2[0] + v1[1] * v2[1]
            curve = math.atan2(cross, dot)
    return yaw, slope, curve


def _terrain_height(terrain: str | None, point: list) -> float:
    if not terrain:
        return float(point[2])
    import blinder
    from mathutils import Vector

    obj = blinder.data.objects.get(terrain)
    if obj is None:
        raise ValueError(f"terrain {terrain!r} was not found")
    origin = Vector((point[0], point[1], point[2] + 5.0))
    direction = Vector((0.0, 0.0, -1.0))
    hit, location, _normal, _index = obj.ray_cast(obj.matrix_world.inverted() @ origin, obj.matrix_world.inverted().to_3x3() @ direction)
    if hit:
        world = obj.matrix_world @ location
        return float(world.z)
    return float(point[2])


def _sample_action(arm, start: int, end: int) -> list[dict]:
    import blinder

    poses = []
    for frame in range(start, end + 1):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        poses.append({
            bone.name: (bone.rotation_quaternion.copy(), bone.location.copy(), bone.scale.copy())
            for bone in arm.pose.bones
        })
    return poses


def _apply_pose(arm, pose: dict) -> None:
    for name, (quat, location, scale) in pose.items():
        bone = arm.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = quat
        bone.location = location
        bone.scale = scale


def _root_name(arm) -> str:
    for name in ("root", "pelvis", "hips"):
        if name in arm.pose.bones:
            return name
    return arm.pose.bones[0].name


def _rest_root(arm, root: str):
    import blinder

    blinder.context.scene.frame_set(blinder.context.scene.frame_start)
    # Rest is the bind pose, not the first animated frame.
    bone = arm.data.bones[root]
    head = arm.matrix_world @ bone.head_local
    return np.array([head.x, head.y, head.z], dtype=np.float64)


def _place_root(arm, root: str, rest, target, yaw: float, slope: float, bank: float) -> None:
    from mathutils import Vector

    bone = arm.pose.bones[root]
    delta = Vector((float(target[0] - rest[0]), float(target[1] - rest[1]), float(target[2] - rest[2])))
    local = arm.matrix_world.inverted().to_3x3() @ delta
    rest_basis = arm.data.bones[root].matrix_local.to_3x3().inverted()
    bone.location = rest_basis @ local
    _rotate(arm, root, (0.0, 0.0, 1.0), yaw)
    _rotate(arm, root, (1.0, 0.0, 0.0), -slope)
    _rotate(arm, root, (0.0, 1.0, 0.0), bank)


def _rotate(arm, name, axis, angle) -> None:
    if name not in arm.pose.bones or abs(angle) < 1e-8:
        return
    import blinder
    from mathutils import Matrix, Quaternion, Vector

    blinder.context.view_layer.update()
    bone = arm.pose.bones[name]
    head = arm.matrix_world @ bone.head
    rotation = Quaternion(Vector(axis), float(angle))
    world = arm.matrix_world @ bone.matrix
    pivot = Matrix.Translation(head)
    posed = pivot @ rotation.to_matrix().to_4x4() @ pivot.inverted() @ world
    bone.matrix = arm.matrix_world.inverted() @ posed
    bone.rotation_mode = "QUATERNION"
    blinder.context.view_layer.update()
