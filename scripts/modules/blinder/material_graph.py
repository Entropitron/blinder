# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Resolution-independent Cycles procedural graphs for material builders."""

from __future__ import annotations

import math

PROCEDURAL_NODES = (
    "ShaderNodeTexNoise",
    "ShaderNodeTexVoronoi",
    "ShaderNodeTexWave",
    "ShaderNodeTexBrick",
    "ShaderNodeAmbientOcclusion",
)


def check_bake_resolution(resolution: int) -> None:
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")


def check_bake(bake: bool) -> None:
    if not isinstance(bake, bool):
        raise ValueError("bake must be a boolean")


DISPLACEMENT_SCALE = {
    "bio_material": 0.012,
    "ceramic_material": 0.04,
    "creature_material": 0.02,
    "env_aging_material": 0.03,
    "fabric_material": 0.015,
    "finish_material": 0.02,
    "liquid_material": 0.02,
    "machined_material": 0.025,
    "material_from_image": 0.03,
    "material_library": 0.05,
    "material_mix": 0.03,
    "mineral_material": 0.06,
    "organic_props_material": 0.035,
    "paper_material": 0.02,
    "pattern_material": 0.045,
    "scifi_retro_material": 0.02,
    "tech_material": 0.02,
    "thermal_material": 0.04,
}


def check_displacement_scale(scale) -> float:
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        raise ValueError("displacement_scale must be a finite number >= 0")
    value = float(scale)
    if not math.isfinite(value) or value < 0.0:
        raise ValueError("displacement_scale must be a finite number >= 0")
    return value


def apply_displacement(material, module: str, displacement_scale=None, *, midlevel: float = 0.5, height_path: str | None = None) -> float:
    """Wire a procedural or baked height field into Material Output Displacement."""
    if module not in DISPLACEMENT_SCALE:
        raise ValueError(f"module {module!r} has no calibrated displacement scale")
    scale = DISPLACEMENT_SCALE[module] if displacement_scale is None else check_displacement_scale(displacement_scale)
    wire_displacement(material, scale, midlevel=midlevel, height_path=height_path)
    return scale


def wire_displacement(material, scale: float, *, midlevel: float = 0.5, height_path: str | None = None) -> None:
    """Connect height through ShaderNodeDisplacement. Scale 0 disables geometric displacement."""
    import blinder

    scale = check_displacement_scale(scale)
    tree = material.node_tree
    output = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
    for link in list(output.inputs["Displacement"].links):
        tree.links.remove(link)
    if scale == 0.0:
        material.displacement_method = "BUMP"
        return

    material.displacement_method = "BOTH"
    height_socket = None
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
    voronoi = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeTexVoronoi"), None)
    brick = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeTexBrick"), None)
    noise = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeTexNoise"), None)
    wave = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeTexWave"), None)
    sources = []
    if voronoi is not None:
        sources.append(voronoi.outputs["Distance"])
    if brick is not None:
        sources.append(brick.outputs["Factor"])
    if noise is not None:
        sources.append(noise.outputs["Factor"])
    if wave is not None:
        sources.append(wave.outputs["Factor"])
    if not sources:
        raise ValueError("procedural height needs a noise, voronoi, wave, or brick node")
    height = sources[0]
    for source in sources[1:]:
        mix = tree.nodes.new("ShaderNodeMix")
        mix.data_type = "FLOAT"
        _in(mix, "Factor_Float").default_value = 0.5
        tree.links.new(height, _in(mix, "A_Float"))
        tree.links.new(source, _in(mix, "B_Float"))
        height = _out(mix, "Result_Float")
    return height


def promote_procedural(material, seed: int, *, wear: bool = False, tint=None) -> None:
    """Drive the Principled BSDF from Cycles procedural nodes.

    Image textures may still be baked later for glTF/USDZ. The live material
    stays resolution-independent.
    """
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    metal = shader.inputs.get("Metallic")
    if metal is not None and metal.links:
        try:
            if float(metal.default_value) <= 0.0:
                metal.default_value = 1.0
        except Exception:
            pass
    for socket_name in ("Base Color", "Roughness", "Metallic", "Normal"):
        socket = shader.inputs.get(socket_name)
        if socket is None:
            continue
        for link in list(socket.links):
            tree.links.remove(link)
    _drop_unused_images(tree)

    coord = tree.nodes.new("ShaderNodeTexCoord")
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value = (float(seed) * 0.17, float(seed) * 0.11, 0.0)
    tree.links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 6.0
    noise.inputs["Detail"].default_value = 8.0
    tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    voronoi = tree.nodes.new("ShaderNodeTexVoronoi")
    voronoi.inputs["Scale"].default_value = 9.0
    tree.links.new(mapping.outputs["Vector"], voronoi.inputs["Vector"])

    wave = tree.nodes.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = 4.5
    tree.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

    brick = tree.nodes.new("ShaderNodeTexBrick")
    brick.inputs["Scale"].default_value = 5.0
    tree.links.new(mapping.outputs["Vector"], brick.inputs["Vector"])

    ao = tree.nodes.new("ShaderNodeAmbientOcclusion")
    ao.inputs["Distance"].default_value = 0.35

    mix_nv = tree.nodes.new("ShaderNodeMix")
    mix_nv.data_type = "RGBA"
    _in(mix_nv, "Factor_Float").default_value = 0.45
    tree.links.new(noise.outputs["Color"], _in(mix_nv, "A_Color"))
    tree.links.new(voronoi.outputs["Color"], _in(mix_nv, "B_Color"))

    mix_wb = tree.nodes.new("ShaderNodeMix")
    mix_wb.data_type = "RGBA"
    _in(mix_wb, "Factor_Float").default_value = 0.35
    tree.links.new(wave.outputs["Color"], _in(mix_wb, "A_Color"))
    tree.links.new(brick.outputs["Color"], _in(mix_wb, "B_Color"))

    mix_color = tree.nodes.new("ShaderNodeMix")
    mix_color.data_type = "RGBA"
    _in(mix_color, "Factor_Float").default_value = 0.5
    tree.links.new(_out(mix_nv, "Result_Color"), _in(mix_color, "A_Color"))
    tree.links.new(_out(mix_wb, "Result_Color"), _in(mix_color, "B_Color"))

    color_out = _out(mix_color, "Result_Color")
    if tint is not None:
        tint_mix = tree.nodes.new("ShaderNodeMix")
        tint_mix.data_type = "RGBA"
        tint_mix.blend_type = "MULTIPLY"
        _in(tint_mix, "Factor_Float").default_value = 0.85
        _in(tint_mix, "B_Color").default_value = (
            float(tint[0]),
            float(tint[1]),
            float(tint[2]),
            1.0,
        )
        tree.links.new(color_out, _in(tint_mix, "A_Color"))
        color_out = _out(tint_mix, "Result_Color")

    if wear:
        color_out = _wire_wear(tree, color_out, ao)

    tree.links.new(color_out, shader.inputs["Base Color"])

    rough_mix = tree.nodes.new("ShaderNodeMix")
    rough_mix.data_type = "FLOAT"
    _in(rough_mix, "Factor_Float").default_value = 0.5
    tree.links.new(noise.outputs["Factor"], _in(rough_mix, "A_Float"))
    tree.links.new(wave.outputs["Factor"], _in(rough_mix, "B_Float"))
    tree.links.new(_out(rough_mix, "Result_Float"), shader.inputs["Roughness"])

    bump = tree.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.25
    tree.links.new(voronoi.outputs["Distance"], bump.inputs["Height"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    ao_mul = tree.nodes.new("ShaderNodeMix")
    ao_mul.data_type = "RGBA"
    ao_mul.blend_type = "MULTIPLY"
    _in(ao_mul, "Factor_Float").default_value = 0.35
    tree.links.new(shader.inputs["Base Color"].links[0].from_socket, _in(ao_mul, "A_Color"))
    tree.links.new(ao.outputs["Color"], _in(ao_mul, "B_Color"))
    for link in list(shader.inputs["Base Color"].links):
        tree.links.remove(link)
    tree.links.new(_out(ao_mul, "Result_Color"), shader.inputs["Base Color"])


def _wire_wear(tree, color_socket, ao):
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    pointiness = tree.nodes.new("ShaderNodeMapRange")
    pointiness.inputs["From Min"].default_value = 0.35
    pointiness.inputs["From Max"].default_value = 0.7
    tree.links.new(geometry.outputs["Pointiness"], pointiness.inputs["Value"])

    separate = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(geometry.outputs["Normal"], separate.inputs["Vector"])

    cavity = tree.nodes.new("ShaderNodeMath")
    cavity.operation = "SUBTRACT"
    cavity.inputs[0].default_value = 1.0
    tree.links.new(ao.outputs["AO"], cavity.inputs[1])

    wear = tree.nodes.new("ShaderNodeMath")
    wear.operation = "MAXIMUM"
    tree.links.new(pointiness.outputs["Result"], wear.inputs[0])
    tree.links.new(cavity.outputs["Value"], wear.inputs[1])

    up = tree.nodes.new("ShaderNodeMath")
    up.operation = "MAXIMUM"
    tree.links.new(wear.outputs["Value"], up.inputs[0])
    tree.links.new(separate.outputs["Z"], up.inputs[1])

    worn = tree.nodes.new("ShaderNodeMix")
    worn.data_type = "RGBA"
    _in(worn, "B_Color").default_value = (0.22, 0.18, 0.12, 1.0)
    tree.links.new(up.outputs["Value"], _in(worn, "Factor_Float"))
    tree.links.new(color_socket, _in(worn, "A_Color"))
    return _out(worn, "Result_Color")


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


def _in(node, identifier):
    return next(socket for socket in node.inputs if socket.identifier == identifier)


def _out(node, identifier):
    return next(socket for socket in node.outputs if socket.identifier == identifier)


def baked_material(name: str, paths: dict, source=None):
    """Build a temporary image-texture material used only for raster export."""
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
    if source is not None:
        src = next(node for node in source.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
        for socket in src.inputs:
            if socket.name not in shader.inputs or shader.inputs[socket.name].links:
                continue
            try:
                shader.inputs[socket.name].default_value = socket.default_value
            except Exception:
                pass
        if src.inputs["Alpha"].links and albedo is not None:
            clip = tree.nodes.new("ShaderNodeMath")
            clip.operation = "GREATER_THAN"
            clip.inputs[1].default_value = 0.5
            tree.links.new(albedo.outputs["Alpha"], clip.inputs[0])
            tree.links.new(clip.outputs["Value"], shader.inputs["Alpha"])
        # Preserve glTF extension sockets and Cycles volume from the live material.
        for node in source.node_tree.nodes:
            if node.bl_idname == "ShaderNodeGroup" and node.name == "glTF Material Output":
                group = tree.nodes.new("ShaderNodeGroup")
                group.node_tree = node.node_tree
                group.name = node.name
                group.label = node.label
                for socket in node.inputs:
                    if socket.name in group.inputs and not socket.is_linked:
                        try:
                            group.inputs[socket.name].default_value = socket.default_value
                        except Exception:
                            pass
            if node.bl_idname in {"ShaderNodeVolumeAbsorption", "ShaderNodeVolumeScatter", "ShaderNodeAddShader"}:
                pass
        if source.node_tree.nodes and any(
            link.to_socket.name == "Volume"
            for link in source.node_tree.links
        ):
            absorb = next(
                (node for node in source.node_tree.nodes if node.bl_idname == "ShaderNodeVolumeAbsorption"),
                None,
            )
            if absorb is not None:
                from blinder.material_publish import wire_volume
                color = absorb.inputs["Color"].default_value
                density = float(absorb.inputs["Density"].default_value) or 1.0
                scatter = any(node.bl_idname == "ShaderNodeVolumeScatter" for node in source.node_tree.nodes)
                wire_volume(tree, output, color, 1.0 / density, scatter=scatter)
        source_disp = next(
            (node for node in source.node_tree.nodes if node.bl_idname == "ShaderNodeDisplacement"),
            None,
        )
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
