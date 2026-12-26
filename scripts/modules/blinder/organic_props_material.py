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

from .material_common import (
    data_image as _data_image,
    gray_rgba as _gray,
    make_swatch_target,
    normal_from_height as _normal,
    set_shader_input as _set,
    voronoi2d as _voronoi,
    write_png as _write_png,
)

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
    "wood_charred",
)
_DISPLACEMENT_MODES = ("BUMP", "BOTH", "DISPLACEMENT")
_DEFAULT_DISPLACEMENT_SCALE = 0.005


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
    displacement_mode: str = "BUMP",
) -> dict:
    """Generate ``preset`` maps, assign the organic shader, and export glTF plus USDZ."""
    import blinder

    from blinder.material_common import check_preset_create
    check_preset_create(
        output_dir, preset, _PRESETS,
        resolution=resolution, seed=seed,
        export=export, create_object=create_object, overwrite=overwrite,
        bake=bake, displacement_scale=displacement_scale,
    )
    if not isinstance(displacement_mode, str) or displacement_mode.upper() not in _DISPLACEMENT_MODES:
        raise ValueError(f"displacement_mode must be one of {list(_DISPLACEMENT_MODES)}")
    disp_mode = displacement_mode.upper()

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
    if preset == "wood_charred":
        material = _wood_charred_material(seed)
    else:
        material = _material(preset, paths)
    assign(target, material)
    if preset != "wood_charred":
        from blinder.material_graph import promote_procedural
        promote_procedural(material, seed, wear=False, preset=preset, family="organic_props", maps=maps)

    from blinder.material_graph import apply_displacement
    if disp_mode == "BUMP" and (displacement_scale is None or displacement_scale == 0.0):
        apply_displacement(material, "organic_props_material", 0.0)
        resolved_disp_mode = "BUMP"
    else:
        eff_scale = _DEFAULT_DISPLACEMENT_SCALE if displacement_scale is None else float(displacement_scale)
        apply_displacement(material, "organic_props_material", eff_scale)
        resolved_disp_mode = disp_mode if disp_mode != "BUMP" else "BOTH"
        if eff_scale > 0.0:
            material.displacement_method = resolved_disp_mode
        else:
            resolved_disp_mode = "BUMP"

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
        "displacement_mode": resolved_disp_mode,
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
    elif preset == "wood_charred":
        f1, f2, cid = _voronoi(u, v * 2.2, 12.0, seed + 17)
        crack = np.clip(1.0 - (f2 - f1) / 0.14, 0.0, 1.0)
        grain = 0.5 + 0.5 * np.sin((u * 26.0 + 0.35 * np.sin(v * 9.0 + seed)) * math.tau)
        ember = np.clip((1.0 - crack) * (0.35 * grain + 0.65 * cid), 0.0, 1.0)
        # Alligator-charred obsidian charcoal ~(0.015, 0.014, 0.016) to warm burnt sienna (0.11, 0.05, 0.02).
        albedo[..., 0] = np.clip(0.015 + 0.095 * ember * (1.0 - 0.65 * crack), 0.0, 1.0)
        albedo[..., 1] = np.clip(0.014 + 0.036 * ember * (1.0 - 0.65 * crack), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.016 + 0.004 * ember * (1.0 - 0.65 * crack), 0.0, 1.0)
        rough = np.clip(0.56 + 0.34 * crack + 0.06 * noise, 0.0, 1.0)
        height = np.clip(0.68 - 0.52 * crack + 0.12 * grain, 0.0, 1.0)
        ao = np.clip(1.0 - 0.55 * crack, 0.0, 1.0)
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


def _wood_charred_material(seed: int):
    """Bump-first alligator-charred wood with dark charcoal-to-burnt-sienna ramp."""
    import blinder

    material = blinder.data.materials.new("Organic_wood_charred")
    tree = material.node_tree
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value = (float(seed) * 0.19, float(seed) * 0.11, float(seed) * 0.07)
    mapping.inputs["Scale"].default_value = (1.0, 2.6, 1.0)
    links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    # Primary alligator-char plate crackle via Voronoi Distance to Edge.
    voronoi = nodes.new("ShaderNodeTexVoronoi")
    voronoi.feature = "DISTANCE_TO_EDGE"
    voronoi.inputs["Scale"].default_value = 14.0
    voronoi.inputs["Randomness"].default_value = 0.85
    links.new(mapping.outputs["Vector"], voronoi.inputs["Vector"])

    # Secondary wood-grain waves + fine charcoal soot noise.
    wave = nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.bands_direction = "X"
    wave.inputs["Scale"].default_value = 16.0
    wave.inputs["Distortion"].default_value = 4.2
    wave.inputs["Detail"].default_value = 5.0
    links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 26.0
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    # Dark charcoal/obsidian ~(0.015, 0.014, 0.016) to warm burnt sienna (0.11, 0.05, 0.02).
    color_mix = nodes.new("ShaderNodeMath")
    color_mix.operation = "MULTIPLY"
    links.new(voronoi.outputs["Distance"], color_mix.inputs[0])
    links.new(noise.outputs["Factor"], color_mix.inputs[1])

    color_ramp = nodes.new("ShaderNodeValToRGB")
    cr = color_ramp.color_ramp
    cr.elements[0].position = 0.06
    cr.elements[0].color = (0.015, 0.014, 0.016, 1.0)
    mid = cr.elements.new(0.45)
    mid.color = (0.036, 0.024, 0.018, 1.0)
    cr.elements[2].position = 0.88
    cr.elements[2].color = (0.11, 0.05, 0.02, 1.0)
    links.new(color_mix.outputs["Value"], color_ramp.inputs["Fac"])
    links.new(color_ramp.outputs["Color"], shader.inputs["Base Color"])

    # Roughness: deep matte soot in cracks, subtle satin char sheen on raised plates.
    rough_ramp = nodes.new("ShaderNodeValToRGB")
    rr = rough_ramp.color_ramp
    rr.elements[0].position = 0.04
    rr.elements[0].color = (0.94, 0.94, 0.94, 1.0)
    rr.elements[1].position = 0.35
    rr.elements[1].color = (0.58, 0.58, 0.58, 1.0)
    links.new(voronoi.outputs["Distance"], rough_ramp.inputs["Fac"])
    links.new(rough_ramp.outputs["Color"], shader.inputs["Roughness"])

    # Bump-first height combining Voronoi alligator fissures and wood-grain micro-relief.
    grain_scale = nodes.new("ShaderNodeMath")
    grain_scale.operation = "MULTIPLY_ADD"
    grain_scale.inputs[1].default_value = 0.22
    links.new(wave.outputs["Factor"], grain_scale.inputs[0])
    links.new(voronoi.outputs["Distance"], grain_scale.inputs[2])

    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.75
    bump.inputs["Distance"].default_value = 0.008
    links.new(grain_scale.outputs["Value"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    _set(shader, "Coat Weight", 0.14)
    _set(shader, "Coat Roughness", 0.38)
    _set(shader, "Specular IOR Level", 0.25)
    material.displacement_method = "BUMP"
    return material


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
    return make_swatch_target(name, "Organic", preset)
