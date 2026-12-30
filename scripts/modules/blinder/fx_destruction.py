# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fracture a mesh, simulate every shard in one Bullet bake, and write a VAT pack.

``fracture_mesh`` splits the source. Every shard is an active body in the same
bake, so pieces collide with each other, the floor, and any animated colliders.
With no impulse, ``strength`` and ``spin`` stay zero and the pieces fall and
crack under gravity, including when a piece is released on ``frame_start``.
An explosion happens only when the caller sets ``strength`` or ``spin`` above
zero. Release can be ordered by height, by direction, or by an explicit frame
per piece. A failed bake fails the call.
The floor built for the bake is removed afterward. The returned tracks are the
keyframes that play. The VAT pack stores a merged rest mesh, per-shard pivots,
UV2 shard indices, and position-offset plus rotation textures.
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
    strength: float = 0.0,
    spin: float = 0.0,
    gravity: float = 9.81,
    floor: float = 0.0,
    bounce: float = 0.35,
    frame_start: int = 1,
    release: str | None = None,
    release_frames: dict | None = None,
    release_start: int | None = None,
    carrier: str | None = None,
    colliders: list | None = None,
    substeps_per_frame: int | None = None,
    solver_iterations: int | None = None,
) -> dict:
    """Fracture ``name``, simulate every shard, and write animation plus a VAT pack."""
    import blinder
    from .fracture import fracture_mesh
    from .rigidbody import rigidbody_bake

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if mode not in ("radial", "directional", "gravity"):
        raise ValueError("mode must be radial, directional, or gravity")
    frames = _int(frames, "frames", 2, 100000)
    count = _int(count, "count", 2, 1000)
    seed = _int(seed, "seed", 0, 1_000_000)
    frame_start = _int(frame_start, "frame_start", -100000, 100000)
    fps = _positive(fps, "fps")
    strength = _nonnegative(strength, "strength")
    spin = _nonnegative(spin, "spin")
    gravity = _nonnegative(gravity, "gravity")
    bounce = float(bounce)
    if not math.isfinite(bounce) or not 0.0 <= bounce <= 1.0:
        raise ValueError("bounce must be between 0 and 1")
    floor = float(floor)
    if not math.isfinite(floor):
        raise ValueError("floor must be a finite height")
    if mode == "gravity":
        strength = 0.0
        spin = 0.0
        if release is None and release_frames is None:
            release = "height"
    if release is not None and release not in ("height", "direction", "frames"):
        raise ValueError("release must be height, direction, or frames")
    if release_frames is not None and not isinstance(release_frames, (dict, list)):
        raise ValueError("release_frames must be an object of piece name to frame, or a list of frames by piece index")
    if colliders is not None and (
        not isinstance(colliders, list) or not all(isinstance(item, str) and item for item in colliders)
    ):
        raise ValueError("colliders must be a list of mesh names")

    source = blinder.data.objects.get(name)
    if source is None or source.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")
    if not blinder.app.build_options.bullet:
        raise RuntimeError("This build does not include Bullet (WITH_BULLET is off)")
    blinder.context.view_layer.update()
    blast_origin = _vec(origin, _center(source))
    blast_dir = _vec(direction, (0.0, 0.0, 1.0))
    if blast_dir.length < 1e-8:
        raise ValueError("direction must be a nonzero vector")
    blast_dir.normalize()
    carrier_obj = None
    if carrier is not None:
        carrier_obj = blinder.data.objects.get(carrier)
        if carrier_obj is None:
            raise ValueError(f"carrier {carrier!r} was not found")
    if colliders:
        for collider in colliders:
            if blinder.data.objects.get(collider) is None:
                raise ValueError(f"collider {collider!r} was not found")
    if isinstance(release_frames, dict):
        for key, frame in release_frames.items():
            if not isinstance(key, str) or not key:
                raise ValueError("release_frames keys must be piece names")
            if isinstance(frame, bool) or not isinstance(frame, int):
                raise ValueError("release_frames values must be frames")
    if isinstance(release_frames, list) and any(
        isinstance(frame, bool) or not isinstance(frame, int) for frame in release_frames
    ):
        raise ValueError("release_frames list must contain frames")

    scene = blinder.context.scene
    saved_gravity = tuple(scene.gravity)
    saved_start = scene.frame_start
    saved_end = scene.frame_end
    saved_fps = scene.render.fps
    shards = []
    floor_obj = None
    finished = False
    timing = {}
    objects_before = set(blinder.data.objects.keys())
    try:
        import time

        started = time.perf_counter()
        fractured = fracture_mesh(name, count=count, seed=seed)
        timing["fracture"] = time.perf_counter() - started
        shards = [blinder.data.objects[piece["name"]] for piece in fractured["pieces"]]
        if isinstance(release_frames, list) and len(release_frames) != len(shards):
            raise ValueError("release_frames list must have one frame per piece")
        for shard in shards:
            _set_origin(shard)
        if carrier_obj is not None:
            for shard in shards:
                world = shard.matrix_world.copy()
                shard.parent = carrier_obj
                shard.matrix_world = world

        frame_end = frame_start + frames - 1
        releases = _release_frames(
            shards,
            release=release,
            release_frames=release_frames,
            release_start=frame_start if release_start is None else release_start,
            frame_start=frame_start,
            frame_end=frame_end,
            direction=blast_dir,
        )
        scene.render.fps = int(round(fps))
        scene.gravity = (0.0, 0.0, -gravity)
        floor_obj = _floor_at(shards, floor, frame_start, frame_end, fps, carrier_obj)
        passive = [floor_obj.name]
        if colliders:
            passive.extend(colliders)
        if carrier_obj is not None and carrier_obj.name not in passive:
            passive.append(carrier_obj.name)

        preroll = []
        # The start frame does not create Bullet bodies, so a piece released on
        # frame_start would stay put for several frames. Begin the bake three
        # frames early, keep those frames kinematic, and drop the extra samples.
        bake_start = frame_start - 3
        bake_frames = frames + 3
        if strength > 0.0 or spin > 0.0:
            # The outward key runs on the frame before release, while the piece
            # is still kinematic.
            preroll = _prime_impulse(
                shards, releases, blast_origin, blast_dir, mode, strength, spin, seed, fps, bake_start
            )
        started = time.perf_counter()
        rigid = rigidbody_bake(
            bodies=[shard.name for shard in shards],
            colliders=passive,
            frames=bake_frames,
            frame_start=bake_start,
            shape="CONVEX_HULL",
            shapes={
                floor_obj.name: "BOX",
                **({carrier_obj.name: "MESH"} if carrier_obj is not None else {}),
                **{collider: "MESH" for collider in (colliders or [])},
            },
            releases=releases,
            overlap="report",
            keep_floor=True,
            restitution=bounce,
            substeps_per_frame=substeps_per_frame,
            solver_iterations=solver_iterations,
        )
        timing["bake"] = time.perf_counter() - started
        timing["overlap"] = float(rigid.get("overlap_seconds", 0.0))

        tracks = {}
        for shard in shards:
            if shard.parent is not None:
                world = shard.matrix_world.copy()
                shard.parent = None
                shard.matrix_world = world
            samples = rigid["tracks"][shard.name]
            if bake_start != frame_start:
                samples = samples[frame_start - bake_start :]
            tracks[shard.name] = [
                {"location": sample["location"], "quaternion": sample["quaternion"]}
                for sample in samples
            ]
            _trim_shot_keys(shard, frame_start, frame_end)
        _delete_object(floor_obj)
        floor_obj = None
        scene.frame_start = frame_start
        scene.frame_end = frame_end

        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        vat = _write_vat(shards, tracks, out, fps, frames, rest_frame=frame_start)
        timing["vat"] = time.perf_counter() - started
        finished = True
    except BaseException:
        for shard in shards:
            if shard.name in blinder.data.objects:
                _delete_object(shard)
        if floor_obj is not None:
            _delete_object(floor_obj)
        for created in set(blinder.data.objects.keys()) - objects_before:
            if created == "DestructionVAT" or created.startswith("DestructionVAT"):
                obj = blinder.data.objects.get(created)
                if obj is not None:
                    _delete_object(obj)
        raise
    finally:
        scene.gravity = saved_gravity
        if not finished:
            scene.render.fps = saved_fps
            scene.frame_start = saved_start
            scene.frame_end = saved_end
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
        "frames": [frame_start, frame_end],
        "fps": fps,
        "mode": mode,
        "releases": releases,
        "mean_travel_m": float(sum(travel) / max(len(travel), 1)),
        "max_travel_m": float(max(travel) if travel else 0.0),
        "rigidbody": {
            "bodies": rigid["bodies"],
            "frames": rigid["frames"],
            "frame_start": rigid["frame_start"],
            "frame_end": rigid["frame_end"],
            "overlap": rigid["overlap"],
            "motion": rigid["motion"],
        },
        "tracks": tracks,
        "vat": vat,
        "preroll": preroll,
        "timing": {key: round(value, 6) for key, value in timing.items()},
    }


def _write_vat(shards, tracks, out: Path, fps: float, frames: int, *, rest_frame: int) -> dict:
    import blinder
    import bmesh

    scene = blinder.context.scene
    saved_frame = scene.frame_current
    # Rest pose and pivots both come from the first baked frame, not whatever
    # frame the scene happened to be on.
    scene.frame_set(rest_frame)
    blinder.context.view_layer.update()
    merged = bmesh.new()
    pivots = []
    rest_chunks = []
    shard_of_vert = []
    try:
        for index, shard in enumerate(shards):
            pivot = np.array(tracks[shard.name][0]["location"], dtype=np.float64)
            pivots.append(pivot.tolist())
            mesh = shard.data
            world = _world_vertices(shard)
            vert_map = {}
            for local_index, point in enumerate(world):
                vert_map[local_index] = len(merged.verts)
                merged.verts.new((float(point[0]), float(point[1]), float(point[2])))
            rest_chunks.append(world)
            shard_of_vert.extend([index] * len(world))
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
        scene.frame_set(saved_frame)
        blinder.context.view_layer.update()
    uv = mesh_data.uv_layers.new(name="UV2")
    for poly in mesh_data.polygons:
        for loop_index in poly.loop_indices:
            vert_index = mesh_data.loops[loop_index].vertex_index
            shard_index = shard_of_vert[vert_index]
            uv.data[loop_index].uv = ((shard_index + 0.5) / max(len(shards), 1), 0.5)
    obj = blinder.data.objects.new("DestructionVAT", mesh_data)
    blinder.context.scene.collection.objects.link(obj)

    rest = np.concatenate(rest_chunks, axis=0) if rest_chunks else np.zeros((0, 3), dtype=np.float64)
    offsets = np.zeros((frames, len(rest), 3), dtype=np.float64)
    rotations = np.zeros((frames, len(shards), 4), dtype=np.float64)
    owners = np.asarray(shard_of_vert, dtype=np.int32)
    for shard_index, shard in enumerate(shards):
        chosen = np.flatnonzero(owners == shard_index)
        if chosen.size == 0:
            continue
        track = tracks[shard.name]
        quat_track = np.asarray([sample["quaternion"] for sample in track], dtype=np.float64)
        pivot_track = np.asarray([sample["location"] for sample in track], dtype=np.float64)
        rotations[:, shard_index] = quat_track
        pivot0 = pivot_track[0]
        quat0 = quat_track[0]
        local = rest[chosen] - pivot0
        # Rest vertices already include the first-frame world rotation.
        relative = _quat_mul_many(quat_track, _quat_conjugate(quat0))
        spun = _rotate_many_frames(local, relative)
        offsets[:, chosen] = pivot_track[:, None, :] + spun - rest[chosen]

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


def _release_frames(shards, *, release, release_frames, release_start, frame_start, frame_end, direction):
    if isinstance(release_frames, list):
        found = {}
        for shard, frame in zip(shards, release_frames):
            if not frame_start <= frame <= frame_end:
                raise ValueError(f"release frame for {shard.name!r} must be inside the shot")
            found[shard.name] = frame
        return found
    if release_frames:
        found = {}
        for shard in shards:
            if shard.name not in release_frames:
                raise ValueError(f"release_frames is missing {shard.name!r}")
            frame = release_frames[shard.name]
            if isinstance(frame, bool) or not isinstance(frame, int) or not frame_start <= frame <= frame_end:
                raise ValueError(f"release frame for {shard.name!r} must be inside the shot")
            found[shard.name] = frame
        return found
    if release is None:
        return {shard.name: frame_start for shard in shards}
    if isinstance(release_start, bool) or not isinstance(release_start, int):
        raise ValueError("release_start must be an integer")
    ordered = list(shards)
    if release == "height":
        ordered.sort(key=lambda shard: _center(shard).z, reverse=True)
    elif release == "direction":
        axis = direction.normalized()
        ordered.sort(key=lambda shard: _center(shard).dot(axis), reverse=True)
    else:
        raise ValueError("release frames needs release_frames")
    # Leave the last fifth of the shot for the final pieces to fall.
    last_release = frame_start + max(int((frame_end - frame_start) * 0.8), 0)
    last_release = min(max(last_release, release_start), frame_end)
    span = max(last_release - release_start, 0)
    found = {}
    last = max(len(ordered) - 1, 1)
    for index, shard in enumerate(ordered):
        frame = release_start + int(round(index * span / last))
        found[shard.name] = min(max(frame, frame_start), frame_end)
    return found


def _prime_impulse(shards, releases, origin, direction, mode, strength, spin, seed, fps, frame_start):
    """Give each shard its impulse on the frame before release, while it is still kinematic."""
    import blinder

    rng = np.random.default_rng(seed)
    dt = 1.0 / fps
    primed = []
    scene = blinder.context.scene
    for shard in shards:
        release = releases[shard.name]
        scene.frame_set(max(release - 1, frame_start))
        blinder.context.view_layer.update()
        pivot = shard.matrix_world.translation.copy()
        offset = pivot - origin
        if mode == "directional":
            heading = direction.copy()
        else:
            heading = offset.normalized() if offset.length > 1e-8 else direction.copy()
        velocity = heading * strength
        axis = rng.normal(size=3)
        axis = axis / max(float(np.linalg.norm(axis)), 1e-6)
        # Offset two frames before release, then return to the rest pose on the
        # last kinematic frame. The release frame is dynamic, so a key change
        # on that frame would not become velocity.
        lead = release - 2
        rest = {}
        for frame in range(frame_start, release + 1):
            scene.frame_set(frame)
            blinder.context.view_layer.update()
            carried = shard.matrix_world.copy()
            rest[frame] = (
                carried.to_translation(),
                carried.to_quaternion(),
                carried.to_scale(),
            )
        for frame in range(frame_start, release + 1):
            location, rotation, scale = rest[frame]
            location = location.copy()
            rotation = rotation.copy()
            if frame == lead:
                location = location - velocity * dt
                rotation = _axis_angle(axis, -spin * dt) @ rotation
            _key_world(shard, frame, location, rotation, scale)
        primed.append(shard.name)
    return primed


def _key_world(shard, frame: int, location, rotation, scale) -> None:
    from mathutils import Matrix

    world = Matrix.LocRotScale(location, rotation, scale)
    if shard.parent is not None:
        local = shard.parent.matrix_world.inverted() @ world
    else:
        local = world
    shard.rotation_mode = "QUATERNION"
    shard.location = local.to_translation()
    shard.rotation_quaternion = local.to_quaternion()
    shard.scale = local.to_scale()
    shard.keyframe_insert("location", frame=frame)
    shard.keyframe_insert("rotation_quaternion", frame=frame)
    shard.keyframe_insert("scale", frame=frame)


def _floor_at(shards, height: float, frame_start: int, frame_end: int, fps: float, carrier=None):
    import blinder
    from mathutils import Vector

    from . import api

    scene = blinder.context.scene
    saved = scene.frame_current
    xs = []
    ys = []
    zs = []
    step = max((frame_end - frame_start) // 12, 1)
    frames = list(range(frame_start, frame_end + 1, step))
    if frames[-1] != frame_end:
        frames.append(frame_end)
    watched = list(shards)
    if carrier is not None:
        watched.append(carrier)
    try:
        for frame in frames:
            scene.frame_set(frame)
            blinder.context.view_layer.update()
            for obj in watched:
                for corner in obj.bound_box:
                    world = obj.matrix_world @ Vector(corner)
                    xs.append(world.x)
                    ys.append(world.y)
                    zs.append(world.z)
    finally:
        scene.frame_set(saved)
        blinder.context.view_layer.update()
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    drop = max((max(zs) if zs else height) - height, 0.5)
    seconds = max(frame_end - frame_start, 1) / max(float(fps), 1.0)
    # Released pieces keep the carrier speed, so the floor has to cover the rest of the shot.
    reach = span + drop + seconds * span
    pad = span + reach * 2.0
    center = ((min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5, height - 0.05)
    return api.create_cube(
        f"{shards[0].name}_DestructionFloor",
        size=1.0,
        location=center,
        scale=(pad, pad, 0.1),
        calc_uvs=False,
    )


def _trim_shot_keys(shard, frame_start: int, frame_end: int) -> None:
    """Drop preroll keys so playback and export start on the shot."""
    from .animation import _action_fcurves

    for curve in _action_fcurves(shard):
        points = curve.keyframe_points
        for index in range(len(points) - 1, -1, -1):
            frame = points[index].co[0]
            if frame < frame_start or frame > frame_end:
                points.remove(points[index])


def _delete_object(obj) -> None:
    import blinder

    mesh = obj.data
    if obj.name in blinder.data.objects:
        blinder.data.objects.remove(obj, do_unlink=True)
    if mesh is not None and mesh.users == 0:
        blinder.data.meshes.remove(mesh)


def _set_origin(obj) -> None:
    import blinder

    for other in blinder.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    blinder.context.view_layer.objects.active = obj
    blinder.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")
    blinder.context.view_layer.update()


def _center(obj):
    corners = [obj.matrix_world @ __import__("mathutils").Vector(corner) for corner in obj.bound_box]
    acc = corners[0].copy()
    for corner in corners[1:]:
        acc += corner
    return acc / len(corners)


def _axis_angle(axis, angle):
    from mathutils import Quaternion, Vector

    return Quaternion(Vector(tuple(float(v) for v in axis)), float(angle))


def _quat_conjugate(quat):
    w, x, y, z = quat
    return (w, -x, -y, -z)


def _quat_mul(left, right):
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return (
        lw * rw - lx * rx - ly * ry - lz * rz,
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
    )


def _world_vertices(shard) -> np.ndarray:
    mesh = shard.data
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    if coords.size:
        mesh.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1, 3)
    matrix = np.array(shard.matrix_world, dtype=np.float64)
    return coords @ matrix[:3, :3].T + matrix[:3, 3]


def _rotate_many(vectors, quat) -> np.ndarray:
    w, x, y, z = (float(v) for v in quat)
    qvec = np.array([x, y, z], dtype=np.float64)
    uv = np.cross(qvec, vectors)
    uuv = np.cross(qvec, uv)
    return vectors + 2.0 * (w * uv + uuv)


def _quat_mul_many(left: np.ndarray, right) -> np.ndarray:
    right = np.asarray(right, dtype=np.float64)
    lw, lx, ly, lz = left[:, 0], left[:, 1], left[:, 2], left[:, 3]
    if right.ndim == 1:
        rw, rx, ry, rz = right
    else:
        rw, rx, ry, rz = right[:, 0], right[:, 1], right[:, 2], right[:, 3]
    return np.stack(
        (
            lw * rw - lx * rx - ly * ry - lz * rz,
            lw * rx + lx * rw + ly * rz - lz * ry,
            lw * ry - lx * rz + ly * rw + lz * rx,
            lw * rz + lx * ry - ly * rx + lz * rw,
        ),
        axis=-1,
    )


def _rotate_many_frames(vectors: np.ndarray, quats: np.ndarray) -> np.ndarray:
    """Rotate ``vectors`` (V, 3) by each quaternion in ``quats`` (F, 4)."""
    qvec = quats[:, None, 1:]
    weights = quats[:, None, 0:1]
    uv = np.cross(qvec, vectors[None, :, :])
    uuv = np.cross(qvec, uv)
    return vectors[None, :, :] + 2.0 * (weights * uv + uuv)


def _rotate(vector, quat) -> np.ndarray:
    return _rotate_many(np.asarray(vector, dtype=np.float64), quat)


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
