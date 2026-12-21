# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Molten, emissive, and extreme-heat materials.

Each preset writes albedo, roughness, metallic, height, AO, normal, and emission
maps, wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "lava",
    "hot_metal",
    "charred_wood",
    "biolume",
    "led_screen",
    "lcd_screen",
    "crt_screen",
)

_EMISSION_STRENGTH = {
    "lava": 8.0,
    "hot_metal": 6.0,
    "charred_wood": 4.0,
    "biolume": 5.0,
    "led_screen": 4.5,
    "lcd_screen": 3.5,
    "crt_screen": 5.0,
}


def create(
    output_dir: str,
    *,
    preset: str = "lava",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the thermal shader, and export glTF plus USDZ."""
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
    apply_displacement(material, 'thermal_material', displacement_scale)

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
        "emission_span": float(maps["emission"][..., :3].max() - maps["emission"][..., :3].min()),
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
    emission = np.zeros((resolution, resolution, 4), dtype=np.float64)
    emission[..., 3] = 1.0
    metallic = np.zeros((resolution, resolution), dtype=np.float64)
    ao = np.ones((resolution, resolution), dtype=np.float64)

    if preset == "lava":
        flow = 0.5 + 0.5 * np.sin((u * 6.0 + 0.35 * np.sin(v * 11.0 + seed)) * math.tau)
        f1, f2, _cid = _voronoi(u + 0.04 * flow, v, 8.0, seed)
        crack = np.clip(1.0 - (f2 - f1) / 0.055, 0.0, 1.0)
        heat = np.clip(crack * (0.55 + 0.45 * flow) + 0.12 * noise, 0.0, 1.0)
        crust = 1.0 - heat
        albedo[..., 0] = np.clip(0.08 + 0.92 * heat, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.03 + 0.42 * heat * heat + 0.18 * heat, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.02 + 0.08 * heat, 0.0, 1.0)
        emission[..., 0] = np.clip(heat * 1.0, 0.0, 1.0)
        emission[..., 1] = np.clip(heat * heat * 0.72, 0.0, 1.0)
        emission[..., 2] = np.clip(heat * heat * heat * 0.18, 0.0, 1.0)
        rough = np.clip(0.28 + 0.52 * crust + 0.06 * noise, 0.0, 1.0)
        height = 0.42 + 0.38 * crust - 0.22 * crack
        ao = 1.0 - 0.40 * crack
    elif preset == "hot_metal":
        cool = np.clip(v * 0.85 + 0.15 * noise, 0.0, 1.0)
        scale = (noise > 0.62).astype(np.float64) * cool
        heat = np.clip(1.0 - cool, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.18 + 0.78 * heat - 0.12 * scale, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.16 + 0.38 * heat * heat - 0.08 * scale, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.14 + 0.10 * heat - 0.06 * scale, 0.0, 1.0)
        emission[..., 0] = np.clip(heat * heat * 0.95, 0.0, 1.0)
        emission[..., 1] = np.clip(heat * heat * heat * 0.55, 0.0, 1.0)
        emission[..., 2] = np.clip(heat ** 4 * 0.12, 0.0, 1.0)
        metallic = np.clip(0.92 - 0.35 * scale, 0.0, 1.0)
        rough = np.clip(0.18 + 0.22 * cool + 0.38 * scale, 0.0, 1.0)
        height = 0.58 - 0.16 * scale + 0.06 * heat
        ao = 1.0 - 0.22 * scale
    elif preset == "charred_wood":
        grain = 0.5 + 0.5 * np.sin(u * 38.0 + 2.4 * np.sin(v * 9.0 + seed))
        f1, f2, _cid = _voronoi(u, v * 0.55, 11.0, seed + 5)
        ember = np.clip(1.0 - (f2 - f1) / 0.04, 0.0, 1.0) * (0.45 + 0.55 * noise)
        char = np.clip(0.55 + 0.35 * grain, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.06 + 0.10 * grain + 0.70 * ember, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.04 + 0.05 * grain + 0.28 * ember, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.03 + 0.03 * grain + 0.06 * ember, 0.0, 1.0)
        emission[..., 0] = np.clip(ember * 0.95, 0.0, 1.0)
        emission[..., 1] = np.clip(ember * ember * 0.42, 0.0, 1.0)
        emission[..., 2] = np.clip(ember * ember * ember * 0.08, 0.0, 1.0)
        rough = np.clip(0.62 + 0.22 * char - 0.18 * ember + 0.05 * noise, 0.0, 1.0)
        height = 0.48 + 0.18 * grain - 0.28 * ember
        ao = 1.0 - 0.28 * ember - 0.10 * (1.0 - grain)
    elif preset == "biolume":
        warp_u = u + 0.08 * np.sin(v * 14.0 + seed)
        warp_v = v + 0.08 * np.sin(u * 12.0 + seed * 0.7)
        f1, f2, cid = _voronoi(warp_u, warp_v, 9.0, seed + 9)
        vein = np.clip(1.0 - (f2 - f1) / 0.035, 0.0, 1.0)
        pulse = 0.55 + 0.45 * np.sin(cid * 8.0 + u * 10.0)
        glow = np.clip(vein * pulse, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.04 + 0.10 * glow, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.07 + 0.55 * glow, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.09 + 0.72 * glow, 0.0, 1.0)
        emission[..., 0] = np.clip(glow * 0.18, 0.0, 1.0)
        emission[..., 1] = np.clip(glow * 0.85, 0.0, 1.0)
        emission[..., 2] = np.clip(glow * 1.0, 0.0, 1.0)
        rough = np.clip(0.34 + 0.18 * (1.0 - glow) + 0.05 * noise, 0.0, 1.0)
        height = 0.52 + 0.22 * glow
        ao = 1.0 - 0.18 * (1.0 - glow)
    elif preset == "led_screen":
        cell = max(2, resolution // 8)
        px = xx % cell
        py = yy % cell
        gap = (px == 0) | (py == 0)
        channel = (xx // cell) % 3
        lit = ((xx // cell) + (yy // cell) + seed) % 5 != 0
        on = (~gap) & lit
        albedo[..., 0] = np.where(on & (channel == 0), 0.92, 0.04)
        albedo[..., 1] = np.where(on & (channel == 1), 0.90, 0.04)
        albedo[..., 2] = np.where(on & (channel == 2), 0.95, 0.05)
        emission[..., 0] = np.where(on & (channel == 0), 1.0, 0.0)
        emission[..., 1] = np.where(on & (channel == 1), 0.95, 0.0)
        emission[..., 2] = np.where(on & (channel == 2), 1.0, 0.0)
        rough = np.where(gap, 0.55, 0.18 + 0.04 * noise)
        height = np.where(gap, 0.32, 0.70)
        ao = np.where(gap, 0.62, 1.0)
    elif preset == "lcd_screen":
        stripe = xx % 3
        scan = (yy % 2).astype(np.float64)
        lit = ((xx // 3) + yy + seed) % 7 != 0
        albedo[..., 0] = np.where(lit & (stripe == 0), 0.78, 0.06)
        albedo[..., 1] = np.where(lit & (stripe == 1), 0.80, 0.06)
        albedo[..., 2] = np.where(lit & (stripe == 2), 0.84, 0.07)
        albedo[..., :3] *= (0.82 + 0.18 * (1.0 - scan))[..., None]
        emission[..., 0] = np.where(lit & (stripe == 0), 0.85, 0.02)
        emission[..., 1] = np.where(lit & (stripe == 1), 0.88, 0.02)
        emission[..., 2] = np.where(lit & (stripe == 2), 0.92, 0.03)
        emission[..., :3] *= (0.78 + 0.22 * (1.0 - scan))[..., None]
        rough = np.clip(0.22 + 0.10 * scan + 0.04 * noise, 0.0, 1.0)
        height = 0.62 - 0.08 * scan
        ao = 0.92 + 0.08 * (1.0 - scan)
    else:
        cell = max(2, resolution // 10)
        cx = (xx % cell) - cell * 0.5
        cy = (yy % cell) - cell * 0.5
        phosphor = np.clip(1.0 - np.sqrt(cx * cx + cy * cy) / (cell * 0.48), 0.0, 1.0)
        channel = ((xx // cell) + (yy // cell)) % 3
        scan = ((yy % 3) == 0).astype(np.float64)
        glow = phosphor * (1.0 - 0.45 * scan)
        albedo[..., 0] = np.where(channel == 0, 0.12 + 0.80 * glow, 0.03)
        albedo[..., 1] = np.where(channel == 1, 0.12 + 0.78 * glow, 0.03)
        albedo[..., 2] = np.where(channel == 2, 0.14 + 0.82 * glow, 0.04)
        emission[..., 0] = np.where(channel == 0, glow, 0.02 * glow)
        emission[..., 1] = np.where(channel == 1, glow, 0.02 * glow)
        emission[..., 2] = np.where(channel == 2, glow, 0.03 * glow)
        rough = np.clip(0.16 + 0.20 * (1.0 - phosphor) + 0.08 * scan, 0.0, 1.0)
        height = 0.50 + 0.28 * phosphor - 0.10 * scan
        ao = 0.78 + 0.22 * phosphor

    return {
        "albedo": albedo,
        "roughness": _gray(rough),
        "metallic": _gray(metallic),
        "height": _gray(np.clip(height, 0.0, 1.0)),
        "ao": _gray(np.clip(ao, 0.0, 1.0)),
        "normal": _normal(np.clip(height, 0.0, 1.0)),
        "emission": np.clip(emission, 0.0, 1.0),
    }


def _material(preset: str, paths: dict):
    import blinder

    material = blinder.data.materials.new(f"Thermal_{preset}")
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
        emit = nodes.new("ShaderNodeTexImage")
        emit.image = blinder.data.images.load(paths["emission"])
        normal_map = nodes.new("ShaderNodeNormalMap")
        links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
        links.new(rough.outputs["Color"], shader.inputs["Roughness"])
        links.new(metal.outputs["Color"], shader.inputs["Metallic"])
        links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
        if "Emission Color" in shader.inputs:
            links.new(emit.outputs["Color"], shader.inputs["Emission Color"])
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    else:
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    _set(shader, "Emission Strength", _EMISSION_STRENGTH[preset])

    if preset == "lava":
        _set(shader, "Coat Weight", 0.15)
        _set(shader, "Coat Roughness", 0.35)
    elif preset == "hot_metal":
        _set(shader, "Metallic", 0.9)
    elif preset == "charred_wood":
        _set(shader, "Roughness", 0.78)
    elif preset == "biolume":
        _set(shader, "Subsurface Weight", 0.22)
        _set(shader, "Subsurface Radius", (0.2, 0.8, 1.0))
    else:
        _set(shader, "Coat Weight", 0.55)
        _set(shader, "Coat Roughness", 0.08)
        _set(shader, "IOR", 1.5)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Subsurface Weight", "Coat Weight", "Metallic", "Emission Color", "Emission Strength"):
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
    mesh = blinder.data.meshes.new(f"Thermal_{preset}")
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
