# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mineral, crystal, and geological strata materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "agate",
    "malachite",
    "lapis",
    "quartz",
    "amethyst",
    "bismuth",
    "pumice",
    "obsidian",
    "shale",
    "ore_vein",
)


def create(
    output_dir: str,
    *,
    preset: str = "agate",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the mineral shader, and export glTF plus USDZ."""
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
    promote_procedural(material, seed, wear=False)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'mineral_material', displacement_scale)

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
    warp = 0.12 * np.sin((u * 4.0 + v * 3.0 + seed) * math.tau)

    if preset == "agate":
        bands = 0.5 + 0.5 * np.sin((v * 9.0 + warp + 0.2 * noise) * math.tau)
        albedo[..., 0] = np.clip(0.62 + 0.22 * bands, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.42 + 0.18 * (1.0 - bands), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.16 * bands, 0.0, 1.0)
        rough = np.clip(0.18 + 0.14 * bands + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.16 * bands
        ao = 0.92 + 0.08 * bands
    elif preset == "malachite":
        bands = 0.5 + 0.5 * np.sin((np.sqrt((u - 0.5) ** 2 + (v - 0.45) ** 2) * 14.0 + warp) * math.tau)
        albedo[..., 0] = np.clip(0.08 + 0.10 * bands, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.28 + 0.38 * bands, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.16 + 0.18 * bands, 0.0, 1.0)
        rough = np.clip(0.22 + 0.16 * (1.0 - bands) + 0.04 * noise, 0.0, 1.0)
        height = 0.48 + 0.18 * bands
        ao = 0.90 + 0.10 * bands
    elif preset == "lapis":
        fleck = (noise > 0.82).astype(np.float64)
        gold = (noise > 0.94).astype(np.float64)
        albedo[..., 0] = np.clip(0.10 + 0.55 * gold + 0.08 * fleck, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.16 + 0.42 * gold + 0.10 * fleck, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.42 + 0.22 * fleck - 0.10 * gold, 0.0, 1.0)
        metallic = np.clip(0.15 * fleck + 0.85 * gold, 0.0, 1.0)
        rough = np.clip(0.28 + 0.18 * fleck - 0.10 * gold + 0.04 * noise, 0.0, 1.0)
        height = 0.52 + 0.10 * fleck + 0.08 * gold
        ao = 0.94 - 0.08 * fleck
    elif preset == "quartz":
        f1, f2, cid = _voronoi(u, v, 7.0, seed)
        plane = np.clip(1.0 - (f2 - f1) / 0.10, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.78 + 0.12 * cid - 0.10 * plane, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.80 + 0.10 * cid - 0.08 * plane, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.84 + 0.10 * cid - 0.06 * plane, 0.0, 1.0)
        rough = np.clip(0.06 + 0.16 * plane + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.16 * cid - 0.12 * plane
        ao = 1.0 - 0.18 * plane
    elif preset == "amethyst":
        f1, f2, cid = _voronoi(u, v, 6.0, seed + 5)
        plane = np.clip(1.0 - (f2 - f1) / 0.11, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.42 + 0.18 * cid - 0.08 * plane, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.22 + 0.10 * cid, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.58 + 0.22 * cid - 0.06 * plane, 0.0, 1.0)
        rough = np.clip(0.08 + 0.14 * plane + 0.03 * noise, 0.0, 1.0)
        height = 0.56 + 0.18 * cid - 0.14 * plane
        ao = 1.0 - 0.16 * plane
    elif preset == "bismuth":
        step = np.floor((u * 8.0 + v * 8.0 + 0.4 * noise) ) / 8.0
        hopper = np.clip(np.abs(np.mod(u * 8.0, 1.0) - 0.5) + np.abs(np.mod(v * 8.0, 1.0) - 0.5), 0.0, 1.0)
        hue = 0.5 + 0.5 * np.sin((step * 6.0 + hopper) * math.tau)
        albedo[..., 0] = np.clip(0.35 + 0.50 * hue, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.28 + 0.45 * np.sin(hue * math.pi), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.40 + 0.50 * (1.0 - hue), 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.08 + 0.14 * hopper + 0.03 * noise, 0.0, 1.0)
        height = 0.40 + 0.40 * (1.0 - hopper)
        ao = 0.78 + 0.22 * (1.0 - hopper)
    elif preset == "pumice":
        pore = (noise > 0.62).astype(np.float64)
        albedo[..., 0] = np.clip(0.48 - 0.16 * pore + 0.06 * noise, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.44 - 0.14 * pore + 0.05 * noise, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.38 - 0.12 * pore, 0.0, 1.0)
        rough = np.clip(0.62 + 0.22 * pore, 0.0, 1.0)
        height = 0.55 - 0.28 * pore
        ao = 1.0 - 0.30 * pore
    elif preset == "obsidian":
        flow = 0.5 + 0.5 * np.sin((u * 5.0 + 0.6 * np.sin(v * 4.0 + seed)) * math.tau)
        albedo[..., 0] = np.clip(0.04 + 0.08 * flow, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.04 + 0.07 * flow, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.05 + 0.08 * flow, 0.0, 1.0)
        rough = np.clip(0.04 + 0.10 * flow + 0.02 * noise, 0.0, 1.0)
        height = 0.60 + 0.08 * flow
        ao = 0.96 + 0.04 * flow
    elif preset == "shale":
        layer = 0.5 + 0.5 * np.sin((v * 16.0 + 0.3 * np.sin(u * 5.0)) * math.tau)
        flake = (noise > 0.86).astype(np.float64)
        albedo[..., 0] = np.clip(0.28 + 0.12 * layer - 0.06 * flake, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.26 + 0.10 * layer - 0.05 * flake, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.24 + 0.08 * layer, 0.0, 1.0)
        rough = np.clip(0.48 + 0.18 * layer + 0.08 * flake, 0.0, 1.0)
        height = 0.46 + 0.16 * layer - 0.10 * flake
        ao = 0.88 + 0.10 * layer - 0.12 * flake
    else:
        vein = np.clip(1.0 - np.abs(np.sin((u * 3.0 + 0.8 * np.sin(v * 5.0 + seed)) * math.pi)) / 0.12, 0.0, 1.0)
        rock = 0.5 + 0.5 * noise
        albedo[..., 0] = np.clip(0.32 + 0.10 * rock + 0.28 * vein, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.30 + 0.08 * rock + 0.18 * vein, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.26 + 0.06 * rock - 0.08 * vein, 0.0, 1.0)
        metallic = np.clip(0.08 + 0.82 * vein, 0.0, 1.0)
        rough = np.clip(0.55 - 0.28 * vein + 0.06 * noise, 0.0, 1.0)
        height = 0.44 + 0.22 * vein + 0.06 * rock
        ao = 0.90 - 0.10 * vein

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

    material = blinder.data.materials.new(f"Mineral_{preset}")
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

    if preset in {"agate", "malachite"}:
        _set(shader, "Coat Weight", 0.55)
        _set(shader, "Coat Roughness", 0.08)
        _set(shader, "Subsurface Weight", 0.18)
    elif preset == "lapis":
        _set(shader, "Coat Weight", 0.25)
        _set(shader, "Coat Roughness", 0.16)
        _set(shader, "Metallic", 0.2)
    elif preset in {"quartz", "amethyst"}:
        _set(shader, "Transmission Weight", 0.72)
        _set(shader, "IOR", 1.54)
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.04)
    elif preset == "bismuth":
        _set(shader, "Metallic", 1.0)
        _set(shader, "Coat Weight", 0.4)
        _set(shader, "Coat Roughness", 0.06)
    elif preset == "pumice":
        _set(shader, "Coat Weight", 0.0)
    elif preset == "obsidian":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.03)
        _set(shader, "IOR", 1.5)
    elif preset == "shale":
        _set(shader, "Coat Weight", 0.08)
        _set(shader, "Coat Roughness", 0.4)
    else:
        _set(shader, "Metallic", 0.35)
        _set(shader, "Coat Weight", 0.12)
        _set(shader, "Coat Roughness", 0.28)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Coat Weight", "Metallic", "Transmission Weight", "Subsurface Weight"):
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
    mesh = blinder.data.meshes.new(f"Mineral_{preset}")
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
