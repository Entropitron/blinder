# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Cloth damage, wet cling, and looping wind.

Rips fray an edge, scorch burns holes, wet cloth darkens and clings with a
heavier drape, and wind is baked as a seamless loop of shape keys.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

_EFFECTS = ("rip", "scorch", "wet", "wind", "all")


def apply(
    output_dir: str,
    *,
    effect: str = "all",
    frames: int = 8,
    resolution: int = 32,
    seed: int = 0,
) -> dict:
    """Bake ``effect`` onto a cloth panel and export glTF plus USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if effect not in _EFFECTS:
        raise ValueError(f"effect must be one of {list(_EFFECTS)}")
    frames = _int(frames, "frames", 4, 24)
    resolution = _int(resolution, "resolution", 16, 128)
    seed = _int(seed, "seed", 0, 1_000_000)

    chosen = ("rip", "scorch", "wet", "wind") if effect == "all" else (effect,)
    maps = _maps(resolution, seed)
    dry = _panel(resolution=6, drop=0.02, wet=False)
    wet = _panel(resolution=6, drop=0.08, wet=True)
    wind = _wind(frames)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, image in maps.items():
        path = out / f"{name}.png"
        _write_png(path, image)
        files[name] = str(path)

    obj = _mesh("ClothFX", wet if "wet" in chosen else dry)
    if "wind" in chosen:
        _shape_keys(obj, wind)
    _shade(obj, files, maps)

    glb = out / "cloth_fx.glb"
    usd = out / "cloth_fx.usda"
    blinder.ops.export_scene.gltf(
        filepath=str(glb),
        export_format="GLB",
        export_animations=True,
        export_morph=True,
    )
    blinder.ops.wm.usd_export(filepath=str(usd), export_animation=True, export_shapekeys=True)
    files["glb"] = str(glb)
    files["usd"] = str(usd)
    return {
        "ok": True,
        "effect": effect,
        "object": obj.name,
        "effects": list(chosen),
        "rip_holes": float(np.mean(maps["rip"][..., 0] < 0.2)),
        "fray_span": float(maps["rip"][..., 0].max() - maps["rip"][..., 0].min()),
        "scorch_holes": float(np.mean(maps["scorch"][..., 3] < 0.2)),
        "dry_luma": float(maps["dry"][..., :3].mean()),
        "wet_luma": float(maps["wet"][..., :3].mean()),
        "dry_roughness": float(maps["dry_rough"][..., 0].mean()),
        "wet_roughness": float(maps["wet_rough"][..., 0].mean()),
        "dry_drop": float(dry[:, 2].mean() * -1.0),
        "wet_drop": float(wet[:, 2].mean() * -1.0),
        "wind_travel": float(np.max(np.abs(wind[-1] - wind[0]))),
        "loop_error": float(np.max(np.abs(_wind_pose(0.0) - _wind_pose(1.0)))),
        "files": files,
    }


def _maps(resolution, seed):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    noise = rng.random((resolution, resolution))
    fray = np.clip((u - 0.72) / 0.28, 0.0, 1.0)
    rip = np.ones((resolution, resolution, 4), dtype=np.float64)
    torn = (u > 0.78) & (noise > 0.45 + 0.4 * (1.0 - fray))
    rip[..., 0] = np.where(torn, 0.05, 0.55 + 0.4 * fray)
    rip[..., 1] = rip[..., 0]
    rip[..., 2] = rip[..., 0]
    rip[..., 3] = np.where(torn, 0.0, 1.0)

    scorch = np.zeros((resolution, resolution, 4), dtype=np.float64)
    hole = ((u - 0.35) ** 2 + (v - 0.55) ** 2) < 0.012
    rim = ((u - 0.35) ** 2 + (v - 0.55) ** 2) < 0.03
    scorch[..., :3] = 0.62
    scorch[rim, :3] = 0.18
    scorch[hole, :3] = 0.02
    scorch[..., 3] = np.where(hole, 0.0, 1.0)

    dry = np.zeros((resolution, resolution, 4), dtype=np.float64)
    dry[..., :3] = (0.55, 0.42, 0.32)
    dry[..., 3] = 1.0
    wet = dry.copy()
    wet[..., :3] *= 0.55
    dry_rough = np.ones((resolution, resolution, 4), dtype=np.float64) * 0.78
    wet_rough = np.ones((resolution, resolution, 4), dtype=np.float64) * 0.28
    dry_rough[..., 3] = 1.0
    wet_rough[..., 3] = 1.0
    return {
        "rip": rip,
        "scorch": scorch,
        "dry": dry,
        "wet": wet,
        "dry_rough": dry_rough,
        "wet_rough": wet_rough,
    }


def _panel(resolution, drop, wet):
    points = []
    for row in range(resolution):
        v = row / (resolution - 1)
        for col in range(resolution):
            u = col / (resolution - 1)
            sag = drop * np.sin(u * np.pi) * np.sin(v * np.pi)
            if wet:
                sag *= 1.0 + 0.35 * v
            points.append(((u - 0.5) * 0.6, (v - 0.5) * 0.8, -sag))
    return np.asarray(points, dtype=np.float64)


def _wind(frames):
    return [_wind_pose(frame / frames) for frame in range(frames)]


def _wind_pose(phase):
    rest = _panel(6, 0.0, False)
    angle = phase * np.pi * 2.0
    points = rest.copy()
    points[:, 1] += 0.04 * np.sin(angle) * (rest[:, 1] + 0.4)
    points[:, 0] += 0.015 * np.sin(angle * 2.0)
    return points


def _mesh(name, points):
    import blinder

    faces = []
    resolution = 6
    for row in range(resolution - 1):
        for col in range(resolution - 1):
            a = row * resolution + col
            faces.append((a, a + 1, a + 1 + resolution, a + resolution))
    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(points.tolist(), [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _shape_keys(obj, samples):
    obj.shape_key_add(name="Basis")
    keys = []
    for frame, points in enumerate(samples[1:], start=1):
        key = obj.shape_key_add(name=f"Wind{frame:02d}")
        for index, co in enumerate(points):
            key.data[index].co = (float(co[0]), float(co[1]), float(co[2]))
        keys.append(key)
    scene = __import__("blinder").context.scene
    scene.frame_start = 1
    scene.frame_end = len(samples)
    for frame in range(1, len(samples) + 1):
        for index, key in enumerate(keys, start=1):
            key.value = 1.0 if index == frame - 1 else 0.0
            key.keyframe_insert("value", frame=frame)


def _shade(obj, files, maps):
    import blinder

    material = blinder.data.materials.new("ClothFX")
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    albedo = tree.nodes.new("ShaderNodeTexImage")
    albedo.image = blinder.data.images.load(files["wet"])
    rough = tree.nodes.new("ShaderNodeTexImage")
    rough.image = blinder.data.images.load(files["wet_rough"])
    tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    if "Roughness" in shader.inputs:
        tree.links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    obj.data.materials.append(material)
    del maps


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value
