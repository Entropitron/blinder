# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Analytic Cycles NPR materials and a backface-culled ink outline.

Live presets shade with ``dot(N, L)``, ambient occlusion, Layer Weight, and
view-aligned window-space halftone or crosshatch. Raster maps are optional
and exist only for glTF/USDZ export.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .material_common import (
    make_swatch_target,
    write_png as _write_png,
)

_PRESETS = (
    "toon_ramp",
    "gouache",
    "halftone",
    "ink_outline",
    "dither",
    "ligne_claire",
    "ben_day_comic",
    "ukiyo_e",
    "impasto_oil",
    "noir_chiaroscuro",
    "cel_anime",
    "cel_band",
    "comic_halftone",
    "risograph",
    "blueprint",
    "copperplate_crosshatch",
    "sumi_e",
)
_LIGHT = (0.35, -0.55, 0.76)
_WINDOW_PRESETS = {
    "halftone",
    "dither",
    "ben_day_comic",
    "comic_halftone",
    "risograph",
    "copperplate_crosshatch",
}
_BAYER = np.array(
    [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]],
    dtype=np.float64,
) / 16.0


def _normalize_light_dir(light_dir) -> tuple[float, float, float]:
    raw = _LIGHT if light_dir is None else light_dir
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise ValueError("light_dir must be a 3-sequence (x, y, z)")
    vec = []
    for channel in raw:
        if isinstance(channel, bool) or not isinstance(channel, (int, float)):
            raise ValueError("light_dir components must be numbers")
        v = float(channel)
        if not np.isfinite(v):
            raise ValueError("light_dir components must be finite")
        vec.append(v)
    norm = float(np.linalg.norm(vec))
    if norm < 1e-8:
        raise ValueError("light_dir must be a non-zero vector")
    return (vec[0] / norm, vec[1] / norm, vec[2] / norm)


def _resolve_coordinates(coordinates: str | None, target, preset: str) -> str:
    if coordinates is not None:
        if not isinstance(coordinates, str):
            raise ValueError("coordinates must be 'UV' or 'OBJECT'")
        mode = coordinates.strip().upper()
        if mode not in {"UV", "OBJECT"}:
            raise ValueError("coordinates must be 'UV' or 'OBJECT'")
        return mode
    if preset == "blueprint":
        has_uv = (
            target is not None
            and getattr(target, "type", None) == "MESH"
            and bool(getattr(target.data, "uv_layers", None))
        )
        return "UV" if has_uv else "OBJECT"
    return "OBJECT"


def create(
    output_dir: str,
    *,
    preset: str = "toon_ramp",
    resolution: int = 64,
    seed: int = 0,
    color: list | None = None,
    light_dir: list | tuple | None = None,
    coordinates: str | None = None,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
) -> dict:
    """Create ``preset`` as an analytic NPR graph and optionally export."""
    from blinder.material_common import check_preset_create
    check_preset_create(
        output_dir, preset, _PRESETS,
        resolution=resolution, seed=seed,
        export=export, create_object=create_object, overwrite=overwrite,
        bake=bake, check_displacement=False,
    )
    tint = np.asarray(_color(color) if color is not None else (0.85, 0.28, 0.22), dtype=np.float64)
    light_vec = _normalize_light_dir(light_dir)

    albedo, bands, binary = _albedo(preset, tint, resolution, seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    albedo_path = None
    if bake or export:
        albedo_path = out / f"{preset}_albedo.png"
        _write_png(albedo_path, albedo)
        paths["albedo"] = str(albedo_path)
    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    coord_mode = _resolve_coordinates(coordinates, target, preset)
    material = _material(preset, tint, seed, light_vec=light_vec, coordinates=coord_mode)
    assign(target, material)
    outline = outline_hull(target) if preset == "ink_outline" and target is not None else None

    baked = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked)
    from blinder.material_publish import publish
    exported = publish(
        out,
        preset,
        target,
        export=export,
        overwrite=overwrite,
        usdz=True,
        extra_objects=(() if outline is None else (outline,)),
    )
    if baked is not None:
        assign(target, material)
    outline_name = None if outline is None else outline.name
    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "outline": outline_name,
        "outline_object": outline_name,
        "material": material.name,
        "light_dir": [float(light_vec[0]), float(light_vec[1]), float(light_vec[2])],
        "coordinates": coord_mode,
        "bands": bands,
        "binary": binary,
        "albedo_span": float(albedo[..., :3].max() - albedo[..., :3].min()),
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "files": {**paths, **exported},
    }


def outline_hull(source, *, scale: float = 1.12):
    """Attach a Cycles-compatible inverted-hull outline transparent on front faces."""
    import blinder

    if source is None or getattr(source, "type", None) != "MESH":
        raise ValueError("outline hull needs a mesh object")
    mesh = source.data.copy()
    mesh.name = f"{source.name}_Hull"
    center = sum((vertex.co for vertex in mesh.vertices), mesh.vertices[0].co * 0.0) / max(len(mesh.vertices), 1)
    for vertex in mesh.vertices:
        vertex.co = center + (vertex.co - center) * float(scale)
    mesh.flip_normals()
    mesh.materials.clear()
    obj = blinder.data.objects.new(f"{source.name}_Outline", mesh)
    obj.matrix_world = source.matrix_world.copy()
    blinder.context.scene.collection.objects.link(obj)
    # Prevent the expanded hull from casting shadows or darkening reflections in Cycles.
    obj.visible_camera = True
    obj.visible_shadow = False
    obj.visible_diffuse = False
    obj.visible_glossy = False
    obj.visible_transmission = False
    obj.visible_volume_scatter = False

    material = blinder.data.materials.new(f"{source.name}_Ink")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
    ink = tree.nodes.new("ShaderNodeEmission")
    ink.inputs["Color"].default_value = (0.01, 0.01, 0.01, 1.0)
    ink.inputs["Strength"].default_value = 1.0
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(geometry.outputs["Backfacing"], mix.inputs["Fac"])
    tree.links.new(transparent.outputs["BSDF"], mix.inputs[1])
    tree.links.new(ink.outputs["Emission"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    mesh.materials.append(material)
    if hasattr(material, "use_backface_culling"):
        material.use_backface_culling = True
    if hasattr(material, "blend_method"):
        material.blend_method = "CLIP"
    return obj


def _material(
    preset: str,
    tint,
    seed: int,
    *,
    light_vec: tuple[float, float, float] = _LIGHT,
    coordinates: str = "OBJECT",
):
    import blinder

    material = blinder.data.materials.new(f"Stylized_{preset}")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    shader.inputs["Roughness"].default_value = 0.92
    if "Specular IOR Level" in shader.inputs:
        shader.inputs["Specular IOR Level"].default_value = 0.08

    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    ao = tree.nodes.new("ShaderNodeAmbientOcclusion")
    ao.inputs["Distance"].default_value = 0.4
    layer = tree.nodes.new("ShaderNodeLayerWeight")
    layer.inputs["Blend"].default_value = 0.35
    tree.links.new(geometry.outputs["Normal"], layer.inputs["Normal"])

    light = tree.nodes.new("ShaderNodeCombineXYZ")
    light.inputs["X"].default_value = float(light_vec[0])
    light.inputs["Y"].default_value = float(light_vec[1])
    light.inputs["Z"].default_value = float(light_vec[2])
    ndotl = tree.nodes.new("ShaderNodeVectorMath")
    ndotl.operation = "DOT_PRODUCT"
    tree.links.new(geometry.outputs["Normal"], ndotl.inputs[0])
    tree.links.new(light.outputs["Vector"], ndotl.inputs[1])
    lit = tree.nodes.new("ShaderNodeMapRange")
    lit.clamp = True
    lit.inputs["From Min"].default_value = -0.15
    lit.inputs["From Max"].default_value = 0.95
    tree.links.new(ndotl.outputs["Value"], lit.inputs["Value"])

    shade = lit.outputs["Result"]
    if preset in {
        "toon_ramp",
        "cel_anime",
        "cel_band",
        "noir_chiaroscuro",
        "ukiyo_e",
        "ligne_claire",
        "comic_halftone",
        "risograph",
        "blueprint",
    }:
        ramp = tree.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.interpolation = "CONSTANT"
        stops = {
            "toon_ramp": ((0.0, 0.06), (0.28, 0.32), (0.55, 0.68), (0.82, 0.96)),
            "cel_anime": ((0.0, 0.08), (0.42, 0.55), (0.78, 0.96)),
            "cel_band": ((0.0, 0.06), (0.35, 0.48), (0.72, 0.98)),
            "noir_chiaroscuro": ((0.0, 0.015), (0.55, 0.96)),
            "ukiyo_e": ((0.0, 0.10), (0.38, 0.58), (0.72, 0.95)),
            "ligne_claire": ((0.0, 0.25), (0.55, 0.95)),
            "comic_halftone": ((0.0, 0.12), (0.45, 0.62), (0.78, 0.98)),
            "risograph": ((0.0, 0.14), (0.52, 0.92)),
            "blueprint": ((0.0, 0.35), (0.50, 0.78), (0.82, 1.0)),
        }[preset]
        _set_ramp_levels(ramp, stops)
        tree.links.new(lit.outputs["Result"], ramp.inputs["Fac"])
        shade = ramp.outputs["Color"]

    color = tree.nodes.new("ShaderNodeRGB")
    paint = tint
    if preset == "sumi_e":
        paint = np.array((0.12, 0.12, 0.13), dtype=np.float64)
    elif preset == "noir_chiaroscuro":
        paint = np.array((0.92, 0.92, 0.94), dtype=np.float64)
    elif preset == "ukiyo_e":
        paint = np.clip(tint * np.array((0.95, 0.82, 0.55)), 0.0, 1.0)
    elif preset == "blueprint":
        paint = np.array((0.05, 0.20, 0.52), dtype=np.float64)
    elif preset == "risograph":
        paint = np.clip(tint * 0.95 + np.array((0.05, 0.02, 0.04)), 0.0, 1.0)
    color.outputs["Color"].default_value = (float(paint[0]), float(paint[1]), float(paint[2]), 1.0)

    tinted = tree.nodes.new("ShaderNodeMix")
    tinted.data_type = "RGBA"
    tinted.blend_type = "MULTIPLY"
    _in(tinted, "Factor_Float").default_value = 1.0
    tree.links.new(color.outputs["Color"], _in(tinted, "A_Color"))
    if shade.name == "Color" or getattr(shade, "type", "") == "RGBA":
        tree.links.new(shade, _in(tinted, "B_Color"))
    else:
        shade_rgb = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(shade, shade_rgb.inputs["X"])
        tree.links.new(shade, shade_rgb.inputs["Y"])
        tree.links.new(shade, shade_rgb.inputs["Z"])
        tree.links.new(shade_rgb.outputs["Vector"], _in(tinted, "B_Color"))

    patterned = _out(tinted, "Result_Color")
    if preset in _WINDOW_PRESETS:
        patterned = _window_pattern(tree, preset, patterned, lit.outputs["Result"], seed)
    elif preset == "blueprint":
        patterned = _blueprint_grid(tree, patterned, seed, coordinates=coordinates)
    elif preset in {"gouache", "impasto_oil", "sumi_e"}:
        patterned = _paint_breakup(tree, preset, patterned, seed)

    ao_mix = tree.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    _in(ao_mix, "Factor_Float").default_value = 0.55 if preset not in {"ligne_claire", "blueprint"} else 0.25
    tree.links.new(patterned, _in(ao_mix, "A_Color"))
    tree.links.new(ao.outputs["Color"], _in(ao_mix, "B_Color"))

    rim = tree.nodes.new("ShaderNodeMix")
    rim.data_type = "RGBA"
    if preset == "blueprint":
        rim_color = (0.78, 0.94, 1.0, 1.0)
    elif preset == "noir_chiaroscuro":
        rim_color = (0.85, 0.85, 0.88, 1.0)
    else:
        rim_color = (0.95, 0.95, 0.92, 1.0)
    _in(rim, "B_Color").default_value = rim_color
    facing = tree.nodes.new("ShaderNodeMath")
    facing.operation = "MULTIPLY"
    facing.inputs[1].default_value = 0.55 if preset in {"cel_anime", "cel_band", "blueprint"} else 0.22
    tree.links.new(layer.outputs["Facing"], facing.inputs[0])
    tree.links.new(facing.outputs["Value"], _in(rim, "Factor_Float"))
    tree.links.new(_out(ao_mix, "Result_Color"), _in(rim, "A_Color"))
    tree.links.new(_out(rim, "Result_Color"), shader.inputs["Base Color"])

    if preset == "impasto_oil":
        noise = tree.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 18.0
        bump = tree.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.45
        tree.links.new(noise.outputs["Factor"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return material


def _blueprint_grid(tree, color_socket, seed: int, *, coordinates: str = "OBJECT"):
    coord = tree.nodes.new("ShaderNodeTexCoord")
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value = (float(seed) * 0.05, float(seed) * 0.03, 0.0)
    coord_socket = coord.outputs["UV"] if coordinates == "UV" else coord.outputs["Object"]
    tree.links.new(coord_socket, mapping.inputs["Vector"])

    wave_u = tree.nodes.new("ShaderNodeTexWave")
    wave_u.wave_type = "BANDS"
    wave_u.bands_direction = "X"
    wave_u.wave_profile = "SAW"
    wave_u.inputs["Scale"].default_value = 12.0 if coordinates == "UV" else 6.0
    wave_u.inputs["Distortion"].default_value = 0.0
    tree.links.new(mapping.outputs["Vector"], wave_u.inputs["Vector"])

    # In UV space, 3D-only Z bands collapse because UV.z == 0; convert Z -> Y automatically.
    wave_v = tree.nodes.new("ShaderNodeTexWave")
    wave_v.wave_type = "BANDS"
    wave_v.bands_direction = "Y" if coordinates == "UV" else "Z"
    wave_v.wave_profile = "SAW"
    wave_v.inputs["Scale"].default_value = 12.0 if coordinates == "UV" else 6.0
    wave_v.inputs["Distortion"].default_value = 0.0
    tree.links.new(mapping.outputs["Vector"], wave_v.inputs["Vector"])

    line_u = tree.nodes.new("ShaderNodeMath")
    line_u.operation = "GREATER_THAN"
    line_u.inputs[1].default_value = 0.90
    tree.links.new(wave_u.outputs["Factor"], line_u.inputs[0])

    line_v = tree.nodes.new("ShaderNodeMath")
    line_v.operation = "GREATER_THAN"
    line_v.inputs[1].default_value = 0.90
    tree.links.new(wave_v.outputs["Factor"], line_v.inputs[0])

    grid = tree.nodes.new("ShaderNodeMath")
    grid.operation = "MAXIMUM"
    tree.links.new(line_u.outputs["Value"], grid.inputs[0])
    tree.links.new(line_v.outputs["Value"], grid.inputs[1])

    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    _in(mix, "B_Color").default_value = (0.82, 0.95, 1.0, 1.0)
    tree.links.new(grid.outputs["Value"], _in(mix, "Factor_Float"))
    tree.links.new(color_socket, _in(mix, "A_Color"))
    return _out(mix, "Result_Color")


def _window_pattern(tree, preset, color_socket, lit_socket, seed):
    coord = tree.nodes.new("ShaderNodeTexCoord")
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value = (float(seed) * 0.03, float(seed) * 0.02, 0.0)
    tree.links.new(coord.outputs["Window"], mapping.inputs["Vector"])
    separate = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(mapping.outputs["Vector"], separate.inputs["Vector"])

    scale = {
        "halftone": 48.0,
        "dither": 96.0,
        "ben_day_comic": 28.0,
        "comic_halftone": 34.0,
        "risograph": 42.0,
        "copperplate_crosshatch": 64.0,
    }[preset]
    pattern = tree.nodes.new("ShaderNodeMath")
    if preset == "copperplate_crosshatch":
        wave_a = tree.nodes.new("ShaderNodeTexWave")
        wave_a.wave_type = "BANDS"
        wave_a.bands_direction = "DIAGONAL"
        wave_a.inputs["Scale"].default_value = scale
        wave_b = tree.nodes.new("ShaderNodeTexWave")
        wave_b.wave_type = "BANDS"
        wave_b.bands_direction = "X"
        wave_b.inputs["Scale"].default_value = scale * 0.85
        tree.links.new(mapping.outputs["Vector"], wave_a.inputs["Vector"])
        tree.links.new(mapping.outputs["Vector"], wave_b.inputs["Vector"])
        hatch = tree.nodes.new("ShaderNodeMath")
        hatch.operation = "MINIMUM"
        tree.links.new(wave_a.outputs["Factor"], hatch.inputs[0])
        tree.links.new(wave_b.outputs["Factor"], hatch.inputs[1])
        pattern.operation = "GREATER_THAN"
        tree.links.new(hatch.outputs["Value"], pattern.inputs[0])
        tree.links.new(lit_socket, pattern.inputs[1])
    else:
        sx = tree.nodes.new("ShaderNodeMath")
        sx.operation = "MULTIPLY"
        sx.inputs[1].default_value = scale
        sy = tree.nodes.new("ShaderNodeMath")
        sy.operation = "MULTIPLY"
        sy.inputs[1].default_value = scale
        tree.links.new(separate.outputs["X"], sx.inputs[0])
        tree.links.new(separate.outputs["Y"], sy.inputs[0])
        fx = tree.nodes.new("ShaderNodeMath")
        fx.operation = "FRACT"
        fy = tree.nodes.new("ShaderNodeMath")
        fy.operation = "FRACT"
        tree.links.new(sx.outputs["Value"], fx.inputs[0])
        tree.links.new(sy.outputs["Value"], fy.inputs[0])
        if preset == "dither":
            pattern.operation = "GREATER_THAN"
            tree.links.new(fx.outputs["Value"], pattern.inputs[0])
            tree.links.new(lit_socket, pattern.inputs[1])
        else:
            dx = tree.nodes.new("ShaderNodeMath")
            dx.operation = "SUBTRACT"
            dx.inputs[1].default_value = 0.5
            dy = tree.nodes.new("ShaderNodeMath")
            dy.operation = "SUBTRACT"
            dy.inputs[1].default_value = 0.5
            tree.links.new(fx.outputs["Value"], dx.inputs[0])
            tree.links.new(fy.outputs["Value"], dy.inputs[0])
            # radius from lighting: darker -> larger dots
            radius = tree.nodes.new("ShaderNodeMath")
            radius.operation = "SUBTRACT"
            radius.inputs[0].default_value = {
                "ben_day_comic": 0.48,
                "comic_halftone": 0.46,
                "risograph": 0.42,
            }.get(preset, 0.38)
            tree.links.new(lit_socket, radius.inputs[1])
            sqx = tree.nodes.new("ShaderNodeMath")
            sqx.operation = "MULTIPLY"
            sqy = tree.nodes.new("ShaderNodeMath")
            sqy.operation = "MULTIPLY"
            tree.links.new(dx.outputs["Value"], sqx.inputs[0])
            tree.links.new(dx.outputs["Value"], sqx.inputs[1])
            tree.links.new(dy.outputs["Value"], sqy.inputs[0])
            tree.links.new(dy.outputs["Value"], sqy.inputs[1])
            add = tree.nodes.new("ShaderNodeMath")
            add.operation = "ADD"
            tree.links.new(sqx.outputs["Value"], add.inputs[0])
            tree.links.new(sqy.outputs["Value"], add.inputs[1])
            pattern.operation = "LESS_THAN"
            tree.links.new(add.outputs["Value"], pattern.inputs[0])
            tree.links.new(radius.outputs["Value"], pattern.inputs[1])

    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    ink_color = (0.08, 0.14, 0.42, 1.0) if preset == "risograph" else (0.03, 0.03, 0.035, 1.0)
    _in(mix, "B_Color").default_value = ink_color
    tree.links.new(color_socket, _in(mix, "A_Color"))
    if preset in {"dither", "copperplate_crosshatch"}:
        invert = tree.nodes.new("ShaderNodeMath")
        invert.operation = "SUBTRACT"
        invert.inputs[0].default_value = 1.0
        tree.links.new(pattern.outputs["Value"], invert.inputs[1])
        tree.links.new(invert.outputs["Value"], _in(mix, "Factor_Float"))
    else:
        tree.links.new(pattern.outputs["Value"], _in(mix, "Factor_Float"))
    return _out(mix, "Result_Color")


def _paint_breakup(tree, preset, color_socket, seed):
    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 7.0 if preset == "gouache" else 14.0
    noise.inputs["Detail"].default_value = 6.0
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value = (float(seed) * 0.11, 0.0, 0.0)
    coord = tree.nodes.new("ShaderNodeTexCoord")
    tree.links.new(coord.outputs["Object"], mapping.inputs["Vector"])
    tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    _in(mix, "Factor_Float").default_value = 0.35 if preset != "sumi_e" else 0.55
    tree.links.new(color_socket, _in(mix, "A_Color"))
    tree.links.new(noise.outputs["Color"], _in(mix, "B_Color"))
    return _out(mix, "Result_Color")


def _set_ramp_levels(node, stops) -> None:
    ramp = node.color_ramp
    while len(ramp.elements) > 1:
        ramp.elements.remove(ramp.elements[-1])
    pos0, val0 = stops[0]
    ramp.elements[0].position = float(pos0)
    ramp.elements[0].color = (float(val0), float(val0), float(val0), 1.0)
    for pos, val in stops[1:]:
        element = ramp.elements.new(float(pos))
        element.color = (float(val), float(val), float(val), 1.0)


def _albedo(preset, tint, resolution, seed):
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    image = np.zeros((resolution, resolution, 4), dtype=np.float64)
    bands = 0
    binary = False
    light = np.clip(0.15 + 0.85 * v, 0.0, 1.0)
    if preset in {"toon_ramp", "cel_anime", "cel_band", "ligne_claire", "ukiyo_e", "noir_chiaroscuro"}:
        steps_n = {
            "toon_ramp": 4,
            "cel_anime": 3,
            "cel_band": 3,
            "ligne_claire": 2,
            "ukiyo_e": 3,
            "noir_chiaroscuro": 2,
        }[preset]
        steps = np.floor(light * steps_n) / max(steps_n - 1, 1)
        image[..., :3] = tint * steps[..., None]
        bands = int(len(np.unique(np.round(steps, 3))))
    elif preset in {"gouache", "impasto_oil", "sumi_e"}:
        stroke = 0.5 + 0.5 * np.sin((u * 3.0 + v * 18.0) * np.pi + rng.random() * 0.2)
        image[..., :3] = tint * (0.65 + 0.35 * stroke)[..., None]
        if preset == "sumi_e":
            image[..., :3] = image[..., :3].mean(axis=2, keepdims=True)
        bands = 8
    elif preset in {"halftone", "ben_day_comic", "comic_halftone", "risograph"}:
        freq = {"halftone": 14.0, "ben_day_comic": 9.0, "comic_halftone": 11.0, "risograph": 12.0}[preset]
        dots = ((np.sin(u * np.pi * freq) > 0.2) & (np.sin(v * np.pi * freq) > 0.2)).astype(np.float64)
        tone = np.where(v < 0.65, dots, 1.0)
        image[..., :3] = tint * tone[..., None]
        bands = 2
    elif preset == "blueprint":
        grid = ((np.sin(u * np.pi * 12.0) > 0.85) | (np.sin(v * np.pi * 12.0) > 0.85)).astype(np.float64)
        base = np.array((0.05, 0.20, 0.52), dtype=np.float64)
        line = np.array((0.82, 0.95, 1.0), dtype=np.float64)
        image[..., :3] = base * (1.0 - grid[..., None]) + line * grid[..., None]
        bands = 2
    elif preset == "ink_outline":
        image[..., :3] = tint
        bands = 1
    elif preset == "copperplate_crosshatch":
        hatch = ((np.sin((u + v) * np.pi * 22.0) > 0.15) | (np.sin((u - v) * np.pi * 18.0) > 0.35)).astype(np.float64)
        image[..., :3] = tint * hatch[..., None]
        bands = 2
        binary = True
    else:
        tone = (light > _BAYER[yy % 4, xx % 4]).astype(np.float64)
        image[..., :3] = tint * tone[..., None]
        bands = 2
        binary = bool(np.all((tone == 0.0) | (tone == 1.0)))
    image[..., 3] = 1.0
    return np.clip(image, 0.0, 1.0), bands, binary


def _target(name, preset):
    return make_swatch_target(name, "Stylized", preset)


def _color(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("color must be three numbers")
    out = tuple(float(v) for v in value)
    if not all(0.0 <= v <= 1.0 for v in out):
        raise ValueError("color channels must be from 0 to 1")
    return out


def _in(node, identifier):
    return next(socket for socket in node.inputs if socket.identifier == identifier)


def _out(node, identifier):
    return next(socket for socket in node.outputs if socket.identifier == identifier)
