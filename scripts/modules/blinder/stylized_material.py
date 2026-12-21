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
    "copperplate_crosshatch",
    "sumi_e",
)
_LIGHT = (0.35, -0.55, 0.76)
_WINDOW_PRESETS = {
    "halftone",
    "dither",
    "ben_day_comic",
    "copperplate_crosshatch",
}
_BAYER = np.array(
    [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]],
    dtype=np.float64,
) / 16.0


def create(
    output_dir: str,
    *,
    preset: str = "toon_ramp",
    resolution: int = 64,
    seed: int = 0,
    color: list | None = None,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
) -> dict:
    """Create ``preset`` as an analytic NPR graph and optionally export."""
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    from blinder.material_publish import check_flags
    check_flags(export=export, create_object=create_object, overwrite=overwrite)
    from blinder.material_graph import check_bake
    check_bake(bake)
    tint = np.asarray(_color(color) if color is not None else (0.85, 0.28, 0.22), dtype=np.float64)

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
    material = _material(preset, tint, seed)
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
    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "outline": None if outline is None else outline.name,
        "material": material.name,
        "bands": bands,
        "binary": binary,
        "albedo_span": float(albedo[..., :3].max() - albedo[..., :3].min()),
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "files": {**paths, **exported},
    }


def outline_hull(source, *, scale: float = 1.12):
    """Attach an inverted-hull outline that is transparent on front faces."""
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
    blinder.context.scene.collection.objects.link(obj)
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
    if hasattr(material, "blend_method"):
        material.blend_method = "CLIP"
    return obj


def _material(preset: str, tint, seed: int):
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
    light.inputs["X"].default_value = _LIGHT[0]
    light.inputs["Y"].default_value = _LIGHT[1]
    light.inputs["Z"].default_value = _LIGHT[2]
    ndotl = tree.nodes.new("ShaderNodeVectorMath")
    ndotl.operation = "DOT_PRODUCT"
    tree.links.new(geometry.outputs["Normal"], ndotl.inputs[0])
    tree.links.new(light.outputs["Vector"], ndotl.inputs[1])
    lit = tree.nodes.new("ShaderNodeMapRange")
    lit.inputs["From Min"].default_value = -0.15
    lit.inputs["From Max"].default_value = 0.95
    tree.links.new(ndotl.outputs["Value"], lit.inputs["Value"])

    shade = lit.outputs["Result"]
    if preset in {"toon_ramp", "cel_anime", "noir_chiaroscuro", "ukiyo_e", "ligne_claire"}:
        ramp = tree.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.interpolation = "CONSTANT"
        stops = {
            "toon_ramp": (0.0, 0.28, 0.55, 0.82),
            "cel_anime": (0.0, 0.42, 0.78),
            "noir_chiaroscuro": (0.0, 0.62),
            "ukiyo_e": (0.0, 0.38, 0.72),
            "ligne_claire": (0.0, 0.55),
        }[preset]
        _set_ramp(ramp, stops)
        tree.links.new(lit.outputs["Result"], ramp.inputs["Fac"])
        shade = ramp.outputs["Color"]

    color = tree.nodes.new("ShaderNodeRGB")
    paint = tint
    if preset == "sumi_e":
        paint = np.array((0.12, 0.12, 0.13), dtype=np.float64)
    elif preset == "noir_chiaroscuro":
        paint = np.clip(tint * 0.35 + np.array((0.08, 0.08, 0.09)), 0.0, 1.0)
    elif preset == "ukiyo_e":
        paint = np.clip(tint * np.array((0.95, 0.82, 0.55)), 0.0, 1.0)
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
    elif preset in {"gouache", "impasto_oil", "sumi_e"}:
        patterned = _paint_breakup(tree, preset, patterned, seed)

    ao_mix = tree.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    _in(ao_mix, "Factor_Float").default_value = 0.55 if preset != "ligne_claire" else 0.25
    tree.links.new(patterned, _in(ao_mix, "A_Color"))
    tree.links.new(ao.outputs["Color"], _in(ao_mix, "B_Color"))

    rim = tree.nodes.new("ShaderNodeMix")
    rim.data_type = "RGBA"
    rim_color = (0.95, 0.95, 0.92, 1.0) if preset != "noir_chiaroscuro" else (0.75, 0.75, 0.78, 1.0)
    _in(rim, "B_Color").default_value = rim_color
    facing = tree.nodes.new("ShaderNodeMath")
    facing.operation = "MULTIPLY"
    facing.inputs[1].default_value = 0.55 if preset == "cel_anime" else 0.22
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
            dist = tree.nodes.new("ShaderNodeMath")
            dist.operation = "MULTIPLY_ADD"
            # radius from lighting: darker -> larger dots
            radius = tree.nodes.new("ShaderNodeMath")
            radius.operation = "SUBTRACT"
            radius.inputs[0].default_value = 0.48 if preset == "ben_day_comic" else 0.38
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
    _in(mix, "B_Color").default_value = (0.04, 0.04, 0.045, 1.0)
    tree.links.new(pattern.outputs["Value"], _in(mix, "Factor_Float"))
    tree.links.new(color_socket, _in(mix, "A_Color"))
    # Invert so lit paper stays light and shadows pick up the mark.
    invert = tree.nodes.new("ShaderNodeMath")
    invert.operation = "SUBTRACT"
    invert.inputs[0].default_value = 1.0
    tree.links.new(pattern.outputs["Value"], invert.inputs[1])
    tree.links.new(invert.outputs["Value"], _in(mix, "Factor_Float"))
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


def _set_ramp(node, stops) -> None:
    ramp = node.color_ramp
    while len(ramp.elements) > 1:
        ramp.elements.remove(ramp.elements[-1])
    ramp.elements[0].position = float(stops[0])
    ramp.elements[0].color = (float(stops[0]), float(stops[0]), float(stops[0]), 1.0)
    for stop in stops[1:]:
        element = ramp.elements.new(float(stop))
        element.color = (float(stop), float(stop), float(stop), 1.0)


def _albedo(preset, tint, resolution, seed):
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    image = np.zeros((resolution, resolution, 4), dtype=np.float64)
    bands = 0
    binary = False
    light = np.clip(0.15 + 0.85 * v, 0.0, 1.0)
    if preset in {"toon_ramp", "cel_anime", "ligne_claire", "ukiyo_e", "noir_chiaroscuro"}:
        steps_n = {"toon_ramp": 4, "cel_anime": 3, "ligne_claire": 2, "ukiyo_e": 3, "noir_chiaroscuro": 2}[preset]
        steps = np.floor(light * steps_n) / max(steps_n - 1, 1)
        image[..., :3] = tint * steps[..., None]
        bands = int(len(np.unique(np.round(steps, 3))))
    elif preset in {"gouache", "impasto_oil", "sumi_e"}:
        stroke = 0.5 + 0.5 * np.sin((u * 3.0 + v * 18.0) * np.pi + rng.random() * 0.2)
        image[..., :3] = tint * (0.65 + 0.35 * stroke)[..., None]
        if preset == "sumi_e":
            image[..., :3] = image[..., :3].mean(axis=2, keepdims=True)
        bands = 8
    elif preset in {"halftone", "ben_day_comic"}:
        freq = 14.0 if preset == "halftone" else 9.0
        dots = ((np.sin(u * np.pi * freq) > 0.2) & (np.sin(v * np.pi * freq) > 0.2)).astype(np.float64)
        tone = np.where(v < 0.65, dots, 1.0)
        image[..., :3] = tint * tone[..., None]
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
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return obj
    mesh = blinder.data.meshes.new(f"Stylized_{preset}")
    mesh.from_pydata(
        [(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0)],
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
