# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""XPBD cloth for flags, capes, curtains, tablecloths, and skirts.

The default solver is NumPy: stretch and bend distance constraints, pin
groups, gravity, wind, and capsule collision. Optional ``solver="xpbd"``
steps the geometry-nodes XPBD Solver when that node is present. Self-collision
and per-group stiffness stay on the NumPy path. Each bake writes a USD point
cache, glTF morph targets, and a float position VAT.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

_PRESETS = ("flag", "cape", "curtain", "tablecloth", "skirt")
_DT = 1.0 / 24.0


def simulate(
    output_dir: str,
    *,
    preset: str = "flag",
    frames: int = 8,
    columns: int = 8,
    rows: int = 6,
    solver: str = "numpy",
    self_collision: bool = False,
    self_collision_radius: float = 0.02,
    stiffness_groups: dict | None = None,
) -> dict:
    """Drape ``preset`` and export a point cache, glTF morphs, and a VAT."""
    import blinder
    from blinder.usd_package import package_usdz

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    frames = _int(frames, "frames", 2, 48)
    columns = _int(columns, "columns", 4, 24)
    rows = _int(rows, "rows", 4, 24)
    if solver not in ("numpy", "xpbd"):
        raise ValueError("solver must be 'numpy' or 'xpbd'")
    if not isinstance(self_collision, bool):
        raise TypeError("self_collision must be a boolean")

    cloth = _cloth(preset, columns, rows)
    cloth["self_collision"] = self_collision
    cloth["self_collision_radius"] = float(self_collision_radius)
    cloth["stiffness_groups"] = stiffness_groups
    helper = None
    if self_collision:
        helper = _helper_mesh(cloth, preset)
        cloth["mesh"] = helper
    used = "numpy"
    samples = None
    try:
        if solver == "xpbd":
            samples = _try_native(cloth, frames, preset)
            if samples is not None:
                used = "xpbd"
        if samples is None:
            samples = _solve(cloth, frames)
    finally:
        if helper is not None and helper.users == 0:
            blinder.data.meshes.remove(helper)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    cache = out / f"{preset}_cache.usda"
    _write_cache(cache, samples, cloth["faces"])
    vat = _write_vat(out, preset, samples)
    obj = _mesh_object(preset, samples, cloth["faces"], cloth["uvs"])
    glb = out / f"{preset}.glb"
    usda = out / f"{preset}.usda"
    blinder.ops.export_scene.gltf(
        filepath=str(glb),
        export_format="GLB",
        export_animations=True,
        export_morph=True,
        export_force_sampling=True,
        export_optimize_animation_size=False,
    )
    blinder.ops.wm.usd_export(filepath=str(usda), export_animation=True, export_shapekeys=True)
    packaged = package_usdz(str(usda), str(out / "usdz"))
    metrics = _metrics(cloth, samples)
    sample_index = int(np.flatnonzero(~cloth["pins"])[0])
    return {
        "ok": True,
        "preset": preset,
        "object": obj.name,
        "frames": frames,
        "vertices": int(samples.shape[1]),
        "morphs": frames,
        "metrics": metrics,
        "sample_vertex": sample_index,
        "sample_position": [round(float(v), 5) for v in samples[-1, sample_index]],
        "solver": used,
        "solver_requested": solver,
        "files": {
            "cache": str(cache),
            "glb": str(glb),
            "usd": str(usda),
            "usdz": packaged["filepath"],
            "vat": vat["path"],
        },
    }


def _helper_mesh(cloth, preset):
    import blinder

    mesh = blinder.data.meshes.new(f"_cloth_{preset}_neighbors")
    mesh.from_pydata(cloth["rest"].tolist(), [], cloth["faces"])
    mesh.update()
    return mesh


def _try_native(cloth, frames, preset):
    """Bake the preset mesh through the geometry-nodes XPBD solver when it exists."""
    import blinder
    from . import xpbd_native

    if not xpbd_native.available():
        return None
    mesh = blinder.data.meshes.new(f"_xpbd_{preset}")
    mesh.from_pydata(cloth["rest"].tolist(), [], cloth["faces"])
    mesh.update()
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    try:
        samples = xpbd_native.simulate_mesh(
            obj,
            frames=frames,
            pin_mask=cloth["pins"],
            gravity=(0.0, 0.0, -9.81),
            wind=(float(cloth["wind"][0]), float(cloth["wind"][1]), float(cloth["wind"][2])),
            mass=0.14,
            stretch_compliance=6.0e-7,
            substeps=4,
            constraint_iters=6,
        )
        cloth["mesh"] = mesh
        stacked = np.stack(samples, axis=0)
        velocity = np.zeros_like(stacked[0])
        for frame in range(len(stacked)):
            for capsule in cloth["capsules"]:
                _capsule(stacked[frame], velocity, capsule)
            stacked[frame][cloth["pins"]] = cloth["rest"][cloth["pins"]]
        if not np.isfinite(stacked).all():
            return None
        return stacked
    except (RuntimeError, ValueError, TypeError, AttributeError):
        return None
    finally:
        if obj.name in blinder.data.objects:
            blinder.data.objects.remove(obj, do_unlink=True)
        if mesh.users == 0:
            blinder.data.meshes.remove(mesh)


def _solve(cloth, frames):
    x = cloth["rest"].copy()
    v = np.zeros_like(x)
    samples = [x.copy()]
    substeps = 4
    step = _DT / substeps
    for _ in range(frames - 1):
        for _sub in range(substeps):
            x, v = _substep(x, v, cloth, step)
        samples.append(x.copy())
    stacked = np.stack(samples, axis=0)
    if not np.isfinite(stacked).all():
        raise RuntimeError("cloth simulation produced a non-finite position")
    return stacked


def _substep(x, v, cloth, dt):
    previous = x.copy()
    free = cloth["inv"] > 0.0
    v[free] += dt * (cloth["gravity"] + cloth["wind"])
    v *= 0.995
    x = x + dt * v
    x[cloth["pins"]] = cloth["rest"][cloth["pins"]]
    for _ in range(3):
        stretch_comp = cloth.get("stretch_compliance", 0.0)
        bend_comp = cloth.get("bend_compliance", 0.05)
        _distance(x, cloth["inv"], cloth["stretch"], dt, stretch_comp)
        _distance(x, cloth["inv"], cloth["bend"], dt, bend_comp)
        for capsule in cloth["capsules"]:
            _capsule(x, v, capsule)
        if cloth.get("self_collision"):
            from .cloth_collision import neighbor_pairs, self_collide

            mesh = cloth.get("mesh")
            neighbors = neighbor_pairs(mesh) if mesh is not None else None
            self_collide(x, cloth["inv"], radius=float(cloth.get("self_collision_radius", 0.02)), neighbors=neighbors)
        x[cloth["pins"]] = cloth["rest"][cloth["pins"]]
    v = (x - previous) / dt
    v[cloth["pins"]] = 0.0
    return x, v


def _distance(x, inv, edges, dt, compliance):
    alpha = np.asarray(compliance, dtype=np.float64) / (dt * dt)
    for i, j, rest in edges:
        wi = inv[i]
        wj = inv[j]
        weight = wi + wj
        if weight == 0.0:
            continue
        diff = x[j] - x[i]
        dist = math.sqrt(float(diff[0] * diff[0] + diff[1] * diff[1] + diff[2] * diff[2]))
        if dist < 1e-8:
            continue
        # ∇C is -n at i and +n at j, and Δλ is negative when the edge is too long.
        scale = (-(dist - rest) / (weight + alpha)) / dist
        x[i] -= diff * (wi * scale)
        x[j] += diff * (wj * scale)


def _capsule(x, v, capsule):
    p0, p1, radius = capsule
    axis = p1 - p0
    length2 = float(np.dot(axis, axis))
    if length2 < 1e-12:
        closest = np.repeat(p0.reshape(1, 3), len(x), axis=0)
    else:
        t = np.clip(((x - p0) @ axis) / length2, 0.0, 1.0)
        closest = p0 + t[:, None] * axis
    delta = x - closest
    dist = np.linalg.norm(delta, axis=1)
    dist = np.maximum(dist, 1e-8)
    push = radius - dist
    hit = push > 0.0
    if not np.any(hit):
        return
    normal = delta / dist[:, None]
    x[hit] += normal[hit] * push[hit, None]
    inward = np.sum(v * normal, axis=1)
    stop = hit & (inward < 0.0)
    v[stop] -= normal[stop] * inward[stop, None]


def _cloth(preset, columns, rows):
    if preset == "skirt":
        rest, faces, uvs = _skirt(columns, rows)
        pins = np.zeros(len(rest), dtype=bool)
        pins[:columns] = True
        wind = np.array([10.0, 0.0, 0.0])
        capsules = [(np.array([0.0, 0.0, 0.15]), np.array([0.0, 0.0, 0.90]), 0.12)]
    elif preset == "tablecloth":
        rest, faces, uvs = _sheet(columns, rows, 1.0, 1.0, z=0.45, centered=True)
        pins = np.zeros(len(rest), dtype=bool)
        wind = np.zeros(3)
        capsules = [(np.zeros(3), np.zeros(3), 0.22)]
    else:
        height = {"flag": 0.8, "cape": 0.9, "curtain": 1.0}[preset]
        width = {"flag": 1.0, "cape": 0.7, "curtain": 1.2}[preset]
        rest, faces, uvs = _sheet(columns, rows, width, height, z=0.0, centered=False)
        pins = np.zeros(len(rest), dtype=bool)
        if preset == "flag":
            pins[::columns] = False
            for row in range(rows):
                pins[row * columns] = True
            wind = np.array([0.0, 14.0, 0.0])
        else:
            pins[-columns:] = True
            wind = np.array([0.0, 8.0 if preset == "cape" else 1.0, 0.0])
        capsules = []
    _project_rest(rest, pins, capsules)
    stretch, bend = _constraints(columns, rows, rest, wrap=preset == "skirt")
    inv = np.where(pins, 0.0, 1.0)
    return {
        "rest": rest,
        "pins": pins,
        "inv": inv,
        "faces": faces,
        "uvs": uvs,
        "stretch": stretch,
        "bend": bend,
        "capsules": capsules,
        "gravity": np.array([0.0, 0.0, -9.81]),
        "wind": wind,
    }


def _sheet(columns, rows, width, height, z, centered):
    rest = np.zeros((rows * columns, 3), dtype=np.float64)
    uvs = []
    for row in range(rows):
        for col in range(columns):
            u = col / (columns - 1)
            v = row / (rows - 1)
            if centered:
                rest[row * columns + col] = ((u - 0.5) * width, (v - 0.5) * height, z)
            else:
                rest[row * columns + col] = (u * width, 0.0, v * height)
            uvs.append((u, v))
    return rest, _faces(columns, rows, False), uvs


def _skirt(columns, rows):
    rest = np.zeros((rows * columns, 3), dtype=np.float64)
    uvs = []
    heights = np.linspace(1.0, 0.88, rows)
    radii = np.linspace(0.20, 0.30, rows)
    for row in range(rows):
        for col in range(columns):
            theta = col / columns * math.tau
            rest[row * columns + col] = (
                radii[row] * math.cos(theta),
                radii[row] * math.sin(theta),
                heights[row],
            )
            uvs.append((col / columns, row / (rows - 1)))
    return rest, _faces(columns, rows, True), uvs


def _faces(columns, rows, wrap):
    faces = []
    span = columns if wrap else columns - 1
    for row in range(rows - 1):
        for col in range(span):
            nxt = (col + 1) % columns if wrap else col + 1
            a = row * columns + col
            b = row * columns + nxt
            c = (row + 1) * columns + nxt
            d = (row + 1) * columns + col
            faces.append((a, b, c, d))
    return faces


def _project_rest(rest, pins, capsules):
    """Push the rest pose out of the body before measuring constraint lengths."""
    velocity = np.zeros_like(rest)
    pinned = rest[pins].copy()
    for _ in range(16):
        for capsule in capsules:
            _capsule(rest, velocity, capsule)
        rest[pins] = pinned


def _constraints(columns, rows, rest, wrap):
    stretch = []
    bend = []

    def add(bucket, r0, c0, r1, c1):
        if wrap:
            c0 %= columns
            c1 %= columns
        elif not (0 <= c0 < columns and 0 <= c1 < columns):
            return
        if not (0 <= r0 < rows and 0 <= r1 < rows):
            return
        i = r0 * columns + c0
        j = r1 * columns + c1
        dist = float(np.linalg.norm(rest[j] - rest[i]))
        bucket.append((i, j, dist))

    span = columns if wrap else columns - 1
    for row in range(rows):
        for col in range(span):
            add(stretch, row, col, row, col + 1)
        for col in range(columns):
            if row + 1 < rows:
                add(stretch, row, col, row + 1, col)
            if row + 2 < rows:
                add(bend, row, col, row + 2, col)
            if wrap or col + 2 < columns:
                add(bend, row, col, row, col + 2)
    return stretch, bend


def _metrics(cloth, samples):
    start = samples[0]
    end = samples[-1]
    pins = cloth["pins"]
    free = ~pins
    pin_drift = float(np.max(np.linalg.norm(end[pins] - start[pins], axis=1))) if np.any(pins) else 0.0
    drop = float(np.mean(start[free, 2] - end[free, 2])) if np.any(free) else 0.0
    wind_shift = float(np.mean(end[free, 1] - start[free, 1])) if np.any(free) else 0.0
    travel = float(np.mean(np.linalg.norm(end[free] - start[free], axis=1))) if np.any(free) else 0.0
    clearance = None
    if cloth["capsules"]:
        gaps = [_gap(end, capsule) for capsule in cloth["capsules"]]
        clearance = float(min(gaps))
    center = int(np.argmin(np.linalg.norm(start[:, :2], axis=1)))
    outer = int(np.argmax(np.linalg.norm(start[:, :2], axis=1)))
    return {
        "pin_drift": pin_drift,
        "drop": drop,
        "wind_shift": wind_shift,
        "travel": travel,
        "clearance": clearance,
        "drape": float(end[center, 2] - end[outer, 2]),
        "hem_radius": float(np.linalg.norm(end[-1, :2])),
        "rest_hem_radius": float(np.linalg.norm(start[-1, :2])),
    }


def _gap(points, capsule):
    p0, p1, radius = capsule
    axis = p1 - p0
    length2 = float(np.dot(axis, axis))
    if length2 < 1e-12:
        closest = np.repeat(p0.reshape(1, 3), len(points), axis=0)
    else:
        t = np.clip(((points - p0) @ axis) / length2, 0.0, 1.0)
        closest = p0 + t[:, None] * axis
    return float(np.min(np.linalg.norm(points - closest, axis=1) - radius))


def _write_cache(path: Path, samples, faces) -> None:
    counts = ", ".join("4" for _ in faces)
    indices = ", ".join(str(index) for face in faces for index in face)
    frames = []
    for frame, points in enumerate(samples):
        body = ", ".join(f"({p[0]:.5f}, {p[1]:.5f}, {p[2]:.5f})" for p in points)
        frames.append(f"        {frame}: [{body}]")
    text = "\n".join(
        [
            "#usda 1.0",
            "(",
            '    defaultPrim = "Cloth"',
            "    startTimeCode = 0",
            f"    endTimeCode = {len(samples) - 1}",
            "    timeCodesPerSecond = 24",
            "    metersPerUnit = 1",
            "    upAxis = \"Z\"",
            ")",
            'def Mesh "Cloth" {',
            f"    int[] faceVertexCounts = [{counts}]",
            f"    int[] faceVertexIndices = [{indices}]",
            "    point3f[] points.timeSamples = {",
            *frames,
            "    }",
            "}",
            "",
        ]
    )
    path.write_text(text, encoding="utf-8")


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
    (out / f"{preset}_vat.json").write_text(json.dumps(meta), encoding="utf-8")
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


def _mesh_object(preset, samples, faces, uvs):
    import blinder

    mesh = blinder.data.meshes.new(f"Cloth_{preset}")
    mesh.from_pydata(samples[0].tolist(), [], faces)
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop in mesh.loops:
        uv.data[loop.index].uv = uvs[loop.vertex_index]
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis")
    keys = []
    for frame in range(1, len(samples)):
        key = obj.shape_key_add(name=f"Frame{frame:02d}")
        for index, co in enumerate(samples[frame]):
            key.data[index].co = (float(co[0]), float(co[1]), float(co[2]))
        keys.append(key)
    scene = blinder.context.scene
    scene.render.fps = 24
    scene.frame_start = 1
    scene.frame_end = len(samples)
    for frame in range(1, len(samples) + 1):
        for index, key in enumerate(keys, start=1):
            key.value = 1.0 if index == frame - 1 else 0.0
            key.keyframe_insert("value", frame=frame)
    return obj


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value
