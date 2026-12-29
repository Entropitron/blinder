# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shader-ball lookdev QA.

Builds a standardized shader ball with sharp bevels, a deep cavity, a thin
SSS/transmission rim, and chrome/matte reference spheres, applies a procedural
material, renders studio and outdoor stills, and exports glTF, USD, and USDZ.
Lookdev runs in an isolated temporary scene so the caller scene stays intact.
"""

from __future__ import annotations

import inspect
import math
import os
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
    "material_stack": "weathered_painted_metal",
    "alloy_material": "gold_24k",
    "architectural_tile_material": "subway_running",
    "trim_sheet_material": "scifi_hull",
    "terrain_material": "alpine_rock_snow",
    "textile_weave_material": "denim_twill_2x2",
    "material_from_image": "swatch",
    "machined_material": "fly_cut",
    "mineral_material": "agate",
    "paper_material": "corrugated",
    "pattern_material": "herringbone",
    "env_aging_material": "tide_marks",
    "scifi_retro_material": "kapton",
    "optical_material": "clear_glass",
    "fabric_material": "denim_twill",
    "bio_material": "skin",
    "stylized_material": "toon_ramp",
    "material_library": "poured_concrete",
    "volume_material": "cloud",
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
    device: str = "AUTO",
    denoise: bool = True,
    mesh: str = "shader_ball",
    use_adaptive_subdivision: bool = False,
    dicing_rate: float = 1.0,
    volume_bounces: int = 2,
    volume_step_rate: float = 1.0,
    volume_max_steps: int = 1024,
    displacement_scale: float | None = None,
    parity_qa: bool = False,
) -> dict:
    """Assign a material to a lookdev mesh, render stills, and export."""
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
    if isinstance(samples, bool) or not isinstance(samples, int) or not 1 <= samples <= 256:
        raise ValueError("samples must be an integer from 1 to 256")
    if isinstance(size, bool) or not isinstance(size, int) or not 32 <= size <= 2048:
        raise ValueError("size must be an integer from 32 to 2048")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    if device not in {"AUTO", "CPU", "GPU"}:
        raise ValueError("device must be AUTO, CPU, or GPU")
    if not isinstance(denoise, bool):
        raise ValueError("denoise must be a boolean")
    if not isinstance(mesh, str) or not mesh:
        raise ValueError("mesh must be shader_ball, teapot, or an object name")
    if not isinstance(use_adaptive_subdivision, bool):
        raise ValueError("use_adaptive_subdivision must be a boolean")
    dicing_rate = _positive(dicing_rate, "dicing_rate")
    if isinstance(volume_bounces, bool) or not isinstance(volume_bounces, int) or volume_bounces < 0:
        raise ValueError("volume_bounces must be an integer >= 0")
    volume_step_rate = _positive(volume_step_rate, "volume_step_rate")
    if isinstance(volume_max_steps, bool) or not isinstance(volume_max_steps, int) or volume_max_steps < 0:
        raise ValueError("volume_max_steps must be an integer >= 0")
    if displacement_scale is not None:
        from blinder.material_graph import check_displacement_scale
        check_displacement_scale(displacement_scale)
    if not isinstance(parity_qa, bool):
        raise ValueError("parity_qa must be a boolean")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    chosen_preset = preset or _MODULES[module]
    lookdev = {
        "device": device,
        "denoise": denoise,
        "use_adaptive_subdivision": use_adaptive_subdivision,
        "dicing_rate": dicing_rate,
        "volume_bounces": volume_bounces,
        "volume_step_rate": volume_step_rate,
        "volume_max_steps": volume_max_steps,
    }

    with _isolated_scene() as scene:
        generated = None
        if material is None:
            generated = _generate(
                module,
                chosen_preset,
                out / "maps",
                resolution,
                seed,
                displacement_scale=displacement_scale,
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

        target = _resolve_mesh(mesh)
        _ground()
        rim = blinder.data.objects.get("ShaderBallRim")
        chrome = _sphere("LookdevChrome", 0.22, (1.05, -0.15, 0.22), _solid("LookdevChrome", (0.95, 0.95, 0.97), 1.0, 0.04))
        matte = _sphere("LookdevMatte", 0.22, (-1.05, -0.15, 0.22), _solid("LookdevMatte", (0.55, 0.55, 0.55), 0.0, 0.85))
        if target.data.materials:
            target.data.materials[0] = shader
        else:
            target.data.materials.append(shader)
        if rim is not None and mesh == "shader_ball":
            if rim.data.materials:
                rim.data.materials[0] = shader
            else:
                rim.data.materials.append(shader)
        if use_adaptive_subdivision:
            _adaptive(target, dicing_rate)
            if rim is not None and mesh == "shader_ball":
                _adaptive(rim, dicing_rate)

        studio = out / "studio.png"
        outdoor = out / "outdoor.png"
        resolved_device = _render(str(studio), "studio", samples, size, lookdev)
        _render(str(outdoor), "outdoor", samples, size, lookdev)

        parity = None
        if parity_qa:
            parity = _run_parity_qa(
                out,
                target,
                rim if mesh == "shader_ball" else None,
                shader,
                generated,
                studio,
                samples,
                size,
                lookdev,
            )

        from blinder.material_publish import publish
        extras = tuple(
            obj for obj in (
                blinder.data.objects.get("ShaderBallRim") if mesh == "shader_ball" else None,
                chrome,
                matte,
                blinder.data.objects.get("LookdevGround"),
            ) if obj is not None
        )
        exported = publish(
            out,
            "material_ball",
            target,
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
        if parity is not None:
            files["baked_studio"] = parity["baked_still"]
            files["parity_comparison"] = parity["comparison"]
        if generated is not None:
            files.update({key: value for key, value in generated["files"].items() if key not in files})
        report = {
            "ok": True,
            "material": shader.name,
            "module": None if material is not None else module,
            "preset": None if material is not None else chosen_preset,
            "object": target.name,
            "mesh": mesh,
            "references": [chrome.name, matte.name],
            "nodes": sorted({node.bl_idname for node in shader.node_tree.nodes}),
            "device": resolved_device,
            "denoise": denoise,
            "adaptive_subdivision": use_adaptive_subdivision,
            "dicing_rate": dicing_rate,
            "volume_bounces": int(scene.cycles.volume_bounces),
            "volume_step_rate": float(scene.cycles.volume_step_rate),
            "volume_max_steps": int(scene.cycles.volume_max_steps),
            "studio_bytes": studio.stat().st_size,
            "outdoor_bytes": outdoor.stat().st_size,
            "files": files,
        }
        if parity is not None:
            report["parity"] = parity
    return report


def _generate(
    module: str,
    preset: str,
    maps: Path,
    resolution: int,
    seed: int,
    displacement_scale: float | None = None,
) -> dict:
    factory = import_module(f"blinder.{module}").create
    accepted = inspect.signature(factory).parameters
    kwargs = {
        "preset": preset,
        "seed": seed,
        "export": False,
        "create_object": False,
    }
    if "resolution" in accepted:
        kwargs["resolution"] = resolution
    if "bake" in accepted:
        kwargs["bake"] = True
    if displacement_scale is not None and "displacement_scale" in accepted:
        kwargs["displacement_scale"] = displacement_scale
    return factory(str(maps), **kwargs)


class _isolated_scene:
    """Build lookdev in a throwaway scene and restore the caller scene."""

    def __enter__(self):
        import blinder

        self._blinder = blinder
        self._previous = blinder.context.scene
        self._kept = {obj.as_pointer() for obj in blinder.data.objects}
        self._scene = blinder.data.scenes.new("LookdevTemp")
        window = blinder.context.window
        if window is not None:
            window.scene = self._scene
        return self._scene

    def __exit__(self, exc_type, exc, tb):
        blinder = self._blinder
        window = blinder.context.window
        if window is not None and self._previous.name in blinder.data.scenes:
            window.scene = self._previous
        scene = self._scene
        if scene.name not in blinder.data.scenes:
            return False
        for obj in list(scene.collection.objects):
            if obj.as_pointer() in self._kept:
                scene.collection.objects.unlink(obj)
            else:
                blinder.data.objects.remove(obj, do_unlink=True)
        blinder.data.scenes.remove(scene)
        return False


def _resolve_mesh(mesh: str):
    import blinder

    if mesh == "shader_ball":
        return _shader_ball()
    if mesh == "teapot":
        return _teapot()
    target = blinder.data.objects.get(mesh)
    if target is None or target.type != "MESH":
        raise ValueError(f"mesh {mesh!r} was not found")
    scene = blinder.context.scene
    if target.name not in scene.collection.objects:
        scene.collection.objects.link(target)
    target.data.shade_smooth()
    return target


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
    mesh.shade_smooth()
    obj = blinder.data.objects.new("ShaderBall", mesh)
    blinder.context.scene.collection.objects.link(obj)
    bevel = obj.modifiers.new("LookdevBevel", "BEVEL")
    bevel.width = 0.012
    bevel.segments = 2
    rim = _torus("ShaderBallRim", 0.70, 0.028)
    _spherical_uv(rim.data)
    rim.data.shade_smooth()
    return obj


def _teapot():
    import blinder

    path = _teapot_path()
    before = {obj.as_pointer() for obj in blinder.data.objects}
    result = blinder.ops.wm.usd_import(filepath=str(path))
    if "FINISHED" not in result:
        raise RuntimeError(f"teapot import failed: {sorted(result)}")
    imported = [obj for obj in blinder.data.objects if obj.as_pointer() not in before and obj.type == "MESH"]
    if not imported:
        raise RuntimeError("teapot import produced no mesh")
    target = imported[0]
    target.name = "LookdevTeapot"
    target.location = (0.0, 0.0, 0.0)
    target.scale = (0.08, 0.08, 0.08)
    target.data.shade_smooth()
    if not target.data.uv_layers:
        _spherical_uv(target.data)
    return target


def _teapot_path() -> Path:
    relative = Path("tests/scenes/teapot/geo/UtahTeapot.usd")
    candidates: list[Path] = []
    override = os.environ.get("BLINDER_TEAPOT", "").strip()
    if override:
        candidates.append(Path(override))
    candidates.append(Path.cwd() / relative)
    for parent in Path(__file__).resolve().parents:
        candidates.append(parent / relative)
    seen: set[Path] = set()
    for path in candidates:
        key = path if path.is_absolute() else path.resolve()
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            return path
    raise ValueError("teapot mesh was not found")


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
    bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=radius)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    _spherical_uv(mesh)
    mesh.shade_smooth()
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
    for poly in mesh.polygons:
        us = [uv.data[loop_index].uv[0] for loop_index in poly.loop_indices]
        if max(us) - min(us) > 0.5:
            for loop_index in poly.loop_indices:
                u, v = uv.data[loop_index].uv
                if u < 0.5:
                    uv.data[loop_index].uv = (float(u) + 1.0, float(v))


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


def _adaptive(obj, dicing_rate: float) -> None:
    modifier = obj.modifiers.new("LookdevAdaptive", "SUBSURF")
    modifier.subdivision_type = "CATMULL_CLARK"
    modifier.levels = 1
    modifier.render_levels = 2
    modifier.use_adaptive_subdivision = True
    modifier.adaptive_pixel_size = float(dicing_rate)


def _render(path: str, lighting: str, samples: int, size: int, lookdev: dict) -> str:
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
        _world_hdri(0.85)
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

    resolved, probe = _apply_device(lookdev["device"])
    scene.render.engine = "CYCLES"
    scene.cycles.device = resolved
    scene.cycles.samples = samples
    oidn_available = bool(probe.get("capabilities", {}).get("openimagedenoise"))
    scene.cycles.use_denoising = bool(lookdev["denoise"]) and oidn_available
    scene.cycles.dicing_rate = float(lookdev["dicing_rate"])
    scene.cycles.volume_bounces = int(lookdev["volume_bounces"])
    scene.cycles.volume_step_rate = float(lookdev["volume_step_rate"])
    scene.cycles.volume_max_steps = int(lookdev["volume_max_steps"])
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = path
    from .render import render_still

    render_still(write_still=True)
    return resolved


def _apply_device(device: str) -> tuple[str, dict]:
    from blinder.render import _gpu_disabled_by_env, probe_render_devices

    disable_gpu = _gpu_disabled_by_env()
    prefer_gpu = device != "CPU" and not disable_gpu
    probe = probe_render_devices(prefer_gpu=prefer_gpu, apply=True)
    resolved = "CPU" if (device == "CPU" or disable_gpu) else str(probe["selected_device"])
    if device == "GPU" and not disable_gpu and resolved != "GPU":
        raise ValueError("GPU device was requested but no Cycles GPU is available")
    return resolved, probe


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


def _hdri_path() -> Path:
    import blinder

    candidates = [
        Path(blinder.utils.resource_path("LOCAL")) / "datafiles/studiolights/world/studio.exr",
        Path(__file__).resolve().parents[3] / "release/datafiles/studiolights/world/studio.exr",
        Path.cwd() / "release/datafiles/studiolights/world/studio.exr",
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError("studio.exr lookdev HDRI was not found")


def _world_hdri(strength: float) -> None:
    import blinder

    scene = blinder.context.scene
    world = scene.world or blinder.data.worlds.new("LookdevWorld")
    scene.world = world
    tree = world.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputWorld")
    background = tree.nodes.new("ShaderNodeBackground")
    env = tree.nodes.new("ShaderNodeTexEnvironment")
    env.image = blinder.data.images.load(str(_hdri_path()))
    background.inputs["Strength"].default_value = float(strength)
    tree.links.new(env.outputs["Color"], background.inputs["Color"])
    tree.links.new(background.outputs["Background"], output.inputs["Surface"])


def _world(color, strength: float) -> None:
    import blinder

    scene = blinder.context.scene
    world = scene.world or blinder.data.worlds.new("LookdevWorld")
    scene.world = world
    tree = world.node_tree
    background = tree.nodes.get("Background")
    if background is None:
        tree.nodes.clear()
        output = tree.nodes.new("ShaderNodeOutputWorld")
        background = tree.nodes.new("ShaderNodeBackground")
        tree.links.new(background.outputs["Background"], output.inputs["Surface"])
    background.inputs["Color"].default_value = (*color, 1.0)
    background.inputs["Strength"].default_value = strength


def _positive(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number > 0")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{label} must be a finite number > 0")
    return number


def _run_parity_qa(
    out: Path,
    target,
    rim,
    live_shader,
    generated: dict | None,
    live_studio: Path,
    samples: int,
    size: int,
    lookdev: dict,
) -> dict:
    """Render a baked PBR twin under identical studio lighting and score L1/RMSE/SSIM parity."""
    import blinder
    from blinder.material_graph import baked_material
    from blinder.material_common import write_png

    map_files: dict[str, str] = {}
    if generated is not None:
        raw_files = generated.get("files") or {}
        for key in ("albedo", "base_color", "roughness", "metallic", "normal", "ao", "emission", "alpha"):
            val = raw_files.get(key)
            if isinstance(val, str) and Path(val).is_file():
                map_files[key] = val

    if not map_files:
        from blinder.textures import bake_material_to_pbr
        bake_dir = out / "parity_bake"
        bake_dir.mkdir(parents=True, exist_ok=True)
        baked_rep = bake_material_to_pbr(
            target,
            str(bake_dir),
            resolution=max(size, 64),
            samples=max(samples, 4),
            maps=("base_color", "roughness", "metallic", "ao", "normal"),
            pack_orm=False,
            assign=False,
            auto_uv=False,
        )
        for key, path in (baked_rep.get("maps") or {}).items():
            if isinstance(path, str) and Path(path).is_file():
                map_files[key] = path

    baked_mat = baked_material(f"{live_shader.name}_ParityBake", map_files, live_shader)
    baked_still = out / "baked_studio.png"
    try:
        target.data.materials[0] = baked_mat
        if rim is not None and rim.data.materials:
            rim.data.materials[0] = baked_mat
        _render(str(baked_still), "studio", samples, size, lookdev)
    finally:
        target.data.materials[0] = live_shader
        if rim is not None and rim.data.materials:
            rim.data.materials[0] = live_shader

    live_rgba = _load_png_topdown(live_studio)
    baked_rgba = _load_png_topdown(baked_still)
    live_rgb = live_rgba[..., :3]
    baked_rgb = baked_rgba[..., :3]
    diff = live_rgb - baked_rgb
    l1 = float(np.mean(np.abs(diff)))
    rmse = float(np.sqrt(np.mean(diff * diff)))
    ssim = _ssim_rgb(live_rgb, baked_rgb)

    divider = np.full((live_rgba.shape[0], 2, 4), (0.35, 0.35, 0.38, 1.0), dtype=np.float64)
    sheet = np.concatenate([live_rgba, divider, baked_rgba], axis=1)
    comparison = out / "parity_comparison.png"
    write_png(comparison, sheet)

    return {
        "l1": round(l1, 6),
        "rmse": round(rmse, 6),
        "ssim": round(ssim, 6),
        "baked_material": baked_mat.name,
        "live_still": str(live_studio),
        "baked_still": str(baked_still),
        "comparison": str(comparison),
    }


def _load_png_topdown(path: Path) -> np.ndarray:
    import blinder

    img = blinder.data.images.load(str(path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
    finally:
        blinder.data.images.remove(img)
    return np.ascontiguousarray(buf.reshape((h, w, 4))[::-1], dtype=np.float64)


def _ssim_rgb(a: np.ndarray, b: np.ndarray) -> float:
    """Global luminance/contrast/structure SSIM across RGB channels in [-1, 1]."""
    c1 = 0.01 ** 2
    c2 = 0.03 ** 2
    scores = []
    for ch in range(3):
        x = a[..., ch]
        y = b[..., ch]
        mx = float(x.mean())
        my = float(y.mean())
        vx = float(np.var(x))
        vy = float(np.var(y))
        cov = float(np.mean((x - mx) * (y - my)))
        num = (2.0 * mx * my + c1) * (2.0 * cov + c2)
        den = (mx * mx + my * my + c1) * (vx + vy + c2)
        scores.append(num / max(den, 1.0e-12))
    return float(np.mean(scores))
