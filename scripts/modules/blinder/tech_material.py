# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Architectural glass and tech composite materials.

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
    "fluted_glass",
    "reeded_glass",
    "shattered_glass",
    "wire_glass",
    "smudged_glass",
    "pcb",
    "pcb_circuit",
    "forged_carbon",
    "kevlar",
    "tire_rubber",
    "silicone",
    "acoustic_foam",
    "holographic_foil",
    "retroreflective",
)
_UV_PATTERN_PRESETS = frozenset(
    {
        "pcb",
        "pcb_circuit",
        "forged_carbon",
        "kevlar",
        "wire_glass",
        "fluted_glass",
        "reeded_glass",
        "holographic_foil",
    }
)


def _validate_trace_color(trace_color) -> tuple[float, float, float]:
    if trace_color is None:
        return (0.85, 0.62, 0.22)
    if not isinstance(trace_color, (list, tuple)) or len(trace_color) not in (3, 4):
        raise ValueError("trace_color must be an RGB 3-sequence")
    vals = []
    for c in trace_color[:3]:
        if isinstance(c, bool) or not isinstance(c, (int, float)):
            raise ValueError("trace_color channels must be numbers")
        f = float(c)
        if not math.isfinite(f) or not 0.0 <= f <= 1.0:
            raise ValueError("trace_color channels must be in [0.0, 1.0]")
        vals.append(f)
    return (vals[0], vals[1], vals[2])


def create(
    output_dir: str,
    *,
    preset: str = "fluted_glass",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
    coordinates: str | None = None,
    trace_color: list | tuple | None = None,
    emission_strength: float = 0.0,
) -> dict:
    """Generate ``preset`` maps, assign the tech shader, and export glTF plus USDZ."""
    import blinder

    from blinder.material_common import check_preset_create
    check_preset_create(
        output_dir, preset, _PRESETS,
        resolution=resolution, seed=seed,
        export=export, create_object=create_object, overwrite=overwrite,
        bake=bake, displacement_scale=displacement_scale,
    )
    t_color = _validate_trace_color(trace_color)
    if isinstance(emission_strength, bool) or not isinstance(emission_strength, (int, float)):
        raise ValueError("emission_strength must be a finite number >= 0")
    em_strength = float(emission_strength)
    if not math.isfinite(em_strength) or em_strength < 0.0:
        raise ValueError("emission_strength must be a finite number >= 0")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    maps = _maps(preset, resolution, seed, trace_color=t_color)
    paths = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    if preset == "pcb_circuit":
        material = _pcb_circuit_material(seed, trace_color=t_color, emission_strength=em_strength)
    else:
        material = _material(preset, paths)
    assign(target, material)
    if preset != "pcb_circuit":
        from blinder.material_graph import promote_procedural
        promote_procedural(material, seed, wear=False, preset=preset, family="tech", maps=maps)
    from blinder.material_graph import apply_coordinate_mode, apply_displacement
    coord_mode = apply_coordinate_mode(
        material,
        target,
        coordinates,
        default_uv=(preset in _UV_PATTERN_PRESETS),
    )
    apply_displacement(material, "tech_material", displacement_scale)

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
        "coordinates": coord_mode,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "inputs": _wired_inputs(material),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _maps(
    preset: str,
    resolution: int,
    seed: int,
    *,
    trace_color: tuple[float, float, float] = (0.85, 0.62, 0.22),
) -> dict:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    albedo[..., 3] = 1.0
    metallic = np.zeros((resolution, resolution), dtype=np.float64)
    ao = np.ones((resolution, resolution), dtype=np.float64)

    if preset == "fluted_glass":
        flute = 0.5 + 0.5 * np.sin(u * 10.0 * math.tau)
        albedo[..., 0] = np.clip(0.62 + 0.18 * flute, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.70 + 0.14 * flute, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.76 + 0.12 * flute, 0.0, 1.0)
        rough = np.clip(0.04 + 0.10 * (1.0 - flute) + 0.02 * noise, 0.0, 1.0)
        height = 0.38 + 0.48 * flute
        ao = 0.82 + 0.18 * flute
    elif preset == "reeded_glass":
        reed = 0.5 + 0.5 * np.sin(u * 18.0 * math.tau)
        albedo[..., 0] = np.clip(0.58 + 0.16 * reed, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.66 + 0.14 * reed, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.72 + 0.12 * reed, 0.0, 1.0)
        rough = np.clip(0.06 + 0.12 * (1.0 - reed) + 0.02 * noise, 0.0, 1.0)
        height = 0.40 + 0.42 * reed
        ao = 0.84 + 0.16 * reed
    elif preset == "shattered_glass":
        f1, f2, cid = _voronoi(u, v, 8.0, seed)
        crack = np.clip(1.0 - (f2 - f1) / 0.035, 0.0, 1.0)
        shard = 0.55 + 0.45 * cid
        albedo[..., 0] = np.clip(0.70 + 0.12 * shard - 0.28 * crack, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.78 + 0.10 * shard - 0.22 * crack, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.84 + 0.08 * shard - 0.16 * crack, 0.0, 1.0)
        rough = np.clip(0.05 + 0.35 * crack + 0.04 * noise, 0.0, 1.0)
        height = 0.62 - 0.38 * crack + 0.08 * shard
        ao = 1.0 - 0.40 * crack
    elif preset == "wire_glass":
        wire_u = (np.abs(np.mod(u * 6.0, 1.0) - 0.5) < 0.04).astype(np.float64)
        wire_v = (np.abs(np.mod(v * 6.0, 1.0) - 0.5) < 0.04).astype(np.float64)
        wire = np.clip(wire_u + wire_v, 0.0, 1.0)
        albedo[..., 0] = np.where(wire > 0.5, 0.42, 0.68)
        albedo[..., 1] = np.where(wire > 0.5, 0.43, 0.74)
        albedo[..., 2] = np.where(wire > 0.5, 0.45, 0.80)
        metallic = wire * 0.85
        rough = np.where(wire > 0.5, 0.28 + 0.06 * noise, 0.06 + 0.03 * noise)
        height = 0.52 + 0.22 * wire
        ao = 1.0 - 0.18 * wire
    elif preset == "smudged_glass":
        smear = 0.5 + 0.5 * np.sin((u * 4.0 + 0.6 * np.sin(v * 7.0 + seed)) * math.tau)
        print_ = (noise > 0.78).astype(np.float64) * smear
        albedo[..., 0] = np.clip(0.64 + 0.10 * smear - 0.12 * print_, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.70 + 0.08 * smear - 0.10 * print_, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.76 + 0.06 * smear - 0.08 * print_, 0.0, 1.0)
        rough = np.clip(0.05 + 0.28 * print_ + 0.10 * smear + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.08 * print_
        ao = 1.0 - 0.12 * print_
    elif preset in {"pcb", "pcb_circuit"}:
        trace_u = (np.abs(np.mod(u * 8.0 + (0.0 if preset == "pcb_circuit" else 0.15 * np.sin(v * 12.0)), 1.0) - 0.5) < 0.06).astype(np.float64)
        trace_v = (np.abs(np.mod(v * 10.0, 1.0) - 0.5) < 0.05).astype(np.float64)
        pad = ((np.mod(u * 8.0, 1.0) - 0.5) ** 2 + (np.mod(v * 10.0, 1.0) - 0.5) ** 2) < 0.015
        copper = np.clip(trace_u + trace_v + pad.astype(np.float64), 0.0, 1.0)
        tr_r, tr_g, tr_b = trace_color if preset == "pcb_circuit" else (0.72, 0.48, 0.18)
        bg_r, bg_g, bg_b = (0.03, 0.18, 0.08) if preset == "pcb_circuit" else (0.08, 0.32, 0.14)
        albedo[..., 0] = np.where(copper > 0.5, tr_r, bg_r)
        albedo[..., 1] = np.where(copper > 0.5, tr_g, bg_g)
        albedo[..., 2] = np.where(copper > 0.5, tr_b, bg_b)
        metallic = copper
        rough = np.where(copper > 0.5, 0.20 + 0.06 * noise, 0.40 + 0.08 * noise)
        height = 0.48 + 0.24 * copper
        ao = 1.0 - 0.14 * copper
    elif preset == "forged_carbon":
        f1, _f2, cid = _voronoi(u * 1.4, v * 0.7, 11.0, seed)
        flake = np.clip(1.0 - f1 * 1.6, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.06 + 0.10 * flake + 0.04 * cid, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.06 + 0.10 * flake + 0.04 * cid, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.07 + 0.11 * flake + 0.04 * cid, 0.0, 1.0)
        metallic = 0.15 * flake
        rough = np.clip(0.18 + 0.16 * (1.0 - flake) + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.18 * flake
        ao = 0.88 + 0.12 * flake
    elif preset == "kevlar":
        weave_u = 0.5 + 0.5 * np.sin(u * 16.0 * math.tau)
        weave_v = 0.5 + 0.5 * np.sin(v * 16.0 * math.tau)
        over = (np.floor(u * 16.0) + np.floor(v * 16.0)) % 2.0
        yarn = np.where(over > 0.5, weave_u, weave_v)
        albedo[..., 0] = np.clip(0.62 + 0.16 * yarn, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.52 + 0.14 * yarn, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.18 + 0.08 * yarn, 0.0, 1.0)
        rough = np.clip(0.38 + 0.16 * (1.0 - yarn) + 0.04 * noise, 0.0, 1.0)
        height = 0.42 + 0.32 * yarn
        ao = 0.80 + 0.20 * yarn
    elif preset == "tire_rubber":
        tread = (np.mod(v * 8.0, 1.0) < 0.35).astype(np.float64)
        groove = 1.0 - tread
        albedo[..., 0] = np.clip(0.05 + 0.10 * tread + 0.03 * noise, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.05 + 0.10 * tread + 0.03 * noise, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.05 + 0.10 * tread + 0.03 * noise, 0.0, 1.0)
        rough = np.clip(0.72 + 0.12 * groove + 0.04 * noise, 0.0, 1.0)
        height = 0.38 + 0.36 * tread
        ao = 1.0 - 0.28 * groove
    elif preset == "silicone":
        speck = 0.5 + 0.5 * np.sin(u * 22.0 + v * 17.0 + noise)
        albedo[..., 0] = np.clip(0.78 + 0.08 * speck, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.80 + 0.08 * speck, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.82 + 0.08 * speck, 0.0, 1.0)
        rough = np.clip(0.32 + 0.10 * speck + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.06 * speck
        ao = np.ones_like(u)
    elif preset == "acoustic_foam":
        cell = max(2, resolution // 6)
        px = (xx % cell) - cell * 0.5
        py = (yy % cell) - cell * 0.5
        wedge = np.clip(1.0 - np.maximum(np.abs(px), np.abs(py)) / (cell * 0.48), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.12 + 0.08 * wedge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.12 + 0.08 * wedge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.13 + 0.08 * wedge, 0.0, 1.0)
        rough = np.clip(0.78 + 0.10 * (1.0 - wedge) + 0.03 * noise, 0.0, 1.0)
        height = 0.28 + 0.52 * wedge
        ao = 0.62 + 0.38 * wedge
    elif preset == "holographic_foil":
        shift = 0.5 + 0.5 * np.sin((u * 6.0 + v * 4.0 + seed) * math.tau)
        bands = 0.5 + 0.5 * np.sin((u * 28.0 + shift * 4.0) * math.tau)
        albedo[..., 0] = np.clip(0.35 + 0.55 * shift, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.30 + 0.50 * np.sin(shift * math.pi), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.40 + 0.50 * (1.0 - shift), 0.0, 1.0)
        metallic = 0.55 + 0.30 * bands
        rough = np.clip(0.08 + 0.10 * bands + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.08 * bands
        ao = 0.94 + 0.06 * bands
    else:
        bead = (noise > 0.55).astype(np.float64)
        sparkle = bead * (0.6 + 0.4 * rng.random((resolution, resolution)))
        albedo[..., 0] = np.clip(0.55 + 0.40 * sparkle, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.55 + 0.40 * sparkle, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.58 + 0.38 * sparkle, 0.0, 1.0)
        metallic = 0.35 + 0.55 * bead
        rough = np.clip(0.12 + 0.18 * (1.0 - bead) + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.22 * bead
        ao = 0.90 + 0.10 * bead

    return {
        "albedo": albedo,
        "roughness": _gray(rough),
        "metallic": _gray(metallic),
        "height": _gray(np.clip(height, 0.0, 1.0)),
        "ao": _gray(np.clip(ao, 0.0, 1.0)),
        "normal": _normal(np.clip(height, 0.0, 1.0)),
    }


def _pcb_circuit_material(
    seed: int,
    *,
    trace_color: tuple[float, float, float] = (0.85, 0.62, 0.22),
    emission_strength: float = 0.0,
):
    """Dedicated PCB circuit board with orthogonal ShaderNodeTexBrick traces and via pads."""
    import blinder

    material = blinder.data.materials.new("Tech_pcb_circuit")
    tree = material.node_tree
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    off = float(seed % 97) * 0.11
    mapping.inputs["Location"].default_value = (off, off * 0.7, 0.0)
    links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    # Primary orthogonal bus traces via ShaderNodeTexBrick (mortar channels = crisp orthogonal traces).
    brick_a = nodes.new("ShaderNodeTexBrick")
    brick_a.offset = 0.0
    brick_a.inputs["Scale"].default_value = 8.0
    brick_a.inputs["Mortar Size"].default_value = 0.045
    brick_a.inputs["Mortar Smooth"].default_value = 0.05
    brick_a.inputs["Brick Width"].default_value = 0.65
    brick_a.inputs["Row Height"].default_value = 0.35
    links.new(mapping.outputs["Vector"], brick_a.inputs["Vector"])

    # Secondary fine orthogonal routing grid rotated 90 degrees.
    rot_map = nodes.new("ShaderNodeMapping")
    rot_map.inputs["Rotation"].default_value = (0.0, 0.0, math.pi * 0.5)
    links.new(mapping.outputs["Vector"], rot_map.inputs["Vector"])

    brick_b = nodes.new("ShaderNodeTexBrick")
    brick_b.offset = 0.5
    brick_b.inputs["Scale"].default_value = 16.0
    brick_b.inputs["Mortar Size"].default_value = 0.035
    brick_b.inputs["Mortar Smooth"].default_value = 0.05
    brick_b.inputs["Brick Width"].default_value = 0.75
    brick_b.inputs["Row Height"].default_value = 0.45
    links.new(rot_map.outputs["Vector"], brick_b.inputs["Vector"])

    traces = nodes.new("ShaderNodeMath")
    traces.operation = "MAXIMUM"
    links.new(brick_a.outputs["Fac"], traces.inputs[0])
    links.new(brick_b.outputs["Fac"], traces.inputs[1])

    # Circular via pads arranged on a clean lattice (Voronoi F1, zero randomness -> orthogonal via centers).
    vias = nodes.new("ShaderNodeTexVoronoi")
    vias.voronoi_dimensions = "2D"
    vias.inputs["Scale"].default_value = 8.0
    vias.inputs["Randomness"].default_value = 0.0
    links.new(mapping.outputs["Vector"], vias.inputs["Vector"])

    pad_outer = nodes.new("ShaderNodeMath")
    pad_outer.operation = "LESS_THAN"
    pad_outer.inputs[1].default_value = 0.16
    links.new(vias.outputs["Distance"], pad_outer.inputs[0])

    drill_hole = nodes.new("ShaderNodeMath")
    drill_hole.operation = "GREATER_THAN"
    drill_hole.inputs[1].default_value = 0.065
    links.new(vias.outputs["Distance"], drill_hole.inputs[0])

    via_ring = nodes.new("ShaderNodeMath")
    via_ring.operation = "MULTIPLY"
    links.new(pad_outer.outputs["Value"], via_ring.inputs[0])
    links.new(drill_hole.outputs["Value"], via_ring.inputs[1])

    copper_mask = nodes.new("ShaderNodeMath")
    copper_mask.operation = "MAXIMUM"
    links.new(traces.outputs["Value"], copper_mask.inputs[0])
    links.new(via_ring.outputs["Value"], copper_mask.inputs[1])

    # Subtle fiberglass weave micro-texture in the emerald solder mask.
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 48.0
    noise.inputs["Detail"].default_value = 6.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    solder_mix = nodes.new("ShaderNodeMix")
    solder_mix.data_type = "RGBA"
    solder_mix.inputs["A"].default_value = (0.025, 0.16, 0.07, 1.0)
    solder_mix.inputs["B"].default_value = (0.045, 0.24, 0.11, 1.0)
    links.new(noise.outputs["Factor"], solder_mix.inputs["Factor"])

    base_mix = nodes.new("ShaderNodeMix")
    base_mix.data_type = "RGBA"
    base_mix.inputs["B"].default_value = (trace_color[0], trace_color[1], trace_color[2], 1.0)
    links.new(copper_mask.outputs["Value"], base_mix.inputs["Factor"])
    links.new(solder_mix.outputs["Result"], base_mix.inputs["A"])
    links.new(base_mix.outputs["Result"], shader.inputs["Base Color"])

    links.new(copper_mask.outputs["Value"], shader.inputs["Metallic"])

    rough_mr = nodes.new("ShaderNodeMapRange")
    rough_mr.clamp = True
    rough_mr.inputs["To Min"].default_value = 0.42
    rough_mr.inputs["To Max"].default_value = 0.18
    links.new(copper_mask.outputs["Value"], rough_mr.inputs["Value"])
    links.new(rough_mr.outputs["Result"], shader.inputs["Roughness"])

    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.35
    bump.inputs["Distance"].default_value = 0.004
    links.new(copper_mask.outputs["Value"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    _set(shader, "Coat Weight", 0.30)
    _set(shader, "Coat Roughness", 0.12)
    if emission_strength > 0.0 and "Emission Color" in shader.inputs:
        em_col = nodes.new("ShaderNodeMix")
        em_col.data_type = "RGBA"
        em_col.inputs["A"].default_value = (0.0, 0.0, 0.0, 1.0)
        em_col.inputs["B"].default_value = (trace_color[0], trace_color[1], trace_color[2], 1.0)
        links.new(copper_mask.outputs["Value"], em_col.inputs["Factor"])
        links.new(em_col.outputs["Result"], shader.inputs["Emission Color"])
        _set(shader, "Emission Strength", float(emission_strength))
    return material


def _material(preset: str, paths: dict):
    import blinder

    material = blinder.data.materials.new(f"Tech_{preset}")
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

    if preset in {"fluted_glass", "reeded_glass", "shattered_glass", "wire_glass", "smudged_glass"}:
        _set(shader, "Transmission Weight", 0.88)
        _set(shader, "IOR", 1.5)
        _set(shader, "Coat Weight", 0.2)
        _set(shader, "Coat Roughness", 0.04)
    elif preset == "pcb":
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.18)
    elif preset == "forged_carbon":
        _set(shader, "Coat Weight", 0.7)
        _set(shader, "Coat Roughness", 0.08)
    elif preset == "kevlar":
        _set(shader, "Sheen Weight", 0.35)
        _set(shader, "Sheen Roughness", 0.4)
    elif preset == "tire_rubber":
        _set(shader, "Roughness", 0.82)
    elif preset == "silicone":
        _set(shader, "Subsurface Weight", 0.35)
        _set(shader, "Subsurface Radius", (1.0, 0.9, 0.8))
        _set(shader, "Coat Weight", 0.25)
        _set(shader, "Coat Roughness", 0.2)
    elif preset == "acoustic_foam":
        _set(shader, "Roughness", 0.88)
    elif preset == "holographic_foil":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.04)
        _set(shader, "Metallic", 0.7)
    else:
        _set(shader, "Coat Weight", 0.55)
        _set(shader, "Coat Roughness", 0.1)
        _set(shader, "Metallic", 0.6)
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
    return make_swatch_target(name, "Tech", preset)
