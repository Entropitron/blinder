# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Guide-curve hair and fur dynamics.

Strands keep a pinned root and integrate wind, gravity, root-motion inertia,
stiffness, and damping. A head or shoulder capsule pushes penetrating points
back out. The bake writes animated hair-card shape keys and USD.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np


def bake(
    name: str,
    output_dir: str,
    *,
    frames: int = 12,
    fps: float = 24.0,
    wind: list | None = None,
    wind_strength: float = 1.5,
    gravity: float = 9.81,
    stiffness: float = 12.0,
    damping: float = 0.35,
    inertia: float = 1.0,
    motion: float = 0.04,
    capsule_radius: float = 0.18,
    capsule_center: list | None = None,
    capsule_height: float = 0.4,
) -> dict:
    """Simulate groom ``name`` and bake animated card morphs."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    frames = _int(frames, "frames", 2, 48)
    fps = _positive(fps, "fps")
    wind_strength = _nonnegative(wind_strength, "wind_strength")
    gravity = _nonnegative(gravity, "gravity")
    stiffness = _positive(stiffness, "stiffness")
    damping = _nonnegative(damping, "damping")
    inertia = _nonnegative(inertia, "inertia")
    motion = _nonnegative(motion, "motion")
    capsule_radius = _positive(capsule_radius, "capsule_radius")
    capsule_height = _positive(capsule_height, "capsule_height")
    wind_dir = np.asarray(_vec(wind, (1.0, 0.0, 0.0)), dtype=np.float64)
    wind_dir /= max(float(np.linalg.norm(wind_dir)), 1e-8)

    groom = blinder.data.objects.get(name)
    if groom is None or groom.type != "CURVES" or groom.data is None:
        raise ValueError(f"groom {name!r} was not found")
    strands = _read_strands(groom)
    if not strands:
        raise ValueError(f"{name!r} has no strands")

    center = np.asarray(_vec(capsule_center, _center(strands)), dtype=np.float64)
    axis_a = center + np.array((0.0, 0.0, -capsule_height * 0.5))
    axis_b = center + np.array((0.0, 0.0, capsule_height * 0.5))

    dt = 1.0 / fps
    state = [strand.copy() for strand in strands]
    velocity = [np.zeros_like(strand) for strand in strands]
    rest = [strand.copy() for strand in strands]
    history = []
    root_prev = [strand[0].copy() for strand in strands]
    clearance = 1e9
    tip_travel = 0.0
    tips0 = np.array([strand[-1] for strand in strands])

    for frame in range(frames):
        phase = frame / max(frames - 1, 1)
        shift = np.array((math.sin(phase * math.tau) * motion, 0.0, 0.0))
        for index, strand in enumerate(state):
            root = rest[index][0] + shift
            root_vel = (root - root_prev[index]) / dt
            root_prev[index] = root.copy()
            strand[0] = root
            velocity[index][0] = 0.0
            for point in range(1, len(strand)):
                target = strand[point - 1] + (rest[index][point] - rest[index][point - 1])
                accel = (target - strand[point]) * stiffness
                accel += wind_dir * wind_strength
                accel += np.array((0.0, 0.0, -gravity))
                accel -= root_vel * inertia
                velocity[index][point] = (velocity[index][point] + accel * dt) * math.exp(-damping * dt * 8.0)
                strand[point] = strand[point] + velocity[index][point] * dt
                pushed, dist = _capsule(strand[point], axis_a, axis_b, capsule_radius)
                strand[point] = pushed
                clearance = min(clearance, dist)
            state[index] = strand
        history.append([strand.copy() for strand in state])
        tips = np.array([strand[-1] for strand in state])
        tip_travel = max(tip_travel, float(np.linalg.norm(tips - tips0, axis=1).max()))

    _write_strands(groom, state)
    cards = _card_mesh(history)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    glb = out / "groom_sim.glb"
    usd = out / "groom_sim.usda"
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = frames
    blinder.ops.export_scene.gltf(
        filepath=str(glb),
        export_format="GLB",
        export_animations=True,
        export_morph=True,
        export_force_sampling=True,
        export_optimize_animation_size=False,
    )
    blinder.ops.wm.usd_export(filepath=str(usd), export_animation=True, export_shapekeys=True)
    return {
        "ok": True,
        "groom": groom.name,
        "cards": cards,
        "strands": len(strands),
        "frames": frames,
        "tip_travel_m": tip_travel,
        "capsule_clearance_m": float(clearance),
        "capsule_radius_m": capsule_radius,
        "files": {"glb": str(glb), "usd": str(usd)},
    }


def _read_strands(groom) -> list[np.ndarray]:
    data = groom.data
    strands = []
    world = groom.matrix_world
    for curve in data.curves:
        points = []
        for point in curve.points:
            co = world @ point.position
            points.append((co.x, co.y, co.z))
        if len(points) >= 2:
            strands.append(np.asarray(points, dtype=np.float64))
    return strands


def _write_strands(groom, strands) -> None:
    from mathutils import Vector

    inverse = groom.matrix_world.inverted()
    flat = []
    for strand in strands:
        for point in strand:
            local = inverse @ Vector(tuple(float(v) for v in point))
            flat.extend((local.x, local.y, local.z))
    groom.data.points.foreach_set("position", flat)
    groom.data.update_tag()


def _card_mesh(history) -> str:
    import blinder

    first = history[0]
    verts, faces = _ribbons(first)
    mesh = blinder.data.meshes.new("GroomSimCards")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis")
    keys = []
    for frame, strands in enumerate(history, start=1):
        frame_verts, _ = _ribbons(strands)
        key = obj.shape_key_add(name=f"Frame{frame:02d}")
        for index, co in enumerate(frame_verts):
            key.data[index].co = co
        keys.append(key)
    for frame in range(1, len(history) + 1):
        for index, key in enumerate(keys, start=1):
            key.value = 1.0 if index == frame else 0.0
            key.keyframe_insert("value", frame=frame)
    return obj.name


def _ribbons(strands):
    verts = []
    faces = []
    for strand in strands:
        base = len(verts)
        for point in strand:
            side = np.array((0.01, 0.0, 0.0))
            verts.append(tuple(float(v) for v in point - side))
            verts.append(tuple(float(v) for v in point + side))
        for index in range(len(strand) - 1):
            a = base + index * 2
            faces.append((a, a + 1, a + 3, a + 2))
    return verts, faces


def _capsule(point, axis_a, axis_b, radius):
    segment = axis_b - axis_a
    length2 = float(np.dot(segment, segment)) or 1e-8
    t = float(np.clip(np.dot(point - axis_a, segment) / length2, 0.0, 1.0))
    closest = axis_a + segment * t
    delta = point - closest
    dist = float(np.linalg.norm(delta))
    if dist < radius:
        normal = delta / dist if dist > 1e-8 else np.array((1.0, 0.0, 0.0))
        point = closest + normal * radius
        dist = radius
    return point, dist


def _center(strands) -> tuple[float, float, float]:
    roots = np.array([strand[0] for strand in strands])
    mean = roots.mean(axis=0)
    return (float(mean[0]), float(mean[1]), float(mean[2]))


def _vec(value, fallback):
    if value is None:
        return tuple(float(v) for v in fallback)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("expected a 3-vector")
    out = tuple(float(v) for v in value)
    if not all(math.isfinite(v) for v in out):
        raise ValueError("vector must be finite")
    return out


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


def _positive(value, name) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return number


def _nonnegative(value, name) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{name} must be a finite number >= 0")
    return number
