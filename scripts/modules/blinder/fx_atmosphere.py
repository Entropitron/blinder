# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Atmospheric and energy FX presets for preview and export.

God rays combine light cards with a volume-scatter world. Fog layers drift
above the ground. Shields and holograms use Fresnel emission. Weather presets
cover rain, snow, sandstorm, and neon haze.
"""

from __future__ import annotations

import math
from pathlib import Path

_PRESETS = (
    "god_rays",
    "fog",
    "shield",
    "hologram",
    "rain",
    "snow",
    "sandstorm",
    "neon_haze",
)


def create(
    output_dir: str,
    *,
    preset: str = "fog",
    preview: bool = False,
    seed: int = 0,
) -> dict:
    """Build ``preset`` in the current scene and export glTF plus USDZ."""
    import blinder
    from .usd_package import package_usdz

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if not isinstance(preview, bool):
        raise TypeError("preview must be a boolean")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    builders = {
        "god_rays": _god_rays,
        "fog": _fog,
        "shield": _shield,
        "hologram": _hologram,
        "rain": _rain,
        "snow": _snow,
        "sandstorm": _sandstorm,
        "neon_haze": _neon_haze,
    }
    built = builders[preset](seed)
    preview_path = None
    if preview:
        preview_path = str(out / f"{preset}_preview.png")
        _preview(preview_path)

    glb = out / f"{preset}.glb"
    usda = out / f"{preset}.usda"
    packed = out / f"{preset}_usdz"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", export_animations=True)
    blinder.ops.wm.usd_export(filepath=str(usda), export_animation=True)
    package_usdz(str(usda), str(packed))
    usdz = packed / "asset.usdz"
    return {
        "ok": True,
        "preset": preset,
        "objects": built["objects"],
        "materials": built["materials"],
        "nodes": built["nodes"],
        "world_volume": built.get("world_volume", False),
        "preview": preview_path,
        "files": {
            "glb": str(glb),
            "usd": str(usda),
            "usdz": str(usdz) if usdz.exists() else None,
        },
    }


def _god_rays(seed: int) -> dict:
    import blinder

    objects = []
    material = _card_material("GodRay", (1.0, 0.92, 0.7, 1.0), alpha=0.35, emission=2.0)
    for index in range(4):
        card = _card(f"GodRay_{index}", width=0.15, height=2.4)
        card.location = ((index - 1.5) * 0.35, 0.0, 1.2)
        card.rotation_euler = (0.4, 0.0, 0.15 * index)
        card.data.materials.append(material)
        objects.append(card.name)
    light_data = blinder.data.lights.new("GodRaySun", "SUN")
    light_data.energy = 4.0
    light = blinder.data.objects.new("GodRaySun", light_data)
    light.rotation_euler = (0.6, 0.2, 0.3)
    blinder.context.scene.collection.objects.link(light)
    objects.append(light.name)
    _world_volume((0.8, 0.85, 1.0), density=0.04)
    return {
        "objects": objects,
        "materials": [material.name],
        "nodes": _node_types(material),
        "world_volume": _world_has("VOLUME_SCATTER"),
    }


def _fog(seed: int) -> dict:
    objects = []
    material = _card_material("GroundFog", (0.75, 0.8, 0.85, 1.0), alpha=0.28, emission=0.2)
    for index in range(3):
        layer = _card(f"FogLayer_{index}", width=4.0, height=4.0)
        layer.location = (0.0, 0.0, 0.15 + index * 0.25)
        layer.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
        layer.data.materials.append(material)
        layer.keyframe_insert("location", frame=1)
        layer.location.x = 0.4 + index * 0.1
        layer.keyframe_insert("location", frame=16)
        objects.append(layer.name)
    _world_volume((0.7, 0.75, 0.8), density=0.02)
    return {
        "objects": objects,
        "materials": [material.name],
        "nodes": _node_types(material),
        "world_volume": _world_has("VOLUME_SCATTER"),
    }


def _shield(seed: int) -> dict:
    mesh = _uv_sphere("EnergyShield", 0.8)
    material = _fresnel_material("EnergyShield", (0.2, 0.7, 1.0, 1.0), hologram=False)
    mesh.data.materials.append(material)
    return {
        "objects": [mesh.name],
        "materials": [material.name],
        "nodes": _node_types(material),
        "world_volume": False,
    }


def _hologram(seed: int) -> dict:
    card = _card("Hologram", width=1.2, height=1.8)
    card.location = (0.0, 0.0, 0.9)
    material = _fresnel_material("Hologram", (0.2, 1.0, 0.85, 1.0), hologram=True)
    card.data.materials.append(material)
    return {
        "objects": [card.name],
        "materials": [material.name],
        "nodes": _node_types(material),
        "world_volume": False,
    }


def _rain(seed: int) -> dict:
    return _weather("rain", seed, count=16, color=(0.6, 0.75, 0.95, 1.0), fall=1.4, size=(0.01, 0.18))


def _snow(seed: int) -> dict:
    return _weather("snow", seed, count=12, color=(0.9, 0.93, 1.0, 1.0), fall=0.35, size=(0.04, 0.04))


def _sandstorm(seed: int) -> dict:
    built = _weather("sandstorm", seed, count=18, color=(0.72, 0.55, 0.28, 1.0), fall=0.1, size=(0.08, 0.03))
    _world_volume((0.7, 0.5, 0.25), density=0.08)
    built["world_volume"] = _world_has("VOLUME_SCATTER")
    return built


def _neon_haze(seed: int) -> dict:
    built = _fog(seed)
    card = _card("NeonHaze", width=2.0, height=1.2)
    card.location = (0.0, -1.2, 0.8)
    material = _fresnel_material("NeonHaze", (1.0, 0.2, 0.8, 1.0), hologram=True)
    card.data.materials.append(material)
    built["objects"].append(card.name)
    built["materials"].append(material.name)
    built["nodes"] = sorted(set(built["nodes"]) | set(_node_types(material)))
    _world_volume((0.4, 0.1, 0.6), density=0.05)
    built["world_volume"] = True
    return built


def _weather(preset, seed, count, color, fall, size) -> dict:
    import numpy as np

    rng = np.random.default_rng(seed)
    material = _card_material(preset, color, alpha=0.8, emission=0.4)
    objects = []
    for index in range(count):
        flake = _card(f"{preset}_{index:02d}", width=size[0], height=size[1])
        x = float(rng.uniform(-1.2, 1.2))
        y = float(rng.uniform(-1.2, 1.2))
        z = float(rng.uniform(0.4, 2.0))
        flake.location = (x, y, z)
        flake.data.materials.append(material)
        flake.keyframe_insert("location", frame=1)
        flake.location = (x + 0.15, y, max(0.05, z - fall))
        flake.keyframe_insert("location", frame=16)
        objects.append(flake.name)
    return {
        "objects": objects,
        "materials": [material.name],
        "nodes": _node_types(material),
        "world_volume": False,
    }


def _card(name: str, width: float, height: float):
    import blinder

    mesh = blinder.data.meshes.new(name)
    hw, hh = width * 0.5, height * 0.5
    mesh.from_pydata([(-hw, 0.0, -hh), (hw, 0.0, -hh), (hw, 0.0, hh), (-hw, 0.0, hh)], [], [(0, 1, 2, 3)])
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _uv_sphere(name: str, radius: float):
    import blinder

    mesh = blinder.data.meshes.new(name)
    verts = []
    faces = []
    rings, segs = 8, 12
    verts.append((0.0, 0.0, radius))
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        for seg in range(segs):
            theta = math.tau * seg / segs
            verts.append((
                radius * math.sin(phi) * math.cos(theta),
                radius * math.sin(phi) * math.sin(theta),
                radius * math.cos(phi),
            ))
    verts.append((0.0, 0.0, -radius))
    for seg in range(segs):
        faces.append((0, 1 + seg, 1 + (seg + 1) % segs))
    for ring in range(rings - 2):
        for seg in range(segs):
            a = 1 + ring * segs + seg
            b = 1 + ring * segs + (seg + 1) % segs
            c = 1 + (ring + 1) * segs + (seg + 1) % segs
            d = 1 + (ring + 1) * segs + seg
            faces.append((a, d, c, b))
    south = len(verts) - 1
    base = 1 + (rings - 2) * segs
    for seg in range(segs):
        faces.append((south, base + (seg + 1) % segs, base + seg))
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    obj.location = (0.0, 0.0, radius)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _card_material(name, color, alpha, emission):
    import blinder

    material = blinder.data.materials.new(name)
    material.use_nodes = True
    material.blend_method = "BLEND"
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = color
    shader.inputs["Alpha"].default_value = alpha
    if "Emission Color" in shader.inputs:
        shader.inputs["Emission Color"].default_value = color
        shader.inputs["Emission Strength"].default_value = emission
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return material


def _fresnel_material(name, color, hologram: bool):
    import blinder

    material = blinder.data.materials.new(name)
    material.use_nodes = True
    material.blend_method = "BLEND"
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    fresnel = nodes.new("ShaderNodeFresnel")
    fresnel.inputs["IOR"].default_value = 1.2
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = color
    emission.inputs["Strength"].default_value = 3.0
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    mix = nodes.new("ShaderNodeMixShader")
    links.new(fresnel.outputs["Fac"], mix.inputs["Fac"])
    links.new(transparent.outputs["BSDF"], mix.inputs[1])
    links.new(emission.outputs["Emission"], mix.inputs[2])
    if hologram:
        wave = nodes.new("ShaderNodeTexWave")
        wave.inputs["Scale"].default_value = 12.0
        math_node = nodes.new("ShaderNodeMath")
        math_node.operation = "MULTIPLY"
        links.new(fresnel.outputs["Fac"], math_node.inputs[0])
        links.new(wave.outputs["Fac"], math_node.inputs[1])
        links.new(math_node.outputs["Value"], mix.inputs["Fac"])
    links.new(mix.outputs["Shader"], output.inputs["Surface"])
    return material


def _world_volume(color, density: float) -> None:
    import blinder

    world = blinder.context.scene.world
    if world is None:
        world = blinder.data.worlds.new("AtmosphereWorld")
        blinder.context.scene.world = world
    world.use_nodes = True
    tree = world.node_tree
    output = next((node for node in tree.nodes if node.type == "OUTPUT_WORLD"), None)
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputWorld")
    scatter = tree.nodes.new("ShaderNodeVolumeScatter")
    scatter.inputs["Color"].default_value = (*color, 1.0)
    scatter.inputs["Density"].default_value = density
    tree.links.new(scatter.outputs["Volume"], output.inputs["Volume"])


def _world_has(node_type: str) -> bool:
    import blinder

    world = blinder.context.scene.world
    if world is None or world.node_tree is None:
        return False
    return any(node.type == node_type for node in world.node_tree.nodes)


def _node_types(material) -> list[str]:
    return sorted({node.bl_idname for node in material.node_tree.nodes})


def _preview(path: str) -> None:
    import blinder

    scene = blinder.context.scene
    camera_data = blinder.data.cameras.new("AtmosphereCamera")
    camera = blinder.data.objects.new("AtmosphereCamera", camera_data)
    camera.location = (3.0, -3.0, 2.0)
    camera.rotation_euler = (1.1, 0.0, 0.8)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.filepath = path
    scene.render.image_settings.file_format = "PNG"
    blinder.ops.render.render(write_still=True)
