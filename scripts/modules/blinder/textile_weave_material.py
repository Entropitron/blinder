# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Micro-geometry yarn-level procedural textile weave materials.

Synthesizes exact warp/weft interlacing matrices (plain, twill, satin,
herringbone, basket, jacquard, rib knit, plush velour) with yarn twist, slub
irregularity, grazing microfiber Sheen, live Cycles shader graphs, and PBR exports.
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
    set_shader_input as _set,
    write_png as _write_png,
)

# (warp_rgb, weft_rgb, roughness, sheen, sheen_rough, weave_kind, default_density)
_PRESETS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float], float, float, float, str, int]] = {
    "linen_plain": ((0.78, 0.72, 0.62), (0.72, 0.66, 0.56), 0.78, 0.45, 0.60, "plain", 24),
    "denim_twill_2x2": ((0.12, 0.22, 0.42), (0.78, 0.76, 0.72), 0.74, 0.55, 0.55, "twill", 28),
    "silk_satin_5": ((0.64, 0.14, 0.20), (0.72, 0.20, 0.26), 0.26, 0.85, 0.25, "satin", 36),
    "tweed_herringbone": ((0.32, 0.30, 0.26), (0.58, 0.54, 0.46), 0.84, 0.70, 0.65, "herringbone", 24),
    "canvas_basket": ((0.68, 0.62, 0.50), (0.62, 0.56, 0.44), 0.82, 0.40, 0.65, "basket", 20),
    "jacquard_brocade": ((0.14, 0.24, 0.36), (0.80, 0.66, 0.32), 0.42, 0.75, 0.35, "jacquard", 28),
    "merino_rib_knit": ((0.44, 0.26, 0.22), (0.38, 0.22, 0.18), 0.86, 0.85, 0.68, "knit", 20),
    "velour_plush": ((0.18, 0.32, 0.28), (0.12, 0.24, 0.20), 0.62, 1.00, 0.38, "plush", 32),
}


def catalog() -> list[dict[str, Any]]:
    return [
        {"name": name, "family": "textile", "weave": spec[5], "sheen": spec[3]}
        for name, spec in _PRESETS.items()
    ]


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
    preset: str = "denim_twill_2x2",
    warp_color: list[float] | tuple[float, ...] | None = None,
    weft_color: list[float] | tuple[float, ...] | None = None,
    thread_density: int | None = None,
    yarn_twist: float = 0.45,
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
    coordinates: str | None = None,
) -> dict[str, Any]:
    """Generate a yarn-level procedural textile weave material and optional PBR/USDZ export."""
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
    def_warp, def_weft, rough, sheen, sheen_r, weave, def_density = _PRESETS[preset]
    w_col = def_warp if warp_color is None else _parse_rgb(warp_color, "warp_color")
    f_col = def_weft if weft_color is None else _parse_rgb(weft_color, "weft_color")
    density = def_density if thread_density is None else int(thread_density)
    if isinstance(thread_density, bool) or not 8 <= density <= 128:
        raise ValueError("thread_density must be an integer in [8, 128]")
    twist = float(yarn_twist)
    if not math.isfinite(twist) or not 0.0 <= twist <= 1.0:
        raise ValueError("yarn_twist must be in [0.0, 1.0]")

    maps = _maps(w_col, f_col, rough, weave, density, twist, resolution, seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: make_swatch_target(None, "Textile", preset))
    coord_mode = _resolve_coordinates(coordinates, target)
    material = _build_live_material(
        preset,
        w_col,
        f_col,
        rough,
        sheen,
        sheen_r,
        weave,
        density,
        twist,
        seed,
        displacement_scale,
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
        "weave": weave,
        "thread_density": density,
        "yarn_twist": twist,
        "coordinates": coord_mode,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _parse_rgb(val, label: str) -> tuple[float, float, float]:
    if not isinstance(val, (list, tuple)) or len(val) < 3:
        raise ValueError(f"{label} must be a 3-float RGB sequence")
    return tuple(float(np.clip(c, 0.0, 1.0)) for c in val[:3])


def _warp_over_weft(ix: np.ndarray, iy: np.ndarray, weave: str) -> np.ndarray:
    if weave == "plain":
        return ((ix + iy) % 2) == 0
    if weave == "twill":
        return ((ix + iy) % 4) < 2
    if weave == "satin":
        return ((ix + iy * 2) % 5) != 0
    if weave == "basket":
        return (((ix // 2) + (iy // 2)) % 2) == 0
    if weave == "herringbone":
        zig = np.where((ix % 8) < 4, ix + iy, (8 - (ix % 8)) + iy)
        return (zig % 4) < 2
    if weave == "jacquard":
        dx = np.abs((ix % 8) - 4)
        dy = np.abs((iy % 8) - 4)
        return (dx + dy) <= 3
    if weave == "knit":
        return (ix % 2) == 0
    return ((ix + iy) % 2) == 0


def _maps(warp_rgb, weft_rgb, base_rough, weave, density, twist, resolution, seed) -> dict[str, np.ndarray]:
    axis = (np.arange(resolution, dtype=np.float64) + 0.5) / float(resolution)
    u, v = np.meshgrid(axis, axis, indexing="xy")

    gx = u * density
    gy = v * density
    ix = np.floor(gx).astype(np.int64)
    iy = np.floor(gy).astype(np.int64)
    fx = gx - ix
    fy = gy - iy

    slub = periodic_fbm(resolution, cells=max(density // 4, 3), seed=seed, octaves=3)
    fiber = periodic_gabor(resolution, freq_u=6, freq_v=28, angle=0.5, seed=seed + 17)

    warp_profile = np.sin(fx * math.pi)
    weft_profile = np.sin(fy * math.pi)
    if weave == "knit":
        # Interlocking V-loop knit profile.
        v_shift = np.abs(fx - 0.5) * 1.4
        loop_h = 0.5 + 0.5 * np.sin((gy + v_shift) * math.tau)
        warp_top = _warp_over_weft(ix, iy, weave)
        height = np.clip(0.32 + 0.52 * loop_h * (0.4 + 0.6 * warp_profile) + 0.14 * twist * fiber, 0.0, 1.0)
        warp_mask = np.where(warp_top, 0.72, 0.28)
    elif weave == "plush":
        pile = periodic_fbm(resolution, cells=16, seed=seed + 31, octaves=4)
        height = np.clip(0.45 + 0.35 * pile + 0.20 * fiber, 0.0, 1.0)
        warp_mask = np.clip(0.35 + 0.65 * pile, 0.0, 1.0)
    else:
        warp_top = _warp_over_weft(ix, iy, weave)
        twist_wave = 0.5 + 0.5 * np.sin((fx * 4.0 + fy * 4.0) * math.tau)
        warp_h = warp_profile * (0.75 + 0.25 * np.sin(fy * math.pi)) + twist * 0.12 * twist_wave
        weft_h = weft_profile * (0.75 + 0.25 * np.sin(fx * math.pi)) + twist * 0.12 * twist_wave
        height = np.where(warp_top, 0.25 + 0.68 * warp_h, 0.25 + 0.68 * weft_h)
        height = np.clip(height + (slub - 0.5) * 0.10, 0.0, 1.0)
        warp_mask = np.where(warp_top, np.clip(warp_profile * 1.2, 0.0, 1.0), np.clip(1.0 - weft_profile * 1.2, 0.0, 1.0))

    w_col = np.asarray(warp_rgb, dtype=np.float64)[None, None, :]
    f_col = np.asarray(weft_rgb, dtype=np.float64)[None, None, :]
    rgb = (w_col * warp_mask[..., None] + f_col * (1.0 - warp_mask[..., None])) * (0.84 + 0.28 * slub[..., None])
    rgb = np.clip(rgb, 0.0, 1.0)

    rough = np.clip(base_rough + (1.0 - height) * 0.14 + (fiber - 0.5) * 0.08, 0.12, 0.98)
    metallic = np.zeros((resolution, resolution), dtype=np.float64)
    ao = height_ao(height, radius=2, strength=0.65)
    normal = periodic_normal_from_height(height, strength=2.2)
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
    warp_rgb,
    weft_rgb,
    base_rough: float,
    sheen: float,
    sheen_r: float,
    weave: str,
    density: int,
    twist: float,
    seed: int,
    displacement_scale: float | None,
    *,
    coordinates: str = "OBJECT",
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

    material = blinder.data.materials.new(f"Textile_{preset}")
    tree = node_tree(material)
    tree.nodes.clear()

    output = _node(tree, "ShaderNodeOutputMaterial", 680, 0)
    shader = _node(tree, "ShaderNodeBsdfPrincipled", 360, 0)
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    coord = _node(tree, "ShaderNodeTexCoord", -1240, 0)
    mapping = _node(tree, "ShaderNodeMapping", -1040, 0)
    off = float(seed % 97) * 0.137
    mapping.inputs["Location"].default_value = (off, off * 0.71, off * 0.43 if coordinates != "UV" else 0.0)
    coord_socket = coord.outputs["UV"] if coordinates == "UV" else coord.outputs["Object"]
    tree.links.new(coord_socket, mapping.inputs["Vector"])

    scale = float(density)
    warp_w = _node(tree, "ShaderNodeTexWave", -780, 260)
    warp_w.wave_type = "BANDS"
    warp_w.bands_direction = "X"
    warp_w.inputs["Scale"].default_value = scale
    warp_w.inputs["Distortion"].default_value = 0.6 * twist
    tree.links.new(mapping.outputs["Vector"], warp_w.inputs["Vector"])

    weft_w = _node(tree, "ShaderNodeTexWave", -780, 0)
    weft_w.wave_type = "BANDS"
    weft_w.bands_direction = "Y"
    weft_w.inputs["Scale"].default_value = scale
    weft_w.inputs["Distortion"].default_value = 0.6 * twist
    tree.links.new(mapping.outputs["Vector"], weft_w.inputs["Vector"])

    gabor = _node(tree, "ShaderNodeTexGabor", -780, -260)
    gabor.gabor_type = "2D"
    gabor.inputs["Scale"].default_value = scale * 1.6
    gabor.inputs["Anisotropy"].default_value = 0.75
    tree.links.new(mapping.outputs["Vector"], gabor.inputs["Vector"])

    slub = _node(tree, "ShaderNodeTexNoise", -780, -500)
    slub.inputs["Scale"].default_value = max(scale * 0.25, 4.0)
    slub.inputs["Detail"].default_value = 6.0
    tree.links.new(mapping.outputs["Vector"], slub.inputs["Vector"])

    ao = _node(tree, "ShaderNodeAmbientOcclusion", -460, -460)
    ao.samples = 8

    weave_fac = _mix_float(tree, -460, 140, None, _out(warp_w, "Fac"), _out(weft_w, "Fac"), factor=0.5)
    height_sock = _mix_float(tree, -200, 60, None, weave_fac, _out(gabor, "Value"), factor=0.25 * twist + 0.1)

    base_col = _mix_rgba(tree, 40, 200, weave_fac, weft_rgb, warp_rgb)
    ao_fac = _map_range(tree, -180, -340, ao.outputs["AO"], 0.0, 1.0, 0.75, 1.0)
    final_col = _mix_rgba(tree, 180, 200, ao_fac, (0.04, 0.04, 0.04), base_col)
    tree.links.new(final_col, shader.inputs["Base Color"])

    rough_sock = _map_range(tree, 100, -20, height_sock, 0.0, 1.0, max(base_rough - 0.08, 0.1), min(base_rough + 0.12, 0.98))
    tree.links.new(rough_sock, shader.inputs["Roughness"])
    _set(shader, "Metallic", 0.0)
    _set(shader, "Sheen Weight", sheen)
    _set(shader, "Sheen Roughness", sheen_r)
    _set(shader, "Sheen Tint", (warp_rgb[0], warp_rgb[1], warp_rgb[2], 1.0))
    if weave == "satin":
        _set(shader, "Anisotropic", 0.45)

    bump = _node(tree, "ShaderNodeBump", 120, -280)
    bump.inputs["Strength"].default_value = 0.28
    bump.inputs["Distance"].default_value = 0.008
    tree.links.new(height_sock, bump.inputs["Height"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    disp_scale = DISPLACEMENT_SCALE.get("textile_weave_material", 0.015) if displacement_scale is None else float(displacement_scale)
    wire_displacement(material, disp_scale)
    return material
