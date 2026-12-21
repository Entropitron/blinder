# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fracture a mesh, blast the shards, and bake a vertex-animation pack.

``fracture_mesh`` splits the source. Each shard gets a radial or directional
impulse, angular spin, gravity, and a floor bounce. ``rigidbody_bake`` records
one shard when Bullet is available. The VAT pack stores a merged rest mesh,
per-shard pivots, UV2 shard indices, and position-offset plus rotation textures.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np


def destroy(
    name: str,
    output_dir: str,
    *,
    count: int = 6,
    seed: int = 0,
    frames: int = 16,
    fps: float = 24.0,
    mode: str = "radial",
    origin: list | None = None,
    direction: list | None = None,
    strength: float = 4.0,
    spin: float = 6.0,
    gravity: float = 9.81,
    floor: float = 0.0,
    bounce: float = 0.35,
) -> dict:
    """Fracture ``name``, simulate the blast, and write shard animation plus a VAT pack."""
    import blinder
    from .fracture import fracture_mesh
    from .rigidbody import rigidbody_bake

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if mode not in ("radial", "directional"):
        raise ValueError("mode must be radial or directional")
    frames = _int(frames, "frames", 2, 48)
    count = _int(count, "count", 2, 64)
    seed = _int(seed, "seed", 0, 1_000_000)
    fps = _positive(fps, "fps")
    strength = _positive(strength, "strength")
    spin = _nonnegative(spin, "spin")
    gravity = _nonnegative(gravity, "gravity")
    bounce = float(bounce)
    if not math.isfinite(bounce) or not 0.0 <= bounce <= 1.0:
        raise ValueError("bounce must be between 0 and 1")
    floor = float(floor)
    if not math.isfinite(floor):
        raise ValueError("floor must be a finite height")

    source = blinder.data.objects.get(name)
    if source is None or source.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")
    fractured = fracture_mesh(name, count=count, seed=seed)
    shards = [blinder.data.objects[piece["name"]] for piece in fractured["pieces"]]
    blast_origin = _vec(origin, _center(source))
    blast_dir = _vec(direction, (0.0, 0.0, 1.0))
    if blast_dir.length < 1e-8:
        raise ValueError("direction must be a nonzero vector")
    blast_dir.normalize()

    rigid = None
    if shards and blinder.app.build_options.bullet:
        try:
            rigid = rigidbody_bake(shards[0].name, frames=frames, shape="CONVEX_HULL")
        except Exception as exc:
            rigid = {"ok": False, "error": str(exc)}

    rng = np.random.default_rng(seed)
    states = []
    for shard in shards:
        _set_origin(shard)
        pivot = np.array(shard.matrix_world.translation, dtype=np.float64)
        offset = pivot - np.array(blast_origin, dtype=np.float64)
        if mode == "radial":
            heading = offset / max(float(np.linalg.norm(offset)), 1e-6)
        else:
            heading = np.array(blast_dir, dtype=np.float64)
        velocity = heading * strength
        axis = rng.normal(size=3)
        axis = axis / max(float(np.linalg.norm(axis)), 1e-6)
        states.append({
            "object": shard,
            "pivot": pivot,
            "velocity": velocity,
            "axis": axis,
            "spin": float(spin),
            "angle": 0.0,
        })

    dt = 1.0 / fps
    tracks = {shard.name: [] for shard in shards}
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = frames
    for frame in range(1, frames + 1):
        for state in states:
            if frame > 1:
                state["velocity"][2] -= gravity * dt
                state["pivot"] = state["pivot"] + state["velocity"] * dt
                state["angle"] += state["spin"] * dt
                if state["pivot"][2] < floor:
                    state["pivot"][2] = floor
                    if state["velocity"][2] < 0.0:
                        state["velocity"][2] *= -bounce
                        state["velocity"][0] *= 0.8
                        state["velocity"][1] *= 0.8
            shard = state["object"]
            shard.location = tuple(float(v) for v in state["pivot"])
            shard.rotation_mode = "QUATERNION"
            shard.rotation_quaternion = _axis_angle(state["axis"], state["angle"])
            shard.keyframe_insert("location", frame=frame)
            shard.keyframe_insert("rotation_quaternion", frame=frame)
            tracks[shard.name].append({
                "location": [float(v) for v in state["pivot"]],
                "quaternion": [float(v) for v in shard.rotation_quaternion],
            })

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    vat = _write_vat(shards, tracks, out, fps, frames)
    travel = []
    for shard in shards:
        start = np.array(tracks[shard.name][0]["location"])
        end = np.array(tracks[shard.name][-1]["location"])
        travel.append(float(np.linalg.norm(end - start)))
    return {
        "ok": True,
        "source": name,
        "shards": [shard.name for shard in shards],
        "shard_count": len(shards),
        "frames": [1, frames],
        "fps": fps,
        "mode": mode,
        "mean_travel_m": float(sum(travel) / max(len(travel), 1)),
        "max_travel_m": float(max(travel) if travel else 0.0),
        "rigidbody": rigid,
        "vat": vat,
    }


def _write_vat(shards, tracks, out: Path, fps: float, frames: int) -> dict:
    import blinder
    import bmesh

    merged = bmesh.new()
    pivots = []
    rest_positions = []
    shard_of_vert = []
    try:
        for index, shard in enumerate(shards):
            pivot = np.array(tracks[shard.name][0]["location"], dtype=np.float64)
            pivots.append(pivot.tolist())
            mesh = shard.data
            vert_map = {}
            for vert in mesh.vertices:
                world = shard.matrix_world @ vert.co
                vert_map[vert.index] = len(merged.verts)
                merged.verts.new((float(world.x), float(world.y), float(world.z)))
                rest_positions.append([float(world.x), float(world.y), float(world.z)])
                shard_of_vert.append(index)
            merged.verts.ensure_lookup_table()
            for poly in mesh.polygons:
                try:
                    merged.faces.new([merged.verts[vert_map[i]] for i in poly.vertices])
                except ValueError:
                    continue
        mesh_data = blinder.data.meshes.new("DestructionVAT")
        merged.to_mesh(mesh_data)
    finally:
        merged.free()
    uv = mesh_data.uv_layers.new(name="UV2")
    for poly in mesh_data.polygons:
        for loop_index in poly.loop_indices:
            vert_index = mesh_data.loops[loop_index].vertex_index
            shard_index = shard_of_vert[vert_index]
            uv.data[loop_index].uv = ((shard_index + 0.5) / max(len(shards), 1), 0.5)
    obj = blinder.data.objects.new("DestructionVAT", mesh_data)
    blinder.context.scene.collection.objects.link(obj)

    rest = np.asarray(rest_positions, dtype=np.float64)
    offsets = np.zeros((frames, len(rest), 3), dtype=np.float64)
    rotations = np.zeros((frames, len(shards), 4), dtype=np.float64)
    for frame in range(frames):
        for shard_index, shard in enumerate(shards):
            sample = tracks[shard.name][frame]
            rotations[frame, shard_index] = sample["quaternion"]
            pivot0 = np.array(tracks[shard.name][0]["location"], dtype=np.float64)
            pivot = np.array(sample["location"], dtype=np.float64)
            quat = sample["quaternion"]
            for vert_index, owner in enumerate(shard_of_vert):
                if owner != shard_index:
                    continue
                local = rest[vert_index] - pivot0
                spun = _rotate(local, quat)
                offsets[frame, vert_index] = (pivot + spun) - rest[vert_index]

    pos_bounds = _bounds(offsets)
    rot_bounds = _bounds(rotations)
    pos_path = out / "vat_position.exr"
    rot_path = out / "vat_rotation.exr"
    _write_exr(pos_path, _encode(offsets, pos_bounds))
    _write_exr(rot_path, _encode(rotations, rot_bounds))
    decoded = _decode(_encode(offsets, pos_bounds), pos_bounds)
    decode_error = float(np.max(np.abs(decoded - offsets))) if offsets.size else 0.0
    meta = {
        "fps": fps,
        "frames": frames,
        "shards": len(shards),
        "vertices": int(len(rest)),
        "pivots": pivots,
        "position_bounds": pos_bounds,
        "rotation_bounds": rot_bounds,
        "position_texture": pos_path.name,
        "rotation_texture": rot_path.name,
        "uv2": "UV2",
        "mesh": obj.name,
    }
    meta_path = out / "vat.json"
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {
        "directory": str(out),
        "mesh": obj.name,
        "position_texture": str(pos_path),
        "rotation_texture": str(rot_path),
        "metadata": str(meta_path),
        "position_size": [int(len(rest)), int(frames)],
        "rotation_size": [int(len(shards)), int(frames)],
        "decode_error": decode_error,
        "bounds": pos_bounds,
    }


def _write_exr(path: Path, rgb: np.ndarray) -> None:
    import blinder

    height, width = rgb.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=False, float_buffer=True)
    try:
        rgba = np.ones((height, width, 4), dtype=np.float32)
        rgba[..., :3] = rgb.astype(np.float32)
        image.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).ravel())
        image.filepath_raw = str(path)
        image.file_format = "OPEN_EXR"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _encode(values: np.ndarray, bounds: dict) -> np.ndarray:
    low = np.array(bounds["min"], dtype=np.float64)
    high = np.array(bounds["max"], dtype=np.float64)
    span = np.maximum(high - low, 1e-8)
    scaled = (values - low) / span
    if scaled.shape[-1] == 4:
        rgb = np.zeros(scaled.shape[:2] + (3,), dtype=np.float64)
        rgb[..., 0] = scaled[..., 0]
        rgb[..., 1] = scaled[..., 1]
        rgb[..., 2] = 0.5 * (scaled[..., 2] + scaled[..., 3])
        return rgb
    return scaled


def _decode(encoded: np.ndarray, bounds: dict) -> np.ndarray:
    low = np.array(bounds["min"], dtype=np.float64)
    high = np.array(bounds["max"], dtype=np.float64)
    span = np.maximum(high - low, 1e-8)
    return encoded * span + low


def _bounds(values: np.ndarray) -> dict:
    flat = values.reshape(-1, values.shape[-1])
    return {
        "min": [float(v) for v in flat.min(axis=0)],
        "max": [float(v) for v in flat.max(axis=0)],
    }


def _set_origin(obj) -> None:
    import blinder

    for other in blinder.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    blinder.context.view_layer.objects.active = obj
    blinder.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")


def _center(obj):
    corners = [obj.matrix_world @ __import__("mathutils").Vector(corner) for corner in obj.bound_box]
    acc = corners[0].copy()
    for corner in corners[1:]:
        acc += corner
    return acc / len(corners)


def _axis_angle(axis, angle):
    from mathutils import Quaternion, Vector

    return Quaternion(Vector(tuple(float(v) for v in axis)), float(angle))


def _rotate(vector, quat) -> np.ndarray:
    w, x, y, z = quat
    qvec = np.array([x, y, z], dtype=np.float64)
    uv = np.cross(qvec, vector)
    uuv = np.cross(qvec, uv)
    return vector + 2.0 * (w * uv + uuv)


def _vec(value, fallback):
    from mathutils import Vector

    if value is None:
        return Vector(fallback)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("expected three numbers")
    point = Vector((float(value[0]), float(value[1]), float(value[2])))
    if not all(math.isfinite(v) for v in point):
        raise ValueError("vector must be finite")
    return point


def _int(value, label, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value


def _positive(value, label) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{label} must be a positive number")
    return number


def _nonnegative(value, label) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{label} must be a nonnegative number")
    return number
