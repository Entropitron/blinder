# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Micro-weave cloth materials.

Each fabric writes albedo, roughness, and a fiber normal. Grazing sheen
exports as KHR_materials_sheen. Lace uses an alpha-to-coverage mask.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

# color, roughness, sheen, sheen_roughness, cutout
_PRESETS = {
    "denim_twill": ((0.18, 0.28, 0.48), 0.72, 0.22, 0.55, False),
    "velvet": ((0.35, 0.08, 0.12), 0.58, 0.85, 0.35, False),
    "suede": ((0.55, 0.42, 0.30), 0.84, 0.28, 0.62, False),
    "herringbone_wool": ((0.42, 0.38, 0.34), 0.76, 0.30, 0.50, False),
    "silk_satin": ((0.72, 0.18, 0.28), 0.18, 0.70, 0.16, False),
    "knit_sweater": ((0.62, 0.55, 0.48), 0.80, 0.34, 0.48, False),
    "ripstop_nylon": ((0.20, 0.32, 0.22), 0.40, 0.26, 0.30, False),
    "canvas": ((0.70, 0.64, 0.50), 0.78, 0.18, 0.58, False),
    "lace_cutout": ((0.90, 0.88, 0.84), 0.46, 0.40, 0.28, True),
}


def create(
    output_dir: str,
    *,
    preset: str = "denim_twill",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the cloth shader, and export glTF plus USD."""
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

    color, rough, sheen, sheen_rough, cutout = _PRESETS[preset]
    maps = _maps(preset, np.asarray(color, dtype=np.float64), rough, resolution, seed, cutout)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    material = _material(preset, paths, sheen, sheen_rough, np.asarray(color), cutout)
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=False)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'fabric_material', displacement_scale)

    baked = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=False)
    if baked is not None:
        assign(target, material)
    alpha = maps["albedo"][..., 3]
    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "material": material.name,
        "sheen": sheen,
        "cutout": cutout,
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "normal_span": float(maps["normal"][..., 0].max() - maps["normal"][..., 0].min()),
        "alpha_holes": bool(cutout and float(alpha.min()) < 0.2 and float(alpha.max()) > 0.8),
        "files": {**paths, **exported},
    }


def _maps(preset, color, rough, resolution, seed, cutout):
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    if preset == "denim_twill":
        height = 0.5 + 0.5 * np.sin((u + v) * 28.0)
    elif preset == "velvet":
        height = 0.5 + 0.15 * np.sin(v * 40.0) + 0.05 * noise
    elif preset == "suede":
        height = noise
    elif preset == "herringbone_wool":
        zigzag = np.where((np.floor(v * 8.0) % 2) == 0, u, 1.0 - u)
        height = 0.5 + 0.5 * np.sin((zigzag + v) * 24.0)
    elif preset == "silk_satin":
        height = 0.5 + 0.08 * np.sin(u * 18.0)
    elif preset == "knit_sweater":
        height = 0.5 + 0.5 * np.sin(u * 16.0) * np.sin(v * 16.0)
    elif preset == "ripstop_nylon":
        grid = ((u * 10.0 % 1.0) < 0.08) | ((v * 10.0 % 1.0) < 0.08)
        height = np.where(grid, 0.85, 0.45 + 0.05 * noise)
    elif preset == "canvas":
        height = 0.5 + 0.5 * np.sin(u * 22.0) * np.sin(v * 22.0)
    else:
        motif = (np.sin(u * math.tau * 6.0) * np.sin(v * math.tau * 6.0)) > 0.05
        ring = ((u - 0.5) ** 2 + (v - 0.5) ** 2) < 0.04
        height = np.where(motif | ring, 0.7, 0.15)
    height = np.clip(height, 0.0, 1.0)
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    shade = 0.82 + 0.18 * height
    albedo[..., :3] = np.clip(color * shade[..., None], 0.0, 1.0)
    if cutout:
        alpha = (height > 0.4).astype(np.float64)
    else:
        alpha = np.ones((resolution, resolution), dtype=np.float64)
    albedo[..., 3] = alpha
    rough_value = np.clip(rough + 0.12 * (0.5 - height), 0.04, 1.0)
    roughness = np.zeros((resolution, resolution, 4), dtype=np.float64)
    roughness[..., :3] = rough_value[..., None]
    roughness[..., 3] = 1.0
    height_map = np.zeros((resolution, resolution, 4), dtype=np.float64)
    height_map[..., :3] = height[..., None]
    height_map[..., 3] = 1.0
    return {"albedo": albedo, "roughness": roughness, "height": height_map, "normal": _normal(height)}


def _material(preset, paths, sheen, sheen_rough, color, cutout):
    import blinder

    material = blinder.data.materials.new(f"Fabric_{preset}")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    if paths.get("albedo"):
        albedo = tree.nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(paths["albedo"])
        rough = tree.nodes.new("ShaderNodeTexImage")
        rough.image = blinder.data.images.load(paths["roughness"])
        normal = tree.nodes.new("ShaderNodeTexImage")
        normal.image = blinder.data.images.load(paths["normal"])
        normal_map = tree.nodes.new("ShaderNodeNormalMap")
        tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
        tree.links.new(rough.outputs["Color"], shader.inputs["Roughness"])
        tree.links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
        tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    else:
        tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    _set(shader, "Sheen Weight", sheen)
    _set(shader, "Sheen Roughness", sheen_rough)
    _set(shader, "Sheen Tint", (float(color[0]), float(color[1]), float(color[2]), 1.0))
    if cutout and paths.get("albedo"):
        clip = tree.nodes.new("ShaderNodeMath")
        clip.operation = "GREATER_THAN"
        clip.inputs[1].default_value = 0.5
        tree.links.new(albedo.outputs["Alpha"], clip.inputs[0])
        tree.links.new(clip.outputs["Value"], shader.inputs["Alpha"])
    elif cutout:
        noise = tree.nodes.new("ShaderNodeTexVoronoi")
        clip = tree.nodes.new("ShaderNodeMath")
        clip.operation = "GREATER_THAN"
        clip.inputs[1].default_value = 0.35
        tree.links.new(noise.outputs["Distance"], clip.inputs[0])
        tree.links.new(clip.outputs["Value"], shader.inputs["Alpha"])
    return material


def _target(name, preset):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return obj
    mesh = blinder.data.meshes.new(f"Fabric_{preset}")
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


def _set(node, name, value) -> None:
    if name in node.inputs:
        node.inputs[name].default_value = value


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
