# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parametric architectural tile and masonry bond procedural materials.

Generates running subway bond, stacked grid, herringbone oak, chevron marble,
hexagon mosaic, terracotta paver, handmade zellige, and penny round tile
materials with configurable grout width, bevel, per-tile variation, live Cycles
node networks, and seamless PBR maps + glTF/USD/USDZ export.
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
    periodic_normal_from_height,
    periodic_voronoi,
    rgb_to_rgba,
    set_shader_input as _set,
    write_png as _write_png,
)

# (tile_rgb, grout_rgb, tile_rough, grout_rough, coat, pattern_kind)
_PRESETS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float], float, float, float, str]] = {
    "subway_running": ((0.91, 0.90, 0.87), (0.68, 0.67, 0.64), 0.14, 0.86, 0.85, "running"),
    "stacked_grid": ((0.22, 0.38, 0.44), (0.76, 0.75, 0.72), 0.16, 0.84, 0.80, "grid"),
    "herringbone_oak": ((0.54, 0.37, 0.21), (0.18, 0.12, 0.08), 0.38, 0.82, 0.30, "herringbone"),
    "chevron_marble": ((0.88, 0.86, 0.82), (0.72, 0.70, 0.67), 0.18, 0.80, 0.65, "chevron"),
    "hexagon_mosaic": ((0.84, 0.86, 0.85), (0.52, 0.53, 0.52), 0.20, 0.86, 0.70, "hex"),
    "terracotta_paver": ((0.64, 0.30, 0.18), (0.48, 0.44, 0.38), 0.68, 0.90, 0.05, "running"),
    "zellige_handmade": ((0.16, 0.48, 0.42), (0.72, 0.70, 0.65), 0.12, 0.88, 0.95, "grid"),
    "penny_round": ((0.20, 0.26, 0.36), (0.82, 0.81, 0.78), 0.16, 0.86, 0.80, "penny"),
}


def catalog() -> list[dict[str, Any]]:
    return [
        {"name": name, "family": "tile", "pattern": spec[5], "coat": spec[4]}
        for name, spec in _PRESETS.items()
    ]


_DISPLACEMENT_MODES = ("BUMP", "BOTH", "DISPLACEMENT")
_DEFAULT_DISPLACEMENT_SCALE = 0.005


def _resolve_coordinates(coordinates: str | None, target) -> str:
    if coordinates is not None:
        if not isinstance(coordinates, str) or coordinates.strip().upper() not in {"UV", "OBJECT"}:
            raise ValueError("coordinates must be 'UV' or 'OBJECT'")
        return coordinates.strip().upper()
    has_uv = (
        target is not None
        and getattr(target, "type", None) == "MESH"
        and bool(getattr(target.data, "uv_layers", None))
    )
    return "UV" if has_uv else "OBJECT"


def create(
    output_dir: str,
    *,
    preset: str = "subway_running",
    grout_width: float = 0.04,
    bevel: float = 0.08,
    tile_variation: float = 0.25,
    grout_color: list[float] | tuple[float, ...] | None = None,
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
    displacement_mode: str = "BUMP",
    coordinates: str | None = None,
) -> dict[str, Any]:
    """Generate a parametric architectural tile material and optional PBR/USDZ export."""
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
    if not isinstance(displacement_mode, str) or displacement_mode.upper() not in _DISPLACEMENT_MODES:
        raise ValueError(f"displacement_mode must be one of {list(_DISPLACEMENT_MODES)}")
    disp_mode = displacement_mode.upper()

    gw = float(grout_width)
    bv = float(bevel)
    tv = float(tile_variation)
    if not math.isfinite(gw) or not 0.005 <= gw <= 0.25:
        raise ValueError("grout_width must be in [0.005, 0.25]")
    if not math.isfinite(bv) or not 0.0 <= bv <= 0.25:
        raise ValueError("bevel must be in [0.0, 0.25]")
    if not math.isfinite(tv) or not 0.0 <= tv <= 1.0:
        raise ValueError("tile_variation must be in [0.0, 1.0]")

    tile_rgb, default_grout, tile_rough, grout_rough, coat, kind = _PRESETS[preset]
    if grout_color is not None:
        if not isinstance(grout_color, (list, tuple)) or len(grout_color) < 3:
            raise ValueError("grout_color must be a 3-float RGB sequence")
        grout_rgb = tuple(float(np.clip(c, 0.0, 1.0)) for c in grout_color[:3])
    else:
        grout_rgb = default_grout

    maps = _maps(tile_rgb, grout_rgb, tile_rough, grout_rough, kind, gw, bv, tv, resolution, seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: make_swatch_target(None, "Tile", preset))
    coord_mode = _resolve_coordinates(coordinates, target)
    material = _build_live_material(
        preset,
        tile_rgb,
        grout_rgb,
        tile_rough,
        grout_rough,
        coat,
        kind,
        gw,
        tv,
        seed,
        displacement_scale,
        displacement_mode=disp_mode,
        coordinates=coord_mode,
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
        "pattern": kind,
        "grout_width": gw,
        "bevel": bv,
        "tile_variation": tv,
        "coordinates": coord_mode,
        "displacement_mode": material.displacement_method,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _cell_hash(ix: np.ndarray, iy: np.ndarray, seed: int) -> np.ndarray:
    v = np.sin(ix.astype(np.float64) * 127.1 + iy.astype(np.float64) * 311.7 + float(seed) * 53.3) * 43758.5453
    return v - np.floor(v)


def _maps(tile_rgb, grout_rgb, tile_rough, grout_rough, kind, gw, bv, tv, resolution, seed) -> dict[str, np.ndarray]:
    axis = (np.arange(resolution, dtype=np.float64) + 0.5) / float(resolution)
    u, v = np.meshgrid(axis, axis, indexing="xy")
    fbm = periodic_fbm(resolution, cells=6, seed=seed, octaves=4)

    if kind == "running":
        cols, rows = 4, 8
        ry = np.floor(v * rows).astype(np.int64)
        shift = (ry % 2) * 0.5
        tx = np.mod(u * cols + shift, 1.0)
        ty = np.mod(v * rows, 1.0)
        ix = np.floor(np.mod(u * cols + shift, cols)).astype(np.int64)
        iy = ry % rows
        edge = np.minimum(np.minimum(tx, 1.0 - tx), np.minimum(ty, 1.0 - ty))
        cid = _cell_hash(ix, iy, seed)
    elif kind == "grid":
        cols, rows = 6, 6
        tx = np.mod(u * cols, 1.0)
        ty = np.mod(v * rows, 1.0)
        ix = np.floor(u * cols).astype(np.int64) % cols
        iy = np.floor(v * rows).astype(np.int64) % rows
        edge = np.minimum(np.minimum(tx, 1.0 - tx), np.minimum(ty, 1.0 - ty))
        cid = _cell_hash(ix, iy, seed)
    elif kind == "herringbone":
        s = 6.0
        gx, gy = u * s, v * s
        ix = np.floor(gx).astype(np.int64)
        iy = np.floor(gy).astype(np.int64)
        fx = gx - ix
        fy = gy - iy
        diag = (ix + iy) % 2 == 0
        # Interlocking L-staggered planks.
        tx = np.where(diag, fx, fy)
        ty = np.where(diag, np.mod(fy * 2.0, 1.0), np.mod(fx * 2.0, 1.0))
        edge = np.minimum(np.minimum(tx, 1.0 - tx), np.minimum(ty, 1.0 - ty))
        cid = _cell_hash(ix % 6, iy % 6, seed)
    elif kind == "chevron":
        cols, rows = 6, 8
        gx = u * cols
        ix = np.floor(gx).astype(np.int64)
        fx = gx - ix
        slope = np.where(ix % 2 == 0, fx, 1.0 - fx)
        gy = v * rows + slope * 1.0
        iy = np.floor(gy).astype(np.int64)
        fy = gy - iy
        edge = np.minimum(np.minimum(fx, 1.0 - fx), np.minimum(fy, 1.0 - fy))
        cid = _cell_hash(ix % cols, iy % rows, seed)
    elif kind == "hex":
        _f1, _f2, edge_d, cid = periodic_voronoi(resolution, cells=6, seed=seed, jitter=0.05)
        edge = edge_d * 0.55
    else:  # penny round
        cols, rows = 8, 8
        ry = np.floor(v * rows).astype(np.int64)
        shift = (ry % 2) * 0.5
        tx = np.mod(u * cols + shift, 1.0) - 0.5
        ty = np.mod(v * rows, 1.0) - 0.5
        dist = np.sqrt(tx * tx + ty * ty)
        edge = np.maximum(0.48 - dist, 0.0)
        ix = np.floor(np.mod(u * cols + shift, cols)).astype(np.int64)
        cid = _cell_hash(ix, ry % rows, seed)

    grout_mask = np.clip((gw - edge) / max(gw * 0.35, 1e-4), 0.0, 1.0)
    bevel_ramp = np.clip((edge - gw) / max(bv, 1e-3), 0.0, 1.0)
    tile_h = 0.25 + 0.65 * bevel_ramp + (cid - 0.5) * 0.08 * tv + (fbm - 0.5) * 0.08
    height = np.clip(tile_h * (1.0 - grout_mask) + (0.14 + 0.08 * fbm) * grout_mask, 0.0, 1.0)

    t_col = np.asarray(tile_rgb, dtype=np.float64)
    g_col = np.asarray(grout_rgb, dtype=np.float64)
    tile_mod = 1.0 + (cid - 0.5) * 0.45 * tv + (fbm - 0.5) * 0.14
    tile_field = np.clip(t_col[None, None, :] * tile_mod[..., None], 0.0, 1.0)
    grout_field = np.clip(g_col[None, None, :] * (0.88 + 0.24 * fbm[..., None]), 0.0, 1.0)
    rgb = tile_field * (1.0 - grout_mask[..., None]) + grout_field * grout_mask[..., None]

    rough = np.clip(
        (tile_rough + (cid - 0.5) * 0.08 * tv + (fbm - 0.5) * 0.06) * (1.0 - grout_mask)
        + (grout_rough + (fbm - 0.5) * 0.08) * grout_mask,
        0.04,
        0.98,
    )
    metallic = np.zeros((resolution, resolution), dtype=np.float64)
    ao = height_ao(height, radius=3, strength=0.75)
    normal = periodic_normal_from_height(height, strength=2.6)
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
    tile_rgb,
    grout_rgb,
    tile_rough: float,
    grout_rough: float,
    coat: float,
    kind: str,
    grout_width: float,
    tile_variation: float,
    seed: int,
    displacement_scale: float | None,
    *,
    displacement_mode: str = "BUMP",
    coordinates: str = "OBJECT",
):
    import blinder
    from blinder.material_graph import (
        _map_range,
        _mix_float,
        _mix_rgba,
        _node,
        _out,
        wire_displacement,
    )
    from blinder.material_publish import node_tree

    material = blinder.data.materials.new(f"Tile_{preset}")
    tree = node_tree(material)
    tree.nodes.clear()

    output = _node(tree, "ShaderNodeOutputMaterial", 680, 0)
    shader = _node(tree, "ShaderNodeBsdfPrincipled", 380, 0)
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    coord = _node(tree, "ShaderNodeTexCoord", -1240, 0)
    mapping = _node(tree, "ShaderNodeMapping", -1040, 0)
    off = float(seed % 97) * 0.137
    mapping.inputs["Location"].default_value = (off, off * 0.71, off * 0.43 if coordinates != "UV" else 0.0)
    coord_socket = coord.outputs["UV"] if coordinates == "UV" else coord.outputs["Object"]
    tree.links.new(coord_socket, mapping.inputs["Vector"])

    surf_noise = _node(tree, "ShaderNodeTexNoise", -760, -240)
    surf_noise.noise_type = "FBM"
    surf_noise.inputs["Scale"].default_value = 14.0
    surf_noise.inputs["Detail"].default_value = 8.0
    tree.links.new(mapping.outputs["Vector"], surf_noise.inputs["Vector"])

    if kind in ("hex", "penny"):
        vor = _node(tree, "ShaderNodeTexVoronoi", -760, 180)
        vor.voronoi_dimensions = "2D" if coordinates == "UV" else "3D"
        vor.feature = "DISTANCE_TO_EDGE" if kind == "hex" else "F1"
        vor.inputs["Scale"].default_value = 8.0
        # In 2D UV space, near-zero Randomness collapses honeycomb into a square waffle.
        vor.inputs["Randomness"].default_value = 0.55 if (coordinates == "UV" and kind == "hex") else 0.05
        tree.links.new(mapping.outputs["Vector"], vor.inputs["Vector"])
        if kind == "hex":
            grout_mask = _map_range(tree, -480, 180, _out(vor, "Distance"), 0.0, max(grout_width * 1.4, 0.02), 1.0, 0.0)
        else:
            grout_mask = _map_range(tree, -480, 180, _out(vor, "Distance"), 0.42 - grout_width, 0.46, 0.0, 1.0)
        cell_var = _out(vor, "Color")
    else:
        brick = _node(tree, "ShaderNodeTexBrick", -760, 180)
        brick.offset = 0.5 if kind == "running" else (0.0 if kind == "grid" else 0.35)
        brick.inputs["Scale"].default_value = 5.0
        brick.inputs["Mortar Size"].default_value = float(np.clip(grout_width * 0.65, 0.005, 0.12))
        brick.inputs["Mortar Smooth"].default_value = 0.2
        brick.inputs["Brick Width"].default_value = 0.65 if kind in ("running", "herringbone") else 0.35
        brick.inputs["Row Height"].default_value = 0.25 if kind == "running" else 0.35
        brick.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
        brick.inputs["Color2"].default_value = (max(1.0 - 0.5 * tile_variation, 0.4), max(1.0 - 0.5 * tile_variation, 0.4), max(1.0 - 0.5 * tile_variation, 0.4), 1.0)
        brick.inputs["Mortar"].default_value = (0.0, 0.0, 0.0, 1.0)
        tree.links.new(mapping.outputs["Vector"], brick.inputs["Vector"])
        grout_mask = _out(brick, "Fac")
        cell_var = _out(brick, "Color")

    ao = _node(tree, "ShaderNodeAmbientOcclusion", -480, -340)
    ao.samples = 8
    ao.inputs["Distance"].default_value = 0.2

    t_lo = tuple(max(c * (1.0 - 0.22 * tile_variation), 0.0) for c in tile_rgb)
    t_hi = tuple(min(c * (1.0 + 0.16 * tile_variation) + 0.01, 1.0) for c in tile_rgb)
    tile_col = _mix_rgba(tree, -240, 220, cell_var, t_lo, t_hi)
    tile_col = _mix_rgba(tree, -40, 220, _out(surf_noise, "Fac"), tile_col, t_hi)
    final_col = _mix_rgba(tree, 140, 200, grout_mask, tile_col, grout_rgb)
    tree.links.new(final_col, shader.inputs["Base Color"])

    rough_sock = _mix_float(tree, 140, 0, grout_mask, tile_rough, grout_rough)
    tree.links.new(rough_sock, shader.inputs["Roughness"])
    _set(shader, "Metallic", 0.0)
    _set(shader, "Coat Weight", coat)
    _set(shader, "Coat Roughness", 0.05 if coat > 0.5 else 0.15)

    height_sock = _mix_float(tree, -120, -200, grout_mask, _out(surf_noise, "Fac"), 0.08)
    bump = _node(tree, "ShaderNodeBump", 140, -240)
    bump.inputs["Strength"].default_value = 0.35
    bump.inputs["Distance"].default_value = 0.012
    tree.links.new(height_sock, bump.inputs["Height"])
    bevel = _node(tree, "ShaderNodeBevel", -120, -360)
    bevel.samples = 4
    bevel.inputs["Radius"].default_value = 0.006
    tree.links.new(bevel.outputs["Normal"], bump.inputs["Normal"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    if displacement_mode == "BUMP" and (displacement_scale is None or displacement_scale == 0.0):
        wire_displacement(material, 0.0)
    else:
        scale = _DEFAULT_DISPLACEMENT_SCALE if displacement_scale is None else float(displacement_scale)
        wire_displacement(material, scale)
        if scale > 0.0 and displacement_mode in ("BOTH", "DISPLACEMENT"):
            material.displacement_method = displacement_mode
    return material
