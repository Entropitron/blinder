# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Resolution-independent Cycles procedural graphs, archetype routing, and baked export wiring."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

MAX_BAKE_RESOLUTION = 4096

PROCEDURAL_NODES = (
    "ShaderNodeTexNoise",
    "ShaderNodeTexVoronoi",
    "ShaderNodeTexWave",
    "ShaderNodeTexBrick",
    "ShaderNodeAmbientOcclusion",
)

EXTENDED_PROCEDURAL_NODES = PROCEDURAL_NODES + (
    "ShaderNodeTexGabor",
    "ShaderNodeRadialTiling",
    "ShaderNodeBevel",
    "ShaderNodeBlackbody",
)

DISPLACEMENT_SCALE = {
    "alloy_material": 0.002,
    "architectural_tile_material": 0.035,
    "bio_material": 0.012,
    "ceramic_material": 0.04,
    "creature_material": 0.02,
    "env_aging_material": 0.03,
    "fabric_material": 0.015,
    "finish_material": 0.02,
    "liquid_material": 0.003,
    "machined_material": 0.025,
    "material_from_image": 0.03,
    "material_library": 0.05,
    "material_mix": 0.03,
    "material_stack": 0.03,
    "mineral_material": 0.005,
    "organic_props_material": 0.035,
    "paper_material": 0.02,
    "pattern_material": 0.045,
    "scifi_retro_material": 0.02,
    "tech_material": 0.02,
    "terrain_material": 0.06,
    "textile_weave_material": 0.015,
    "thermal_material": 0.04,
    "trim_sheet_material": 0.025,
}

ARCHETYPES = (
    "masonry_tile",
    "cracks_veins",
    "wood_grain",
    "anisotropic_machined",
    "banded_mineral",
    "woven_cloth",
    "cellular_organic",
    "smooth_optical",
    "weathering_earth",
)

_MASONRY_KEYS = (
    "brick", "tile", "herringbone", "chevron", "hex", "zellige", "ashlar",
    "trim_", "stained_glass", "pcb", "led_screen", "lcd_screen", "crt_screen",
    "ripstop", "corrugated", "diamond_plate", "perforated", "embossed",
    "checker", "parquet", "mosaic", "masonry", "subway", "basketweave", "grid",
)

_CRACK_KEYS = (
    "crack", "craquelure", "kintsugi", "raku", "lava", "shattered", "magma",
    "fractur", "fissure",
)

_WOOD_KEYS = (
    "wood", "bark", "timber", "plank", "oak", "walnut", "cedar", "bamboo",
    "cork", "mahogany", "pine", "plywood", "driftwood",
)

_RADIAL_MACHINED_KEYS = (
    "lathe", "fly_cut", "guilloche", "vinyl", "spindle", "turned", "radial",
    "engine_turned",
)

_LINEAR_MACHINED_KEYS = (
    "anodized", "brushed", "nickel", "gold_leaf", "chrome", "titanium",
    "gunmetal", "micro_scratch", "stainless", "aluminum", "aluminium",
    "steel", "alloy", "knurled", "machined", "milled", "satin_metal",
    "brass", "copper", "bronze", "silver", "platinum", "gold",
)

_BANDED_MINERAL_KEYS = (
    "marble", "damascus", "agate", "malachite", "sandstone", "slate", "shale",
    "sand_ripples", "heat_tinted", "lapis", "amethyst", "quartz", "bismuth",
    "ore_vein", "onyx", "travertine", "granite", "basalt", "obsidian",
    "mineral", "gem", "crystal", "jade",
)

_WOVEN_KEYS = (
    "denim", "twill", "velvet", "suede", "wool", "silk", "satin", "knit",
    "canvas", "lace", "carbon_fiber", "kevlar", "bookcloth", "fiber_optic",
    "acoustic_foam", "fabric", "linen", "tweed", "burlap", "felt", "cloth",
    "weave", "cotton", "fleece", "nylon", "mesh_fabric", "neoprene",
)

_CELLULAR_KEYS = (
    "scale", "feather", "chitin", "citrus", "coral", "sponge", "lichen",
    "barnacle", "cobble", "hammered", "pewter", "forged_carbon", "terrazzo",
    "die_cast", "sand_cast", "pumice", "pebble", "leather", "foam", "bubble",
    "moss", "leaf", "foliage", "shell", "carapace", "hive", "honeycomb",
    "creature", "reptile", "fish", "dragon",
)

_SMOOTH_OPTICAL_KEYS = (
    "glass", "ice", "wax", "diamond", "ruby", "oil_slick", "soap_film", "oil",
    "honey", "amber", "syrup", "milk", "wine", "coffee", "blood", "water",
    "rain", "condensation", "hoarfrost", "puddle", "silicone", "kapton",
    "frosted", "yellowed", "bakelite", "chocolate", "caramel", "porcelain",
    "liquid", "optical", "plastic", "acrylic", "resin", "lacquer", "gloss",
    "enamel", "mercury", "iridescent",
)


def check_bake_resolution(resolution: int) -> None:
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= MAX_BAKE_RESOLUTION:
        raise ValueError(f"resolution must be an integer from 16 to {MAX_BAKE_RESOLUTION}")


def check_bake(bake: bool) -> None:
    if not isinstance(bake, bool):
        raise ValueError("bake must be a boolean")


def check_displacement_scale(scale) -> float:
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        raise ValueError("displacement_scale must be a finite number >= 0")
    value = float(scale)
    if not math.isfinite(value) or value < 0.0:
        raise ValueError("displacement_scale must be a finite number >= 0")
    return value


def _in(node, identifier: str):
    return next(socket for socket in node.inputs if socket.identifier == identifier)


def _out(node, identifier: str):
    return next(socket for socket in node.outputs if socket.identifier == identifier)


def _node(tree, bl_idname: str, x: float = 0.0, y: float = 0.0):
    node = tree.nodes.new(bl_idname)
    node.location = (x, y)
    return node


def _rgba(rgb: tuple[float, float, float]) -> tuple[float, float, float, float]:
    return (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)


def _mix_rgba(tree, x: float, y: float, fac_socket, col_a, col_b, *, blend_type: str = "MIX"):
    mix = _node(tree, "ShaderNodeMix", x, y)
    mix.data_type = "RGBA"
    mix.blend_type = blend_type
    mix.clamp_factor = True
    if fac_socket is not None:
        tree.links.new(fac_socket, _in(mix, "Factor_Float"))
    if isinstance(col_a, tuple):
        _in(mix, "A_Color").default_value = _rgba(col_a)
    else:
        tree.links.new(col_a, _in(mix, "A_Color"))
    if isinstance(col_b, tuple):
        _in(mix, "B_Color").default_value = _rgba(col_b)
    else:
        tree.links.new(col_b, _in(mix, "B_Color"))
    return _out(mix, "Result_Color")


def _mix_float(tree, x: float, y: float, fac_socket, val_a, val_b, *, factor: float = 0.5):
    mix = _node(tree, "ShaderNodeMix", x, y)
    mix.data_type = "FLOAT"
    mix.clamp_factor = True
    if fac_socket is not None:
        tree.links.new(fac_socket, _in(mix, "Factor_Float"))
    else:
        _in(mix, "Factor_Float").default_value = float(factor)
    if isinstance(val_a, (int, float)):
        _in(mix, "A_Float").default_value = float(val_a)
    else:
        tree.links.new(val_a, _in(mix, "A_Float"))
    if isinstance(val_b, (int, float)):
        _in(mix, "B_Float").default_value = float(val_b)
    else:
        tree.links.new(val_b, _in(mix, "B_Float"))
    return _out(mix, "Result_Float")


def _map_range(tree, x: float, y: float, src, from_min: float, from_max: float, to_min: float, to_max: float):
    mr = _node(tree, "ShaderNodeMapRange", x, y)
    mr.clamp = True
    tree.links.new(src, _in(mr, "Value"))
    _in(mr, "From Min").default_value = float(from_min)
    _in(mr, "From Max").default_value = float(from_max)
    _in(mr, "To Min").default_value = float(to_min)
    _in(mr, "To Max").default_value = float(to_max)
    return _out(mr, "Result")


def select_archetype(
    preset: str | None = None,
    *,
    family: str | None = None,
    material_name: str = "",
) -> str:
    """Choose the Cycles procedural node archetype for a preset/family."""
    fam = (family or "").strip().lower()
    name = (preset or material_name or "").strip().lower()

    if any(k in name for k in _CRACK_KEYS):
        return "cracks_veins"
    if any(k in name for k in _MASONRY_KEYS):
        return "masonry_tile"
    if any(k in name for k in _WOOD_KEYS):
        return "wood_grain"
    if any(k in name for k in _RADIAL_MACHINED_KEYS):
        return "anisotropic_machined"
    if any(k in name for k in _WOVEN_KEYS):
        return "woven_cloth"
    if any(k in name for k in _CELLULAR_KEYS):
        return "cellular_organic"
    if any(k in name for k in _BANDED_MINERAL_KEYS):
        return "banded_mineral"
    if any(k in name for k in _LINEAR_MACHINED_KEYS) or "machined" in fam:
        return "anisotropic_machined"
    if any(k in name for k in _SMOOTH_OPTICAL_KEYS) or fam in ("optical", "optical_material", "liquid", "liquid_material"):
        return "smooth_optical"
    if fam in ("fabric", "fabric_material"):
        return "woven_cloth"
    if fam in ("creature", "creature_material"):
        return "cellular_organic"
    if fam in ("mineral", "mineral_material"):
        return "banded_mineral"
    if fam in ("pattern", "pattern_material"):
        return "masonry_tile"
    if fam in ("thermal", "thermal_material"):
        return "cracks_veins"
    return "weathering_earth"


def _is_radial_machined(preset: str | None, material_name: str = "") -> bool:
    name = (preset or material_name or "").lower()
    return any(k in name for k in _RADIAL_MACHINED_KEYS)


def _extract_map_stats(maps: dict[str, Any] | None, shader, *, tint=None) -> dict[str, Any]:
    """Extract calibrated physical surface/crevice statistics from generated maps."""
    if tint is not None:
        default_col = (float(tint[0]), float(tint[1]), float(tint[2]))
    else:
        default_col = tuple(float(c) for c in shader.inputs["Base Color"].default_value[:3])
    default_rough = float(shader.inputs["Roughness"].default_value)
    default_metal = float(shader.inputs["Metallic"].default_value)
    stats: dict[str, Any] = {
        "surface_color": default_col,
        "crevice_color": tuple(max(c * 0.62, 0.0) for c in default_col),
        "accent_color": tuple(min(c * 1.15 + 0.02, 1.0) for c in default_col),
        "rough_surface": float(np.clip(default_rough * 0.85, 0.01, 0.99)),
        "rough_crevice": float(np.clip(default_rough * 1.15 + 0.04, 0.02, 0.99)),
        "metal_min": default_metal,
        "metal_max": default_metal,
        "metal_in_crevice": False,
        "has_emission": False,
        "emission_color": (0.0, 0.0, 0.0),
        "emission_peak": 0.0,
        "emission_in_crevice": True,
        "height_span": 0.5,
    }
    if not maps:
        return stats

    albedo = maps.get("albedo")
    height = maps.get("height")
    rough = maps.get("roughness")
    metal = maps.get("metallic")
    emission = maps.get("emission")

    h_field = None
    if height is not None:
        h_arr = np.asarray(height, dtype=np.float64)
        h_field = h_arr[..., 0] if h_arr.ndim == 3 else h_arr
        stats["height_span"] = float(np.percentile(h_field, 95) - np.percentile(h_field, 5))

    low_mask = None
    high_mask = None
    if h_field is not None and stats["height_span"] > 0.02:
        q_lo = float(np.percentile(h_field, 18))
        q_hi = float(np.percentile(h_field, 75))
        low_mask = h_field <= q_lo
        high_mask = h_field >= q_hi

    if albedo is not None:
        rgb = np.asarray(albedo, dtype=np.float64)[..., :3]
        if low_mask is not None and np.any(low_mask) and np.any(high_mask):
            crev = np.median(rgb[low_mask], axis=0)
            surf = np.median(rgb[high_mask], axis=0)
            accent = np.percentile(rgb, 90, axis=(0, 1))
        else:
            lum = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
            order = np.argsort(lum.ravel())
            flat = rgb.reshape(-1, 3)
            n = flat.shape[0]
            crev = np.median(flat[order[: max(n // 5, 1)]], axis=0)
            surf = np.median(flat[order[max(n // 3, 1) : max(4 * n // 5, 2)]], axis=0)
            accent = np.median(flat[order[max(4 * n // 5, 1) :]], axis=0)
        stats["surface_color"] = tuple(float(np.clip(c, 0.0, 1.0)) for c in surf)
        stats["crevice_color"] = tuple(float(np.clip(c, 0.0, 1.0)) for c in crev)
        stats["accent_color"] = tuple(float(np.clip(c, 0.0, 1.0)) for c in accent)

    if rough is not None:
        r_arr = np.asarray(rough, dtype=np.float64)
        r_field = r_arr[..., 0] if r_arr.ndim == 3 else r_arr
        if low_mask is not None and np.any(low_mask) and np.any(high_mask):
            r_surf = float(np.median(r_field[high_mask]))
            r_crev = float(np.median(r_field[low_mask]))
        else:
            r_surf = float(np.percentile(r_field, 15))
            r_crev = float(np.percentile(r_field, 85))
        stats["rough_surface"] = float(np.clip(r_surf, 0.01, 0.99))
        stats["rough_crevice"] = float(np.clip(r_crev, 0.01, 0.99))

    if metal is not None:
        m_arr = np.asarray(metal, dtype=np.float64)
        m_field = m_arr[..., 0] if m_arr.ndim == 3 else m_arr
        stats["metal_min"] = float(np.clip(m_field.min(), 0.0, 1.0))
        stats["metal_max"] = float(np.clip(m_field.max(), 0.0, 1.0))
        if low_mask is not None and np.any(low_mask) and np.any(high_mask):
            stats["metal_in_crevice"] = float(np.mean(m_field[low_mask])) > float(np.mean(m_field[high_mask]))

    if emission is not None:
        e_arr = np.asarray(emission, dtype=np.float64)[..., :3]
        e_mag = np.max(e_arr, axis=-1)
        peak = float(np.percentile(e_mag, 98))
        if peak > 0.02:
            stats["has_emission"] = True
            stats["emission_peak"] = float(np.clip(peak, 0.0, 1.0))
            hot = e_mag >= max(peak * 0.5, 0.02)
            if np.any(hot):
                stats["emission_color"] = tuple(float(np.clip(c, 0.0, 1.0)) for c in np.mean(e_arr[hot], axis=0))
            if low_mask is not None and np.any(low_mask) and np.any(high_mask):
                stats["emission_in_crevice"] = float(np.mean(e_mag[low_mask])) >= float(np.mean(e_mag[high_mask]))

    return stats


def _build_archetype_signals(
    tree,
    archetype: str,
    vec_socket,
    *,
    scale: float,
    detail: float,
    roughness: float,
    preset: str | None = None,
    material_name: str = "",
):
    """Build preset-specific procedural pattern sockets.

    Returns ``(feature_mask, detail_var, height_socket, extra_meta)``.
    """
    s = max(float(scale), 0.1)
    d = max(float(detail), 1.0)
    r = float(np.clip(roughness, 0.05, 0.95))
    extra: dict[str, Any] = {}

    if archetype == "masonry_tile":
        brick = _node(tree, "ShaderNodeTexBrick", -900, 320)
        brick.inputs["Scale"].default_value = 4.5 * s
        brick.inputs["Mortar Size"].default_value = 0.028
        brick.inputs["Mortar Smooth"].default_value = 0.15
        brick.inputs["Color1"].default_value = (0.95, 0.95, 0.95, 1.0)
        brick.inputs["Color2"].default_value = (0.65, 0.65, 0.65, 1.0)
        brick.inputs["Mortar"].default_value = (0.05, 0.05, 0.05, 1.0)
        tree.links.new(vec_socket, brick.inputs["Vector"])

        surf_noise = _node(tree, "ShaderNodeTexNoise", -900, 40)
        surf_noise.noise_type = "FBM"
        surf_noise.inputs["Scale"].default_value = 10.0 * s
        surf_noise.inputs["Detail"].default_value = d
        surf_noise.inputs["Roughness"].default_value = r
        tree.links.new(vec_socket, surf_noise.inputs["Vector"])

        micro = _node(tree, "ShaderNodeTexNoise", -900, -220)
        micro.noise_type = "MULTIFRACTAL"
        micro.inputs["Scale"].default_value = 28.0 * s
        micro.inputs["Detail"].default_value = min(d + 2.0, 15.0)
        tree.links.new(vec_socket, micro.inputs["Vector"])

        feature_mask = _out(brick, "Fac")
        body_height = _mix_float(tree, -640, 120, None, _out(surf_noise, "Fac"), _out(micro, "Fac"), factor=0.35)
        height_socket = _mix_float(tree, -440, 120, feature_mask, body_height, 0.08)
        detail_var = _mix_float(tree, -640, -100, None, _out(brick, "Color"), _out(surf_noise, "Fac"), factor=0.55)
        return feature_mask, detail_var, height_socket, extra

    if archetype == "cracks_veins":
        warp_noise = _node(tree, "ShaderNodeTexNoise", -1140, 260)
        warp_noise.noise_type = "FBM"
        warp_noise.inputs["Scale"].default_value = 5.0 * s
        warp_noise.inputs["Detail"].default_value = d
        tree.links.new(vec_socket, warp_noise.inputs["Vector"])

        warp_scale = _node(tree, "ShaderNodeVectorMath", -960, 120)
        warp_scale.operation = "SCALE"
        warp_scale.inputs["Scale"].default_value = 0.16
        tree.links.new(_out(warp_noise, "Color"), warp_scale.inputs[0])

        warped = _node(tree, "ShaderNodeVectorMath", -820, 260)
        warped.operation = "ADD"
        tree.links.new(vec_socket, warped.inputs[0])
        tree.links.new(warp_scale.outputs["Vector"], warped.inputs[1])

        vor = _node(tree, "ShaderNodeTexVoronoi", -660, 280)
        vor.feature = "DISTANCE_TO_EDGE"
        vor.inputs["Scale"].default_value = 6.5 * s
        tree.links.new(warped.outputs["Vector"], vor.inputs["Vector"])

        crack_mask = _map_range(tree, -460, 280, _out(vor, "Distance"), 0.0, 0.065, 1.0, 0.0)

        body = _node(tree, "ShaderNodeTexNoise", -660, -40)
        body.noise_type = "MULTIFRACTAL"
        body.inputs["Scale"].default_value = 12.0 * s
        body.inputs["Detail"].default_value = d
        body.inputs["Roughness"].default_value = r
        tree.links.new(vec_socket, body.inputs["Vector"])

        height_socket = _mix_float(tree, -280, 100, crack_mask, _out(body, "Fac"), 0.04)
        extra["crack_mask"] = crack_mask
        return crack_mask, _out(body, "Fac"), height_socket, extra

    if archetype == "wood_grain":
        stretch = _node(tree, "ShaderNodeMapping", -1140, 260)
        stretch.inputs["Scale"].default_value = (1.0, 5.5, 1.0)
        tree.links.new(vec_socket, stretch.inputs["Vector"])

        wave = _node(tree, "ShaderNodeTexWave", -900, 300)
        wave.wave_type = "RINGS"
        wave.rings_direction = "Y"
        wave.inputs["Scale"].default_value = 3.2 * s
        wave.inputs["Distortion"].default_value = 7.5
        wave.inputs["Detail"].default_value = d
        wave.inputs["Detail Scale"].default_value = 2.0
        tree.links.new(stretch.outputs["Vector"], wave.inputs["Vector"])

        gabor = _node(tree, "ShaderNodeTexGabor", -900, 20)
        gabor.gabor_type = "2D"
        gabor.inputs["Scale"].default_value = 16.0 * s
        gabor.inputs["Frequency"].default_value = 4.0
        gabor.inputs["Anisotropy"].default_value = 0.88
        tree.links.new(stretch.outputs["Vector"], gabor.inputs["Vector"])

        knot_noise = _node(tree, "ShaderNodeTexNoise", -900, -240)
        knot_noise.inputs["Scale"].default_value = 3.0 * s
        knot_noise.inputs["Detail"].default_value = 5.0
        tree.links.new(vec_socket, knot_noise.inputs["Vector"])

        feature_mask = _map_range(tree, -640, 280, _out(wave, "Fac"), 0.15, 0.85, 1.0, 0.0)
        detail_var = _mix_float(tree, -640, 20, None, _out(gabor, "Value"), _out(knot_noise, "Fac"), factor=0.4)
        height_socket = _mix_float(tree, -420, 120, None, _out(wave, "Fac"), _out(gabor, "Value"), factor=0.35)
        return feature_mask, detail_var, height_socket, extra

    if archetype == "anisotropic_machined":
        radial = _is_radial_machined(preset, material_name)
        extra["anisotropic"] = 0.65 if radial else 0.55
        if radial:
            rt = _node(tree, "ShaderNodeRadialTiling", -1100, 280)
            rt.inputs["Sides"].default_value = 24.0
            rt.inputs["Roundness"].default_value = 0.5
            tree.links.new(vec_socket, rt.inputs["Vector"])

            rings = _node(tree, "ShaderNodeTexWave", -840, 280)
            rings.wave_type = "RINGS"
            rings.rings_direction = "Z"
            rings.inputs["Scale"].default_value = 26.0 * s
            rings.inputs["Distortion"].default_value = 0.8
            rings.inputs["Detail"].default_value = 4.0
            tree.links.new(vec_socket, rings.inputs["Vector"])

            gabor = _node(tree, "ShaderNodeTexGabor", -840, 0)
            gabor.gabor_type = "2D"
            gabor.inputs["Scale"].default_value = 28.0 * s
            gabor.inputs["Frequency"].default_value = 5.0
            gabor.inputs["Anisotropy"].default_value = 0.85
            tree.links.new(_out(rt, "Segment Coordinates"), gabor.inputs["Vector"])

            micro = _node(tree, "ShaderNodeTexNoise", -840, -240)
            micro.noise_type = "FBM"
            micro.inputs["Scale"].default_value = 24.0 * s
            micro.inputs["Detail"].default_value = min(d, 6.0)
            tree.links.new(vec_socket, micro.inputs["Vector"])

            feature_mask = _mix_float(tree, -580, 180, None, _out(rings, "Fac"), _out(gabor, "Value"), factor=0.35)
            detail_var = _mix_float(tree, -580, -80, None, _out(rt, "Segment ID"), _out(micro, "Fac"), factor=0.35)
            return feature_mask, detail_var, feature_mask, extra

        gabor = _node(tree, "ShaderNodeTexGabor", -900, 280)
        gabor.gabor_type = "3D"
        gabor.inputs["Scale"].default_value = 34.0 * s
        gabor.inputs["Frequency"].default_value = 5.5
        gabor.inputs["Anisotropy"].default_value = 0.92
        tree.links.new(vec_socket, gabor.inputs["Vector"])

        fine_noise = _node(tree, "ShaderNodeTexNoise", -900, 0)
        fine_noise.noise_type = "FBM"
        fine_noise.inputs["Scale"].default_value = 18.0 * s
        fine_noise.inputs["Detail"].default_value = d
        tree.links.new(vec_socket, fine_noise.inputs["Vector"])

        feature_mask = _map_range(tree, -640, 240, _out(gabor, "Value"), 0.25, 0.75, 0.0, 1.0)
        height_socket = _mix_float(tree, -440, 120, None, _out(gabor, "Value"), _out(fine_noise, "Fac"), factor=0.25)
        return feature_mask, _out(fine_noise, "Fac"), height_socket, extra

    if archetype == "banded_mineral":
        ridged = _node(tree, "ShaderNodeTexNoise", -1040, 280)
        ridged.noise_type = "RIDGED_MULTIFRACTAL"
        ridged.inputs["Scale"].default_value = 4.2 * s
        ridged.inputs["Detail"].default_value = d
        ridged.inputs["Roughness"].default_value = r
        tree.links.new(vec_socket, ridged.inputs["Vector"])

        wave = _node(tree, "ShaderNodeTexWave", -800, 280)
        wave.wave_type = "BANDS"
        wave.bands_direction = "DIAGONAL"
        wave.inputs["Scale"].default_value = 3.5 * s
        wave.inputs["Distortion"].default_value = 6.0
        wave.inputs["Detail"].default_value = d
        tree.links.new(vec_socket, wave.inputs["Vector"])

        flecks = _node(tree, "ShaderNodeTexVoronoi", -800, -20)
        flecks.feature = "F1"
        flecks.inputs["Scale"].default_value = 14.0 * s
        tree.links.new(vec_socket, flecks.inputs["Vector"])

        vein_mask = _mix_float(tree, -560, 220, None, _out(wave, "Fac"), _out(ridged, "Fac"), factor=0.5)
        height_socket = _mix_float(tree, -380, 100, None, vein_mask, _out(flecks, "Distance"), factor=0.22)
        return vein_mask, _out(flecks, "Distance"), height_socket, extra

    if archetype == "woven_cloth":
        warp = _node(tree, "ShaderNodeTexWave", -920, 320)
        warp.wave_type = "BANDS"
        warp.bands_direction = "X"
        warp.inputs["Scale"].default_value = 28.0 * s
        warp.inputs["Distortion"].default_value = 0.4
        tree.links.new(vec_socket, warp.inputs["Vector"])

        weft = _node(tree, "ShaderNodeTexWave", -920, 80)
        weft.wave_type = "BANDS"
        weft.bands_direction = "Y"
        weft.inputs["Scale"].default_value = 28.0 * s
        weft.inputs["Distortion"].default_value = 0.4
        tree.links.new(vec_socket, weft.inputs["Vector"])

        gabor = _node(tree, "ShaderNodeTexGabor", -920, -160)
        gabor.gabor_type = "2D"
        gabor.inputs["Scale"].default_value = 42.0 * s
        gabor.inputs["Frequency"].default_value = 3.5
        gabor.inputs["Anisotropy"].default_value = 0.72
        tree.links.new(vec_socket, gabor.inputs["Vector"])

        slub = _node(tree, "ShaderNodeTexNoise", -920, -380)
        slub.inputs["Scale"].default_value = 6.0 * s
        slub.inputs["Detail"].default_value = 5.0
        tree.links.new(vec_socket, slub.inputs["Vector"])

        weave = _mix_float(tree, -640, 200, None, _out(warp, "Fac"), _out(weft, "Fac"), factor=0.5)
        feature_mask = _map_range(tree, -440, 200, weave, 0.2, 0.8, 1.0, 0.0)
        height_socket = _mix_float(tree, -440, -20, None, weave, _out(gabor, "Value"), factor=0.25)
        return feature_mask, _out(slub, "Fac"), height_socket, extra

    if archetype == "cellular_organic":
        cells = _node(tree, "ShaderNodeTexVoronoi", -900, 300)
        cells.feature = "SMOOTH_F1"
        cells.inputs["Scale"].default_value = 11.0 * s
        cells.inputs["Smoothness"].default_value = 0.25
        tree.links.new(vec_socket, cells.inputs["Vector"])

        edges = _node(tree, "ShaderNodeTexVoronoi", -900, 20)
        edges.feature = "DISTANCE_TO_EDGE"
        edges.inputs["Scale"].default_value = 11.0 * s
        tree.links.new(vec_socket, edges.inputs["Vector"])

        organic = _node(tree, "ShaderNodeTexNoise", -900, -240)
        organic.noise_type = "MULTIFRACTAL"
        organic.inputs["Scale"].default_value = 14.0 * s
        organic.inputs["Detail"].default_value = d
        organic.inputs["Roughness"].default_value = r
        tree.links.new(vec_socket, organic.inputs["Vector"])

        feature_mask = _map_range(tree, -620, 120, _out(edges, "Distance"), 0.0, 0.14, 1.0, 0.0)
        dome = _map_range(tree, -620, 300, _out(cells, "Distance"), 0.0, 0.85, 1.0, 0.15)
        height_socket = _mix_float(tree, -400, 160, None, dome, _out(organic, "Fac"), factor=0.25)
        return feature_mask, _out(organic, "Fac"), height_socket, extra

    if archetype == "smooth_optical":
        ripple = _node(tree, "ShaderNodeTexNoise", -900, 220)
        ripple.noise_type = "FBM"
        ripple.inputs["Scale"].default_value = 6.0 * s
        ripple.inputs["Detail"].default_value = min(d, 4.0)
        ripple.inputs["Roughness"].default_value = 0.35
        tree.links.new(vec_socket, ripple.inputs["Vector"])

        micro = _node(tree, "ShaderNodeTexNoise", -900, -60)
        micro.noise_type = "FBM"
        micro.inputs["Scale"].default_value = 24.0 * s
        micro.inputs["Detail"].default_value = 3.0
        tree.links.new(vec_socket, micro.inputs["Vector"])

        feature_mask = _map_range(tree, -620, 160, _out(ripple, "Fac"), 0.3, 0.7, 0.0, 1.0)
        height_socket = _mix_float(tree, -420, 80, None, _out(ripple, "Fac"), _out(micro, "Fac"), factor=0.3)
        extra["bump_strength"] = 0.06
        return feature_mask, _out(micro, "Fac"), height_socket, extra

    # Default: weathering_earth (multi-scale FBM + Multifractal + Voronoi pores + Bevel)
    macro = _node(tree, "ShaderNodeTexNoise", -920, 320)
    macro.noise_type = "FBM"
    macro.inputs["Scale"].default_value = 5.5 * s
    macro.inputs["Detail"].default_value = d
    macro.inputs["Roughness"].default_value = r
    tree.links.new(vec_socket, macro.inputs["Vector"])

    grit = _node(tree, "ShaderNodeTexNoise", -920, 40)
    grit.noise_type = "MULTIFRACTAL"
    grit.inputs["Scale"].default_value = 20.0 * s
    grit.inputs["Detail"].default_value = min(d + 2.0, 15.0)
    grit.inputs["Roughness"].default_value = min(r + 0.12, 0.95)
    tree.links.new(vec_socket, grit.inputs["Vector"])

    pores = _node(tree, "ShaderNodeTexVoronoi", -920, -240)
    pores.feature = "F1"
    pores.inputs["Scale"].default_value = 16.0 * s
    tree.links.new(vec_socket, pores.inputs["Vector"])

    feature_mask = _mix_float(tree, -620, 160, None, _out(macro, "Fac"), _out(pores, "Distance"), factor=0.35)
    height_socket = _mix_float(tree, -420, 120, None, _out(grit, "Fac"), feature_mask, factor=0.5)
    extra["use_bevel"] = True
    return feature_mask, _out(macro, "Fac"), height_socket, extra


def _drop_unused_images(tree) -> None:
    """Remove baked image nodes that no longer feed the live shader."""
    changed = True
    while changed:
        changed = False
        for node in list(tree.nodes):
            if node.bl_idname not in {"ShaderNodeTexImage", "ShaderNodeNormalMap"}:
                continue
            if any(socket.is_linked for socket in node.outputs):
                continue
            tree.nodes.remove(node)
            changed = True


def _wire_wear(tree, feature_mask, ao):
    geom = _node(tree, "ShaderNodeNewGeometry", -1140, -520)
    sep = _node(tree, "ShaderNodeSeparateXYZ", -920, -560)
    tree.links.new(geom.outputs["Normal"], sep.inputs["Vector"])

    edge_mask = _map_range(tree, -720, -480, geom.outputs["Pointiness"], 0.46, 0.56, 0.0, 1.0)
    up_mask = _map_range(tree, -720, -640, sep.outputs["Z"], 0.15, 0.85, 0.0, 1.0)
    ao_crev = _map_range(tree, -420, -340, ao.outputs["AO"], 0.25, 0.95, 1.0, 0.0)

    wear_blend = _mix_float(tree, -460, -540, None, edge_mask, up_mask, factor=0.45)
    wear_total = _mix_float(tree, -260, -460, None, wear_blend, ao_crev, factor=0.5)
    return _mix_float(tree, -160, -280, None, feature_mask, wear_total, factor=0.55)


def promote_procedural(
    material,
    seed: int,
    *,
    wear: bool = False,
    tint=None,
    scale: float = 1.0,
    detail: float = 8.0,
    roughness: float = 0.5,
    preset: str | None = None,
    family: str | None = None,
    maps: dict[str, Any] | None = None,
    archetype: str | None = None,
) -> None:
    """Drive the Principled BSDF from preset-calibrated Cycles procedural nodes.

    Image textures may still be baked later for glTF/USDZ. The live material
    stays resolution-independent and preserves optical, coat, sheen, subsurface,
    alpha, and volume settings.
    """
    tree = material.node_tree
    if tree is None:
        return
    shader = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if shader is None:
        return

    stats = _extract_map_stats(maps, shader, tint=tint)
    chosen_archetype = archetype or select_archetype(preset, family=family, material_name=material.name)

    metallic_was_linked = bool(shader.inputs["Metallic"].links)
    emission_was_linked = "Emission Color" in shader.inputs and bool(shader.inputs["Emission Color"].links)

    sockets_to_clear = ["Base Color", "Roughness", "Metallic", "Normal"]
    if emission_was_linked or stats["has_emission"]:
        sockets_to_clear.append("Emission Color")
    for socket_name in sockets_to_clear:
        socket = shader.inputs.get(socket_name)
        if socket is None:
            continue
        for link in list(socket.links):
            tree.links.remove(link)
    _drop_unused_images(tree)

    coord = _node(tree, "ShaderNodeTexCoord", -1580, 120)
    mapping = _node(tree, "ShaderNodeMapping", -1360, 120)
    offset = float(seed % 97) * 0.137
    mapping.inputs["Location"].default_value = (offset, offset * 0.71, offset * 0.43)
    tree.links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    feature_mask, detail_var, height_socket, extra = _build_archetype_signals(
        tree,
        chosen_archetype,
        mapping.outputs["Vector"],
        scale=scale,
        detail=detail,
        roughness=roughness,
        preset=preset,
        material_name=material.name,
    )

    ao = _node(tree, "ShaderNodeAmbientOcclusion", -620, -340)
    ao.samples = 8
    ao.inputs["Distance"].default_value = 0.25

    effective_mask = _wire_wear(tree, feature_mask, ao) if wear else feature_mask

    body_col = _mix_rgba(tree, -260, 260, detail_var, stats["surface_color"], stats["accent_color"])
    albedo_col = _mix_rgba(tree, -80, 240, effective_mask, body_col, stats["crevice_color"])
    if tint is not None and maps is None:
        albedo_col = _mix_rgba(tree, 0, 240, None, albedo_col, (float(tint[0]), float(tint[1]), float(tint[2])), blend_type="MULTIPLY")
        _in(albedo_col.node, "Factor_Float").default_value = 0.85

    ao_darken = _map_range(tree, -260, -220, ao.outputs["AO"], 0.0, 1.0, 0.72, 1.0)
    final_col = _mix_rgba(tree, 80, 220, ao_darken, stats["crevice_color"], albedo_col)
    tree.links.new(final_col, shader.inputs["Base Color"])

    rough_sock = _mix_float(tree, 60, -20, effective_mask, stats["rough_surface"], stats["rough_crevice"])
    tree.links.new(rough_sock, shader.inputs["Roughness"])

    m_min = stats["metal_min"]
    m_max = stats["metal_max"]
    shader.inputs["Metallic"].default_value = float(np.clip(m_max, 0.0, 1.0))
    if m_max - m_min > 0.05:
        if stats["metal_in_crevice"]:
            metal_sock = _mix_float(tree, 60, -180, effective_mask, m_min, m_max)
        else:
            metal_sock = _mix_float(tree, 60, -180, effective_mask, m_max, m_min)
        tree.links.new(metal_sock, shader.inputs["Metallic"])
    elif metallic_was_linked and m_max < 0.5:
        # Preserve linked Metallic socket contract while keeping physical value at m_min..m_max (e.g. 0.0 for dielectrics).
        metal_sock = _mix_float(tree, 60, -180, effective_mask, m_min, m_max)
        tree.links.new(metal_sock, shader.inputs["Metallic"])

    if "anisotropic" in extra and "Anisotropic" in shader.inputs and float(shader.inputs["Anisotropic"].default_value) <= 0.01:
        shader.inputs["Anisotropic"].default_value = float(extra["anisotropic"])

    if stats["has_emission"] and "Emission Color" in shader.inputs:
        em_mask = effective_mask if stats["emission_in_crevice"] else _map_range(tree, -160, -360, effective_mask, 0.0, 1.0, 1.0, 0.0)
        if chosen_archetype == "cracks_veins" and "lava" in (preset or material.name).lower():
            bb = _node(tree, "ShaderNodeBlackbody", -80, -360)
            bb.inputs["Temperature"].default_value = 1850.0
            em_col = _mix_rgba(tree, 80, -340, em_mask, (0.0, 0.0, 0.0), bb.outputs["Color"])
        else:
            em_col = _mix_rgba(tree, 80, -340, em_mask, (0.0, 0.0, 0.0), stats["emission_color"])
        tree.links.new(em_col, shader.inputs["Emission Color"])
        if "Emission Strength" in shader.inputs and float(shader.inputs["Emission Strength"].default_value) <= 0.01:
            shader.inputs["Emission Strength"].default_value = max(float(stats["emission_peak"]) * 2.5, 1.0)

    bump = _node(tree, "ShaderNodeBump", 80, -500)
    bump.inputs["Strength"].default_value = float(extra.get("bump_strength", 0.32 if chosen_archetype != "smooth_optical" else 0.06))
    bump.inputs["Distance"].default_value = 0.015 if chosen_archetype != "smooth_optical" else 0.004
    tree.links.new(height_socket, bump.inputs["Height"])
    if extra.get("use_bevel"):
        bevel = _node(tree, "ShaderNodeBevel", -120, -540)
        bevel.samples = 4
        bevel.inputs["Radius"].default_value = 0.008
        tree.links.new(bevel.outputs["Normal"], bump.inputs["Normal"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])


_DISPLACEMENT_MODES = ("BUMP", "BOTH", "DISPLACEMENT")


def resolve_displacement_mode(displacement_mode: str | None) -> str | None:
    if displacement_mode is None:
        return None
    if not isinstance(displacement_mode, str) or displacement_mode.upper() not in _DISPLACEMENT_MODES:
        raise ValueError(f"displacement_mode must be one of {list(_DISPLACEMENT_MODES)}")
    return displacement_mode.upper()


def apply_coordinate_mode(
    material,
    target,
    coordinates: str | None = None,
    *,
    default_uv: bool = False,
) -> str:
    """Switch procedural TexCoord links between UV and OBJECT and adapt 3D-only nodes."""
    if coordinates is not None:
        if not isinstance(coordinates, str) or coordinates.strip().upper() not in {"UV", "OBJECT"}:
            raise ValueError("coordinates must be 'UV' or 'OBJECT'")
        mode = coordinates.strip().upper()
    elif default_uv:
        has_uv = (
            target is not None
            and getattr(target, "type", None) == "MESH"
            and bool(getattr(target.data, "uv_layers", None))
        )
        mode = "UV" if has_uv else "OBJECT"
    else:
        mode = "OBJECT"

    tree = material.node_tree
    if tree is None:
        return mode
    if mode == "UV":
        for node in tree.nodes:
            if node.bl_idname == "ShaderNodeTexCoord":
                obj_out = node.outputs.get("Object")
                uv_out = node.outputs.get("UV")
                if obj_out is not None and uv_out is not None:
                    for link in list(obj_out.links):
                        to_sock = link.to_socket
                        tree.links.remove(link)
                        tree.links.new(uv_out, to_sock)
            elif node.bl_idname == "ShaderNodeTexWave":
                if getattr(node, "bands_direction", None) == "Z":
                    node.bands_direction = "Y"
                if getattr(node, "rings_direction", None) == "Z":
                    node.rings_direction = "SPHERICAL"
            elif node.bl_idname == "ShaderNodeTexVoronoi":
                if getattr(node, "voronoi_dimensions", None) == "3D":
                    node.voronoi_dimensions = "2D"
                    rand_in = node.inputs.get("Randomness")
                    if rand_in is not None and not rand_in.is_linked and float(rand_in.default_value) < 0.2:
                        rand_in.default_value = 0.55
    else:
        for node in tree.nodes:
            if node.bl_idname == "ShaderNodeTexCoord":
                uv_out = node.outputs.get("UV")
                obj_out = node.outputs.get("Object")
                if uv_out is not None and obj_out is not None:
                    for link in list(uv_out.links):
                        to_sock = link.to_socket
                        tree.links.remove(link)
                        tree.links.new(obj_out, to_sock)
    return mode


def apply_displacement(
    material,
    module: str,
    displacement_scale=None,
    *,
    midlevel: float = 0.5,
    height_path: str | None = None,
    displacement_mode: str | None = None,
) -> float:
    """Wire a procedural or baked height field into Material Output Displacement."""
    if module not in DISPLACEMENT_SCALE:
        raise ValueError(f"module {module!r} has no calibrated displacement scale")
    scale = DISPLACEMENT_SCALE[module] if displacement_scale is None else check_displacement_scale(displacement_scale)
    wire_displacement(
        material,
        scale,
        midlevel=midlevel,
        height_path=height_path,
        displacement_mode=displacement_mode,
    )
    return scale


def wire_displacement(
    material,
    scale: float,
    *,
    midlevel: float = 0.5,
    height_path: str | None = None,
    displacement_mode: str | None = None,
) -> None:
    """Connect height through ShaderNodeDisplacement. Scale 0 or BUMP mode disables geometric displacement."""
    import blinder

    scale = check_displacement_scale(scale)
    mode = resolve_displacement_mode(displacement_mode)
    tree = material.node_tree
    output = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
    for link in list(output.inputs["Displacement"].links):
        tree.links.remove(link)
    if scale == 0.0 or mode == "BUMP":
        material.displacement_method = "BUMP"
        return

    material.displacement_method = mode if mode in ("BOTH", "DISPLACEMENT") else "BOTH"
    if height_path:
        image = tree.nodes.new("ShaderNodeTexImage")
        image.image = blinder.data.images.load(height_path)
        image.image.colorspace_settings.name = "Non-Color"
        height_socket = image.outputs["Color"]
    else:
        height_socket = _procedural_height(tree)

    displacement = tree.nodes.new("ShaderNodeDisplacement")
    displacement.inputs["Midlevel"].default_value = float(midlevel)
    displacement.inputs["Scale"].default_value = float(scale)
    tree.links.new(height_socket, displacement.inputs["Height"])
    tree.links.new(displacement.outputs["Displacement"], output.inputs["Displacement"])


def _procedural_height(tree):
    # Prefer the calibrated archetype height socket wired into ShaderNodeBump.
    bump = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeBump"), None)
    if bump is not None and bump.inputs["Height"].is_linked:
        return bump.inputs["Height"].links[0].from_socket

    sources = []
    for bl_idname, out_id in (
        ("ShaderNodeTexVoronoi", "Distance"),
        ("ShaderNodeTexBrick", "Fac"),
        ("ShaderNodeTexNoise", "Fac"),
        ("ShaderNodeTexWave", "Fac"),
        ("ShaderNodeTexGabor", "Value"),
    ):
        node = next((n for n in tree.nodes if n.bl_idname == bl_idname), None)
        if node is not None:
            sources.append(_out(node, out_id))
    if not sources:
        raise ValueError("procedural height needs a noise, voronoi, wave, brick, or gabor node")
    height = sources[0]
    for source in sources[1:]:
        height = _mix_float(tree, 0, 0, None, height, source, factor=0.5)
    return height


def _gltf_output_group():
    import blinder

    name = "glTF Material Output"
    group = blinder.data.node_groups.get(name)
    if group is None:
        group = blinder.data.node_groups.new(name, "ShaderNodeTree")
        group.interface.new_socket("Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    return group


def baked_material(name: str, paths: dict, source=None):
    """Build a temporary image-texture material used for glTF/USD export."""
    import blinder

    material = blinder.data.materials.new(name)
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    albedo = None
    if "albedo" in paths:
        albedo = tree.nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(paths["albedo"])
        tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    if "roughness" in paths:
        rough = tree.nodes.new("ShaderNodeTexImage")
        rough.image = blinder.data.images.load(paths["roughness"])
        rough.image.colorspace_settings.name = "Non-Color"
        tree.links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    if "metallic" in paths:
        metal = tree.nodes.new("ShaderNodeTexImage")
        metal.image = blinder.data.images.load(paths["metallic"])
        metal.image.colorspace_settings.name = "Non-Color"
        tree.links.new(metal.outputs["Color"], shader.inputs["Metallic"])
    if "normal" in paths:
        normal = tree.nodes.new("ShaderNodeTexImage")
        normal.image = blinder.data.images.load(paths["normal"])
        normal.image.colorspace_settings.name = "Non-Color"
        normal_map = tree.nodes.new("ShaderNodeNormalMap")
        tree.links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    if "emission" in paths and "Emission Color" in shader.inputs:
        em_tex = tree.nodes.new("ShaderNodeTexImage")
        em_tex.image = blinder.data.images.load(paths["emission"])
        tree.links.new(em_tex.outputs["Color"], shader.inputs["Emission Color"])
        if "Emission Strength" in shader.inputs and float(shader.inputs["Emission Strength"].default_value) <= 0.0:
            shader.inputs["Emission Strength"].default_value = 1.0

    ao_path = paths.get("ao") or paths.get("occlusion")
    if ao_path:
        ao_tex = tree.nodes.new("ShaderNodeTexImage")
        ao_tex.name = "Occlusion"
        ao_tex.label = "Occlusion"
        ao_tex.image = blinder.data.images.load(ao_path)
        ao_tex.image.colorspace_settings.name = "Non-Color"
        gltf_out = tree.nodes.new("ShaderNodeGroup")
        gltf_out.node_tree = _gltf_output_group()
        gltf_out.name = "glTF Material Output"
        gltf_out.label = "glTF Material Output"
        if "Occlusion" in gltf_out.inputs:
            tree.links.new(ao_tex.outputs["Color"], gltf_out.inputs["Occlusion"])

    alpha_path = paths.get("alpha") or paths.get("opacity")
    if alpha_path and "Alpha" in shader.inputs:
        alpha_tex = tree.nodes.new("ShaderNodeTexImage")
        alpha_tex.image = blinder.data.images.load(alpha_path)
        alpha_tex.image.colorspace_settings.name = "Non-Color"
        tree.links.new(alpha_tex.outputs["Color"], shader.inputs["Alpha"])

    if source is not None:
        src = next(node for node in source.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
        for socket in src.inputs:
            if socket.name not in shader.inputs or shader.inputs[socket.name].links:
                continue
            try:
                shader.inputs[socket.name].default_value = socket.default_value
            except Exception:
                pass
        if "emission" in paths and "Emission Strength" in shader.inputs:
            if float(shader.inputs["Emission Strength"].default_value) <= 0.0:
                shader.inputs["Emission Strength"].default_value = 1.0
        if src.inputs["Alpha"].links and albedo is not None and not shader.inputs["Alpha"].links:
            clip = tree.nodes.new("ShaderNodeMath")
            clip.operation = "GREATER_THAN"
            clip.inputs[1].default_value = 0.5
            tree.links.new(albedo.outputs["Alpha"], clip.inputs[0])
            tree.links.new(clip.outputs["Value"], shader.inputs["Alpha"])

        for node in source.node_tree.nodes:
            if node.bl_idname == "ShaderNodeGroup" and node.name == "glTF Material Output":
                existing = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeGroup" and n.name == "glTF Material Output"), None)
                group = existing or tree.nodes.new("ShaderNodeGroup")
                if existing is None:
                    group.node_tree = node.node_tree
                    group.name = node.name
                    group.label = node.label
                for socket in node.inputs:
                    if socket.name in group.inputs and not socket.is_linked and not group.inputs[socket.name].is_linked:
                        try:
                            group.inputs[socket.name].default_value = socket.default_value
                        except Exception:
                            pass

        if source.node_tree.nodes and any(link.to_socket.name == "Volume" for link in source.node_tree.links):
            absorb = next((node for node in source.node_tree.nodes if node.bl_idname == "ShaderNodeVolumeAbsorption"), None)
            if absorb is not None:
                from blinder.material_publish import wire_volume

                color = absorb.inputs["Color"].default_value
                density = float(absorb.inputs["Density"].default_value) or 1.0
                scatter = any(node.bl_idname == "ShaderNodeVolumeScatter" for node in source.node_tree.nodes)
                wire_volume(tree, output, color, 1.0 / density, scatter=scatter)

        source_disp = next((node for node in source.node_tree.nodes if node.bl_idname == "ShaderNodeDisplacement"), None)
        if source_disp is not None and "height" in paths:
            material.displacement_method = getattr(source, "displacement_method", "BOTH")
            height = tree.nodes.new("ShaderNodeTexImage")
            height.image = blinder.data.images.load(paths["height"])
            height.image.colorspace_settings.name = "Non-Color"
            displacement = tree.nodes.new("ShaderNodeDisplacement")
            displacement.inputs["Midlevel"].default_value = source_disp.inputs["Midlevel"].default_value
            displacement.inputs["Scale"].default_value = source_disp.inputs["Scale"].default_value
            tree.links.new(height.outputs["Color"], displacement.inputs["Height"])
            tree.links.new(displacement.outputs["Displacement"], output.inputs["Displacement"])

    return material


def write_maps(root: Path, preset: str, maps: dict[str, Any], write_png, *, bit_depth: int = 8) -> dict[str, str]:
    """Write generated map arrays under root and return their paths."""
    from blinder.material_common import write_png_16

    written = {}
    for key, array in maps.items():
        path = root / f"{preset}_{key}.png"
        if bit_depth == 16 and key in ("height", "normal"):
            write_png_16(path, array)
        else:
            write_png(path, array)
        written[key] = str(path)
    return written
