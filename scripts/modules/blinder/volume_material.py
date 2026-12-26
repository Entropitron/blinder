# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Standalone heterogeneous Cycles volumes.

The mesh is the volume domain: Material Output Surface stays unconnected and
ShaderNodeVolumePrincipled feeds Volume. Object-space noise and voronoi drive
density. Emissive presets add Blackbody temperature.
"""

from __future__ import annotations

import math
from pathlib import Path

# color, density, scale, anisotropy, emission_strength, blackbody_intensity, temperature, ramp_low, ramp_high
_PRESETS = {
    "cloud": ((0.92, 0.94, 0.97), 1.4, 2.8, 0.15, 0.0, 0.0, 0.0, 0.42, 0.78),
    "smoke": ((0.18, 0.18, 0.19), 2.6, 3.4, 0.35, 0.0, 0.0, 0.0, 0.38, 0.76),
    "fog": ((0.55, 0.62, 0.70), 0.85, 1.6, 0.05, 0.0, 0.0, 0.0, 0.28, 0.75),
    "mist": ((0.78, 0.82, 0.86), 0.35, 1.2, 0.0, 0.0, 0.0, 0.0, 0.32, 0.74),
    "fire": ((1.0, 0.38, 0.06), 3.2, 4.5, 0.2, 8.0, 1.0, 1800.0, 0.36, 0.72),
    "plasma": ((0.35, 0.55, 1.0), 2.4, 5.2, -0.15, 12.0, 0.85, 6500.0, 0.35, 0.74),
    "nebula": ((0.42, 0.18, 0.72), 1.1, 2.2, 0.45, 3.5, 0.4, 4200.0, 0.38, 0.78),
}


def create(
    output_dir: str,
    *,
    preset: str = "cloud",
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    density: float | None = None,
    scale: float | None = None,
    noise_scale: float | None = None,
    density_min: float = 0.0,
    density_max: float | None = None,
    edge_softness: float = 0.25,
    anisotropy: float | None = None,
    color: list | None = None,
    temperature: float | None = None,
) -> dict:
    """Create a heterogeneous volume-only ``preset`` material and optionally export."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    from blinder.material_publish import check_flags
    check_flags(export=export, create_object=create_object, overwrite=overwrite)

    (
        base_color,
        base_density,
        base_scale,
        base_aniso,
        emission,
        blackbody,
        base_temp,
        ramp_low,
        ramp_high,
    ) = _PRESETS[preset]
    density_value = base_density if density is None else _finite(density, "density", minimum=0.0)
    scale_value = base_scale if scale is None else _finite(scale, "scale", minimum=0.0, exclusive=True)
    noise_scale_value = (
        1.0 if noise_scale is None else _finite(noise_scale, "noise_scale", minimum=0.0, exclusive=True)
    )
    d_min = _finite(density_min, "density_min", minimum=0.0)
    d_max = density_value if density_max is None else _finite(density_max, "density_max", minimum=0.0)
    if d_max < d_min:
        raise ValueError("density_max must be >= density_min")
    softness = _finite(edge_softness, "edge_softness", minimum=0.0, maximum=1.0)
    aniso_value = base_aniso if anisotropy is None else _finite(anisotropy, "anisotropy", minimum=-1.0, maximum=1.0)
    temp_value = base_temp if temperature is None else _finite(temperature, "temperature", minimum=0.0)
    tint = base_color if color is None else _color(color)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    material = _material(
        preset,
        seed,
        tint,
        scale_value,
        noise_scale_value,
        d_min,
        d_max,
        softness,
        ramp_low,
        ramp_high,
        aniso_value,
        emission,
        blackbody,
        temp_value,
    )
    assign(target, material)

    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=True)
    tree = material.node_tree
    output = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
    volume = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeVolumePrincipled")
    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in tree.nodes}),
        "surface_linked": bool(output.inputs["Surface"].links),
        "volume_linked": bool(output.inputs["Volume"].links),
        "density": float(d_max),
        "density_min": float(d_min),
        "density_max": float(d_max),
        "noise_scale": float(noise_scale_value),
        "edge_softness": float(softness),
        "anisotropy": float(volume.inputs["Anisotropy"].default_value),
        "temperature": float(volume.inputs["Temperature"].default_value),
        "files": exported,
    }


def _material(
    preset,
    seed,
    color,
    scale,
    noise_scale,
    density_min,
    density_max,
    edge_softness,
    ramp_low,
    ramp_high,
    anisotropy,
    emission,
    blackbody,
    temperature,
):
    import blinder

    material = blinder.data.materials.new(f"Volume_{preset}")
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    volume = tree.nodes.new("ShaderNodeVolumePrincipled")
    volume.inputs["Color"].default_value = (float(color[0]), float(color[1]), float(color[2]), 1.0)
    volume.inputs["Absorption Color"].default_value = (
        float(color[0]) * 0.35,
        float(color[1]) * 0.35,
        float(color[2]) * 0.35,
        1.0,
    )
    volume.inputs["Anisotropy"].default_value = float(anisotropy)
    volume.inputs["Emission Strength"].default_value = float(emission)
    volume.inputs["Emission Color"].default_value = (float(color[0]), float(color[1]), float(color[2]), 1.0)
    volume.inputs["Blackbody Intensity"].default_value = float(blackbody if temperature > 0.0 else 0.0)
    volume.inputs["Temperature"].default_value = float(temperature if temperature > 0.0 else 1000.0)

    coord = tree.nodes.new("ShaderNodeTexCoord")
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value = (float(seed) * 0.17, float(seed) * 0.11, float(seed) * 0.07)
    mapping.inputs["Scale"].default_value = (float(scale), float(scale), float(scale))
    tree.links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.noise_dimensions = "3D"
    noise.inputs["Scale"].default_value = float(noise_scale)
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Roughness"].default_value = 0.58
    tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    voronoi = tree.nodes.new("ShaderNodeTexVoronoi")
    voronoi.inputs["Scale"].default_value = float(noise_scale) * 1.35
    tree.links.new(mapping.outputs["Vector"], voronoi.inputs["Vector"])

    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "FLOAT"
    _in(mix, "Factor_Float").default_value = 0.32 if preset in {"cloud", "nebula", "mist"} else 0.45
    tree.links.new(noise.outputs["Factor"], _in(mix, "A_Float"))
    tree.links.new(voronoi.outputs["Distance"], _in(mix, "B_Float"))

    # ColorRamp carves clear gaps and billowing peaks so volumes read as heterogeneous out of the box.
    ramp = tree.nodes.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.interpolation = "EASE"
    cr.elements[0].position = float(ramp_low)
    cr.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    cr.elements[1].position = float(ramp_high)
    cr.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    tree.links.new(_out(mix, "Result_Float"), ramp.inputs["Fac"])

    density_range = tree.nodes.new("ShaderNodeMapRange")
    density_range.clamp = True
    density_range.inputs["From Min"].default_value = 0.0
    density_range.inputs["From Max"].default_value = 1.0
    density_range.inputs["To Min"].default_value = float(density_min)
    density_range.inputs["To Max"].default_value = float(density_max)
    tree.links.new(ramp.outputs["Color"], density_range.inputs["Value"])
    density_socket = density_range.outputs["Result"]

    if edge_softness > 0.0:
        radial = tree.nodes.new("ShaderNodeVectorMath")
        radial.operation = "LENGTH"
        tree.links.new(coord.outputs["Object"], radial.inputs[0])

        falloff = tree.nodes.new("ShaderNodeMapRange")
        falloff.interpolation_type = "SMOOTHSTEP"
        falloff.clamp = True
        inner = max(0.02, 0.55 - float(edge_softness) * 0.45)
        falloff.inputs["From Min"].default_value = inner
        falloff.inputs["From Max"].default_value = 0.62
        falloff.inputs["To Min"].default_value = 1.0
        falloff.inputs["To Max"].default_value = 0.0
        tree.links.new(radial.outputs["Value"], falloff.inputs["Value"])

        edge_mul = tree.nodes.new("ShaderNodeMath")
        edge_mul.operation = "MULTIPLY"
        tree.links.new(density_socket, edge_mul.inputs[0])
        tree.links.new(falloff.outputs["Result"], edge_mul.inputs[1])
        density_socket = edge_mul.outputs["Value"]

    tree.links.new(density_socket, volume.inputs["Density"])

    if temperature > 0.0 and blackbody > 0.0:
        blackbody_node = tree.nodes.new("ShaderNodeBlackbody")
        blackbody_node.inputs["Temperature"].default_value = float(temperature)
        tree.links.new(blackbody_node.outputs["Color"], volume.inputs["Emission Color"])

    tree.links.new(volume.outputs["Volume"], output.inputs["Volume"])
    return material


def _target(name: str | None, preset: str):
    import blinder

    if name:
        target = blinder.data.objects.get(name)
        if target is None or target.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return target
    mesh = blinder.data.meshes.new(f"Volume_{preset}")
    verts = [
        (-0.5, -0.5, -0.5),
        (0.5, -0.5, -0.5),
        (0.5, 0.5, -0.5),
        (-0.5, 0.5, -0.5),
        (-0.5, -0.5, 0.5),
        (0.5, -0.5, 0.5),
        (0.5, 0.5, 0.5),
        (-0.5, 0.5, 0.5),
    ]
    faces = [
        (0, 1, 2, 3),
        (4, 7, 6, 5),
        (0, 4, 5, 1),
        (1, 5, 6, 2),
        (2, 6, 7, 3),
        (3, 7, 4, 0),
    ]
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _finite(value, label: str, *, minimum: float | None = None, maximum: float | None = None, exclusive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    if minimum is not None and (number <= minimum if exclusive else number < minimum):
        bound = ">" if exclusive else ">="
        raise ValueError(f"{label} must be {bound} {minimum}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{label} must be <= {maximum}")
    return number


def _color(color) -> tuple[float, float, float]:
    if not isinstance(color, (list, tuple)) or len(color) != 3:
        raise ValueError("color must be an RGB triple")
    channels = tuple(_finite(channel, "color", minimum=0.0, maximum=1.0) for channel in color)
    return channels


def _in(node, identifier):
    return next(socket for socket in node.inputs if socket.identifier == identifier)


def _out(node, identifier):
    return next(socket for socket in node.outputs if socket.identifier == identifier)
