# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake 3D particle bursts and ribbon trails to animated meshes.

Particles integrate gravity, drag, and a curl-noise turbulence field, then
bounce on a floor or a collider mesh. Point presets become instanced meshes.
Slash and lightning presets become ribbon meshes with shape-key frames.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "sparks",
    "embers",
    "dust",
    "rain",
    "snow",
    "magic_swirl",
    "slash_ribbon",
    "lightning_arc",
)
_RIBBONS = {"slash_ribbon", "lightning_arc"}


def bake(
    output_dir: str,
    *,
    preset: str = "sparks",
    count: int = 24,
    frames: int = 16,
    fps: float = 24.0,
    seed: int = 0,
    origin: list | None = None,
    gravity: float | None = None,
    drag: float | None = None,
    turbulence: float = 0.6,
    floor: float = 0.0,
    bounce: float | None = None,
    collider: str | None = None,
    ribbon_width: float = 0.05,
    samples: int = 12,
) -> dict:
    """Simulate ``preset`` and write animated meshes plus glTF and USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    count = _int(count, "count", 1, 256)
    frames = _int(frames, "frames", 2, 48)
    samples = _int(samples, "samples", 3, 64)
    seed = _int(seed, "seed", 0, 1_000_000)
    fps = _positive(fps, "fps")
    turbulence = _nonnegative(turbulence, "turbulence")
    ribbon_width = _positive(ribbon_width, "ribbon_width")
    floor = float(floor)
    if not math.isfinite(floor):
        raise ValueError("floor must be a finite height")
    if collider is not None and (not isinstance(collider, str) or not collider):
        raise ValueError("collider must be a mesh object name")

    spec = _spec(preset)
    g = spec["gravity"] if gravity is None else float(gravity)
    if not math.isfinite(g):
        raise ValueError("gravity must be finite")
    drag_v = spec["drag"] if drag is None else float(drag)
    if not math.isfinite(drag_v) or drag_v < 0.0:
        raise ValueError("drag must be a finite number >= 0")
    bounce_v = spec["bounce"] if bounce is None else float(bounce)
    if not math.isfinite(bounce_v) or not 0.0 <= bounce_v <= 1.0:
        raise ValueError("bounce must be between 0 and 1")

    start = np.array(_vec(origin, spec["origin"]), dtype=np.float64)
    tree = _collider_tree(collider) if collider else None
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = frames

    if preset in _RIBBONS:
        report = _bake_ribbon(
            preset, start, frames, fps, seed, samples, ribbon_width, floor, bounce_v, tree, g, drag_v, turbulence
        )
    else:
        report = _bake_points(
            preset, spec, start, count, frames, fps, seed, g, drag_v, turbulence, floor, bounce_v, tree
        )

    meta_path = out / f"{preset}.json"
    meta_path.write_text(json.dumps(report["tracks"], indent=2), encoding="utf-8")
    glb = out / f"{preset}.glb"
    usd = out / f"{preset}.usda"
    morph = preset in _RIBBONS
    blinder.ops.export_scene.gltf(
        filepath=str(glb),
        export_format="GLB",
        export_animations=True,
        export_morph=morph,
        export_force_sampling=True,
        export_optimize_animation_size=False,
    )
    blinder.ops.wm.usd_export(
        filepath=str(usd),
        export_animation=True,
        export_shapekeys=morph,
    )
    report.update({
        "ok": True,
        "preset": preset,
        "frames": frames,
        "fps": fps,
        "files": {"json": str(meta_path), "glb": str(glb), "usd": str(usd)},
    })
    report.pop("tracks")
    return report


def _bake_points(preset, spec, start, count, frames, fps, seed, gravity, drag, turbulence, floor, bounce, tree) -> dict:
    import blinder

    rng = np.random.default_rng(seed)
    pos = np.repeat(start[None, :], count, axis=0)
    vel = _emit(preset, spec, count, rng)
    radius = spec["radius"]
    tracks = []
    objects = []
    for index in range(count):
        mesh = blinder.data.meshes.new(f"{preset}_{index:03d}")
        _sphere(mesh, radius)
        obj = blinder.data.objects.new(mesh.name, mesh)
        blinder.context.scene.collection.objects.link(obj)
        objects.append(obj)
        tracks.append([])

    dt = 1.0 / fps
    bounce_events = 0
    min_z = float(pos[:, 2].min())
    for frame in range(1, frames + 1):
        if frame > 1:
            for index in range(count):
                accel = np.array((0.0, 0.0, gravity), dtype=np.float64)
                accel += _curl(pos[index], frame * dt, seed) * turbulence
                if preset == "magic_swirl":
                    radial = pos[index] - start
                    accel += np.array((-radial[1], radial[0], 0.15), dtype=np.float64) * 2.0
                vel[index] = (vel[index] + accel * dt) * math.exp(-drag * dt)
                previous = pos[index].copy()
                pos[index] = pos[index] + vel[index] * dt
                hit = _resolve(pos[index], vel[index], floor, bounce, radius, tree, previous)
                pos[index], vel[index], bounced = hit
                if bounced:
                    bounce_events += 1
        min_z = min(min_z, float(pos[:, 2].min()))
        for index, obj in enumerate(objects):
            obj.location = tuple(float(v) for v in pos[index])
            obj.keyframe_insert("location", frame=frame)
            tracks[index].append([float(v) for v in pos[index]])

    stacked = np.asarray(tracks, dtype=np.float64)
    return {
        "kind": "particles",
        "count": count,
        "objects": [obj.name for obj in objects],
        "bounds": {
            "min": stacked.reshape(-1, 3).min(axis=0).tolist(),
            "max": stacked.reshape(-1, 3).max(axis=0).tolist(),
        },
        "min_z": min_z,
        "bounce_events": bounce_events,
        "travel_m": float(np.linalg.norm(stacked[:, -1] - stacked[:, 0], axis=1).mean()),
        "tracks": tracks,
        "ribbon": None,
    }


def _bake_ribbon(preset, start, frames, fps, seed, samples, width, floor, bounce, tree, gravity, drag, turbulence) -> dict:
    import blinder

    rng = np.random.default_rng(seed)
    paths = []
    for frame in range(frames):
        t = frame / max(frames - 1, 1)
        if preset == "slash_ribbon":
            paths.append(_slash_path(start, t, samples, rng))
        else:
            paths.append(_lightning_path(start, t, samples, rng, seed))
        paths[-1][:, 2] = np.maximum(paths[-1][:, 2], floor)

    verts0, faces, uvs = _ribbon_mesh(paths[0], width)
    mesh = blinder.data.meshes.new(preset)
    mesh.from_pydata(verts0.tolist(), [], faces)
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop in mesh.loops:
        uv.data[loop.index].uv = uvs[loop.vertex_index]
    obj = blinder.data.objects.new(preset, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis")
    keys = []
    for frame, path in enumerate(paths, start=1):
        verts, _, _ = _ribbon_mesh(path, width)
        key = obj.shape_key_add(name=f"Frame{frame:02d}")
        for index, co in enumerate(verts):
            key.data[index].co = tuple(float(v) for v in co)
        keys.append(key)

    for frame in range(1, frames + 1):
        for index, key in enumerate(keys, start=1):
            key.value = 1.0 if index == frame else 0.0
            key.keyframe_insert("value", frame=frame)

    centers = np.asarray([path for path in paths])
    segments = np.linalg.norm(np.diff(centers, axis=1), axis=2)
    u_values = [uvs[i][0] for i in range(0, len(uvs), 2)]
    return {
        "kind": "ribbon",
        "count": 1,
        "objects": [obj.name],
        "bounds": {
            "min": centers.reshape(-1, 3).min(axis=0).tolist(),
            "max": centers.reshape(-1, 3).max(axis=0).tolist(),
        },
        "min_z": float(centers[..., 2].min()),
        "bounce_events": 0,
        "travel_m": float(np.linalg.norm(centers[-1, -1] - centers[0, 0])),
        "tracks": centers.tolist(),
        "ribbon": {
            "samples": samples,
            "vertices": int(len(mesh.vertices)),
            "faces": int(len(mesh.polygons)),
            "uv_span": float(max(u_values) - min(u_values)),
            "uv_monotonic": bool(all(u_values[i] <= u_values[i + 1] + 1e-9 for i in range(len(u_values) - 1))),
            "min_segment_m": float(segments.min()),
            "max_segment_m": float(segments.max()),
            "shape_keys": len(keys),
        },
    }


def _slash_path(start, t, samples, rng) -> np.ndarray:
    path = np.zeros((samples, 3), dtype=np.float64)
    for index in range(samples):
        u = index / max(samples - 1, 1)
        age = t * 0.65 + u * 0.35
        angle = -0.8 + age * 2.2
        path[index] = start + np.array((math.cos(angle) * 0.8, math.sin(angle) * 0.35, 0.4 + age * 0.5))
    return path


def _lightning_path(start, t, samples, rng, seed) -> np.ndarray:
    end = start + np.array((1.2, 0.2, -0.8))
    path = np.zeros((samples, 3), dtype=np.float64)
    local = np.random.default_rng(seed + int(t * 1000))
    for index in range(samples):
        u = index / max(samples - 1, 1)
        jitter = local.normal(scale=0.08 * math.sin(u * math.pi), size=3)
        path[index] = start * (1.0 - u) + end * u + jitter
    path[0] = start
    path[-1] = end
    return path


def _ribbon_mesh(path: np.ndarray, width: float):
    samples = len(path)
    verts = []
    uvs = []
    for index, point in enumerate(path):
        if index == 0:
            tangent = path[1] - path[0]
        elif index == samples - 1:
            tangent = path[-1] - path[-2]
        else:
            tangent = path[index + 1] - path[index - 1]
        side = np.cross(tangent, np.array((0.0, 0.0, 1.0)))
        if float(np.linalg.norm(side)) < 1e-8:
            side = np.array((1.0, 0.0, 0.0))
        side = side / float(np.linalg.norm(side)) * (width * 0.5)
        verts.append((point - side).tolist())
        verts.append((point + side).tolist())
        u = index / max(samples - 1, 1)
        uvs.append((u, 0.0))
        uvs.append((u, 1.0))
    faces = []
    for index in range(samples - 1):
        a = index * 2
        faces.append((a, a + 1, a + 3, a + 2))
    return np.asarray(verts, dtype=np.float64), faces, uvs


def _emit(preset, spec, count, rng) -> np.ndarray:
    direction = np.asarray(spec["direction"], dtype=np.float64)
    direction = direction / max(float(np.linalg.norm(direction)), 1e-8)
    vel = np.zeros((count, 3), dtype=np.float64)
    for index in range(count):
        jitter = rng.normal(scale=spec["spread"], size=3)
        vel[index] = direction * spec["speed"] + jitter
        if preset == "magic_swirl":
            vel[index] = np.array((-jitter[1], jitter[0], 0.4)) * spec["speed"]
    return vel


def _curl(point: np.ndarray, time: float, seed: int) -> np.ndarray:
    eps = 0.08
    def potential(p):
        x, y, z = p
        phase = seed * 0.17
        return np.array((
            math.sin(y * 1.7 + time + phase) + math.cos(z * 1.3 - time),
            math.sin(z * 1.5 - time + phase) + math.cos(x * 1.1 + time),
            math.sin(x * 1.9 + time * 0.7 + phase) + math.cos(y * 1.4 - time),
        ))
    dx = (potential(point + (eps, 0, 0)) - potential(point - (eps, 0, 0))) / (2 * eps)
    dy = (potential(point + (0, eps, 0)) - potential(point - (0, eps, 0))) / (2 * eps)
    dz = (potential(point + (0, 0, eps)) - potential(point - (0, 0, eps))) / (2 * eps)
    return np.array((dy[2] - dz[1], dz[0] - dx[2], dx[1] - dy[0]))


def _resolve(pos, vel, floor, bounce, radius, tree, previous=None):
    bounced = False
    pos = np.array(pos, dtype=np.float64, copy=True)
    vel = np.array(vel, dtype=np.float64, copy=True)
    if pos[2] < floor + radius:
        pos[2] = floor + radius
        if vel[2] < 0.0:
            vel[2] *= -bounce
            vel[0] *= 0.85
            vel[1] *= 0.85
            bounced = True
    if tree is not None:
        contact = None
        if previous is not None:
            delta = pos - previous
            distance = float(np.linalg.norm(delta))
            if distance > 1e-8:
                direction = delta / distance
                hit = tree.ray_cast(tuple(float(v) for v in previous), tuple(float(v) for v in direction), distance + radius)
                if hit[0] is not None:
                    contact = hit
        if contact is None:
            nearest = tree.find_nearest(tuple(float(v) for v in pos))
            if nearest[0] is not None and nearest[3] < radius:
                contact = nearest
        if contact is not None:
            normal = np.array(contact[1], dtype=np.float64)
            length = float(np.linalg.norm(normal))
            if length > 1e-8:
                normal /= length
                pos = np.array(contact[0], dtype=np.float64) + normal * radius
                closing = float(np.dot(vel, normal))
                if closing < 0.0:
                    vel = vel - (1.0 + bounce) * closing * normal
                    bounced = True
    return pos, vel, bounced


def _collider_tree(name: str):
    import blinder
    from mathutils.bvhtree import BVHTree

    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"collider mesh {name!r} was not found")
    depsgraph = blinder.context.evaluated_depsgraph_get()
    return BVHTree.FromObject(obj, depsgraph)


def _sphere(mesh, radius: float) -> None:
    verts = []
    faces = []
    rings = 4
    segs = 6
    verts.append((0.0, 0.0, radius))
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        for seg in range(segs):
            theta = math.tau * seg / segs
            verts.append((
                radius * math.sin(phi) * math.cos(theta),
                radius * math.sin(phi) * math.sin(theta),
                radius * math.cos(phi),
            ))
    verts.append((0.0, 0.0, -radius))
    for seg in range(segs):
        faces.append((0, 1 + seg, 1 + (seg + 1) % segs))
    for ring in range(rings - 2):
        for seg in range(segs):
            a = 1 + ring * segs + seg
            b = 1 + ring * segs + (seg + 1) % segs
            c = 1 + (ring + 1) * segs + (seg + 1) % segs
            d = 1 + (ring + 1) * segs + seg
            faces.append((a, d, c, b))
    south = len(verts) - 1
    base = 1 + (rings - 2) * segs
    for seg in range(segs):
        faces.append((south, base + (seg + 1) % segs, base + seg))
    mesh.from_pydata(verts, [], faces)
    mesh.update()


def _spec(preset: str) -> dict:
    table = {
        "sparks": {"origin": (0, 0, 0.4), "direction": (0, 0, 1), "speed": 3.2, "spread": 1.1, "gravity": -9.81, "drag": 0.3, "bounce": 0.4, "radius": 0.02},
        "embers": {"origin": (0, 0, 0.2), "direction": (0, 0, 1), "speed": 0.5, "spread": 0.25, "gravity": 0.3, "drag": 0.8, "bounce": 0.1, "radius": 0.025},
        "dust": {"origin": (0, 0, 0.3), "direction": (0.2, 0, 0.1), "speed": 0.3, "spread": 0.2, "gravity": -0.4, "drag": 1.2, "bounce": 0.05, "radius": 0.03},
        "rain": {"origin": (0, 0, 1.6), "direction": (0, 0, -1), "speed": 4.0, "spread": 0.3, "gravity": -12.0, "drag": 0.05, "bounce": 0.15, "radius": 0.015},
        "snow": {"origin": (0, 0, 1.4), "direction": (0, 0, -1), "speed": 0.4, "spread": 0.2, "gravity": -1.2, "drag": 0.9, "bounce": 0.0, "radius": 0.02},
        "magic_swirl": {"origin": (0, 0, 0.6), "direction": (0, 0, 1), "speed": 1.2, "spread": 0.4, "gravity": 0.0, "drag": 0.2, "bounce": 0.2, "radius": 0.02},
        "slash_ribbon": {"origin": (0, 0, 0.8), "direction": (1, 0, 0), "speed": 1.0, "spread": 0.0, "gravity": 0.0, "drag": 0.0, "bounce": 0.0, "radius": 0.02},
        "lightning_arc": {"origin": (0, 0, 1.2), "direction": (1, 0, -1), "speed": 1.0, "spread": 0.0, "gravity": 0.0, "drag": 0.0, "bounce": 0.0, "radius": 0.02},
    }
    return table[preset]


def _vec(value, fallback):
    if value is None:
        return tuple(float(v) for v in fallback)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("origin must be a 3-vector")
    out = tuple(float(v) for v in value)
    if not all(math.isfinite(v) for v in out):
        raise ValueError("origin must be finite")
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
