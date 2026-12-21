# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shader-ball lookdev QA.

Builds a standardized shader ball with sharp bevels, a deep cavity, a thin
SSS/transmission rim, and chrome/matte reference spheres, applies a procedural
material, renders studio and outdoor stills, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

from importlib import import_module
from pathlib import Path

import numpy as np

_MODULES = {
    "ceramic_material": "cracked_porcelain",
    "thermal_material": "lava",
    "creature_material": "reptile_scales",
    "finish_material": "chrome",
    "liquid_material": "honey",
    "tech_material": "fluted_glass",
    "organic_props_material": "citrus_peel",
    "material_mix": "rust_over_paint",
    "material_from_image": "swatch",
    "machined_material": "fly_cut",
    "mineral_material": "agate",
    "paper_material": "corrugated",
    "pattern_material": "herringbone",
    "env_aging_material": "tide_marks",
    "scifi_retro_material": "kapton",
}


def create(
    output_dir: str,
    *,
    material: str | None = None,
    module: str = "ceramic_material",
    preset: str | None = None,
    resolution: int = 32,
    samples: int = 8,
    size: int = 128,
    seed: int = 0,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
) -> dict:
    """Assign a material to a shader ball, render lookdev stills, and export."""
    import blinder
    from blinder.material_publish import check_flags

    check_flags(export=export, create_object=create_object, overwrite=overwrite)

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if material is not None and (not isinstance(material, str) or not material):
        raise ValueError("material must be a nonempty name")
    if module not in _MODULES:
        raise ValueError(f"module must be one of {list(_MODULES)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")
    if isinstance(samples, bool) or not isinstance(samples, int) or not 1 <= samples <= 32:
        raise ValueError("samples must be an integer from 1 to 32")
    if isinstance(size, bool) or not isinstance(size, int) or not 32 <= size <= 512:
        raise ValueError("size must be an integer from 32 to 512")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    chosen_preset = preset or _MODULES[module]
    generated = None
    if material is None:
        generated = import_module(f"blinder.{module}").create(
            str(out / "maps"),
            preset=chosen_preset,
            resolution=resolution,
            seed=seed,
            export=False,
            create_object=False,
            bake=True,
        )
        material_name = generated["material"]
        generated_object = generated.get("object")
        if generated_object and generated_object in blinder.data.objects:
            blinder.data.objects.remove(blinder.data.objects[generated_object], do_unlink=True)
    else:
        material_name = material
    shader = blinder.data.materials.get(material_name)
    if shader is None:
        raise ValueError(f"material {material_name!r} was not found")

    ball = _shader_ball()
    _ground()
    rim = blinder.data.objects.get("ShaderBallRim")
    chrome = _sphere("LookdevChrome", 0.22, (1.05, -0.15, 0.22), _solid("LookdevChrome", (0.95, 0.95, 0.97), 1.0, 0.04))
    matte = _sphere("LookdevMatte", 0.22, (-1.05, -0.15, 0.22), _solid("LookdevMatte", (0.55, 0.55, 0.55), 0.0, 0.85))
    if ball.data.materials:
        ball.data.materials[0] = shader
    else:
        ball.data.materials.append(shader)
    if rim is not None:
        if rim.data.materials:
            rim.data.materials[0] = shader
        else:
            rim.data.materials.append(shader)

    studio = out / "studio.png"
    outdoor = out / "outdoor.png"
    _render(str(studio), "studio", samples, size)
    _render(str(outdoor), "outdoor", samples, size)

    from blinder.material_publish import publish
    extras = tuple(
        obj for obj in (
            blinder.data.objects.get("ShaderBallRim"),
            chrome,
            matte,
            blinder.data.objects.get("LookdevGround"),
        ) if obj is not None
    )
    exported = publish(
        out,
        "material_ball",
        ball,
        export=export,
        overwrite=overwrite,
        usdz=True,
        extra_objects=extras,
    )
    files = {
        "studio": str(studio),
        "outdoor": str(outdoor),
        **exported,
    }
    if generated is not None:
        files.update({key: value for key, value in generated["files"].items() if key not in files})
    return {
        "ok": True,
        "material": shader.name,
        "module": None if material is not None else module,
        "preset": None if material is not None else chosen_preset,
        "object": ball.name,
        "references": [chrome.name, matte.name],
        "nodes": sorted({node.bl_idname for node in shader.node_tree.nodes}),
        "studio_bytes": studio.stat().st_size,
        "outdoor_bytes": outdoor.stat().st_size,
        "files": files,
    }


def _shader_ball():
    import bmesh
    import blinder

    mesh = blinder.data.meshes.new("ShaderBall")
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=0.72)
    for vert in bm.verts:
        radial = (vert.co.x ** 2 + vert.co.y ** 2) ** 0.5
        if vert.co.z > 0.18 and radial < 0.30:
            depth = 0.52 * (1.0 - radial / 0.30)
            vert.co.z -= depth
        elif vert.co.z > 0.28 and 0.30 <= radial < 0.40:
            vert.co.z += 0.04
        if 0.62 < radial < 0.74 and abs(vert.co.z) < 0.08:
            vert.co.x *= 1.08
            vert.co.y *= 1.08
        if vert.co.z < -0.55:
            vert.co.z = -0.55
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    _spherical_uv(mesh)
    obj = blinder.data.objects.new("ShaderBall", mesh)
    blinder.context.scene.collection.objects.link(obj)
    bevel = obj.modifiers.new("LookdevBevel", "BEVEL")
    bevel.width = 0.012
    bevel.segments = 2
    rim = _torus("ShaderBallRim", 0.70, 0.028)
    _spherical_uv(rim.data)
    return obj


def _torus(name: str, radius: float, tube: float):
    import blinder

    segments = 32
    sides = 8
    verts = []
    faces = []
    for i in range(segments):
        theta = 2.0 * np.pi * i / segments
        for j in range(sides):
            phi = 2.0 * np.pi * j / sides
            x = (radius + tube * np.cos(phi)) * np.cos(theta)
            y = (radius + tube * np.cos(phi)) * np.sin(theta)
            z = tube * np.sin(phi) + 0.02
            verts.append((float(x), float(y), float(z)))
    for i in range(segments):
        for j in range(sides):
            a = i * sides + j
            b = i * sides + (j + 1) % sides
            c = ((i + 1) % segments) * sides + (j + 1) % sides
            d = ((i + 1) % segments) * sides + j
            faces.append((a, b, c, d))
    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _sphere(name: str, radius: float, location, material):
    import bmesh
    import blinder

    mesh = blinder.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=8, radius=radius)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    obj.location = location
    blinder.context.scene.collection.objects.link(obj)
    obj.data.materials.append(material)
    return obj


def _spherical_uv(mesh) -> None:
    uv = mesh.uv_layers[0] if mesh.uv_layers else mesh.uv_layers.new(name="UVMap")
    for loop in mesh.loops:
        co = mesh.vertices[loop.vertex_index].co
        u = 0.5 + np.arctan2(co.y, co.x) / (2.0 * np.pi)
        v = 0.5 + np.arcsin(max(-1.0, min(1.0, co.z / max(co.length, 1.0e-6)))) / np.pi
        uv.data[loop.index].uv = (float(u), float(v))


def _ground() -> None:
    import blinder

    mesh = blinder.data.meshes.new("LookdevGround")
    mesh.from_pydata(
        [(-3.0, -3.0, -0.56), (3.0, -3.0, -0.56), (3.0, 3.0, -0.56), (-3.0, 3.0, -0.56)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    obj = blinder.data.objects.new("LookdevGround", mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.data.materials.append(_solid("LookdevGround", (0.18, 0.18, 0.19), 0.0, 0.7))


def _solid(name: str, color, metallic: float, roughness: float):
    import blinder

    material = blinder.data.materials.new(name)
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = (*color, 1.0)
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Roughness"].default_value = roughness
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return material


def _render(path: str, lighting: str, samples: int, size: int) -> None:
    import blinder
    from mathutils import Vector

    scene = blinder.context.scene
    for obj in list(scene.collection.objects):
        if obj.type in {"LIGHT", "CAMERA"}:
            blinder.data.objects.remove(obj, do_unlink=True)

    camera_data = blinder.data.cameras.new("LookdevCamera")
    camera = blinder.data.objects.new("LookdevCamera", camera_data)
    camera.location = Vector((1.70, -2.05, 2.05))
    camera.rotation_euler = (Vector((0.0, 0.0, 0.12)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(camera)
    scene.camera = camera

    if lighting == "studio":
        _area("KeyLight", (1.8, -1.4, 2.2), 160.0, (1.0, 0.97, 0.92))
        _area("FillLight", (-1.8, -1.0, 1.3), 80.0, (0.72, 0.80, 1.0))
        _area("RimLight", (0.1, 1.8, 1.6), 90.0, (1.0, 1.0, 1.0))
        _area("ChromeCard", (0.4, -2.4, 1.4), 120.0, (1.0, 1.0, 1.0))
        _world((0.28, 0.28, 0.30), 0.85)
        scene.view_settings.exposure = -0.35
    else:
        sun_data = blinder.data.lights.new("SunLight", type="SUN")
        sun_data.energy = 5.0
        sun_data.color = (1.0, 0.96, 0.88)
        sun = blinder.data.objects.new("SunLight", sun_data)
        sun.rotation_euler = (0.85, 0.15, 0.55)
        scene.collection.objects.link(sun)
        _area("SkyFill", (-1.6, -1.2, 1.8), 50.0, (0.70, 0.82, 1.0))
        _world((0.38, 0.55, 0.82), 0.55)
        scene.view_settings.exposure = -0.2

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = path
    blinder.ops.render.render(write_still=True)


def _area(name: str, location, energy: float, color) -> None:
    import blinder
    from mathutils import Vector

    data = blinder.data.lights.new(name, type="AREA")
    data.energy = energy
    data.color = color
    data.size = 1.4
    obj = blinder.data.objects.new(name, data)
    obj.location = location
    obj.rotation_euler = (Vector((0.0, 0.0, 0.1)) - Vector(location)).to_track_quat("-Z", "Y").to_euler()
    blinder.context.scene.collection.objects.link(obj)


def _world(color, strength: float) -> None:
    import blinder

    scene = blinder.context.scene
    world = scene.world or blinder.data.worlds.new("LookdevWorld")
    scene.world = world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background is None:
        background = world.node_tree.nodes.new("ShaderNodeBackground")
    background.inputs["Color"].default_value = (*color, 1.0)
    background.inputs["Strength"].default_value = strength
