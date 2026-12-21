# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Organic and specialty material presets.

Skin, eyes, feathers, iridescent carapace, and metallic-flake clearcoat each
write albedo, roughness, and normal maps and wire a Principled BSDF for glTF
and USD export.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = ("skin", "eyes", "feathers", "carapace", "metallic_flake")


def create(
    output_dir: str,
    *,
    preset: str = "skin",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the material, and export glTF plus USD."""
    import blinder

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
    from blinder.material_graph import check_displacement_scale
    if displacement_scale is not None:
        check_displacement_scale(displacement_scale)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    maps = _maps(preset, resolution, seed)
    paths = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _swatch(preset))
    material = _material(preset, paths)
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=False)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'bio_material', displacement_scale)

    baked = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=False)
    if baked is not None:
        assign(target, material)
    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "inputs": _wired_inputs(material),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _maps(preset: str, resolution: int, seed: int) -> dict:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    if preset == "skin":
        pores = (np.sin(u * 80.0) * np.sin(v * 80.0) > 0.72).astype(np.float64)
        wrinkles = 0.5 + 0.5 * np.sin(v * 40.0 + np.sin(u * 12.0))
        melanin = 0.35 + 0.25 * noise
        hemoglobin = 0.15 * np.clip(np.sin(u * 9.0 + v * 4.0), 0.0, 1.0)
        albedo = np.zeros((resolution, resolution, 4))
        albedo[..., 0] = np.clip(0.72 - melanin * 0.35 + hemoglobin, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 - melanin * 0.25 + hemoglobin * 0.3, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.38 - melanin * 0.2, 0.0, 1.0)
        albedo[..., 3] = 1.0
        rough = np.clip(0.35 + 0.25 * pores + 0.15 * wrinkles, 0.0, 1.0)
        height = pores * 0.6 + wrinkles * 0.4
    elif preset == "eyes":
        dx = u - 0.5
        dy = v - 0.5
        radius = np.sqrt(dx * dx + dy * dy)
        angle = np.arctan2(dy, dx)
        fibers = 0.5 + 0.5 * np.sin(angle * 28.0 + radius * 40.0)
        iris = radius < 0.22
        limbal = (radius >= 0.20) & (radius < 0.24)
        pupil = radius < 0.07
        veins = (np.sin(u * 30.0 + noise * 4.0) > 0.92) & (radius > 0.26)
        albedo = np.ones((resolution, resolution, 4))
        albedo[..., 0] = np.where(iris, 0.25 + 0.35 * fibers, 0.92)
        albedo[..., 1] = np.where(iris, 0.35 + 0.25 * fibers, 0.9)
        albedo[..., 2] = np.where(iris, 0.55 + 0.2 * fibers, 0.88)
        albedo[limbal] = (0.05, 0.05, 0.06, 1.0)
        albedo[pupil] = (0.01, 0.01, 0.01, 1.0)
        albedo[veins, 0] = 0.7
        albedo[veins, 1] = 0.25
        albedo[veins, 2] = 0.25
        rough = np.where(radius < 0.24, 0.08, 0.35)
        height = np.where(iris, fibers, 0.2)
    elif preset == "feathers":
        barb = 0.5 + 0.5 * np.sin((u * 18.0 + v * 2.0) * math.tau)
        vane = 0.5 + 0.5 * np.sin(v * 60.0)
        albedo = np.zeros((resolution, resolution, 4))
        albedo[..., 0] = 0.15 + 0.35 * barb
        albedo[..., 1] = 0.25 + 0.4 * vane
        albedo[..., 2] = 0.45 + 0.3 * barb
        albedo[..., 3] = 1.0
        rough = 0.4 + 0.2 * vane
        height = barb
    elif preset == "carapace":
        bands = 0.5 + 0.5 * np.sin((u + v) * 20.0 + noise)
        albedo = np.zeros((resolution, resolution, 4))
        albedo[..., 0] = 0.1 + 0.5 * bands
        albedo[..., 1] = 0.4 + 0.4 * np.sin(bands * math.pi)
        albedo[..., 2] = 0.2 + 0.6 * (1.0 - bands)
        albedo[..., 3] = 1.0
        rough = 0.12 + 0.1 * noise
        height = bands
    else:
        flakes = (noise > 0.82).astype(np.float64)
        albedo = np.zeros((resolution, resolution, 4))
        albedo[..., 0] = 0.15 + 0.7 * flakes
        albedo[..., 1] = 0.16 + 0.7 * flakes
        albedo[..., 2] = 0.18 + 0.75 * flakes
        albedo[..., 3] = 1.0
        rough = 0.18 + 0.25 * (1.0 - flakes)
        height = flakes
    return {
        "albedo": albedo,
        "roughness": _gray(rough),
        "height": _gray(np.clip(height, 0.0, 1.0)),
        "normal": _normal(height),
    }


def _material(preset: str, paths: dict):
    import blinder

    material = blinder.data.materials.new(f"Bio_{preset}")
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    if paths.get("albedo"):
        albedo = nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(paths["albedo"])
        rough = nodes.new("ShaderNodeTexImage")
        rough.image = blinder.data.images.load(paths["roughness"])
        normal = nodes.new("ShaderNodeTexImage")
        normal.image = blinder.data.images.load(paths["normal"])
        normal_map = nodes.new("ShaderNodeNormalMap")
        links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
        links.new(rough.outputs["Color"], shader.inputs["Roughness"])
        links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    else:
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if preset == "skin":
        _set(shader, "Subsurface Weight", 0.35)
        _set(shader, "Subsurface Radius", (1.0, 0.2, 0.1))
        _set(shader, "Roughness", 0.45)
    elif preset == "eyes":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.02)
        _set(shader, "Roughness", 0.1)
    elif preset == "feathers":
        _set(shader, "Roughness", 0.5)
        _set(shader, "Sheen Weight", 0.4)
    elif preset == "carapace":
        _set(shader, "Metallic", 0.6)
        _set(shader, "Coat Weight", 0.8)
        _set(shader, "Coat Roughness", 0.05)
    else:
        _set(shader, "Metallic", 1.0)
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.04)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Subsurface Weight", "Coat Weight", "Metallic", "Sheen Weight"):
        if key in shader.inputs and float(shader.inputs[key].default_value) > 0.0:
            names.append(key)
    return names


def _swatch(preset: str):
    import blinder

    mesh = blinder.data.meshes.new(f"Bio_{preset}")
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


def _set(shader, name, value) -> None:
    if name in shader.inputs:
        shader.inputs[name].default_value = value


def _gray(values: np.ndarray) -> np.ndarray:
    image = np.zeros(values.shape + (4,), dtype=np.float64)
    image[..., 0] = values
    image[..., 1] = values
    image[..., 2] = values
    image[..., 3] = 1.0
    return image


def _normal(height: np.ndarray) -> np.ndarray:
    dx = np.zeros_like(height)
    dy = np.zeros_like(height)
    dx[:, 1:-1] = height[:, 2:] - height[:, :-2]
    dy[1:-1, :] = height[2:, :] - height[:-2, :]
    normal = np.zeros(height.shape + (4,), dtype=np.float64)
    normal[..., 0] = np.clip(0.5 - dx, 0.0, 1.0)
    normal[..., 1] = np.clip(0.5 - dy, 0.0, 1.0)
    normal[..., 2] = 1.0
    normal[..., 3] = 1.0
    return normal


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
