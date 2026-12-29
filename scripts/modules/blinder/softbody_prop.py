# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Squishy prop presets for stuffed toys, balloons, cushions, and jelly.

Water balloons and plush toys use Cloth with internal pressure so the
volume holds. Cushions and jelly use Soft Body. Each preset drops onto a
collider and exports a VAT, GLB, USDZ, and a preview still.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

_PRESETS = ("stuffed_animal", "water_balloon", "cushion", "jelly")
_PRESSURE = {"stuffed_animal", "water_balloon"}
_PRESSURE_FORCE = {
    "stuffed_animal": 1.4,
    "water_balloon": 2.6,
    "cushion": 0.0,
    "jelly": 0.0,
}
_SOFT = {
    "cushion": (0.35, 0.55, 0.8, 0.45),
    "jelly": (0.12, 0.18, 0.35, 0.15),
}


def simulate(
    output_dir: str,
    *,
    preset: str = "jelly",
    mesh: str | None = None,
    frames: int = 18,
    drop_height: float = 0.8,
) -> dict:
    """Drop a squishy prop onto a collider and export the bake."""
    import blinder
    from blinder.usd_package import package_usdz

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    frames = _int(frames, "frames", 4, 48)
    drop_height = _positive(drop_height, "drop_height")

    obj = _prop(mesh, preset)
    obj.location.z = float(obj.location.z) + drop_height
    ground = _ground()
    solver = "cloth_pressure" if preset in _PRESSURE else "soft_body"
    if solver == "cloth_pressure":
        _cloth_pressure(obj, preset, frames)
    else:
        _soft_body(obj, preset, frames)

    if solver == "cloth_pressure":
        samples = _simulate_pressure(obj, preset, frames)
        for mod in obj.modifiers:
            if mod.type == "CLOTH":
                mod.show_viewport = False
                mod.show_render = False
    else:
        samples = _simulate(obj, frames)
    rest = samples[0]
    impact = samples[int(np.argmin(samples[:, :, 2].min(axis=1)))]
    squash = _height(rest) - _height(impact)
    rest_volume = _volume(rest, obj)
    impact_volume = _volume(impact, obj)
    volume_ratio = impact_volume / max(rest_volume, 1e-8)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    vat = _write_vat(out, preset, samples)
    cache = out / f"{preset}_cache.usda"
    _write_cache(cache, samples, obj)
    _shape_keys(obj, samples)
    preview = out / f"{preset}_preview.png"
    _preview(str(preview), obj)
    glb = out / f"{preset}.glb"
    usda = out / f"{preset}.usda"
    _export(obj, ground, glb, usda)
    packaged = package_usdz(str(usda), str(out / "usdz"))
    return {
        "ok": True,
        "preset": preset,
        "object": obj.name,
        "solver": solver,
        "frames": frames,
        "vertices": int(samples.shape[1]),
        "squash": float(squash),
        "rest_volume": float(rest_volume),
        "impact_volume": float(impact_volume),
        "volume_ratio": float(volume_ratio),
        "files": {
            "vat": vat["path"],
            "vat_meta": str(Path(vat["path"]).with_suffix(".json")),
            "cache": str(cache),
            "preview": str(preview),
            "glb": str(glb),
            "usd": str(usda),
            "usdz": packaged["filepath"],
        },
    }


def _prop(name: str | None, preset: str):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return obj
    bpy_mesh = blinder.data.meshes.new(f"SoftProp_{preset}")
    verts, faces = _block(0.28 if preset != "cushion" else 0.34)
    if preset == "cushion":
        verts = [(x * 1.3, y * 1.3, z * 0.45) for x, y, z in verts]
    bpy_mesh.from_pydata(verts, [], faces)
    bpy_mesh.update()
    obj = blinder.data.objects.new(bpy_mesh.name, bpy_mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.location.z = 0.4
    return obj


def _block(radius: float):
    steps = 3
    verts = []
    index = {}
    faces = []

    def add(point):
        key = tuple(round(float(value), 6) for value in point)
        if key not in index:
            index[key] = len(verts)
            verts.append(key)
        return index[key]

    axes = (
        ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
        ((-1, 0, 0), (0, -1, 0), (0, 0, 1)),
        ((0, 1, 0), (-1, 0, 0), (0, 0, 1)),
        ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
        ((0, 0, 1), (1, 0, 0), (0, 1, 0)),
        ((0, 0, -1), (1, 0, 0), (0, -1, 0)),
    )
    for normal, axis_u, axis_v in axes:
        grid = []
        for v in range(steps + 1):
            row = []
            for u in range(steps + 1):
                point = (
                    normal[0] + axis_u[0] * (2.0 * u / steps - 1.0) + axis_v[0] * (2.0 * v / steps - 1.0),
                    normal[1] + axis_u[1] * (2.0 * u / steps - 1.0) + axis_v[1] * (2.0 * v / steps - 1.0),
                    normal[2] + axis_u[2] * (2.0 * u / steps - 1.0) + axis_v[2] * (2.0 * v / steps - 1.0),
                )
                length = max(np.linalg.norm(point), 1e-8)
                row.append(add(tuple(radius * value / length for value in point)))
            grid.append(row)
        for v in range(steps):
            for u in range(steps):
                faces.append((grid[v][u], grid[v][u + 1], grid[v + 1][u + 1], grid[v + 1][u]))
    return verts, faces


def _ground():
    import blinder

    mesh = blinder.data.meshes.new("SoftPropGround")
    mesh.from_pydata([(-2, -2, 0), (2, -2, 0), (2, 2, 0), (-2, 2, 0)], [], [(0, 1, 2, 3)])
    mesh.update()
    ground = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(ground)
    ground.modifiers.new("Collision", "COLLISION")
    ground.hide_render = True
    return ground


def _cloth_pressure(obj, preset, frames) -> None:
    for mod in list(obj.modifiers):
        if mod.type in {"CLOTH", "SOFT_BODY"}:
            obj.modifiers.remove(mod)
    mod = obj.modifiers.new("Cloth", "CLOTH")
    settings = mod.settings
    settings.quality = 4
    settings.mass = 0.2 if preset == "water_balloon" else 0.35
    settings.tension_stiffness = 8.0
    settings.use_pressure = True
    settings.use_pressure_volume = True
    settings.uniform_pressure_force = _PRESSURE_FORCE[preset]
    collision = mod.collision_settings
    collision.use_collision = True
    collision.distance_min = 0.01
    mod.point_cache.frame_start = 1
    mod.point_cache.frame_end = frames


def _soft_body(obj, preset, frames) -> None:
    pull, push, mass, goal = _SOFT[preset]
    for mod in list(obj.modifiers):
        if mod.type in {"CLOTH", "SOFT_BODY"}:
            obj.modifiers.remove(mod)
    group = obj.vertex_groups.get("softbody_goal")
    if group is None:
        group = obj.vertex_groups.new(name="softbody_goal")
    for vert in obj.data.vertices:
        group.add([vert.index], goal, "REPLACE")
    mod = obj.modifiers.new("Softbody", "SOFT_BODY")
    settings = mod.settings
    settings.use_goal = True
    settings.vertex_group_goal = "softbody_goal"
    settings.goal_min = 0.0
    settings.goal_max = 1.0
    settings.goal_default = goal
    settings.goal_spring = 0.4
    settings.goal_friction = 0.4
    settings.damping = 0.8
    settings.pull = pull
    settings.push = push
    settings.mass = mass
    settings.use_edges = True
    mod.point_cache.frame_start = 1
    mod.point_cache.frame_end = frames
    collision = getattr(mod, "collision_settings", None)
    if collision is not None and hasattr(collision, "use_collision"):
        collision.use_collision = True


def _simulate_pressure(obj, preset, frames) -> np.ndarray:
    rest = _points(obj)
    positions = rest.copy()
    velocity = np.zeros_like(positions)
    edges = _edges(obj, rest)
    rest_volume = max(_volume(rest, obj), 1e-8)
    pressure = 14.0 if preset == "water_balloon" else 8.0
    samples = [positions.copy()]
    dt = 1.0 / 24.0
    substeps = 4
    step = dt / substeps
    for _frame in range(frames - 1):
        for _sub in range(substeps):
            previous = positions.copy()
            velocity[:, 2] -= 9.81 * step
            velocity *= 0.992
            positions = positions + velocity * step
            for _ in range(4):
                _distance(positions, edges)
                positions = _pressure(positions, obj, rest_volume, pressure)
                hit = positions[:, 2] < 0.012
                positions[hit, 2] = 0.012
            velocity = (positions - previous) / step
            grounded = positions[:, 2] <= 0.013
            velocity[grounded, 2] = np.maximum(velocity[grounded, 2], 0.0)
        samples.append(positions.copy())
    stacked = np.stack(samples, axis=0)
    if not np.isfinite(stacked).all():
        raise ValueError("pressure cloth samples must be finite")
    return stacked


def _edges(obj, rest) -> list[tuple[int, int, float]]:
    found = set()
    edges = []
    for poly in obj.data.polygons:
        ids = list(poly.vertices)
        for index, start in enumerate(ids):
            end = ids[(index + 1) % len(ids)]
            key = (start, end) if start < end else (end, start)
            if key in found:
                continue
            found.add(key)
            length = float(np.linalg.norm(rest[key[0]] - rest[key[1]]))
            edges.append((key[0], key[1], length))
    return edges


def _distance(positions, edges) -> None:
    for i, j, rest in edges:
        delta = positions[j] - positions[i]
        dist = float(np.linalg.norm(delta))
        if dist < 1e-8:
            continue
        correction = delta * (0.5 * (dist - rest) / dist)
        positions[i] += correction
        positions[j] -= correction


def _pressure(positions, obj, rest_volume, pressure) -> np.ndarray:
    volume = _volume(positions, obj)
    normals = np.zeros_like(positions)
    for poly in obj.data.polygons:
        ids = list(poly.vertices)
        normal = np.cross(positions[ids[1]] - positions[ids[0]], positions[ids[2]] - positions[ids[0]])
        for index in ids:
            normals[index] += normal
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1e-8
    normals[valid] /= lengths[valid, None]
    error = (rest_volume - volume) / rest_volume
    return positions + normals * (pressure * error * 0.01)


def _simulate(obj, frames) -> np.ndarray:
    import blinder

    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = frames
    scene.gravity = (0.0, 0.0, -9.81)
    samples = []
    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        blinder.context.view_layer.update()
        samples.append(_points(obj))
    stacked = np.stack(samples, axis=0)
    if not np.isfinite(stacked).all():
        raise ValueError("soft-body prop samples must be finite")
    return stacked


def _points(obj) -> np.ndarray:
    import blinder

    deps = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(deps)
    matrix = np.array(evaluated.matrix_world, dtype=np.float64)
    local = np.array([vert.co[:] for vert in evaluated.data.vertices], dtype=np.float64)
    homo = np.concatenate([local, np.ones((len(local), 1))], axis=1)
    return (homo @ matrix.T)[:, :3]


def _height(points: np.ndarray) -> float:
    return float(points[:, 2].max() - points[:, 2].min())


def _volume(points: np.ndarray, obj) -> float:
    volume = 0.0
    for poly in obj.data.polygons:
        ids = list(poly.vertices)
        for index in range(1, len(ids) - 1):
            a, b, c = points[ids[0]], points[ids[index]], points[ids[index + 1]]
            volume += float(np.dot(a, np.cross(b, c)))
    return abs(volume) / 6.0


def _shape_keys(obj, samples) -> None:
    import blinder

    if obj.data.shape_keys is not None:
        obj.shape_key_clear()
    obj.shape_key_add(name="Basis")
    keys = []
    inverse = np.array(obj.matrix_world.inverted(), dtype=np.float64)
    for frame in range(1, len(samples)):
        key = obj.shape_key_add(name=f"Frame{frame:02d}")
        local = samples[frame]
        homo = np.concatenate([local, np.ones((len(local), 1))], axis=1)
        local = (homo @ inverse.T)[:, :3]
        for index, co in enumerate(local):
            key.data[index].co = (float(co[0]), float(co[1]), float(co[2]))
        keys.append(key)
    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = len(samples)
    for frame in range(1, len(samples) + 1):
        for index, key in enumerate(keys, start=1):
            key.value = 1.0 if index == frame - 1 else 0.0
            key.keyframe_insert("value", frame=frame)


def _preview(path: str, obj) -> None:
    import blinder

    scene = blinder.context.scene
    camera_data = blinder.data.cameras.new("SoftPropCamera")
    camera = blinder.data.objects.new("SoftPropCamera", camera_data)
    camera.location = (1.4, -1.6, 1.1)
    camera.rotation_euler = (1.1, 0.0, 0.7)
    scene.collection.objects.link(camera)
    scene.camera = camera
    light_data = blinder.data.lights.new("SoftPropLight", "AREA")
    light_data.energy = 250.0
    light = blinder.data.objects.new("SoftPropLight", light_data)
    light.location = (1.0, -1.0, 2.0)
    scene.collection.objects.link(light)
    scene.frame_set(scene.frame_end)
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.filepath = path
    scene.render.image_settings.file_format = "PNG"
    from .render import render_still

    render_still(write_still=True)
    _ = obj


def _export(obj, ground, glb: Path, usda: Path) -> None:
    import blinder

    view = blinder.context.view_layer
    for item in view.objects:
        item.select_set(False)
    obj.select_set(True)
    view.objects.active = obj
    ground.select_set(False)
    blinder.ops.export_scene.gltf(
        filepath=str(glb),
        export_format="GLB",
        export_animations=True,
        export_morph=True,
        use_selection=True,
    )
    blinder.ops.wm.usd_export(filepath=str(usda), export_animation=True, export_shapekeys=True, selected_objects_only=True)


def _write_vat(out: Path, preset, samples) -> dict:
    rest = samples[0]
    offsets = samples - rest
    bounds = np.stack([offsets.reshape(-1, 3).min(axis=0), offsets.reshape(-1, 3).max(axis=0)])
    span = np.maximum(bounds[1] - bounds[0], 1e-8)
    encoded = (offsets - bounds[0]) / span
    path = out / f"{preset}_vat.exr"
    _write_exr(path, encoded)
    meta = {
        "frames": int(samples.shape[0]),
        "vertices": int(samples.shape[1]),
        "min": bounds[0].tolist(),
        "max": bounds[1].tolist(),
    }
    path.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    return {"path": str(path), "bounds": meta}


def _write_exr(path: Path, rgb: np.ndarray) -> None:
    import blinder

    height, width = rgb.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=False, float_buffer=True)
    try:
        image.colorspace_settings.name = "Non-Color"
        pixels = np.ones((height, width, 4), dtype=np.float32)
        pixels[..., :3] = np.clip(rgb, 0.0, 1.0).astype(np.float32)
        image.pixels.foreach_set(np.ascontiguousarray(pixels).ravel())
        image.filepath_raw = str(path)
        image.file_format = "OPEN_EXR"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _write_cache(path: Path, samples, obj) -> None:
    faces = [tuple(poly.vertices) for poly in obj.data.polygons]
    counts = ", ".join(str(len(face)) for face in faces)
    indices = ", ".join(str(index) for face in faces for index in face)
    frames = []
    for frame, points in enumerate(samples):
        body = ", ".join(f"({p[0]:.5f}, {p[1]:.5f}, {p[2]:.5f})" for p in points)
        frames.append(f"        {frame}: [{body}]")
    path.write_text(
        "\n".join(
            [
                "#usda 1.0",
                "(",
                '    defaultPrim = "SoftProp"',
                "    startTimeCode = 0",
                f"    endTimeCode = {len(samples) - 1}",
                "    timeCodesPerSecond = 24",
                ")",
                'def Mesh "SoftProp" {',
                f"    int[] faceVertexCounts = [{counts}]",
                f"    int[] faceVertexIndices = [{indices}]",
                "    point3f[] points.timeSamples = {",
                *frames,
                "    }",
                "}",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


def _positive(value, name) -> float:
    number = float(value)
    if not np.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a positive finite number")
    return number
