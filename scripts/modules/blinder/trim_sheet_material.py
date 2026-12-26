# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Horizontal-strip procedural trim-sheet atlas generator for game & environment art.

Packs 4-6 distinct seamless horizontal bands (beveled panels, louvers/vents,
rivet strips, cable ribs, chamfers, optional emissive strips) and returns exact
[v_min, v_max] UV band coordinates alongside Cycles shaders and glTF/USD/USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .material_common import (
    check_preset_create,
    gray_rgba as _gray,
    height_ao,
    make_swatch_target,
    periodic_fbm,
    periodic_gabor,
    periodic_normal_from_height,
    rgb_to_rgba,
    write_png as _write_png,
)

# Each preset defines palette + ordered horizontal bands from V=0 (bottom) to V=1 (top).
_PRESETS: dict[str, dict[str, Any]] = {
    "scifi_hull": {
        "base": (0.34, 0.37, 0.41),
        "accent": (0.62, 0.66, 0.70),
        "metallic": 0.85,
        "roughness": 0.32,
        "emissive": (0.18, 0.78, 0.98),
        "bands": [
            ("beveled_panel", 0.00, 0.30, "panel"),
            ("rivet_seam", 0.30, 0.44, "rivets"),
            ("louver_vent", 0.44, 0.68, "vents"),
            ("glow_strip", 0.68, 0.78, "emissive"),
            ("ribbed_trim", 0.78, 1.00, "ribs"),
        ],
    },
    "industrial_steel": {
        "base": (0.28, 0.30, 0.32),
        "accent": (0.68, 0.50, 0.12),
        "metallic": 0.92,
        "roughness": 0.38,
        "emissive": None,
        "bands": [
            ("girder_plate", 0.00, 0.28, "panel"),
            ("bolt_flange", 0.28, 0.46, "rivets"),
            ("hazard_stripe", 0.46, 0.64, "stripes"),
            ("intake_vent", 0.64, 0.84, "vents"),
            ("edge_chamfer", 0.84, 1.00, "ribs"),
        ],
    },
    "architectural_stone": {
        "base": (0.68, 0.64, 0.57),
        "accent": (0.54, 0.50, 0.44),
        "metallic": 0.0,
        "roughness": 0.74,
        "emissive": None,
        "bands": [
            ("ashlar_base", 0.00, 0.32, "panel"),
            ("dentil_frieze", 0.32, 0.54, "vents"),
            ("fluted_band", 0.54, 0.80, "ribs"),
            ("cornice_lip", 0.80, 1.00, "rivets"),
        ],
    },
    "wood_molding": {
        "base": (0.46, 0.30, 0.17),
        "accent": (0.34, 0.20, 0.11),
        "metallic": 0.0,
        "roughness": 0.46,
        "emissive": None,
        "bands": [
            ("baseboard_flat", 0.00, 0.30, "panel"),
            ("bead_molding", 0.30, 0.52, "ribs"),
            ("carved_frieze", 0.52, 0.78, "rivets"),
            ("crown_lip", 0.78, 1.00, "vents"),
        ],
    },
    "cyber_conduit": {
        "base": (0.14, 0.16, 0.20),
        "accent": (0.36, 0.40, 0.48),
        "metallic": 0.80,
        "roughness": 0.28,
        "emissive": (0.98, 0.32, 0.14),
        "bands": [
            ("armor_plate", 0.00, 0.26, "panel"),
            ("cable_ribs", 0.26, 0.52, "ribs"),
            ("neon_bus", 0.52, 0.64, "emissive"),
            ("heat_fins", 0.64, 0.86, "vents"),
            ("fastener_bar", 0.86, 1.00, "rivets"),
        ],
    },
    "ornate_brass": {
        "base": (0.76, 0.58, 0.26),
        "accent": (0.46, 0.34, 0.14),
        "metallic": 0.96,
        "roughness": 0.26,
        "emissive": None,
        "bands": [
            ("filigree_panel", 0.00, 0.30, "panel"),
            ("stud_border", 0.30, 0.48, "rivets"),
            ("fluted_rail", 0.48, 0.76, "ribs"),
            ("crown_bevel", 0.76, 1.00, "vents"),
        ],
    },
}


def catalog() -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "family": "trim",
            "band_count": len(spec["bands"]),
            "emissive": spec["emissive"] is not None,
        }
        for name, spec in _PRESETS.items()
    ]


def create(
    output_dir: str,
    *,
    preset: str = "scifi_hull",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict[str, Any]:
    """Generate a seamless horizontal-band trim-sheet material and layout metadata."""
    check_preset_create(
        output_dir,
        preset,
        _PRESETS,
        resolution=resolution,
        seed=seed,
        export=export,
        create_object=create_object,
        overwrite=overwrite,
        bake=bake,
        displacement_scale=displacement_scale,
    )
    spec = _PRESETS[preset]
    maps = _maps(spec, resolution, seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: make_swatch_target(None, "Trim", preset))
    material = _build_live_material(preset, spec, seed, displacement_scale)
    assign(target, material)

    baked_mat = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked_mat = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked_mat)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=True)
    if baked_mat is not None:
        assign(target, material)

    band_layout = [
        {"name": bname, "v_min": vmin, "v_max": vmax, "kind": kind}
        for bname, vmin, vmax, kind in spec["bands"]
    ]
    return {
        "ok": True,
        "preset": preset,
        "bands": band_layout,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _maps(spec: dict[str, Any], resolution: int, seed: int) -> dict[str, np.ndarray]:
    axis = (np.arange(resolution, dtype=np.float64) + 0.5) / float(resolution)
    u, v_top = np.meshgrid(axis, axis, indexing="xy")
    v = 1.0 - v_top  # UV V=0 bottom, V=1 top

    fbm = periodic_fbm(resolution, cells=6, seed=seed, octaves=4)
    brush = periodic_gabor(resolution, freq_u=4, freq_v=24, angle=0.0, seed=seed + 19)

    base = np.asarray(spec["base"], dtype=np.float64)
    accent = np.asarray(spec["accent"], dtype=np.float64)
    rgb = np.zeros((resolution, resolution, 3), dtype=np.float64)
    rough = np.full((resolution, resolution), spec["roughness"], dtype=np.float64)
    metal = np.full((resolution, resolution), spec["metallic"], dtype=np.float64)
    height = np.full((resolution, resolution), 0.5, dtype=np.float64)
    emission = np.zeros((resolution, resolution, 3), dtype=np.float64)

    for _bname, vmin, vmax, kind in spec["bands"]:
        sel = (v >= vmin) & (v <= vmax)
        if not np.any(sel):
            continue
        lv = np.clip((v - vmin) / max(vmax - vmin, 1e-4), 0.0, 1.0)
        border = np.minimum(lv, 1.0 - lv)
        bevel = np.clip(border * 10.0, 0.0, 1.0)

        if kind == "panel":
            seam_x = np.abs(np.mod(u * 4.0 + 0.5, 1.0) - 0.5)
            seam = np.clip(seam_x * 18.0, 0.0, 1.0)
            bh = 0.30 + 0.55 * bevel * seam + (brush - 0.5) * 0.06
            bc = base[None, None, :] * (0.86 + 0.24 * brush[..., None])
            br = spec["roughness"] + (1.0 - seam) * 0.25 + (fbm - 0.5) * 0.1
            bm = spec["metallic"]
        elif kind == "rivets":
            rx = np.mod(u * 12.0, 1.0) - 0.5
            ry = lv - 0.5
            rad = np.sqrt(rx * rx + (ry * 1.4) ** 2)
            stud = np.clip((0.26 - rad) * 8.0, 0.0, 1.0)
            bh = 0.38 + 0.25 * bevel + 0.35 * stud
            bc = base[None, None, :] * (1.0 - stud[..., None]) + accent[None, None, :] * stud[..., None]
            br = spec["roughness"] - 0.08 * stud + (fbm - 0.5) * 0.08
            bm = spec["metallic"]
        elif kind == "vents":
            slat = 0.5 + 0.5 * np.sin(u * 16.0 * math.tau)
            recess = np.clip(lv * (1.0 - lv) * 6.0, 0.0, 1.0)
            bh = 0.22 + 0.52 * bevel * (0.35 + 0.65 * slat * recess)
            bc = base[None, None, :] * (0.55 + 0.45 * slat[..., None])
            br = spec["roughness"] + (1.0 - slat) * 0.22
            bm = spec["metallic"] * (0.7 + 0.3 * slat)
        elif kind == "ribs":
            rib = 0.5 + 0.5 * np.cos(lv * 4.0 * math.tau)
            bh = 0.28 + 0.58 * bevel * (0.3 + 0.7 * rib)
            bc = base[None, None, :] * (0.78 + 0.30 * rib[..., None])
            br = spec["roughness"] + (1.0 - rib) * 0.15
            bm = spec["metallic"]
        elif kind == "stripes":
            diag = (np.floor((u * 8.0 + lv * 2.0)) % 2.0) > 0.5
            bh = 0.42 + 0.35 * bevel
            bc = np.where(diag[..., None], accent[None, None, :], base[None, None, :] * 0.35)
            br = np.where(diag, 0.44, 0.56)
            bm = np.zeros_like(u)
        else:  # emissive
            core = np.clip((0.35 - np.abs(lv - 0.5)) * 6.0, 0.0, 1.0)
            bh = 0.34 + 0.30 * bevel
            em_col = np.asarray(spec["emissive"] or (0.8, 0.9, 1.0), dtype=np.float64)
            bc = base[None, None, :] * (1.0 - core[..., None]) + em_col[None, None, :] * core[..., None]
            br = spec["roughness"] * (1.0 - core) + 0.12 * core
            bm = spec["metallic"] * (1.0 - core)
            emission[sel] = (em_col[None, None, :] * core[..., None])[sel]

        rgb[sel] = np.clip(bc[sel], 0.0, 1.0)
        rough[sel] = np.clip(br[sel] if np.ndim(br) == 2 else br, 0.05, 0.96)
        metal[sel] = np.clip(bm[sel] if np.ndim(bm) == 2 else bm, 0.0, 1.0)
        height[sel] = np.clip(bh[sel], 0.0, 1.0)

    ao = height_ao(height, radius=3, strength=0.75)
    normal = periodic_normal_from_height(height, strength=2.6)
    result = {
        "albedo": rgb_to_rgba(rgb),
        "roughness": _gray(rough),
        "metallic": _gray(metal),
        "height": _gray(height),
        "ao": _gray(ao),
        "normal": normal,
    }
    if spec["emissive"] is not None:
        result["emission"] = rgb_to_rgba(emission)
    return result


def _build_live_material(preset: str, spec: dict[str, Any], seed: int, displacement_scale: float | None):
    import blinder
    from blinder.material_graph import (
        DISPLACEMENT_SCALE,
        _map_range,
        _mix_float,
        _mix_rgba,
        _node,
        _out,
        wire_displacement,
    )
    from blinder.material_publish import node_tree

    material = blinder.data.materials.new(f"Trim_{preset}")
    tree = node_tree(material)
    tree.nodes.clear()

    output = _node(tree, "ShaderNodeOutputMaterial", 680, 0)
    shader = _node(tree, "ShaderNodeBsdfPrincipled", 360, 0)
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    coord = _node(tree, "ShaderNodeTexCoord", -1240, 0)
    sep = _node(tree, "ShaderNodeSeparateXYZ", -1020, 260)
    tree.links.new(coord.outputs["UV"], sep.inputs["Vector"])

    brick = _node(tree, "ShaderNodeTexBrick", -760, 240)
    brick.offset = 0.0
    brick.inputs["Scale"].default_value = 5.0
    brick.inputs["Mortar Size"].default_value = 0.03
    brick.inputs["Brick Width"].default_value = 0.5
    brick.inputs["Row Height"].default_value = 0.2
    tree.links.new(coord.outputs["UV"], brick.inputs["Vector"])

    wave = _node(tree, "ShaderNodeTexWave", -760, -20)
    wave.wave_type = "BANDS"
    wave.bands_direction = "Y"
    wave.inputs["Scale"].default_value = 10.0
    tree.links.new(coord.outputs["UV"], wave.inputs["Vector"])

    gabor = _node(tree, "ShaderNodeTexGabor", -760, -280)
    gabor.gabor_type = "2D"
    gabor.inputs["Scale"].default_value = 28.0
    gabor.inputs["Anisotropy"].default_value = 0.88
    tree.links.new(coord.outputs["UV"], gabor.inputs["Vector"])

    noise = _node(tree, "ShaderNodeTexNoise", -760, -520)
    noise.inputs["Scale"].default_value = 16.0
    noise.inputs["Detail"].default_value = 6.0
    tree.links.new(coord.outputs["UV"], noise.inputs["Vector"])

    ao = _node(tree, "ShaderNodeAmbientOcclusion", -440, -480)
    ao.samples = 8

    band_sig = _mix_float(tree, -440, 140, None, _out(brick, "Fac"), _out(wave, "Fac"), factor=0.45)
    height_sock = _mix_float(tree, -200, 40, None, band_sig, _out(gabor, "Value"), factor=0.25)

    col = _mix_rgba(tree, 60, 200, band_sig, spec["base"], spec["accent"])
    ao_fac = _map_range(tree, -180, -360, ao.outputs["AO"], 0.0, 1.0, 0.72, 1.0)
    col = _mix_rgba(tree, 180, 200, ao_fac, (0.05, 0.05, 0.06), col)
    tree.links.new(col, shader.inputs["Base Color"])

    rough_sock = _map_range(tree, 100, -20, _out(noise, "Fac"), 0.0, 1.0, max(spec["roughness"] - 0.1, 0.04), min(spec["roughness"] + 0.14, 0.95))
    tree.links.new(rough_sock, shader.inputs["Roughness"])
    shader.inputs["Metallic"].default_value = float(spec["metallic"])

    if spec["emissive"] is not None and "Emission Color" in shader.inputs:
        em_band = _map_range(tree, -440, -180, sep.outputs["Y"], 0.65, 0.75, 0.0, 1.0)
        em_col = _mix_rgba(tree, 100, -180, em_band, (0.0, 0.0, 0.0), spec["emissive"])
        tree.links.new(em_col, shader.inputs["Emission Color"])
        shader.inputs["Emission Strength"].default_value = 3.0

    bump = _node(tree, "ShaderNodeBump", 120, -340)
    bump.inputs["Strength"].default_value = 0.35
    bump.inputs["Distance"].default_value = 0.012
    tree.links.new(height_sock, bump.inputs["Height"])
    bevel = _node(tree, "ShaderNodeBevel", -120, -420)
    bevel.samples = 4
    bevel.inputs["Radius"].default_value = 0.005
    tree.links.new(bevel.outputs["Normal"], bump.inputs["Normal"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    scale = DISPLACEMENT_SCALE.get("trim_sheet_material", 0.025) if displacement_scale is None else float(displacement_scale)
    wire_displacement(material, scale)
    return material
