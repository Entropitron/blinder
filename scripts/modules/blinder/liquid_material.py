# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Liquids, viscous fluids, wetness, ice, and frost.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "oil",
    "honey",
    "amber",
    "syrup",
    "milk",
    "wine",
    "coffee",
    "blood",
    "rain_glass",
    "condensation",
    "glacier_ice",
    "hoarfrost",
    "wet_puddle",
)


def create(
    output_dir: str,
    *,
    preset: str = "oil",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
) -> dict:
    """Generate ``preset`` maps, assign the liquid shader, and export glTF plus USDZ."""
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
    swirl = 0.5 + 0.5 * np.sin((u * 5.0 + 0.4 * np.sin(v * 9.0 + seed)) * math.tau)

    if preset == "oil":
        film = 0.5 + 0.5 * np.sin((u * 8.0 + v * 3.0 + swirl) * math.tau)
        albedo[..., 0] = np.clip(0.18 + 0.22 * film, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.12 + 0.10 * film, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.04 + 0.06 * (1.0 - film), 0.0, 1.0)
        rough = np.clip(0.06 + 0.08 * film + 0.03 * noise, 0.0, 1.0)
        height = 0.55 + 0.12 * swirl
        ao = 0.96 + 0.04 * film
    elif preset == "honey":
        albedo[..., 0] = np.clip(0.72 + 0.16 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.42 + 0.18 * swirl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.08 + 0.08 * swirl, 0.0, 1.0)
        rough = np.clip(0.08 + 0.10 * (1.0 - swirl) + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.14 * swirl
        ao = 0.95 + 0.05 * swirl
    elif preset == "amber":
        bubble = (noise > 0.90).astype(np.float64)
        albedo[..., 0] = np.clip(0.78 + 0.10 * swirl - 0.12 * bubble, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.46 + 0.12 * swirl - 0.08 * bubble, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.10 + 0.06 * swirl, 0.0, 1.0)
        rough = np.clip(0.05 + 0.12 * bubble + 0.03 * noise, 0.0, 1.0)
        height = 0.62 + 0.08 * swirl - 0.10 * bubble
        ao = 1.0 - 0.12 * bubble
    elif preset == "syrup":
        albedo[..., 0] = np.clip(0.38 + 0.16 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.16 + 0.08 * swirl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.06 + 0.04 * swirl, 0.0, 1.0)
        rough = np.clip(0.10 + 0.12 * (1.0 - swirl) + 0.03 * noise, 0.0, 1.0)
        height = 0.54 + 0.16 * swirl
        ao = 0.94 + 0.06 * swirl
    elif preset == "milk":
        fat = 0.5 + 0.5 * np.sin(u * 14.0 + v * 11.0 + noise)
        albedo[..., 0] = np.clip(0.90 + 0.06 * fat, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.88 + 0.06 * fat, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.82 + 0.08 * fat, 0.0, 1.0)
        rough = np.clip(0.28 + 0.10 * fat + 0.03 * noise, 0.0, 1.0)
        height = 0.60 + 0.06 * fat
        ao = np.ones_like(u)
    elif preset == "wine":
        albedo[..., 0] = np.clip(0.42 + 0.16 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.06 + 0.05 * swirl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.10 + 0.08 * swirl, 0.0, 1.0)
        rough = np.clip(0.04 + 0.08 * (1.0 - swirl) + 0.02 * noise, 0.0, 1.0)
        height = 0.58 + 0.08 * swirl
        ao = 0.96 + 0.04 * swirl
    elif preset == "coffee":
        crema = np.clip(1.0 - v, 0.0, 1.0) * (0.55 + 0.45 * noise)
        albedo[..., 0] = np.clip(0.22 + 0.28 * crema + 0.06 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.12 + 0.16 * crema, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.06 + 0.08 * crema, 0.0, 1.0)
        rough = np.clip(0.18 + 0.22 * crema + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.18 * crema
        ao = 1.0 - 0.10 * crema
    elif preset == "blood":
        cells = (noise > 0.72).astype(np.float64)
        albedo[..., 0] = np.clip(0.38 + 0.28 * cells + 0.08 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.04 + 0.06 * cells, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.05 + 0.04 * cells, 0.0, 1.0)
        rough = np.clip(0.16 + 0.14 * cells + 0.04 * noise, 0.0, 1.0)
        height = 0.52 + 0.12 * cells
        ao = 1.0 - 0.12 * cells
    elif preset == "rain_glass":
        streak = np.clip(0.5 + 0.5 * np.sin(u * 48.0 + noise * 3.0), 0.0, 1.0) * np.clip(v * 1.2, 0.0, 1.0)
        drop = (noise > 0.88).astype(np.float64)
        wet = np.clip(streak + drop, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.55 + 0.20 * wet, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.62 + 0.18 * wet, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.68 + 0.16 * wet, 0.0, 1.0)
        rough = np.clip(0.04 + 0.22 * (1.0 - wet) + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.28 * wet
        ao = 1.0 - 0.12 * wet
    elif preset == "condensation":
        f1, _f2, _cid = _voronoi(u, v, 14.0, seed)
        drop = np.clip(1.0 - f1 * 2.4, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.62 + 0.22 * drop, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.68 + 0.18 * drop, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.74 + 0.16 * drop, 0.0, 1.0)
        rough = np.clip(0.08 + 0.28 * (1.0 - drop) + 0.04 * noise, 0.0, 1.0)
        height = 0.42 + 0.40 * drop
        ao = 1.0 - 0.16 * drop
    elif preset == "glacier_ice":
        f1, f2, _cid = _voronoi(u, v, 7.0, seed + 2)
        crack = np.clip(1.0 - (f2 - f1) / 0.04, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.62 - 0.18 * crack + 0.08 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.78 - 0.12 * crack + 0.06 * swirl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.88 - 0.08 * crack, 0.0, 1.0)
        rough = np.clip(0.08 + 0.28 * crack + 0.04 * noise, 0.0, 1.0)
        height = 0.64 - 0.32 * crack
        ao = 1.0 - 0.30 * crack
    elif preset == "hoarfrost":
        crystal = 0.5 + 0.5 * np.sin(u * 52.0 + v * 37.0 + noise * 6.0)
        needle = np.clip(crystal * (0.4 + 0.6 * noise), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.78 + 0.16 * needle, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.84 + 0.12 * needle, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.90 + 0.08 * needle, 0.0, 1.0)
        rough = np.clip(0.22 + 0.28 * needle + 0.05 * noise, 0.0, 1.0)
        height = 0.40 + 0.42 * needle
        ao = 0.86 + 0.14 * needle
    else:
        puddle = np.clip(1.0 - np.sqrt((u - 0.5) ** 2 + (v - 0.48) ** 2) / 0.42, 0.0, 1.0)
        ripple = 0.5 + 0.5 * np.sin((np.sqrt((u - 0.5) ** 2 + (v - 0.48) ** 2) * 28.0) * math.tau)
        albedo[..., 0] = np.clip(0.18 + 0.10 * puddle + 0.06 * ripple * puddle, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.20 + 0.10 * puddle + 0.05 * ripple * puddle, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.22 + 0.12 * puddle + 0.06 * ripple * puddle, 0.0, 1.0)
        rough = np.clip(0.42 - 0.34 * puddle + 0.06 * ripple * puddle + 0.03 * noise, 0.0, 1.0)
        height = 0.40 + 0.18 * puddle + 0.08 * ripple * puddle
        ao = 1.0 - 0.18 * puddle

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

    material = blinder.data.materials.new(f"Liquid_{preset}")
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

    if preset == "oil":
        _set(shader, "Transmission Weight", 0.72)
        _set(shader, "IOR", 1.47)
        _set(shader, "Coat Weight", 0.4)
        _set(shader, "Coat Roughness", 0.06)
    elif preset in {"honey", "amber", "syrup"}:
        _set(shader, "Transmission Weight", 0.8 if preset != "syrup" else 0.55)
        _set(shader, "IOR", 1.49)
        _set(shader, "Subsurface Weight", 0.18)
        _set(shader, "Subsurface Radius", (1.0, 0.45, 0.12))
    elif preset == "milk":
        _set(shader, "Subsurface Weight", 0.7)
        _set(shader, "Subsurface Radius", (1.0, 0.9, 0.7))
    elif preset == "wine":
        _set(shader, "Transmission Weight", 0.85)
        _set(shader, "IOR", 1.34)
    elif preset == "coffee":
        _set(shader, "Subsurface Weight", 0.35)
        _set(shader, "Subsurface Radius", (0.8, 0.4, 0.2))
        _set(shader, "Coat Weight", 0.45)
        _set(shader, "Coat Roughness", 0.08)
    elif preset == "blood":
        _set(shader, "Subsurface Weight", 0.55)
        _set(shader, "Subsurface Radius", (1.0, 0.2, 0.1))
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.1)
    elif preset in {"rain_glass", "condensation"}:
        _set(shader, "Transmission Weight", 0.9)
        _set(shader, "IOR", 1.5)
        _set(shader, "Coat Weight", 0.3)
        _set(shader, "Coat Roughness", 0.04)
    elif preset == "glacier_ice":
        _set(shader, "Transmission Weight", 0.7)
        _set(shader, "IOR", 1.31)
        _set(shader, "Subsurface Weight", 0.2)
        _set(shader, "Subsurface Radius", (0.4, 0.7, 1.0))
    elif preset == "hoarfrost":
        _set(shader, "Subsurface Weight", 0.4)
        _set(shader, "Subsurface Radius", (0.7, 0.85, 1.0))
        _set(shader, "Coat Weight", 0.25)
        _set(shader, "Coat Roughness", 0.2)
    else:
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.03)
        _set(shader, "IOR", 1.33)

    color, distance, scatter = _VOLUME[preset]
    from io_scene_gltf2.blender.com.material_helpers import create_settings_group, get_gltf_node_name
    from blinder.material_publish import wire_volume

    group_name = get_gltf_node_name()
    node_group = blinder.data.node_groups.get(group_name)
    if node_group is None:
        node_group = create_settings_group(group_name)
    group = nodes.new("ShaderNodeGroup")
    group.node_tree = node_group
    group.name = "glTF Material Output"
    group.label = "glTF Material Output"
    _set(group, "Thickness", distance)
    wire_volume(material.node_tree, output, color, distance, scatter=scatter)
    return material


_VOLUME = {
    "oil": ((0.35, 0.22, 0.08), 0.40, False),
    "honey": ((0.85, 0.55, 0.12), 0.22, True),
    "amber": ((0.82, 0.50, 0.14), 0.30, False),
    "syrup": ((0.46, 0.20, 0.08), 0.18, False),
    "milk": ((0.94, 0.92, 0.86), 0.12, True),
    "wine": ((0.50, 0.08, 0.14), 0.45, False),
    "coffee": ((0.32, 0.18, 0.08), 0.16, True),
    "blood": ((0.48, 0.05, 0.06), 0.14, True),
    "rain_glass": ((0.70, 0.78, 0.82), 0.20, False),
    "condensation": ((0.74, 0.80, 0.86), 0.16, False),
    "glacier_ice": ((0.70, 0.84, 0.92), 0.35, True),
    "hoarfrost": ((0.86, 0.90, 0.95), 0.18, True),
    "wet_puddle": ((0.24, 0.26, 0.28), 0.25, False),
}


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Subsurface Weight", "Coat Weight", "Metallic", "Transmission Weight"):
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
    mesh = blinder.data.meshes.new(f"Liquid_{preset}")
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
