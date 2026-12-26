# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hex-lattice 3-tap stochastic anti-tiling shader node group for Cycles.

Breaks up visible macro repetition on tiled image textures by sampling three
Voronoi-offset, per-cell-rotated/shifted UV taps and blending them with
normalized soft-edge weights. Works for both sRGB color maps and Non-Color
data/normal maps inside Blender 5.3 Cycles shader node trees.
"""

from __future__ import annotations

_GROUP_NAME = "BlinderStochasticHexUV"


def ensure_stochastic_tiling_group():
    """Return (or create) the reusable ``BlinderStochasticHexUV`` node group."""
    import blinder

    existing = blinder.data.node_groups.get(_GROUP_NAME)
    if existing is not None:
        return existing

    group = blinder.data.node_groups.new(_GROUP_NAME, "ShaderNodeTree")
    iface = group.interface

    in_uv = iface.new_socket(name="UV", in_out="INPUT", socket_type="NodeSocketVector")
    in_scale = iface.new_socket(name="Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    in_scale.default_value = 1.0
    in_scale.min_value = 0.01
    in_rot = iface.new_socket(name="Rotation", in_out="INPUT", socket_type="NodeSocketFloat")
    in_rot.default_value = 0.35
    in_rot.min_value = 0.0
    in_rot.max_value = 1.0
    in_blend = iface.new_socket(name="Blend", in_out="INPUT", socket_type="NodeSocketFloat")
    in_blend.default_value = 0.30
    in_blend.min_value = 0.02
    in_blend.max_value = 1.0
    _ = in_uv

    for out_name in ("UV_A", "UV_B", "UV_C"):
        iface.new_socket(name=out_name, in_out="OUTPUT", socket_type="NodeSocketVector")
    for out_name in ("Weight_A", "Weight_B", "Weight_C"):
        iface.new_socket(name=out_name, in_out="OUTPUT", socket_type="NodeSocketFloat")

    nodes = group.nodes
    links = group.links

    g_in = nodes.new("NodeGroupInput")
    g_in.location = (-1200, 0)
    g_out = nodes.new("NodeGroupOutput")
    g_out.location = (760, 0)

    # Scale UV once before 3 shifted Voronoi cell lattices.
    uv_scaled = nodes.new("ShaderNodeVectorMath")
    uv_scaled.operation = "SCALE"
    uv_scaled.location = (-960, 0)
    links.new(g_in.outputs["UV"], uv_scaled.inputs[0])
    links.new(g_in.outputs["Scale"], uv_scaled.inputs["Scale"])

    # Convert normalized Rotation [0, 1] -> radians [0, 2*pi].
    rot_rad = nodes.new("ShaderNodeMath")
    rot_rad.operation = "MULTIPLY"
    rot_rad.location = (-960, -240)
    rot_rad.inputs[1].default_value = 6.283185307179586
    links.new(g_in.outputs["Rotation"], rot_rad.inputs[0])

    # Three mutually shifted hexagonal/triangular lattice offsets so cell borders never align.
    tap_specs = (
        ("A", (0.0, 0.0, 0.0), 300),
        ("B", (0.37, 0.64, 0.0), 0),
        ("C", (0.74, 0.28, 0.0), -300),
    )

    raw_weights = []
    for tag, offset, y in tap_specs:
        shift = nodes.new("ShaderNodeVectorMath")
        shift.operation = "ADD"
        shift.location = (-740, y)
        shift.inputs[1].default_value = offset
        links.new(uv_scaled.outputs["Vector"], shift.inputs[0])

        # F1 Voronoi gives per-cell random Color (used for random UV offset + rotation)
        # and Distance (smaller near cell center -> larger tap weight).
        vor = nodes.new("ShaderNodeTexVoronoi")
        vor.voronoi_dimensions = "2D"
        vor.feature = "F1"
        vor.location = (-520, y)
        vor.inputs["Scale"].default_value = 1.0
        vor.inputs["Randomness"].default_value = 0.85
        links.new(shift.outputs["Vector"], vor.inputs["Vector"])

        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (-300, y + 60)
        links.new(vor.outputs["Color"], sep.inputs["Color"])

        # Per-cell angle = (Blue - 0.5) * rot_rad.
        angle_center = nodes.new("ShaderNodeMath")
        angle_center.operation = "SUBTRACT"
        angle_center.location = (-100, y + 110)
        angle_center.inputs[1].default_value = 0.5
        links.new(sep.outputs["Blue"], angle_center.inputs[0])

        angle = nodes.new("ShaderNodeMath")
        angle.operation = "MULTIPLY"
        angle.location = (80, y + 110)
        links.new(angle_center.outputs["Value"], angle.inputs[0])
        links.new(rot_rad.outputs["Value"], angle.inputs[1])

        # Rotate scaled UV around cell center (Position) using VectorRotate Z-axis.
        vrot = nodes.new("ShaderNodeVectorRotate")
        vrot.rotation_type = "Z_AXIS"
        vrot.location = (260, y + 80)
        links.new(uv_scaled.outputs["Vector"], vrot.inputs["Vector"])
        links.new(vor.outputs["Position"], vrot.inputs["Center"])
        links.new(angle.outputs["Value"], vrot.inputs["Angle"])

        # Add per-cell random UV offset (Red, Green, 0).
        comb = nodes.new("ShaderNodeCombineXYZ")
        comb.location = (80, y - 10)
        links.new(sep.outputs["Red"], comb.inputs["X"])
        links.new(sep.outputs["Green"], comb.inputs["Y"])

        uv_tap = nodes.new("ShaderNodeVectorMath")
        uv_tap.operation = "ADD"
        uv_tap.location = (460, y + 60)
        links.new(vrot.outputs["Vector"], uv_tap.inputs[0])
        links.new(comb.outputs["Vector"], uv_tap.inputs[1])
        links.new(uv_tap.outputs["Vector"], g_out.inputs[f"UV_{tag}"])

        # Smooth radial cell weight: clamp(1 - Distance / max(Blend, 0.05), 0.001, 1.0)^2
        inv_dist = nodes.new("ShaderNodeMapRange")
        inv_dist.clamp = True
        inv_dist.interpolation_type = "SMOOTHSTEP"
        inv_dist.location = (-100, y - 100)
        inv_dist.inputs["From Min"].default_value = 0.0
        inv_dist.inputs["To Min"].default_value = 1.0
        inv_dist.inputs["To Max"].default_value = 0.001
        links.new(vor.outputs["Distance"], inv_dist.inputs["Value"])

        # Map Blend [0.02, 1.0] -> From Max [0.55, 1.25] so soft blend widens overlap.
        blend_range = nodes.new("ShaderNodeMapRange")
        blend_range.clamp = True
        blend_range.location = (-300, y - 120)
        blend_range.inputs["From Min"].default_value = 0.02
        blend_range.inputs["From Max"].default_value = 1.0
        blend_range.inputs["To Min"].default_value = 0.55
        blend_range.inputs["To Max"].default_value = 1.25
        links.new(g_in.outputs["Blend"], blend_range.inputs["Value"])
        links.new(blend_range.outputs["Result"], inv_dist.inputs["From Max"])

        w_sq = nodes.new("ShaderNodeMath")
        w_sq.operation = "POWER"
        w_sq.location = (100, y - 120)
        w_sq.inputs[1].default_value = 2.0
        links.new(inv_dist.outputs["Result"], w_sq.inputs[0])
        raw_weights.append((tag, y, w_sq.outputs["Value"]))

    # Normalize weights: sum = wA + wB + wC; Wi = wi / max(sum, 1e-5).
    sum_ab = nodes.new("ShaderNodeMath")
    sum_ab.operation = "ADD"
    sum_ab.location = (280, -460)
    links.new(raw_weights[0][2], sum_ab.inputs[0])
    links.new(raw_weights[1][2], sum_ab.inputs[1])

    sum_abc = nodes.new("ShaderNodeMath")
    sum_abc.operation = "ADD"
    sum_abc.location = (440, -460)
    links.new(sum_ab.outputs["Value"], sum_abc.inputs[0])
    links.new(raw_weights[2][2], sum_abc.inputs[1])

    for tag, y, w_sock in raw_weights:
        div = nodes.new("ShaderNodeMath")
        div.operation = "DIVIDE"
        div.location = (560, y - 120)
        links.new(w_sock, div.inputs[0])
        links.new(sum_abc.outputs["Value"], div.inputs[1])
        links.new(div.outputs["Value"], g_out.inputs[f"Weight_{tag}"])

    return group


def apply_stochastic_tiling(
    material,
    *,
    scale: float = 1.0,
    rotation: float = 0.35,
    blend: float = 0.30,
) -> dict:
    """Wrap image texture samplers in ``material`` with 3-tap hex stochastic tiling.

    Each ``ShaderNodeTexImage`` node with an assigned image is expanded into
    3 synchronized taps (``UV_A``, ``UV_B``, ``UV_C``) blended by normalized
    hex weights (``Weight_A``, ``Weight_B``, ``Weight_C``) so every PBR map
    (albedo, roughness, metallic, normal, AO, height) stays locked in phase.
    """
    tree = getattr(material, "node_tree", None)
    if tree is None:
        raise ValueError("material has no shader node tree")

    images = [
        node for node in list(tree.nodes)
        if node.bl_idname == "ShaderNodeTexImage" and node.image is not None
    ]
    if not images:
        return {"applied": False, "samplers_wrapped": 0, "group": _GROUP_NAME}

    group_data = ensure_stochastic_tiling_group()
    nodes = tree.nodes
    links = tree.links

    coord = nodes.new("ShaderNodeTexCoord")
    coord.location = (-1320, 0)

    hex_node = nodes.new("ShaderNodeGroup")
    hex_node.name = "StochasticHexUV"
    hex_node.label = "Stochastic Hex UV"
    hex_node.node_tree = group_data
    hex_node.location = (-1100, 0)
    hex_node.inputs["Scale"].default_value = float(scale)
    hex_node.inputs["Rotation"].default_value = float(rotation)
    hex_node.inputs["Blend"].default_value = float(blend)

    # Respect an existing UV vector input from the first image node if present.
    first_uv_links = images[0].inputs["Vector"].links
    if first_uv_links:
        links.new(first_uv_links[0].from_socket, hex_node.inputs["UV"])
    else:
        links.new(coord.outputs["UV"], hex_node.inputs["UV"])

    # Compute mix_ab_factor = Weight_B / max(Weight_A + Weight_B, 1e-5) once for all maps.
    w_ab = nodes.new("ShaderNodeMath")
    w_ab.operation = "ADD"
    w_ab.location = (-860, -240)
    links.new(hex_node.outputs["Weight_A"], w_ab.inputs[0])
    links.new(hex_node.outputs["Weight_B"], w_ab.inputs[1])

    w_ab_safe = nodes.new("ShaderNodeMath")
    w_ab_safe.operation = "MAXIMUM"
    w_ab_safe.location = (-680, -240)
    w_ab_safe.inputs[1].default_value = 1.0e-5
    links.new(w_ab.outputs["Value"], w_ab_safe.inputs[0])

    fac_ab = nodes.new("ShaderNodeMath")
    fac_ab.operation = "DIVIDE"
    fac_ab.use_clamp = True
    fac_ab.location = (-500, -240)
    links.new(hex_node.outputs["Weight_B"], fac_ab.inputs[0])
    links.new(w_ab_safe.outputs["Value"], fac_ab.inputs[1])

    wrapped = 0
    for idx, tex_a in enumerate(images):
        downstream_color = [link.to_socket for link in list(tex_a.outputs["Color"].links)]
        downstream_alpha = [link.to_socket for link in list(tex_a.outputs["Alpha"].links)]
        if not downstream_color and not downstream_alpha:
            continue

        # Clear existing vector link on tex_a and bind UV_A.
        for link in list(tex_a.inputs["Vector"].links):
            links.remove(link)
        links.new(hex_node.outputs["UV_A"], tex_a.inputs["Vector"])

        bx, by = float(tex_a.location.x), float(tex_a.location.y)

        tex_b = nodes.new("ShaderNodeTexImage")
        tex_b.image = tex_a.image
        tex_b.interpolation = tex_a.interpolation
        tex_b.extension = tex_a.extension
        tex_b.location = (bx, by - 260)
        links.new(hex_node.outputs["UV_B"], tex_b.inputs["Vector"])

        tex_c = nodes.new("ShaderNodeTexImage")
        tex_c.image = tex_a.image
        tex_c.interpolation = tex_a.interpolation
        tex_c.extension = tex_a.extension
        tex_c.location = (bx, by - 520)
        links.new(hex_node.outputs["UV_C"], tex_c.inputs["Vector"])

        if downstream_color:
            for link in list(tex_a.outputs["Color"].links):
                links.remove(link)
            mix_ab = nodes.new("ShaderNodeMix")
            mix_ab.data_type = "RGBA"
            mix_ab.clamp_factor = True
            mix_ab.location = (bx + 280, by - 120)
            links.new(fac_ab.outputs["Value"], mix_ab.inputs["Factor"])
            links.new(tex_a.outputs["Color"], mix_ab.inputs["A"])
            links.new(tex_b.outputs["Color"], mix_ab.inputs["B"])

            mix_abc = nodes.new("ShaderNodeMix")
            mix_abc.data_type = "RGBA"
            mix_abc.clamp_factor = True
            mix_abc.location = (bx + 480, by - 120)
            links.new(hex_node.outputs["Weight_C"], mix_abc.inputs["Factor"])
            links.new(mix_ab.outputs["Result"], mix_abc.inputs["A"])
            links.new(tex_c.outputs["Color"], mix_abc.inputs["B"])

            for target in downstream_color:
                links.new(mix_abc.outputs["Result"], target)

        if downstream_alpha:
            for link in list(tex_a.outputs["Alpha"].links):
                links.remove(link)
            amix_ab = nodes.new("ShaderNodeMix")
            amix_ab.data_type = "FLOAT"
            amix_ab.clamp_factor = True
            amix_ab.location = (bx + 280, by - 360)
            links.new(fac_ab.outputs["Value"], amix_ab.inputs["Factor"])
            links.new(tex_a.outputs["Alpha"], amix_ab.inputs["A"])
            links.new(tex_b.outputs["Alpha"], amix_ab.inputs["B"])

            amix_abc = nodes.new("ShaderNodeMix")
            amix_abc.data_type = "FLOAT"
            amix_abc.clamp_factor = True
            amix_abc.location = (bx + 480, by - 360)
            links.new(hex_node.outputs["Weight_C"], amix_abc.inputs["Factor"])
            links.new(amix_ab.outputs["Result"], amix_abc.inputs["A"])
            links.new(tex_c.outputs["Alpha"], amix_abc.inputs["B"])

            for target in downstream_alpha:
                links.new(amix_abc.outputs["Result"], target)

        wrapped += 1

    return {
        "applied": wrapped > 0,
        "samplers_wrapped": wrapped,
        "group": _GROUP_NAME,
        "scale": float(scale),
        "rotation": float(rotation),
        "blend": float(blend),
    }
