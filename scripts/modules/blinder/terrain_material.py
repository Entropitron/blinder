# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""World-space triplanar slope/altitude biome terrain procedural materials.

Blends up to three terrain strata (flat ground cover, cliff rock, high-altitude
cap) directly from world-space surface slope (Normal.Z) and elevation
(Position.Z) without UV stretching on steep cliffs, plus seamless PBR exports.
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
    periodic_domain_warp,
    periodic_fbm,
    periodic_normal_from_height,
    periodic_ridged,
    rgb_to_rgba,
    write_png as _write_png,
)

# (flat_rgb, cliff_rgb, high_rgb, flat_rough, cliff_rough, high_rough, default_slope, default_alt)
_PRESETS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float], float, float, float, float, float]] = {
    "alpine_rock_snow": ((0.24, 0.34, 0.16), (0.36, 0.35, 0.33), (0.90, 0.93, 0.96), 0.78, 0.84, 0.56, 0.65, 0.65),
    "temperate_cliff_grass": ((0.20, 0.36, 0.13), (0.38, 0.35, 0.31), (0.30, 0.38, 0.18), 0.80, 0.86, 0.76, 0.62, 0.85),
    "desert_dunes_sandstone": ((0.76, 0.61, 0.40), (0.58, 0.36, 0.24), (0.82, 0.68, 0.46), 0.84, 0.88, 0.82, 0.58, 0.75),
    "volcanic_basalt_ash": ((0.18, 0.18, 0.19), (0.09, 0.09, 0.10), (0.30, 0.28, 0.27), 0.88, 0.78, 0.92, 0.55, 0.70),
    "coastal_shale_moss": ((0.16, 0.28, 0.12), (0.24, 0.26, 0.28), (0.32, 0.36, 0.22), 0.74, 0.62, 0.78, 0.60, 0.80),
    "canyon_stratified": ((0.66, 0.36, 0.22), (0.52, 0.24, 0.14), (0.76, 0.52, 0.34), 0.82, 0.86, 0.80, 0.56, 0.68),
}


def catalog() -> list[dict[str, Any]]:
    return [
        {"name": name, "family": "terrain", "slope_threshold": spec[6], "snow_altitude": spec[7]}
        for name, spec in _PRESETS.items()
    ]


def create(
    output_dir: str,
    *,
    preset: str = "alpine_rock_snow",
    slope_threshold: float | None = None,
    snow_altitude: float | None = None,
    world_scale: float = 1.0,
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict[str, Any]:
    """Generate a world-space slope & altitude blended terrain material."""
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
    flat_rgb, cliff_rgb, high_rgb, flat_r, cliff_r, high_r, def_slope, def_alt = _PRESETS[preset]
    slope = def_slope if slope_threshold is None else float(slope_threshold)
    alt = def_alt if snow_altitude is None else float(snow_altitude)
    wscale = float(world_scale)
    if not math.isfinite(slope) or not 0.05 <= slope <= 0.98:
        raise ValueError("slope_threshold must be in [0.05, 0.98]")
    if not math.isfinite(alt):
        raise ValueError("snow_altitude must be finite")
    if not math.isfinite(wscale) or wscale <= 0.0:
        raise ValueError("world_scale must be > 0")

    maps = _maps(flat_rgb, cliff_rgb, high_rgb, flat_r, cliff_r, high_r, slope, alt, resolution, seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: make_swatch_target(None, "Terrain", preset))
    material = _build_live_material(
        preset, flat_rgb, cliff_rgb, high_rgb, flat_r, cliff_r, high_r, slope, alt, wscale, seed, displacement_scale
    )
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

    return {
        "ok": True,
        "preset": preset,
        "slope_threshold": slope,
        "snow_altitude": alt,
        "world_scale": wscale,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _maps(flat_rgb, cliff_rgb, high_rgb, flat_r, cliff_r, high_r, slope, alt, resolution, seed) -> dict[str, np.ndarray]:
    macro = periodic_domain_warp(resolution, cells=4, seed=seed, strength=0.22, octaves=4)
    ridge = periodic_ridged(resolution, cells=6, seed=seed + 17, octaves=4)
    detail = periodic_fbm(resolution, cells=12, seed=seed + 43, octaves=3)
    height = np.clip(0.45 * macro + 0.40 * ridge + 0.15 * detail, 0.0, 1.0)

    gx = np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)
    gy = np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)
    grad = np.sqrt(gx * gx + gy * gy) * (resolution / 16.0)
    flatness = np.clip(1.0 / np.sqrt(1.0 + grad * grad), 0.0, 1.0)
    cliff_mask = np.clip((slope - flatness) * 4.5 + 0.5, 0.0, 1.0)
    high_mask = np.clip((height - float(np.clip(alt, 0.1, 0.9))) * 4.0 + 0.5, 0.0, 1.0) * (1.0 - cliff_mask * 0.65)

    c_flat = np.asarray(flat_rgb, dtype=np.float64)[None, None, :] * (0.82 + 0.34 * detail[..., None])
    c_cliff = np.asarray(cliff_rgb, dtype=np.float64)[None, None, :] * (0.76 + 0.42 * ridge[..., None])
    c_high = np.asarray(high_rgb, dtype=np.float64)[None, None, :] * (0.90 + 0.18 * detail[..., None])

    rgb = c_flat * (1.0 - cliff_mask[..., None]) + c_cliff * cliff_mask[..., None]
    rgb = np.clip(rgb * (1.0 - high_mask[..., None]) + c_high * high_mask[..., None], 0.0, 1.0)

    rough = flat_r * (1.0 - cliff_mask) + cliff_r * cliff_mask
    rough = np.clip(rough * (1.0 - high_mask) + high_r * high_mask + (detail - 0.5) * 0.1, 0.1, 0.98)
    metallic = np.zeros((resolution, resolution), dtype=np.float64)
    ao = height_ao(height, radius=4, strength=0.8)
    normal = periodic_normal_from_height(height, strength=3.0)
    return {
        "albedo": rgb_to_rgba(rgb),
        "roughness": _gray(rough),
        "metallic": _gray(metallic),
        "height": _gray(height),
        "ao": _gray(ao),
        "normal": normal,
    }


def _build_live_material(
    preset: str,
    flat_rgb,
    cliff_rgb,
    high_rgb,
    flat_r: float,
    cliff_r: float,
    high_r: float,
    slope: float,
    alt: float,
    world_scale: float,
    seed: int,
    displacement_scale: float | None,
):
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

    material = blinder.data.materials.new(f"Terrain_{preset}")
    tree = node_tree(material)
    tree.nodes.clear()

    output = _node(tree, "ShaderNodeOutputMaterial", 760, 0)
    shader = _node(tree, "ShaderNodeBsdfPrincipled", 440, 0)
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    geom = _node(tree, "ShaderNodeNewGeometry", -1320, 120)
    mapping = _node(tree, "ShaderNodeMapping", -1080, 180)
    off = float(seed % 97) * 0.137
    mapping.inputs["Location"].default_value = (off, off * 0.71, off * 0.43)
    mapping.inputs["Scale"].default_value = (world_scale, world_scale, world_scale)
    tree.links.new(geom.outputs["Position"], mapping.inputs["Vector"])

    sep_n = _node(tree, "ShaderNodeSeparateXYZ", -1080, -180)
    tree.links.new(geom.outputs["Normal"], sep_n.inputs["Vector"])
    sep_p = _node(tree, "ShaderNodeSeparateXYZ", -1080, -380)
    tree.links.new(geom.outputs["Position"], sep_p.inputs["Vector"])

    ridged = _node(tree, "ShaderNodeTexNoise", -780, 260)
    ridged.noise_type = "RIDGED_MULTIFRACTAL"
    ridged.inputs["Scale"].default_value = 3.5
    ridged.inputs["Detail"].default_value = 10.0
    tree.links.new(mapping.outputs["Vector"], ridged.inputs["Vector"])

    detail = _node(tree, "ShaderNodeTexNoise", -780, 0)
    detail.noise_type = "FBM"
    detail.inputs["Scale"].default_value = 14.0
    detail.inputs["Detail"].default_value = 8.0
    tree.links.new(mapping.outputs["Vector"], detail.inputs["Vector"])

    fracture = _node(tree, "ShaderNodeTexVoronoi", -780, -260)
    fracture.feature = "DISTANCE_TO_EDGE"
    fracture.inputs["Scale"].default_value = 6.0
    tree.links.new(mapping.outputs["Vector"], fracture.inputs["Vector"])

    # Slope mask: 1.0 on cliffs (Normal.Z < slope), 0.0 on flat ground.
    cliff_mask = _map_range(tree, -520, -160, sep_n.outputs["Z"], max(slope - 0.18, 0.0), min(slope + 0.18, 1.0), 1.0, 0.0)
    # Elevation mask: 1.0 above snow_altitude.
    alt_mask = _map_range(tree, -520, -380, sep_p.outputs["Z"], alt - 0.25, alt + 0.25, 0.0, 1.0)

    ao = _node(tree, "ShaderNodeAmbientOcclusion", -520, -560)
    ao.samples = 8

    flat_lo = tuple(max(c * 0.78, 0.0) for c in flat_rgb)
    flat_col = _mix_rgba(tree, -240, 260, _out(detail, "Fac"), flat_lo, flat_rgb)
    cliff_lo = tuple(max(c * 0.72, 0.0) for c in cliff_rgb)
    cliff_col = _mix_rgba(tree, -240, 60, _out(ridged, "Fac"), cliff_lo, cliff_rgb)
    ground_col = _mix_rgba(tree, 0, 180, cliff_mask, flat_col, cliff_col)
    final_col = _mix_rgba(tree, 200, 180, alt_mask, ground_col, high_rgb)
    tree.links.new(final_col, shader.inputs["Base Color"])

    ground_r = _mix_float(tree, 0, -40, cliff_mask, flat_r, cliff_r)
    final_r = _mix_float(tree, 200, -40, alt_mask, ground_r, high_r)
    tree.links.new(final_r, shader.inputs["Roughness"])
    shader.inputs["Metallic"].default_value = 0.0

    height_sock = _mix_float(tree, -180, -240, None, _out(ridged, "Fac"), _out(fracture, "Distance"), factor=0.35)
    bump = _node(tree, "ShaderNodeBump", 180, -260)
    bump.inputs["Strength"].default_value = 0.45
    bump.inputs["Distance"].default_value = 0.03
    tree.links.new(height_sock, bump.inputs["Height"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    scale = DISPLACEMENT_SCALE.get("terrain_material", 0.06) if displacement_scale is None else float(displacement_scale)
    wire_displacement(material, scale)
    return material
