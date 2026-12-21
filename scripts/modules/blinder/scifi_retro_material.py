# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sci-fi and retro physical-media materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "kapton",
    "frosted_panel",
    "abs_yellowed",
    "bakelite",
    "vinyl_groove",
    "anodized_faceplate",
    "fiber_optic",
    "metamaterial",
)


def create(
    output_dir: str,
    *,
    preset: str = "kapton",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the sci-fi shader, and export glTF plus USDZ."""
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
    apply_displacement(material, 'scifi_retro_material', displacement_scale)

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
    dx = u - 0.5
    dy = v - 0.5
    radius = np.sqrt(dx * dx + dy * dy)

    if preset == "kapton":
        wrinkle = 0.5 + 0.5 * np.sin((u * 14.0 + 0.6 * np.sin(v * 9.0 + seed)) * math.tau)
        crease = np.clip(np.abs(np.sin((u * 7.0 - v * 5.0) * math.tau)), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.72 + 0.18 * wrinkle - 0.10 * crease, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 + 0.16 * wrinkle - 0.08 * crease, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.10 + 0.08 * wrinkle, 0.0, 1.0)
        metallic = np.clip(0.55 + 0.25 * wrinkle, 0.0, 1.0)
        rough = np.clip(0.18 + 0.22 * crease + 0.06 * noise, 0.0, 1.0)
        height = 0.50 + 0.22 * wrinkle - 0.12 * crease
        ao = 0.90 + 0.08 * wrinkle
    elif preset == "frosted_panel":
        frost = 0.5 + 0.5 * noise
        legend = ((np.abs(u - 0.5) < 0.28) & (np.abs(v - 0.5) < 0.08)).astype(np.float64)
        albedo[..., 0] = np.clip(0.55 + 0.18 * frost - 0.20 * legend, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.62 + 0.16 * frost - 0.10 * legend, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.58 + 0.18 * frost + 0.12 * legend, 0.0, 1.0)
        rough = np.clip(0.42 + 0.22 * frost - 0.10 * legend, 0.0, 1.0)
        height = 0.54 + 0.08 * frost + 0.06 * legend
        ao = 0.94 - 0.06 * legend
    elif preset == "abs_yellowed":
        fade = np.clip(0.35 + 0.65 * v + 0.08 * noise, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.62 + 0.18 * fade, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.52 + 0.12 * fade, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 - 0.08 * fade, 0.0, 1.0)
        rough = np.clip(0.38 + 0.16 * fade + 0.04 * noise, 0.0, 1.0)
        height = 0.56 + 0.04 * fade
        ao = np.ones_like(u)
    elif preset == "bakelite":
        swirl = 0.5 + 0.5 * np.sin((u * 6.0 + 0.8 * np.sin(v * 5.0 + seed)) * math.tau)
        albedo[..., 0] = np.clip(0.28 + 0.16 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.12 + 0.08 * swirl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.06 + 0.04 * swirl, 0.0, 1.0)
        rough = np.clip(0.22 + 0.14 * swirl + 0.04 * noise, 0.0, 1.0)
        height = 0.58 + 0.08 * swirl
        ao = 0.95 + 0.05 * swirl
    elif preset == "vinyl_groove":
        groove = 0.5 + 0.5 * np.sin(radius * 90.0 * math.tau)
        hue = 0.5 + 0.5 * np.sin((radius * 18.0 + u * 2.0) * math.tau)
        albedo[..., 0] = np.clip(0.06 + 0.35 * hue * groove, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.05 + 0.28 * np.sin(hue * math.pi) * groove, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.06 + 0.40 * (1.0 - hue) * groove, 0.0, 1.0)
        metallic = np.clip(0.15 + 0.25 * groove, 0.0, 1.0)
        rough = np.clip(0.10 + 0.18 * groove + 0.03 * noise, 0.0, 1.0)
        height = 0.48 + 0.16 * groove
        ao = 0.88 + 0.12 * groove
    elif preset == "anodized_faceplate":
        brush = 0.5 + 0.5 * np.sin(v * 48.0 + noise)
        panel = ((np.mod(u * 3.0, 1.0) < 0.04) | (np.mod(v * 4.0, 1.0) < 0.04)).astype(np.float64)
        albedo[..., 0] = np.clip(0.18 + 0.10 * brush - 0.06 * panel, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.28 + 0.12 * brush - 0.06 * panel, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.42 + 0.14 * brush - 0.04 * panel, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.18 + 0.14 * brush + 0.10 * panel, 0.0, 1.0)
        height = 0.60 - 0.10 * panel + 0.04 * brush
        ao = 1.0 - 0.12 * panel
    elif preset == "fiber_optic":
        weave_u = 0.5 + 0.5 * np.sin(u * 22.0 * math.tau)
        weave_v = 0.5 + 0.5 * np.sin(v * 22.0 * math.tau)
        fiber = np.clip(np.maximum(weave_u, weave_v), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.08 + 0.55 * fiber * weave_u, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.10 + 0.45 * fiber, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.16 + 0.60 * fiber * weave_v, 0.0, 1.0)
        rough = np.clip(0.16 + 0.20 * (1.0 - fiber) + 0.04 * noise, 0.0, 1.0)
        height = 0.46 + 0.22 * fiber
        ao = 0.86 + 0.14 * fiber
    else:
        grid_u = np.mod(u * 10.0, 1.0)
        grid_v = np.mod(v * 10.0, 1.0)
        cell = ((grid_u > 0.18) & (grid_u < 0.82) & (grid_v > 0.18) & (grid_v < 0.82)).astype(np.float64)
        hue = 0.5 + 0.5 * np.sin((u * 4.0 + v * 3.0 + seed) * math.tau)
        albedo[..., 0] = np.clip(0.12 + 0.40 * cell * hue, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.14 + 0.35 * cell * np.sin(hue * math.pi), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.18 + 0.45 * cell * (1.0 - hue), 0.0, 1.0)
        metallic = np.clip(0.25 + 0.45 * cell, 0.0, 1.0)
        rough = np.clip(0.12 + 0.22 * (1.0 - cell) + 0.04 * noise, 0.0, 1.0)
        height = 0.40 + 0.28 * cell
        ao = 0.82 + 0.18 * cell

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

    material = blinder.data.materials.new(f"SciFi_{preset}")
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

    if preset == "kapton":
        _set(shader, "Metallic", 0.65)
        _set(shader, "Coat Weight", 0.45)
        _set(shader, "Coat Roughness", 0.12)
    elif preset == "frosted_panel":
        _set(shader, "Transmission Weight", 0.55)
        _set(shader, "Emission Color", (0.55, 0.85, 1.0, 1.0))
        _set(shader, "Emission Strength", 1.4)
        _set(shader, "Coat Weight", 0.2)
        _set(shader, "Coat Roughness", 0.35)
    elif preset in {"abs_yellowed", "bakelite"}:
        _set(shader, "Coat Weight", 0.25)
        _set(shader, "Coat Roughness", 0.18)
        _set(shader, "Subsurface Weight", 0.12)
    elif preset == "vinyl_groove":
        _set(shader, "Coat Weight", 0.7)
        _set(shader, "Coat Roughness", 0.04)
        _set(shader, "Metallic", 0.2)
    elif preset == "anodized_faceplate":
        _set(shader, "Metallic", 1.0)
        _set(shader, "Anisotropic", 0.45)
    elif preset == "fiber_optic":
        _set(shader, "Emission Color", (0.35, 0.85, 1.0, 1.0))
        _set(shader, "Emission Strength", 1.8)
        _set(shader, "Coat Weight", 0.3)
        _set(shader, "Coat Roughness", 0.1)
    else:
        _set(shader, "Metallic", 0.4)
        _set(shader, "Coat Weight", 0.5)
        _set(shader, "Coat Roughness", 0.06)
        _set(shader, "Emission Strength", 0.4)
        _set(shader, "Emission Color", (0.4, 0.7, 1.0, 1.0))
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in (
        "Coat Weight",
        "Metallic",
        "Transmission Weight",
        "Subsurface Weight",
        "Emission Strength",
        "Anisotropic",
    ):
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
    mesh = blinder.data.meshes.new(f"SciFi_{preset}")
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
