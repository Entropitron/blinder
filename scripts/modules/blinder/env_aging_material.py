# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Deep environmental aging materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "tide_marks",
    "limescale",
    "peeling_plaster",
    "peeling_wallpaper",
    "sun_chalk",
    "soot_scorch",
    "rain_streaks",
    "frost",
    "lichen",
    "barnacle",
    "mold",
)


def create(
    output_dir: str,
    *,
    preset: str = "tide_marks",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the aging shader, and export glTF plus USDZ."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    from blinder.material_publish import check_flags
    check_flags(export=export, create_object=create_object, overwrite=overwrite)
    from blinder.material_graph import check_bake
    check_bake(bake)
    from blinder.material_graph import check_displacement_scale
    if displacement_scale is not None:
        check_displacement_scale(displacement_scale)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    maps = _maps(preset, resolution, seed)
    paths = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    material = _material(preset, paths)
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=True)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'env_aging_material', displacement_scale)

    baked = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=True)
    if baked is not None:
        assign(target, material)
    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "inputs": _wired_inputs(material),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _maps(preset: str, resolution: int, seed: int) -> dict:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    albedo[..., 3] = 1.0
    metallic = np.zeros((resolution, resolution), dtype=np.float64)
    ao = np.ones((resolution, resolution), dtype=np.float64)
    grain = 0.5 + 0.5 * np.sin((u * 18.0 + v * 7.0 + seed) * math.tau)

    if preset == "tide_marks":
        line = np.clip(1.0 - np.abs(v - 0.42 - 0.04 * np.sin(u * 8.0)) / 0.08, 0.0, 1.0)
        wet = (v < 0.42).astype(np.float64)
        albedo[..., 0] = np.clip(0.46 - 0.10 * wet + 0.16 * line, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.44 - 0.08 * wet + 0.14 * line, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.38 - 0.04 * wet + 0.10 * line, 0.0, 1.0)
        rough = np.clip(0.42 + 0.18 * wet + 0.12 * line + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.10 * line - 0.04 * wet
        ao = 0.92 - 0.10 * line
    elif preset == "limescale":
        crust = np.clip((noise > 0.45).astype(np.float64) * (0.4 + 0.6 * grain), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.55 + 0.28 * crust, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.54 + 0.26 * crust, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.48 + 0.22 * crust, 0.0, 1.0)
        rough = np.clip(0.38 + 0.32 * crust, 0.0, 1.0)
        height = 0.46 + 0.28 * crust
        ao = 0.90 - 0.12 * crust
    elif preset == "peeling_plaster":
        peel = np.clip((noise > 0.58).astype(np.float64) * (0.5 + 0.5 * grain), 0.0, 1.0)
        brick = ((np.mod(u * 6.0 + np.where(np.floor(v * 8.0).astype(np.int32) % 2 == 0, 0.0, 0.5), 1.0) < 0.08)
                 | (np.mod(v * 8.0, 1.0) < 0.10)).astype(np.float64)
        albedo[..., 0] = np.clip(0.78 * (1.0 - peel) + (0.52 - 0.18 * brick) * peel, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.74 * (1.0 - peel) + (0.28 - 0.10 * brick) * peel, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.66 * (1.0 - peel) + (0.20 - 0.06 * brick) * peel, 0.0, 1.0)
        rough = np.clip(0.48 + 0.18 * peel + 0.08 * brick, 0.0, 1.0)
        height = 0.62 * (1.0 - peel) + 0.40 * peel - 0.08 * brick
        ao = 0.94 - 0.18 * peel
    elif preset == "peeling_wallpaper":
        peel = np.clip((noise > 0.62).astype(np.float64), 0.0, 1.0)
        stripe = 0.5 + 0.5 * np.sin(u * 10.0 * math.tau)
        lath = (np.mod(v * 12.0, 1.0) < 0.18).astype(np.float64)
        albedo[..., 0] = np.clip((0.55 + 0.18 * stripe) * (1.0 - peel) + (0.42 - 0.08 * lath) * peel, 0.0, 1.0)
        albedo[..., 1] = np.clip((0.42 + 0.10 * stripe) * (1.0 - peel) + (0.30 - 0.06 * lath) * peel, 0.0, 1.0)
        albedo[..., 2] = np.clip((0.28 + 0.08 * stripe) * (1.0 - peel) + (0.18 - 0.04 * lath) * peel, 0.0, 1.0)
        rough = np.clip(0.40 + 0.16 * peel + 0.08 * stripe, 0.0, 1.0)
        height = 0.58 * (1.0 - peel) + 0.42 * peel
        ao = 0.93 - 0.14 * peel
    elif preset == "sun_chalk":
        chalk = np.clip(0.35 + 0.65 * v + 0.08 * noise, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.28 + 0.42 * chalk, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.34 + 0.36 * chalk, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.48 + 0.28 * chalk, 0.0, 1.0)
        rough = np.clip(0.32 + 0.40 * chalk, 0.0, 1.0)
        height = 0.56 - 0.08 * chalk
        ao = 0.96 - 0.06 * chalk
    elif preset == "soot_scorch":
        blast = np.clip(np.exp(-((u - 0.5) ** 2 + (v - 0.55) ** 2) / 0.05) * (0.6 + 0.4 * noise), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.42 - 0.30 * blast, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.38 - 0.28 * blast, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.32 - 0.24 * blast, 0.0, 1.0)
        rough = np.clip(0.40 + 0.32 * blast, 0.0, 1.0)
        height = 0.54 - 0.10 * blast
        ao = 0.94 - 0.22 * blast
    elif preset == "rain_streaks":
        streak = np.clip(np.exp(-((np.mod(u * 9.0 + 0.15 * np.sin(v * 4.0), 1.0) - 0.5) ** 2) / 0.01)
                         * np.clip(v + 0.1, 0.0, 1.0), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.50 - 0.16 * streak, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 - 0.14 * streak, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.44 - 0.10 * streak, 0.0, 1.0)
        rough = np.clip(0.36 + 0.22 * streak + 0.04 * noise, 0.0, 1.0)
        height = 0.54 - 0.06 * streak
        ao = 0.95 - 0.10 * streak
    elif preset == "frost":
        crystal = np.clip((noise > 0.5).astype(np.float64) * (0.45 + 0.55 * grain), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.62 + 0.28 * crystal, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.68 + 0.24 * crystal, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.74 + 0.20 * crystal, 0.0, 1.0)
        rough = np.clip(0.18 + 0.28 * crystal, 0.0, 1.0)
        height = 0.50 + 0.22 * crystal
        ao = 0.92 + 0.06 * crystal
    elif preset == "lichen":
        f1, _f2, cid = _voronoi(u, v, 7.0, seed)
        growth = np.clip((1.0 - f1) * (0.4 + 0.6 * (v < 0.7).astype(np.float64)), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.40 - 0.16 * growth + 0.08 * cid, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.42 + 0.18 * growth, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 - 0.08 * growth, 0.0, 1.0)
        rough = np.clip(0.50 + 0.18 * growth, 0.0, 1.0)
        height = 0.48 + 0.20 * growth
        ao = 0.90 - 0.10 * growth
    elif preset == "barnacle":
        f1, f2, _cid = _voronoi(u, v, 9.0, seed + 2)
        shell = np.clip(1.0 - f1 / 0.35, 0.0, 1.0) * (v < 0.65).astype(np.float64)
        albedo[..., 0] = np.clip(0.38 + 0.28 * shell, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.36 + 0.24 * shell, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.32 + 0.18 * shell, 0.0, 1.0)
        rough = np.clip(0.34 + 0.28 * shell + 0.06 * f2, 0.0, 1.0)
        height = 0.42 + 0.36 * shell
        ao = 0.88 - 0.16 * shell
    else:
        colony = np.clip((noise > 0.52).astype(np.float64) * (0.35 + 0.65 * (1.0 - v)), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.46 - 0.18 * colony, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 - 0.08 * colony, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.40 - 0.16 * colony, 0.0, 1.0)
        rough = np.clip(0.48 + 0.20 * colony, 0.0, 1.0)
        height = 0.52 + 0.10 * colony
        ao = 0.93 - 0.14 * colony

    return {
        "albedo": albedo,
        "roughness": _gray(rough),
        "metallic": _gray(metallic),
        "height": _gray(np.clip(height, 0.0, 1.0)),
        "ao": _gray(np.clip(ao, 0.0, 1.0)),
        "normal": _normal(np.clip(height, 0.0, 1.0)),
    }


def _material(preset: str, paths: dict):
    import blinder

    material = blinder.data.materials.new(f"Aging_{preset}")
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    if paths.get("albedo"):
        albedo = nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(paths["albedo"])
        rough = nodes.new("ShaderNodeTexImage")
        rough.image = _data_image(paths["roughness"])
        metal = nodes.new("ShaderNodeTexImage")
        metal.image = _data_image(paths["metallic"])
        normal = nodes.new("ShaderNodeTexImage")
        normal.image = _data_image(paths["normal"])
        normal_map = nodes.new("ShaderNodeNormalMap")
        links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
        links.new(rough.outputs["Color"], shader.inputs["Roughness"])
        links.new(metal.outputs["Color"], shader.inputs["Metallic"])
        links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    else:
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    if preset in {"tide_marks", "rain_streaks"}:
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.18)
    elif preset == "limescale":
        _set(shader, "Coat Weight", 0.12)
        _set(shader, "Coat Roughness", 0.4)
    elif preset in {"peeling_plaster", "peeling_wallpaper", "sun_chalk", "soot_scorch"}:
        _set(shader, "Coat Weight", 0.05)
        _set(shader, "Coat Roughness", 0.5)
    elif preset == "frost":
        _set(shader, "Coat Weight", 0.55)
        _set(shader, "Coat Roughness", 0.12)
        _set(shader, "Subsurface Weight", 0.2)
    elif preset in {"lichen", "barnacle", "mold"}:
        _set(shader, "Subsurface Weight", 0.15)
        _set(shader, "Coat Weight", 0.08)
        _set(shader, "Coat Roughness", 0.35)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Coat Weight", "Metallic", "Subsurface Weight"):
        if key not in shader.inputs:
            continue
        value = shader.inputs[key].default_value
        linked = bool(shader.inputs[key].links)
        if linked or (not hasattr(value, "__len__") and float(value) > 0.0):
            names.append(key)
    return names


def _target(name: str | None, preset: str):
    import blinder

    if name:
        target = blinder.data.objects.get(name)
        if target is None or target.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return target
    mesh = blinder.data.meshes.new(f"Aging_{preset}")
    mesh.from_pydata(
        [(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, coord in zip(uv.data, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        loop.uv = coord
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _voronoi(u: np.ndarray, v: np.ndarray, scale: float, seed: int):
    x = u * scale
    y = v * scale
    ix = np.floor(x).astype(np.int32)
    iy = np.floor(y).astype(np.int32)
    f1 = np.full(u.shape, 1.0e9, dtype=np.float64)
    f2 = np.full(u.shape, 1.0e9, dtype=np.float64)
    cid = np.zeros(u.shape, dtype=np.float64)
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            cx = ix + ox
            cy = iy + oy
            jitter_x = _hash(cx, cy, seed)
            jitter_y = _hash(cx, cy, seed + 19)
            dx = x - (cx + jitter_x)
            dy = y - (cy + jitter_y)
            dist = np.sqrt(dx * dx + dy * dy)
            closer = dist < f1
            f2 = np.where(closer, f1, np.minimum(f2, dist))
            cid = np.where(closer, jitter_x + 2.0 * jitter_y, cid)
            f1 = np.where(closer, dist, f1)
    return f1, f2, cid


def _hash(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    n = np.sin(x * 127.1 + y * 311.7 + seed * 74.7) * 43758.5453
    return n - np.floor(n)


def _set(shader, name, value) -> None:
    if name in shader.inputs:
        shader.inputs[name].default_value = value


def _gray(values: np.ndarray) -> np.ndarray:
    image = np.zeros(values.shape + (4,), dtype=np.float64)
    image[..., 0] = values
    image[..., 1] = values
    image[..., 2] = values
    image[..., 3] = 1.0
    return image


def _normal(height: np.ndarray) -> np.ndarray:
    dx = np.zeros_like(height)
    dy = np.zeros_like(height)
    dx[:, 1:-1] = height[:, 2:] - height[:, :-2]
    dy[1:-1, :] = height[2:, :] - height[:-2, :]
    normal = np.zeros(height.shape + (4,), dtype=np.float64)
    normal[..., 0] = np.clip(0.5 - dx, 0.0, 1.0)
    normal[..., 1] = np.clip(0.5 - dy, 0.0, 1.0)
    normal[..., 2] = 1.0
    normal[..., 3] = 1.0
    return normal


def _data_image(path: str):
    import blinder

    image = blinder.data.images.load(path)
    image.colorspace_settings.name = "Non-Color"
    return image


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(
            np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel()
        )
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)
