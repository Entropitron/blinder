# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Botanical and food organic materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "citrus_peel",
    "fruit_peel",
    "flower_petal",
    "mushroom_gills",
    "lichen",
    "coral",
    "sponge",
    "baked_crust",
    "chocolate",
    "caramel",
    "marbled_raw",
    "seared",
)


def create(
    output_dir: str,
    *,
    preset: str = "citrus_peel",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the organic shader, and export glTF plus USDZ."""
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
    apply_displacement(material, 'organic_props_material', displacement_scale)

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

    if preset == "citrus_peel":
        pore = (noise > 0.72).astype(np.float64)
        bump = 0.5 + 0.5 * np.sin(u * 28.0 + v * 24.0 + noise * 3.0)
        albedo[..., 0] = np.clip(0.86 + 0.08 * bump - 0.10 * pore, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 + 0.12 * bump - 0.08 * pore, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.08 + 0.06 * bump, 0.0, 1.0)
        rough = np.clip(0.38 + 0.18 * pore + 0.08 * bump, 0.0, 1.0)
        height = 0.48 + 0.22 * bump - 0.16 * pore
        ao = 1.0 - 0.22 * pore
    elif preset == "fruit_peel":
        blush = 0.5 + 0.5 * np.sin((u * 3.0 + v * 2.0 + seed) * math.tau)
        speck = (noise > 0.86).astype(np.float64)
        albedo[..., 0] = np.clip(0.62 + 0.22 * blush - 0.10 * speck, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.18 + 0.28 * (1.0 - blush) - 0.06 * speck, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.10 + 0.08 * blush, 0.0, 1.0)
        rough = np.clip(0.28 + 0.14 * speck + 0.06 * blush + 0.03 * noise, 0.0, 1.0)
        height = 0.55 + 0.10 * blush - 0.08 * speck
        ao = 1.0 - 0.10 * speck
    elif preset == "flower_petal":
        vein = np.clip(1.0 - np.abs(np.sin((u * 7.0 + 0.2 * np.sin(v * 9.0)) * math.tau)) * 4.0, 0.0, 1.0)
        fade = np.clip(v, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.72 + 0.18 * fade - 0.12 * vein, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.28 + 0.22 * fade - 0.08 * vein, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.42 + 0.28 * fade - 0.06 * vein, 0.0, 1.0)
        rough = np.clip(0.34 + 0.12 * vein + 0.05 * noise, 0.0, 1.0)
        height = 0.50 + 0.18 * vein
        ao = 1.0 - 0.14 * vein
    elif preset == "mushroom_gills":
        gill = 0.5 + 0.5 * np.sin(u * 22.0 * math.tau)
        albedo[..., 0] = np.clip(0.62 + 0.16 * gill, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.50 + 0.14 * gill, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.36 + 0.10 * gill, 0.0, 1.0)
        rough = np.clip(0.48 + 0.16 * (1.0 - gill) + 0.04 * noise, 0.0, 1.0)
        height = 0.32 + 0.48 * gill
        ao = 0.70 + 0.30 * gill
    elif preset == "lichen":
        f1, f2, cid = _voronoi(u, v, 10.0, seed)
        crust = np.clip((f2 - f1) / 0.10, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.28 + 0.22 * crust + 0.10 * cid, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.38 + 0.24 * crust + 0.08 * cid, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.16 + 0.10 * crust, 0.0, 1.0)
        rough = np.clip(0.62 + 0.16 * (1.0 - crust) + 0.05 * noise, 0.0, 1.0)
        height = 0.40 + 0.28 * crust
        ao = 0.82 + 0.18 * crust
    elif preset == "coral":
        f1, _f2, cid = _voronoi(u, v, 12.0, seed + 3)
        polyp = np.clip(1.0 - f1 * 2.0, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.72 + 0.16 * polyp + 0.06 * cid, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.32 + 0.18 * polyp, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.12 * polyp, 0.0, 1.0)
        rough = np.clip(0.42 + 0.18 * (1.0 - polyp) + 0.04 * noise, 0.0, 1.0)
        height = 0.36 + 0.42 * polyp
        ao = 0.74 + 0.26 * polyp
    elif preset == "sponge":
        pore = (noise > 0.58).astype(np.float64)
        albedo[..., 0] = np.clip(0.72 - 0.28 * pore, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.58 - 0.22 * pore, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 - 0.10 * pore, 0.0, 1.0)
        rough = np.clip(0.70 + 0.16 * pore + 0.04 * noise, 0.0, 1.0)
        height = 0.62 - 0.38 * pore
        ao = 1.0 - 0.40 * pore
    elif preset == "baked_crust":
        crack = (noise > 0.80).astype(np.float64)
        blister = 0.5 + 0.5 * np.sin(u * 16.0 + v * 13.0)
        albedo[..., 0] = np.clip(0.62 + 0.18 * blister - 0.22 * crack, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.38 + 0.12 * blister - 0.16 * crack, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.16 + 0.06 * blister - 0.08 * crack, 0.0, 1.0)
        rough = np.clip(0.52 + 0.18 * crack + 0.08 * blister, 0.0, 1.0)
        height = 0.48 + 0.22 * blister - 0.20 * crack
        ao = 1.0 - 0.24 * crack
    elif preset == "chocolate":
        temper = 0.5 + 0.5 * np.sin((u * 5.0 + v * 3.0) * math.tau)
        albedo[..., 0] = np.clip(0.22 + 0.10 * temper, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.10 + 0.06 * temper, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.06 + 0.04 * temper, 0.0, 1.0)
        rough = np.clip(0.18 + 0.12 * temper + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.08 * temper
        ao = 0.94 + 0.06 * temper
    elif preset == "caramel":
        swirl = 0.5 + 0.5 * np.sin((u * 4.0 + 0.5 * np.sin(v * 8.0 + seed)) * math.tau)
        albedo[..., 0] = np.clip(0.62 + 0.22 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.32 + 0.16 * swirl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.08 + 0.06 * swirl, 0.0, 1.0)
        rough = np.clip(0.10 + 0.12 * (1.0 - swirl) + 0.03 * noise, 0.0, 1.0)
        height = 0.56 + 0.12 * swirl
        ao = 0.95 + 0.05 * swirl
    elif preset == "marbled_raw":
        fat = np.clip(0.5 + 0.5 * np.sin((u * 6.0 + 0.7 * np.sin(v * 11.0 + seed)) * math.tau), 0.0, 1.0)
        fat = np.clip((fat - 0.45) * 3.0, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.48 + 0.38 * fat, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.12 + 0.55 * fat, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.12 + 0.50 * fat, 0.0, 1.0)
        rough = np.clip(0.28 + 0.16 * fat + 0.04 * noise, 0.0, 1.0)
        height = 0.52 + 0.10 * fat
        ao = 1.0 - 0.08 * (1.0 - fat)
    else:
        grill = (np.mod(u * 7.0 + v * 7.0, 1.0) < 0.18).astype(np.float64)
        crust = np.clip(0.45 + 0.35 * noise, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.28 + 0.22 * crust - 0.16 * grill, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.14 + 0.10 * crust - 0.08 * grill, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.08 + 0.04 * crust - 0.04 * grill, 0.0, 1.0)
        rough = np.clip(0.34 + 0.22 * grill + 0.10 * crust, 0.0, 1.0)
        height = 0.50 + 0.12 * crust - 0.22 * grill
        ao = 1.0 - 0.22 * grill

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

    material = blinder.data.materials.new(f"Organic_{preset}")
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

    if preset in {"citrus_peel", "fruit_peel"}:
        _set(shader, "Subsurface Weight", 0.28)
        _set(shader, "Subsurface Radius", (1.0, 0.45, 0.2))
        _set(shader, "Coat Weight", 0.25)
        _set(shader, "Coat Roughness", 0.18)
    elif preset == "flower_petal":
        _set(shader, "Subsurface Weight", 0.45)
        _set(shader, "Subsurface Radius", (1.0, 0.4, 0.5))
        _set(shader, "Sheen Weight", 0.2)
    elif preset in {"mushroom_gills", "lichen", "coral", "sponge"}:
        _set(shader, "Subsurface Weight", 0.18)
        _set(shader, "Subsurface Radius", (0.8, 0.5, 0.3))
    elif preset == "baked_crust":
        _set(shader, "Subsurface Weight", 0.12)
        _set(shader, "Coat Weight", 0.15)
        _set(shader, "Coat Roughness", 0.35)
    elif preset == "chocolate":
        _set(shader, "Coat Weight", 0.55)
        _set(shader, "Coat Roughness", 0.12)
        _set(shader, "Subsurface Weight", 0.1)
    elif preset == "caramel":
        _set(shader, "Transmission Weight", 0.35)
        _set(shader, "IOR", 1.48)
        _set(shader, "Coat Weight", 0.6)
        _set(shader, "Coat Roughness", 0.06)
    elif preset == "marbled_raw":
        _set(shader, "Subsurface Weight", 0.5)
        _set(shader, "Subsurface Radius", (1.0, 0.25, 0.15))
        _set(shader, "Coat Weight", 0.2)
        _set(shader, "Coat Roughness", 0.12)
    else:
        _set(shader, "Subsurface Weight", 0.22)
        _set(shader, "Subsurface Radius", (0.9, 0.3, 0.15))
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.16)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Subsurface Weight", "Coat Weight", "Metallic", "Sheen Weight", "Transmission Weight"):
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
    mesh = blinder.data.meshes.new(f"Organic_{preset}")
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
