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
    "marble",
    "basalt",
    "terrazzo",
    "travertine",
)
_CALIBRATED_MINERALS = frozenset({"marble", "basalt", "terrazzo", "travertine"})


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
    displacement_mode: str | None = None,
    moss: bool = False,
    moss_strength: float = 0.0,
) -> dict:
    """Generate ``preset`` maps, assign the mineral shader, and export glTF plus USDZ."""
    import blinder

    from blinder.material_common import check_preset_create
    check_preset_create(
        output_dir, preset, _PRESETS,
        resolution=resolution, seed=seed,
        export=export, create_object=create_object, overwrite=overwrite,
        bake=bake, displacement_scale=displacement_scale,
    )
    if not isinstance(moss, bool):
        raise ValueError("moss must be a boolean")
    if isinstance(moss_strength, bool) or not isinstance(moss_strength, (int, float)):
        raise ValueError("moss_strength must be a number in [0.0, 1.0]")
    eff_moss = float(moss_strength)
    if not math.isfinite(eff_moss) or not 0.0 <= eff_moss <= 1.0:
        raise ValueError("moss_strength must be a finite number in [0.0, 1.0]")
    if moss and eff_moss == 0.0:
        eff_moss = 0.65

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    maps = _maps(preset, resolution, seed, moss_strength=eff_moss)
    paths = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    if preset in _CALIBRATED_MINERALS:
        material = _calibrated_mineral_material(preset, seed, moss_strength=eff_moss)
    else:
        material = _material(preset, paths)
    assign(target, material)
    if preset not in _CALIBRATED_MINERALS:
        from blinder.material_graph import promote_procedural
        promote_procedural(material, seed, wear=False, preset=preset, family="mineral", maps=maps)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, "mineral_material", displacement_scale, displacement_mode=displacement_mode)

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
        "displacement_method": material.displacement_method,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "inputs": _wired_inputs(material),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _maps(preset: str, resolution: int, seed: int, *, moss_strength: float = 0.0) -> dict:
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
    elif preset == "marble":
        vein = np.clip(1.0 - np.abs(np.sin((u * 3.5 + v * 2.0 + warp * 2.4 + 0.15 * noise) * math.pi)) / 0.16, 0.0, 1.0)
        sub_vein = np.clip(1.0 - np.abs(np.sin((u * 7.0 - v * 5.0 + warp * 1.8) * math.pi)) / 0.10, 0.0, 1.0) * 0.45
        dark = np.clip(vein + sub_vein, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.86 - 0.74 * dark, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.84 - 0.71 * dark, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.80 - 0.66 * dark, 0.0, 1.0)
        rough = np.clip(0.10 + 0.22 * dark + 0.03 * noise, 0.0, 1.0)
        height = 0.56 - 0.14 * dark
        ao = 1.0 - 0.18 * dark
    elif preset == "basalt":
        pore = (noise > 0.68).astype(np.float64)
        crag = 0.5 + 0.5 * np.sin((u * 12.0 + v * 10.0 + warp * 2.0) * math.tau)
        albedo[..., 0] = np.clip(0.06 + 0.07 * crag - 0.03 * pore, 0.02, 0.20)
        albedo[..., 1] = np.clip(0.06 + 0.07 * crag - 0.03 * pore, 0.02, 0.20)
        albedo[..., 2] = np.clip(0.07 + 0.08 * crag - 0.03 * pore, 0.02, 0.22)
        rough = np.clip(0.76 + 0.16 * pore + 0.06 * (1.0 - crag), 0.68, 0.96)
        height = 0.52 + 0.18 * crag - 0.30 * pore
        ao = 0.92 - 0.38 * pore
    elif preset == "terrazzo":
        f1, f2, cid = _voronoi(u, v, 6.0, seed + 11)
        chip = (f1 < 0.26).astype(np.float64)
        dark_chip = chip * (cid < 0.33).astype(np.float64)
        ochre_chip = chip * ((cid >= 0.33) & (cid < 0.66)).astype(np.float64)
        terra_chip = chip * (cid >= 0.66).astype(np.float64)
        albedo[..., 0] = np.clip(0.76 * (1.0 - chip) + 0.10 * dark_chip + 0.72 * ochre_chip + 0.58 * terra_chip, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.74 * (1.0 - chip) + 0.11 * dark_chip + 0.48 * ochre_chip + 0.22 * terra_chip, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.70 * (1.0 - chip) + 0.13 * dark_chip + 0.18 * ochre_chip + 0.14 * terra_chip, 0.0, 1.0)
        rough = np.clip(0.34 - 0.18 * chip + 0.04 * noise, 0.08, 0.65)
        height = 0.50 + 0.10 * chip
        ao = 0.96 - 0.10 * (1.0 - chip)
    elif preset == "travertine":
        strata = 0.5 + 0.5 * np.sin((v * 14.0 + 0.25 * np.sin(u * 4.0 + seed)) * math.tau)
        pore = ((noise > 0.74) & (strata < 0.45)).astype(np.float64)
        r = 0.68 - 0.22 * (1.0 - strata) - 0.26 * pore
        g = 0.58 - 0.20 * (1.0 - strata) - 0.22 * pore
        b = 0.44 - 0.16 * (1.0 - strata) - 0.18 * pore
        if moss_strength > 0.0:
            m = pore * moss_strength
            r = r * (1.0 - m) + 0.14 * m
            g = g * (1.0 - m) + 0.28 * m
            b = b * (1.0 - m) + 0.09 * m
        albedo[..., 0] = np.clip(r, 0.0, 1.0)
        albedo[..., 1] = np.clip(g, 0.0, 1.0)
        albedo[..., 2] = np.clip(b, 0.0, 1.0)
        rough = np.clip(0.46 + 0.34 * pore + 0.10 * (1.0 - strata), 0.30, 0.94)
        height = 0.54 + 0.14 * strata - 0.32 * pore
        ao = 0.95 - 0.38 * pore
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


def _calibrated_mineral_material(preset: str, seed: int, *, moss_strength: float = 0.0):
    """AgX-calibrated high-contrast Cycles procedural mineral shaders."""
    import blinder

    material = blinder.data.materials.new(f"Mineral_{preset}")
    tree = material.node_tree
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    off = float(seed % 97) * 0.13
    mapping.inputs["Location"].default_value = (off, off * 0.7, off * 0.4)
    links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Detail"].default_value = 8.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    if preset == "marble":
        # Clear charcoal/graphite veining on warm ivory stone, legible at hero distance under AgX.
        noise.inputs["Scale"].default_value = 4.5
        wave = nodes.new("ShaderNodeTexWave")
        wave.wave_type = "BANDS"
        wave.bands_direction = "DIAGONAL"
        wave.wave_profile = "SAW"
        wave.inputs["Scale"].default_value = 2.6
        wave.inputs["Distortion"].default_value = 9.5
        wave.inputs["Detail"].default_value = 8.0
        wave.inputs["Detail Scale"].default_value = 1.6
        links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

        vein_ramp = nodes.new("ShaderNodeValToRGB")
        vr = vein_ramp.color_ramp
        vr.elements[0].position = 0.02
        vr.elements[0].color = (0.09, 0.10, 0.12, 1.0)
        mid = vr.elements.new(0.18)
        mid.color = (0.42, 0.43, 0.45, 1.0)
        vr.elements[2].position = 0.36
        vr.elements[2].color = (0.88, 0.86, 0.82, 1.0)
        links.new(wave.outputs["Factor"], vein_ramp.inputs["Fac"])
        links.new(vein_ramp.outputs["Color"], shader.inputs["Base Color"])

        rough_mr = nodes.new("ShaderNodeMapRange")
        rough_mr.clamp = True
        rough_mr.inputs["To Min"].default_value = 0.28
        rough_mr.inputs["To Max"].default_value = 0.08
        links.new(wave.outputs["Factor"], rough_mr.inputs["Value"])
        links.new(rough_mr.outputs["Result"], shader.inputs["Roughness"])

        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.16
        bump.inputs["Distance"].default_value = 0.004
        links.new(wave.outputs["Factor"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], shader.inputs["Normal"])
        _set(shader, "Coat Weight", 0.45)
        _set(shader, "Coat Roughness", 0.06)
    elif preset == "basalt":
        # Rough dark volcanic charcoal/slate with vesicular pores.
        noise.noise_type = "MULTIFRACTAL"
        noise.inputs["Scale"].default_value = 12.0
        noise.inputs["Roughness"].default_value = 0.72
        pores = nodes.new("ShaderNodeTexVoronoi")
        pores.inputs["Scale"].default_value = 26.0
        links.new(mapping.outputs["Vector"], pores.inputs["Vector"])

        comb = nodes.new("ShaderNodeMath")
        comb.operation = "MULTIPLY"
        links.new(noise.outputs["Factor"], comb.inputs[0])
        links.new(pores.outputs["Distance"], comb.inputs[1])

        ramp = nodes.new("ShaderNodeValToRGB")
        cr = ramp.color_ramp
        cr.elements[0].position = 0.10
        cr.elements[0].color = (0.035, 0.038, 0.042, 1.0)
        cr.elements[1].position = 0.85
        cr.elements[1].color = (0.14, 0.145, 0.155, 1.0)
        links.new(comb.outputs["Value"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], shader.inputs["Base Color"])

        rough_mr = nodes.new("ShaderNodeMapRange")
        rough_mr.clamp = True
        rough_mr.inputs["To Min"].default_value = 0.94
        rough_mr.inputs["To Max"].default_value = 0.76
        links.new(pores.outputs["Distance"], rough_mr.inputs["Value"])
        links.new(rough_mr.outputs["Result"], shader.inputs["Roughness"])

        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.65
        bump.inputs["Distance"].default_value = 0.010
        links.new(comb.outputs["Value"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], shader.inputs["Normal"])
        _set(shader, "Coat Weight", 0.04)
    elif preset == "terrazzo":
        # Larger, higher-contrast multi-tone Voronoi aggregate chips in light cement matrix.
        noise.inputs["Scale"].default_value = 18.0
        vor = nodes.new("ShaderNodeTexVoronoi")
        vor.inputs["Scale"].default_value = 7.5
        vor.inputs["Randomness"].default_value = 0.92
        links.new(mapping.outputs["Vector"], vor.inputs["Vector"])

        chip_mask = nodes.new("ShaderNodeValToRGB")
        cm = chip_mask.color_ramp
        cm.interpolation = "CONSTANT"
        cm.elements[0].position = 0.0
        cm.elements[0].color = (1.0, 1.0, 1.0, 1.0)
        cm.elements[1].position = 0.44
        cm.elements[1].color = (0.0, 0.0, 0.0, 1.0)
        links.new(vor.outputs["Distance"], chip_mask.inputs["Fac"])

        chip_palette = nodes.new("ShaderNodeValToRGB")
        cp = chip_palette.color_ramp
        cp.interpolation = "CONSTANT"
        cp.elements[0].position = 0.0
        cp.elements[0].color = (0.08, 0.09, 0.11, 1.0)
        e1 = cp.elements.new(0.28)
        e1.color = (0.72, 0.46, 0.16, 1.0)
        e2 = cp.elements.new(0.56)
        e2.color = (0.58, 0.20, 0.13, 1.0)
        cp.elements[-1].position = 0.80
        cp.elements[-1].color = (0.90, 0.88, 0.84, 1.0)
        links.new(vor.outputs["Color"], chip_palette.inputs["Fac"])

        base_mix = nodes.new("ShaderNodeMix")
        base_mix.data_type = "RGBA"
        base_mix.inputs["A"].default_value = (0.74, 0.72, 0.68, 1.0)
        links.new(chip_mask.outputs["Color"], base_mix.inputs["Factor"])
        links.new(chip_palette.outputs["Color"], base_mix.inputs["B"])
        links.new(base_mix.outputs["Result"], shader.inputs["Base Color"])

        rough_mr = nodes.new("ShaderNodeMapRange")
        rough_mr.clamp = True
        rough_mr.inputs["To Min"].default_value = 0.36
        rough_mr.inputs["To Max"].default_value = 0.14
        links.new(chip_mask.outputs["Color"], rough_mr.inputs["Value"])
        links.new(rough_mr.outputs["Result"], shader.inputs["Roughness"])

        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.18
        bump.inputs["Distance"].default_value = 0.004
        links.new(chip_mask.outputs["Color"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], shader.inputs["Normal"])
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.10)
    else:  # travertine
        # Clear horizontal porous sedimentary banding + optional moss crevice mask.
        strata_map = nodes.new("ShaderNodeMapping")
        strata_map.inputs["Scale"].default_value = (1.0, 1.0, 3.8)
        links.new(mapping.outputs["Vector"], strata_map.inputs["Vector"])

        wave = nodes.new("ShaderNodeTexWave")
        wave.wave_type = "BANDS"
        wave.bands_direction = "Z"
        wave.inputs["Scale"].default_value = 4.2
        wave.inputs["Distortion"].default_value = 3.2
        wave.inputs["Detail"].default_value = 6.0
        links.new(strata_map.outputs["Vector"], wave.inputs["Vector"])

        noise.inputs["Scale"].default_value = 20.0
        noise.inputs["Roughness"].default_value = 0.68
        links.new(strata_map.outputs["Vector"], noise.inputs["Vector"])

        pore_ramp = nodes.new("ShaderNodeValToRGB")
        pr = pore_ramp.color_ramp
        pr.elements[0].position = 0.25
        pr.elements[0].color = (0.28, 0.22, 0.15, 1.0)
        mid = pr.elements.new(0.45)
        mid.color = (0.58, 0.49, 0.36, 1.0)
        pr.elements[2].position = 0.78
        pr.elements[2].color = (0.76, 0.67, 0.52, 1.0)
        band_mix = nodes.new("ShaderNodeMath")
        band_mix.operation = "MULTIPLY"
        links.new(wave.outputs["Factor"], band_mix.inputs[0])
        links.new(noise.outputs["Factor"], band_mix.inputs[1])
        links.new(band_mix.outputs["Value"], pore_ramp.inputs["Fac"])
        color_socket = pore_ramp.outputs["Color"]

        if moss_strength > 0.0:
            ao = nodes.new("ShaderNodeAmbientOcclusion")
            ao.inputs["Distance"].default_value = 0.28
            inv_ao = nodes.new("ShaderNodeMath")
            inv_ao.operation = "SUBTRACT"
            inv_ao.inputs[0].default_value = 1.0
            links.new(ao.outputs["AO"], inv_ao.inputs[1])
            moss_mul = nodes.new("ShaderNodeMath")
            moss_mul.operation = "MULTIPLY"
            links.new(inv_ao.outputs["Value"], moss_mul.inputs[0])
            links.new(noise.outputs["Factor"], moss_mul.inputs[1])
            moss_ramp = nodes.new("ShaderNodeValToRGB")
            mr = moss_ramp.color_ramp
            mr.elements[0].position = max(0.05, 0.55 - 0.35 * moss_strength)
            mr.elements[0].color = (0.0, 0.0, 0.0, 1.0)
            mr.elements[1].position = min(0.95, 0.78 - 0.20 * moss_strength)
            mr.elements[1].color = (float(moss_strength), float(moss_strength), float(moss_strength), 1.0)
            links.new(moss_mul.outputs["Value"], moss_ramp.inputs["Fac"])

            moss_mix = nodes.new("ShaderNodeMix")
            moss_mix.data_type = "RGBA"
            moss_mix.inputs["B"].default_value = (0.14, 0.28, 0.09, 1.0)
            links.new(moss_ramp.outputs["Color"], moss_mix.inputs["Factor"])
            links.new(color_socket, moss_mix.inputs["A"])
            color_socket = moss_mix.outputs["Result"]

        links.new(color_socket, shader.inputs["Base Color"])

        rough_mr = nodes.new("ShaderNodeMapRange")
        rough_mr.clamp = True
        rough_mr.inputs["To Min"].default_value = 0.88
        rough_mr.inputs["To Max"].default_value = 0.44
        links.new(band_mix.outputs["Value"], rough_mr.inputs["Value"])
        links.new(rough_mr.outputs["Result"], shader.inputs["Roughness"])

        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.58
        bump.inputs["Distance"].default_value = 0.010
        links.new(band_mix.outputs["Value"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], shader.inputs["Normal"])
        _set(shader, "Coat Weight", 0.08)
        _set(shader, "Coat Roughness", 0.38)

    return material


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
    return make_swatch_target(name, "Mineral", preset)
