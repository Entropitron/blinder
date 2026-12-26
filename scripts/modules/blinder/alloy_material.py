# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Physical conductor alloy materials powered by Blender 5.3 Metallic BSDF.

Uses physically measured complex indices of refraction (n, k) across R/G/B
wavelengths with ShaderNodeBsdfMetallic (PHYSICAL_CONDUCTOR), anisotropic
Gabor/Radial micro-finishes, and portable Principled PBR maps + glTF/USD/USDZ.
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

# Physical conductor (n_rgb, k_rgb, srgb_f0, default_roughness, default_finish, default_anisotropy)
_PRESETS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float], float, str, float]] = {
    "gold_24k": ((0.18, 0.42, 1.37), (3.42, 2.35, 1.77), (0.98, 0.78, 0.34), 0.14, "mirror", 0.15),
    "silver_999": ((0.15, 0.13, 0.14), (4.10, 3.18, 2.40), (0.96, 0.95, 0.91), 0.08, "mirror", 0.10),
    "copper_pure": ((0.27, 0.92, 1.24), (3.60, 2.60, 2.38), (0.95, 0.64, 0.54), 0.20, "brushed", 0.55),
    "aluminum_6061": ((1.48, 0.96, 0.62), (7.60, 6.45, 5.45), (0.91, 0.92, 0.93), 0.26, "brushed", 0.65),
    "titanium_grade5": ((2.74, 2.50, 2.26), (3.76, 3.38, 3.04), (0.56, 0.53, 0.49), 0.30, "satin", 0.45),
    "brass_c260": ((0.44, 0.56, 1.18), (3.48, 2.56, 1.98), (0.90, 0.76, 0.40), 0.22, "turned", 0.60),
    "stainless_316l": ((2.48, 2.25, 1.96), (4.15, 3.74, 3.28), (0.68, 0.69, 0.70), 0.24, "brushed", 0.60),
    "bronze_phosphor": ((0.58, 0.74, 1.16), (3.25, 2.42, 1.96), (0.78, 0.55, 0.34), 0.32, "cast", 0.20),
    # AgX-calibrated dark/oxidized/iridescent studio alloys
    "cast_iron": ((2.10, 2.10, 2.15), (1.35, 1.35, 1.38), (0.14, 0.14, 0.15), 0.72, "cast", 0.12),
    "rose_gold": ((0.20, 0.88, 1.50), (3.72, 2.42, 1.82), (0.96, 0.54, 0.46), 0.16, "mirror", 0.18),
    "blued_steel": ((1.92, 1.52, 0.82), (2.40, 2.78, 4.18), (0.20, 0.28, 0.56), 0.22, "satin", 0.45),
    "verdigris_copper": ((0.27, 0.92, 1.24), (3.60, 2.60, 2.38), (0.58, 0.48, 0.38), 0.46, "cast", 0.22),
    "anodized_titanium": ((2.65, 2.35, 1.85), (3.65, 3.45, 3.85), (0.48, 0.44, 0.72), 0.24, "satin", 0.52),
}

_FINISHES = ("mirror", "brushed", "satin", "turned", "cast")


def catalog() -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "family": "alloy",
            "ior": list(spec[0]),
            "extinction": list(spec[1]),
            "finish": spec[4],
        }
        for name, spec in _PRESETS.items()
    ]


def create(
    output_dir: str,
    *,
    preset: str = "gold_24k",
    finish: str | None = None,
    anisotropy: float | None = None,
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
    displacement_mode: str | None = None,
) -> dict[str, Any]:
    """Generate a physical conductor alloy material with Metallic BSDF and PBR exports."""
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
    ior_rgb, ext_rgb, f0_rgb, base_rough, default_finish, default_aniso = _PRESETS[preset]
    chosen_finish = default_finish if finish is None else str(finish)
    if chosen_finish not in _FINISHES:
        raise ValueError(f"finish must be one of {list(_FINISHES)}")
    aniso = default_aniso if anisotropy is None else float(anisotropy)
    if not math.isfinite(aniso) or not 0.0 <= aniso <= 1.0:
        raise ValueError("anisotropy must be between 0 and 1")

    maps = _maps(preset, f0_rgb, base_rough, chosen_finish, resolution, seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: make_swatch_target(None, "Alloy", preset))
    material = _build_live_material(
        preset,
        ior_rgb,
        ext_rgb,
        f0_rgb,
        base_rough,
        chosen_finish,
        aniso,
        seed,
        displacement_scale,
        displacement_mode=displacement_mode,
    )
    assign(target, material)

    baked_mat = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked_mat = baked_material(f"{material.name}_Bake", paths)
        assign(target, baked_mat)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=True)
    if baked_mat is not None:
        assign(target, material)

    return {
        "ok": True,
        "preset": preset,
        "finish": chosen_finish,
        "ior": list(ior_rgb),
        "extinction": list(ext_rgb),
        "anisotropy": aniso,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _maps(
    preset: str,
    f0_rgb: tuple[float, float, float],
    base_rough: float,
    finish: str,
    resolution: int,
    seed: int,
) -> dict[str, np.ndarray]:
    fbm = periodic_fbm(resolution, cells=6, seed=seed, octaves=4)
    if finish == "brushed":
        grain = periodic_gabor(resolution, freq_u=4, freq_v=36, angle=0.0, seed=seed + 13)
        r_span, h_amp = 0.14, 0.32
    elif finish == "turned":
        yy, xx = np.mgrid[0:resolution, 0:resolution]
        u = (xx + 0.5) / resolution - 0.5
        v = (yy + 0.5) / resolution - 0.5
        rad = np.sqrt(u * u + v * v)
        grain = 0.5 + 0.5 * np.sin(rad * 48.0 * math.tau + fbm * 1.2)
        r_span, h_amp = 0.16, 0.38
    elif finish == "cast":
        grain = periodic_fbm(resolution, cells=12, seed=seed + 29, octaves=5)
        r_span, h_amp = 0.22, 0.52
    elif finish == "satin":
        grain = 0.5 * periodic_gabor(resolution, freq_u=8, freq_v=20, angle=0.3, seed=seed + 19) + 0.5 * fbm
        r_span, h_amp = 0.12, 0.24
    else:  # mirror
        grain = fbm
        r_span, h_amp = 0.05, 0.10

    f0 = np.asarray(f0_rgb, dtype=np.float64)
    tone = 0.90 + 0.16 * grain + 0.06 * (fbm - 0.5)
    rgb = np.clip(f0[None, None, :] * tone[..., None], 0.0, 1.0)
    rough = np.clip(base_rough + (grain - 0.5) * r_span + (fbm - 0.5) * 0.04, 0.02, 0.92)
    metallic = np.ones((resolution, resolution), dtype=np.float64)
    if preset == "cast_iron":
        pit = (grain < 0.32).astype(np.float64)
        rgb = np.clip(rgb * (1.0 - 0.35 * pit[..., None]), 0.05, 0.26)
        rough = np.clip(0.66 + 0.20 * pit + 0.08 * fbm, 0.58, 0.92)
        metallic = np.clip(0.88 - 0.25 * pit, 0.55, 0.92)
    elif preset == "verdigris_copper":
        patina = np.clip((fbm * 0.65 + (1.0 - grain) * 0.35 - 0.44) * 3.8, 0.0, 1.0)
        cu = np.array([0.88, 0.52, 0.36], dtype=np.float64)
        vg = np.array([0.14, 0.48, 0.40], dtype=np.float64)
        rgb = np.clip(cu[None, None, :] * (1.0 - patina[..., None]) + vg[None, None, :] * patina[..., None], 0.0, 1.0)
        metallic = np.clip(1.0 - patina, 0.0, 1.0)
        rough = np.clip(0.24 + 0.58 * patina + 0.06 * grain, 0.18, 0.90)
    elif preset == "anodized_titanium":
        shift = np.clip(fbm * 0.7 + grain * 0.3, 0.0, 1.0)
        rgb[..., 0] = np.clip(0.24 + 0.56 * np.sin(shift * math.pi), 0.0, 1.0)
        rgb[..., 1] = np.clip(0.28 + 0.48 * np.sin((shift + 0.33) * math.pi), 0.0, 1.0)
        rgb[..., 2] = np.clip(0.45 + 0.48 * np.cos(shift * math.pi * 0.8), 0.0, 1.0)
    height = np.clip(0.5 + (grain - 0.5) * h_amp, 0.0, 1.0)
    ao = height_ao(height, radius=2, strength=0.45)
    normal = periodic_normal_from_height(height, strength=1.4 if finish != "mirror" else 0.4)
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
    ior_rgb: tuple[float, float, float],
    ext_rgb: tuple[float, float, float],
    f0_rgb: tuple[float, float, float],
    base_rough: float,
    finish: str,
    aniso: float,
    seed: int,
    displacement_scale: float | None,
    *,
    displacement_mode: str | None = None,
):
    import blinder
    from blinder.material_graph import DISPLACEMENT_SCALE, _map_range, _mix_float, _node, _out, wire_displacement
    from blinder.material_publish import node_tree

    material = blinder.data.materials.new(f"Alloy_{preset}")
    tree = node_tree(material)
    tree.nodes.clear()

    output = _node(tree, "ShaderNodeOutputMaterial", 520, 0)
    bsdf = _node(tree, "ShaderNodeBsdfMetallic", 220, 0)
    if preset in {"cast_iron", "blued_steel", "anodized_titanium"}:
        bsdf.fresnel_type = "F82"
        if preset == "cast_iron":
            bsdf.inputs["Base Color"].default_value = (0.14, 0.14, 0.15, 1.0)
            bsdf.inputs["Edge Tint"].default_value = (0.18, 0.18, 0.20, 1.0)
        elif preset == "blued_steel":
            bsdf.inputs["Base Color"].default_value = (0.12, 0.18, 0.40, 1.0)
            bsdf.inputs["Edge Tint"].default_value = (0.24, 0.36, 0.82, 1.0)
    else:
        bsdf.fresnel_type = "PHYSICAL_CONDUCTOR"
        bsdf.inputs["IOR"].default_value = ior_rgb
        bsdf.inputs["Extinction"].default_value = ext_rgb
    bsdf.inputs["Anisotropy"].default_value = float(aniso)
    surface_out = bsdf.outputs["BSDF"]

    coord = _node(tree, "ShaderNodeTexCoord", -1100, 0)
    mapping = _node(tree, "ShaderNodeMapping", -900, 0)
    off = float(seed % 97) * 0.137
    mapping.inputs["Location"].default_value = (off, off * 0.71, off * 0.43)
    tree.links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    noise = _node(tree, "ShaderNodeTexNoise", -660, -200)
    noise.noise_type = "MULTIFRACTAL" if finish == "cast" else "FBM"
    noise.inputs["Scale"].default_value = 28.0 if preset == "cast_iron" else (24.0 if finish == "cast" else 16.0)
    noise.inputs["Detail"].default_value = 10.0 if preset == "cast_iron" else 8.0
    tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    if preset == "cast_iron":
        pits = _node(tree, "ShaderNodeTexVoronoi", -660, 180)
        pits.inputs["Scale"].default_value = 42.0
        tree.links.new(mapping.outputs["Vector"], pits.inputs["Vector"])
        height_sock = _mix_float(tree, -360, 60, None, _out(pits, "Distance"), _out(noise, "Fac"), factor=0.55)
    elif finish == "turned":
        rt = _node(tree, "ShaderNodeRadialTiling", -720, 200)
        rt.inputs["Sides"].default_value = 24.0
        tree.links.new(mapping.outputs["Vector"], rt.inputs["Vector"])
        gabor = _node(tree, "ShaderNodeTexGabor", -480, 200)
        gabor.gabor_type = "2D"
        gabor.inputs["Scale"].default_value = 32.0
        gabor.inputs["Anisotropy"].default_value = 0.90
        tree.links.new(_out(rt, "Segment Coordinates"), gabor.inputs["Vector"])
        height_sock = _mix_float(tree, -240, 60, None, _out(gabor, "Value"), _out(noise, "Fac"), factor=0.25)
    elif finish in ("brushed", "satin"):
        gabor = _node(tree, "ShaderNodeTexGabor", -660, 180)
        gabor.gabor_type = "3D"
        gabor.inputs["Scale"].default_value = 38.0 if finish == "brushed" else 22.0
        gabor.inputs["Anisotropy"].default_value = 0.92 if finish == "brushed" else 0.65
        tree.links.new(mapping.outputs["Vector"], gabor.inputs["Vector"])
        height_sock = _mix_float(tree, -360, 60, None, _out(gabor, "Value"), _out(noise, "Fac"), factor=0.3)
    else:
        height_sock = _out(noise, "Fac")

    r_lo = max(base_rough - (0.04 if finish == "mirror" else 0.09), 0.01)
    r_hi = min(base_rough + (0.04 if finish == "mirror" else 0.12), 0.90)
    rough_sock = _map_range(tree, -40, 80, height_sock, 0.0, 1.0, r_lo, r_hi)
    tree.links.new(rough_sock, bsdf.inputs["Roughness"])

    bump = _node(tree, "ShaderNodeBump", -20, -180)
    bump.inputs["Strength"].default_value = (
        0.48 if preset == "cast_iron" else (0.05 if finish == "mirror" else (0.28 if finish == "cast" else 0.14))
    )
    bump.inputs["Distance"].default_value = 0.008 if preset == "cast_iron" else 0.006
    tree.links.new(height_sock, bump.inputs["Height"])
    bevel = _node(tree, "ShaderNodeBevel", -240, -260)
    bevel.samples = 4
    bevel.inputs["Radius"].default_value = 0.004
    tree.links.new(bevel.outputs["Normal"], bump.inputs["Normal"])
    tree.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    if preset == "anodized_titanium":
        # Strong Fresnel/LayerWeight thin-film anodization iridescence calibrated for AgX.
        lw = _node(tree, "ShaderNodeLayerWeight", -260, 320)
        lw.inputs["Blend"].default_value = 0.42
        irid_ramp = _node(tree, "ShaderNodeValToRGB", -40, 320)
        cr = irid_ramp.color_ramp
        cr.elements[0].position = 0.0
        cr.elements[0].color = (0.14, 0.28, 0.88, 1.0)
        e1 = cr.elements.new(0.36)
        e1.color = (0.58, 0.16, 0.86, 1.0)
        e2 = cr.elements.new(0.68)
        e2.color = (0.14, 0.82, 0.72, 1.0)
        cr.elements[-1].position = 1.0
        cr.elements[-1].color = (0.92, 0.72, 0.18, 1.0)
        tree.links.new(lw.outputs["Facing"], irid_ramp.inputs["Fac"])
        tree.links.new(irid_ramp.outputs["Color"], bsdf.inputs["Base Color"])
        edge_ramp = _node(tree, "ShaderNodeValToRGB", -40, 140)
        er = edge_ramp.color_ramp
        er.elements[0].position = 0.0
        er.elements[0].color = (0.35, 0.88, 0.96, 1.0)
        er.elements[1].position = 1.0
        er.elements[1].color = (0.85, 0.30, 0.95, 1.0)
        tree.links.new(lw.outputs["Fresnel"], edge_ramp.inputs["Fac"])
        tree.links.new(edge_ramp.outputs["Color"], bsdf.inputs["Edge Tint"])
    elif preset == "verdigris_copper":
        # Patchy multi-scale patina mask blending raw copper Metallic BSDF into matte verdigris carbonate.
        macro_noise = _node(tree, "ShaderNodeTexNoise", -660, 360)
        macro_noise.inputs["Scale"].default_value = 4.5
        macro_noise.inputs["Detail"].default_value = 6.0
        macro_noise.inputs["Roughness"].default_value = 0.65
        tree.links.new(mapping.outputs["Vector"], macro_noise.inputs["Vector"])

        ao = _node(tree, "ShaderNodeAmbientOcclusion", -660, 520)
        ao.inputs["Distance"].default_value = 0.35
        inv_ao = _node(tree, "ShaderNodeMath", -440, 520)
        inv_ao.operation = "SUBTRACT"
        inv_ao.inputs[0].default_value = 1.0
        tree.links.new(ao.outputs["AO"], inv_ao.inputs[1])

        mask_blend = _mix_float(tree, -240, 420, None, _out(macro_noise, "Fac"), inv_ao.outputs["Value"], factor=0.45)
        patina_ramp = _node(tree, "ShaderNodeValToRGB", -40, 420)
        pr = patina_ramp.color_ramp
        pr.elements[0].position = 0.42
        pr.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        pr.elements[1].position = 0.68
        pr.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        tree.links.new(mask_blend, patina_ramp.inputs["Fac"])

        patina_bsdf = _node(tree, "ShaderNodeBsdfPrincipled", 220, 320)
        patina_bsdf.inputs["Base Color"].default_value = (0.14, 0.48, 0.40, 1.0)
        patina_bsdf.inputs["Roughness"].default_value = 0.80
        patina_bsdf.inputs["Metallic"].default_value = 0.0
        tree.links.new(bump.outputs["Normal"], patina_bsdf.inputs["Normal"])

        mix_shader = _node(tree, "ShaderNodeMixShader", 420, 120)
        tree.links.new(patina_ramp.outputs["Color"], mix_shader.inputs["Fac"])
        tree.links.new(bsdf.outputs["BSDF"], mix_shader.inputs[1])
        tree.links.new(patina_bsdf.outputs["BSDF"], mix_shader.inputs[2])
        surface_out = mix_shader.outputs["Shader"]

    tree.links.new(surface_out, output.inputs["Surface"])

    scale = DISPLACEMENT_SCALE.get("alloy_material", 0.002) if displacement_scale is None else float(displacement_scale)
    wire_displacement(material, scale, displacement_mode=displacement_mode)
    return material
