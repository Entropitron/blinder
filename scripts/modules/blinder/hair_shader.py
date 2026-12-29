# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Melanin and dual-lobe hair and fur shader presets.

Each preset drives a Cycles Principled Hair BSDF from melanin concentration
and redness, and bakes a card material whose anisotropy, sheen, and specular
export as glTF KHR extensions.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = {
    "jet_black": {"melanin": 0.95, "redness": 0.08, "roughness": 0.42, "radial": 0.52, "coat": 0.18, "anisotropy": 0.62},
    "chestnut": {"melanin": 0.48, "redness": 0.55, "roughness": 0.34, "radial": 0.42, "coat": 0.40, "anisotropy": 0.70},
    "auburn": {"melanin": 0.36, "redness": 0.92, "roughness": 0.32, "radial": 0.40, "coat": 0.46, "anisotropy": 0.74},
    "blonde": {"melanin": 0.12, "redness": 0.68, "roughness": 0.28, "radial": 0.34, "coat": 0.55, "anisotropy": 0.80},
    "platinum": {"melanin": 0.04, "redness": 0.18, "roughness": 0.22, "radial": 0.30, "coat": 0.64, "anisotropy": 0.84},
    "silver_gray": {"melanin": 0.16, "redness": 0.04, "roughness": 0.48, "radial": 0.58, "coat": 0.22, "anisotropy": 0.52},
    "dyed_ombre": {"melanin": 0.72, "redness": 0.40, "roughness": 0.30, "radial": 0.38, "coat": 0.50, "anisotropy": 0.76},
    "double_coat_animal": {"melanin": 0.28, "redness": 0.35, "roughness": 0.16, "radial": 0.28, "coat": 0.82, "anisotropy": 0.90},
}

_UNDERCOAT = {"melanin": 0.70, "redness": 0.30, "roughness": 0.72, "radial": 0.80, "coat": 0.04}


def _validate_rgb(value: list[float] | tuple[float, ...] | None, label: str) -> tuple[float, float, float] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
        raise ValueError(f"{label} must be an RGB 3-sequence (or RGBA 4-sequence)")
    rgb = []
    for channel in value[:3]:
        if isinstance(channel, bool) or not isinstance(channel, (int, float)):
            raise ValueError(f"{label} channels must be numbers")
        v = float(channel)
        if not math.isfinite(v) or not 0.0 <= v <= 1.0:
            raise ValueError(f"{label} channels must be in [0.0, 1.0]")
        rgb.append(v)
    return (rgb[0], rgb[1], rgb[2])


def apply(
    output_dir: str,
    *,
    preset: str = "chestnut",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    root_color: list[float] | tuple[float, ...] | None = None,
    tip_color: list[float] | tuple[float, ...] | None = None,
    emission_tip_strength: float = 0.0,
    iridescence: float = 0.0,
) -> dict:
    """Apply ``preset`` to guide curves and a hair card, then export glTF and USD.

    Optional ``root_color``, ``tip_color``, ``emission_tip_strength``, and
    ``iridescence`` drive ``ShaderNodeHairInfo`` (``Intercept``) so exotic,
    animal-fur, and sci-fi fiber grooms can be authored in one call.
    """
    import blinder
    from .groom import sync_groom_material

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    root_rgb = _validate_rgb(root_color, "root_color")
    tip_rgb = _validate_rgb(tip_color, "tip_color")
    if isinstance(emission_tip_strength, bool) or not isinstance(emission_tip_strength, (int, float)):
        raise ValueError("emission_tip_strength must be a number >= 0")
    emission_strength = float(emission_tip_strength)
    if not math.isfinite(emission_strength) or emission_strength < 0.0:
        raise ValueError("emission_tip_strength must be a finite number >= 0")
    if isinstance(iridescence, bool) or not isinstance(iridescence, (int, float)):
        raise ValueError("iridescence must be a number in [0.0, 1.0]")
    iridescence_val = float(iridescence)
    if not math.isfinite(iridescence_val) or not 0.0 <= iridescence_val <= 1.0:
        raise ValueError("iridescence must be a finite number in [0.0, 1.0]")

    spec = _PRESETS[preset]
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    albedo, roughness, melanin_map = _maps(
        preset,
        spec,
        resolution,
        seed,
        root_color=root_rgb,
        tip_color=tip_rgb,
        emission_tip_strength=emission_strength,
        iridescence=iridescence_val,
    )
    albedo_path = out / f"{preset}_albedo.png"
    rough_path = out / f"{preset}_roughness.png"
    melanin_path = out / f"{preset}_melanin.png"
    _write_png(albedo_path, albedo)
    _write_png(rough_path, roughness)
    _write_png(melanin_path, melanin_map)

    guides = _guides(name)
    hair = _hair_material(
        preset,
        spec,
        str(melanin_path),
        root_color=root_rgb,
        tip_color=tip_rgb,
        emission_tip_strength=emission_strength,
        iridescence=iridescence_val,
    )
    sync_groom_material(guides, hair)

    card = _card(preset)
    realtime = _card_material(
        preset,
        spec,
        str(albedo_path),
        str(rough_path),
        root_color=root_rgb,
        tip_color=tip_rgb,
        emission_tip_strength=emission_strength,
    )
    card.data.materials.append(realtime)

    glb = out / f"{preset}.glb"
    usd = out / f"{preset}.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))
    lobes = 2 if preset == "double_coat_animal" else 1
    return {
        "ok": True,
        "preset": preset,
        "guides": guides.name,
        "groom_name": guides.name,
        "card": card.name,
        "hair_material": hair.name,
        "material_name": hair.name,
        "card_material": realtime.name,
        "melanin": float(spec["melanin"]),
        "redness": float(spec["redness"]),
        "roughness": float(spec["roughness"]),
        "coat": float(spec["coat"]),
        "root_color": list(root_rgb) if root_rgb is not None else None,
        "tip_color": list(tip_rgb) if tip_rgb is not None else None,
        "emission_tip_strength": emission_strength,
        "iridescence": iridescence_val,
        "lobes": lobes,
        "albedo_span": float(albedo[..., :3].max() - albedo[..., :3].min()),
        "hair_nodes": sorted({node.bl_idname for node in hair.node_tree.nodes}),
        "files": {
            "albedo": str(albedo_path),
            "roughness": str(rough_path),
            "melanin": str(melanin_path),
            "glb": str(glb),
            "usd": str(usd),
        },
    }


def _maps(
    preset: str,
    spec: dict,
    resolution: int,
    seed: int,
    *,
    root_color: tuple[float, float, float] | None = None,
    tip_color: tuple[float, float, float] | None = None,
    emission_tip_strength: float = 0.0,
    iridescence: float = 0.0,
):
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    fiber = 0.5 + 0.5 * np.sin((u * 28.0 + seed * 0.17) * math.tau)
    if preset == "dyed_ombre":
        melanin = spec["melanin"] * (1.0 - v) + 0.06 * v
    else:
        melanin = np.full((resolution, resolution), spec["melanin"], dtype=np.float64)
    if root_color is not None or tip_color is not None:
        base_rgb = _melanin_rgb(np.array(spec["melanin"]), spec["redness"])
        r_col = np.array(root_color if root_color is not None else base_rgb, dtype=np.float64)
        t_col = np.array(tip_color if tip_color is not None else r_col, dtype=np.float64)
        color = r_col[None, None, :] * (1.0 - v[..., None]) + t_col[None, None, :] * v[..., None]
    else:
        color = _melanin_rgb(melanin, spec["redness"])
        if preset == "silver_gray":
            gray = color.mean(axis=-1, keepdims=True)
            color = color * 0.25 + gray * 0.75
    if iridescence > 0.0:
        phase = (v * 1.4 + u * 0.6) * math.tau
        irid_rgb = np.stack(
            [
                0.5 + 0.5 * np.sin(phase),
                0.5 + 0.5 * np.sin(phase + 2.094),
                0.5 + 0.5 * np.sin(phase + 4.188),
            ],
            axis=-1,
        )
        color = color * (1.0 - 0.55 * iridescence) + irid_rgb * (0.55 * iridescence)
    if emission_tip_strength > 0.0:
        tip_mask = np.clip((v - 0.55) / 0.45, 0.0, 1.0)[..., None]
        color = color + tip_mask * min(emission_tip_strength, 2.0) * 0.25
    color = np.clip(color * (0.92 + 0.08 * fiber[..., None]), 0.0, 1.0)
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    albedo[..., :3] = color
    albedo[..., 3] = 1.0
    rough = np.clip(spec["roughness"] + 0.06 * (fiber - 0.5), 0.0, 1.0)
    rough_img = np.zeros((resolution, resolution, 4), dtype=np.float64)
    rough_img[..., :3] = rough[..., None]
    rough_img[..., 3] = 1.0
    melanin_img = np.zeros((resolution, resolution, 4), dtype=np.float64)
    melanin_img[..., :3] = np.clip(melanin, 0.0, 1.0)[..., None]
    melanin_img[..., 3] = 1.0
    return albedo, rough_img, melanin_img


def _melanin_rgb(melanin: np.ndarray, redness: float) -> np.ndarray:
    eumelanin = np.array([0.419, 0.697, 1.370], dtype=np.float64)
    pheomelanin = np.array([0.187, 0.400, 1.050], dtype=np.float64)
    sigma = melanin[..., None] * ((1.0 - redness) * eumelanin + redness * pheomelanin)
    return np.exp(-sigma * 3.5)


def _hair_material(
    preset: str,
    spec: dict,
    melanin_path: str,
    *,
    root_color: tuple[float, float, float] | None = None,
    tip_color: tuple[float, float, float] | None = None,
    emission_tip_strength: float = 0.0,
    iridescence: float = 0.0,
):
    import blinder

    material = blinder.data.materials.new(f"Hair_{preset}")
    tree = material.node_tree
    if tree is None:
        raise RuntimeError(f"Material {material.name!r} has no node tree")
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")

    use_hair_info = (
        root_color is not None
        or tip_color is not None
        or emission_tip_strength > 0.0
        or iridescence > 0.0
    )
    hair_info = tree.nodes.new("ShaderNodeHairInfo") if use_hair_info else None

    if preset == "double_coat_animal":
        under = _hair_bsdf(
            tree,
            _UNDERCOAT,
            None,
            hair_info=hair_info,
            root_color=root_color,
            tip_color=tip_color,
            iridescence=iridescence * 0.4,
        )
        guard = _hair_bsdf(
            tree,
            spec,
            None,
            hair_info=hair_info,
            root_color=root_color,
            tip_color=tip_color,
            iridescence=iridescence,
        )
        mix = tree.nodes.new("ShaderNodeMixShader")
        mix.inputs[0].default_value = 0.45
        tree.links.new(under.outputs["BSDF"], mix.inputs[1])
        tree.links.new(guard.outputs["BSDF"], mix.inputs[2])
        surface_socket = mix.outputs["Shader"]
    else:
        path = melanin_path if preset == "dyed_ombre" and root_color is None and tip_color is None else None
        bsdf = _hair_bsdf(
            tree,
            spec,
            path,
            hair_info=hair_info,
            root_color=root_color,
            tip_color=tip_color,
            iridescence=iridescence,
        )
        surface_socket = bsdf.outputs["BSDF"]

    if emission_tip_strength > 0.0 and hair_info is not None:
        tip_range = tree.nodes.new("ShaderNodeMapRange")
        tip_range.clamp = True
        tip_range.inputs["From Min"].default_value = 0.55
        tip_range.inputs["From Max"].default_value = 1.0
        tip_range.inputs["To Min"].default_value = 0.0
        tip_range.inputs["To Max"].default_value = float(emission_tip_strength)
        tree.links.new(hair_info.outputs["Intercept"], tip_range.inputs["Value"])

        emission = tree.nodes.new("ShaderNodeEmission")
        if tip_color is not None:
            em_rgb = tip_color
        elif root_color is not None:
            em_rgb = root_color
        else:
            em_rgb = tuple(float(c) for c in _melanin_rgb(np.array(spec["melanin"]), spec["redness"]))
        emission.inputs["Color"].default_value = (em_rgb[0], em_rgb[1], em_rgb[2], 1.0)
        tree.links.new(tip_range.outputs["Result"], emission.inputs["Strength"])

        add_shader = tree.nodes.new("ShaderNodeAddShader")
        tree.links.new(surface_socket, add_shader.inputs[0])
        tree.links.new(emission.outputs["Emission"], add_shader.inputs[1])
        surface_socket = add_shader.outputs["Shader"]

    tree.links.new(surface_socket, output.inputs["Surface"])
    return material


def _hair_bsdf(
    tree,
    spec: dict,
    melanin_path: str | None,
    *,
    hair_info=None,
    root_color: tuple[float, float, float] | None = None,
    tip_color: tuple[float, float, float] | None = None,
    iridescence: float = 0.0,
):
    import blinder

    bsdf = tree.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.model = "CHIANG"
    use_color_mode = root_color is not None or tip_color is not None or iridescence > 0.0
    bsdf.parametrization = "COLOR" if use_color_mode else "MELANIN"
    if not use_color_mode:
        if "Melanin" in bsdf.inputs:
            bsdf.inputs["Melanin"].default_value = float(spec["melanin"])
        if "Melanin Redness" in bsdf.inputs:
            bsdf.inputs["Melanin Redness"].default_value = float(spec["redness"])
    bsdf.inputs["Roughness"].default_value = float(spec["roughness"])
    bsdf.inputs["Radial Roughness"].default_value = float(spec["radial"])
    bsdf.inputs["Coat"].default_value = min(1.0, float(spec["coat"]) + 0.35 * iridescence)

    if use_color_mode and hair_info is not None:
        base_rgb = tuple(float(c) for c in _melanin_rgb(np.array(spec["melanin"]), spec["redness"]))
        r_rgb = root_color if root_color is not None else base_rgb
        t_rgb = tip_color if tip_color is not None else (r_rgb if root_color is not None else base_rgb)
        ramp = tree.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (r_rgb[0], r_rgb[1], r_rgb[2], 1.0)
        ramp.color_ramp.elements[1].position = 1.0
        ramp.color_ramp.elements[1].color = (t_rgb[0], t_rgb[1], t_rgb[2], 1.0)
        tree.links.new(hair_info.outputs["Intercept"], ramp.inputs["Fac"])
        color_socket = ramp.outputs["Color"]

        if iridescence > 0.0:
            lw = tree.nodes.new("ShaderNodeLayerWeight")
            lw.inputs["Blend"].default_value = 0.45
            shift = tree.nodes.new("ShaderNodeMath")
            shift.operation = "ADD"
            tree.links.new(lw.outputs["Facing"], shift.inputs[0])
            tree.links.new(hair_info.outputs["Intercept"], shift.inputs[1])
            wrap = tree.nodes.new("ShaderNodeMath")
            wrap.operation = "FRACT"
            tree.links.new(shift.outputs["Value"], wrap.inputs[0])

            irid_ramp = tree.nodes.new("ShaderNodeValToRGB")
            cr = irid_ramp.color_ramp
            cr.elements[0].position = 0.0
            cr.elements[0].color = (0.15, 0.85, 0.95, 1.0)
            mid = cr.elements.new(0.5)
            mid.color = (0.78, 0.25, 0.95, 1.0)
            cr.elements[2].position = 1.0
            cr.elements[2].color = (0.25, 0.95, 0.55, 1.0)
            tree.links.new(wrap.outputs["Value"], irid_ramp.inputs["Fac"])

            mix = tree.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.inputs["Factor"].default_value = float(iridescence)
            tree.links.new(color_socket, mix.inputs["A"])
            tree.links.new(irid_ramp.outputs["Color"], mix.inputs["B"])
            color_socket = mix.outputs["Result"]

        tree.links.new(color_socket, bsdf.inputs["Color"])
    elif melanin_path:
        image = tree.nodes.new("ShaderNodeTexImage")
        image.image = blinder.data.images.load(melanin_path)
        tree.links.new(image.outputs["Color"], bsdf.inputs["Melanin"])
    return bsdf


def _card_material(
    preset: str,
    spec: dict,
    albedo_path: str,
    rough_path: str,
    *,
    root_color: tuple[float, float, float] | None = None,
    tip_color: tuple[float, float, float] | None = None,
    emission_tip_strength: float = 0.0,
):
    import blinder

    material = blinder.data.materials.new(f"HairCard_{preset}")
    tree = material.node_tree
    if tree is None:
        raise RuntimeError(f"Material {material.name!r} has no node tree")
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    albedo = tree.nodes.new("ShaderNodeTexImage")
    albedo.image = blinder.data.images.load(albedo_path)
    rough = tree.nodes.new("ShaderNodeTexImage")
    rough.image = blinder.data.images.load(rough_path)
    tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if tip_color is not None:
        color = np.array(tip_color, dtype=np.float64)
    elif root_color is not None:
        color = np.array(root_color, dtype=np.float64)
    else:
        color = _melanin_rgb(np.array(spec["melanin"]), spec["redness"])
        if preset == "silver_gray":
            color = color * 0.25 + float(color.mean()) * 0.75
    sheen = 0.55 if preset == "double_coat_animal" else 0.18 + (1.0 - spec["coat"]) * 0.25
    _set(shader, "Anisotropic", float(spec["anisotropy"]))
    _set(shader, "Anisotropic Rotation", 0.12)
    _set(shader, "Sheen Weight", float(sheen))
    _set(shader, "Sheen Roughness", 0.72 if preset == "double_coat_animal" else 0.35)
    _set(shader, "Sheen Tint", (float(color[0]), float(color[1]), float(color[2]), 1.0))
    _set(shader, "Specular IOR Level", 0.35)
    _set(shader, "Specular Tint", (float(color[0]), float(color[1]), float(color[2]), 1.0))
    if emission_tip_strength > 0.0:
        _set(shader, "Emission Color", (float(color[0]), float(color[1]), float(color[2]), 1.0))
        _set(shader, "Emission Strength", float(emission_tip_strength) * 0.35)
    return material


def _guides(name: str | None):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "CURVES" or obj.data is None:
            raise ValueError(f"groom {name!r} was not found")
        return obj
    curves = blinder.data.hair_curves.new("HairShaderGuides")
    curves.add_curves([4, 4])
    curves.set_types(type="POLY")
    curves.points.foreach_set(
        "position",
        [
            0.0, 0.0, 0.0, 0.0, 0.0, 0.08, 0.0, 0.0, 0.16, 0.0, 0.0, 0.24,
            0.04, 0.0, 0.0, 0.04, 0.0, 0.08, 0.04, 0.0, 0.16, 0.04, 0.0, 0.24,
        ],
    )
    obj = blinder.data.objects.new("HairShaderGuides", curves)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _card(preset: str):
    import blinder

    mesh = blinder.data.meshes.new(f"HairCard_{preset}")
    mesh.from_pydata(
        [(-0.2, 0.0, 0.0), (0.2, 0.0, 0.0), (0.2, 0.0, 0.4), (-0.2, 0.0, 0.4)],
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


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)
