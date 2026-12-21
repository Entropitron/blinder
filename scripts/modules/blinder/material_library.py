# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Architectural, metal, and natural PBR presets.

Each preset is parameterized by seed, scale, wear, and color, and writes
albedo, roughness, and normal maps for glTF and USD export.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

# name, family, pattern, base color, metallic, roughness
_ENTRIES = (
    ("anodized_aluminum", "metal", "brushed", (0.72, 0.75, 0.78), 1.0, 0.32),
    ("carbon_fiber", "metal", "weave", (0.08, 0.08, 0.09), 0.15, 0.35),
    ("tarnished_brass", "metal", "blotch", (0.72, 0.55, 0.22), 1.0, 0.38),
    ("hammered_copper", "metal", "hammer", (0.72, 0.38, 0.22), 1.0, 0.34),
    ("damascus_steel", "metal", "waves", (0.62, 0.64, 0.66), 1.0, 0.28),
    ("galvanized_steel", "metal", "spangle", (0.68, 0.70, 0.72), 1.0, 0.36),
    ("brushed_nickel", "metal", "brushed", (0.66, 0.67, 0.64), 1.0, 0.30),
    ("rusted_iron", "metal", "blotch", (0.45, 0.22, 0.12), 0.7, 0.62),
    ("gold_leaf", "metal", "brushed", (0.83, 0.66, 0.22), 1.0, 0.24),
    ("pewter", "metal", "hammer", (0.55, 0.56, 0.54), 1.0, 0.40),
    ("poured_concrete", "architectural", "noise", (0.62, 0.62, 0.60), 0.0, 0.78),
    ("veined_marble", "architectural", "veins", (0.88, 0.86, 0.82), 0.0, 0.22),
    ("terrazzo", "architectural", "chips", (0.78, 0.76, 0.72), 0.0, 0.34),
    ("travertine", "architectural", "pits", (0.80, 0.72, 0.58), 0.0, 0.46),
    ("glazed_tile", "architectural", "tile", (0.35, 0.48, 0.62), 0.0, 0.18),
    ("stucco", "architectural", "noise", (0.78, 0.74, 0.66), 0.0, 0.84),
    ("asphalt", "architectural", "aggregate", (0.16, 0.16, 0.17), 0.0, 0.80),
    ("weathered_brick", "architectural", "brick", (0.55, 0.28, 0.20), 0.0, 0.72),
    ("plaster", "architectural", "noise", (0.86, 0.84, 0.78), 0.0, 0.55),
    ("sandstone", "architectural", "layers", (0.76, 0.64, 0.46), 0.0, 0.68),
    ("ceramic", "architectural", "tile", (0.82, 0.84, 0.86), 0.0, 0.16),
    ("oak_parquet", "architectural", "grain", (0.55, 0.36, 0.18), 0.0, 0.48),
    ("granite", "natural", "speckle", (0.48, 0.48, 0.50), 0.0, 0.42),
    ("slate", "natural", "layers", (0.32, 0.34, 0.36), 0.0, 0.50),
    ("bark", "natural", "ridges", (0.36, 0.24, 0.14), 0.0, 0.82),
    ("leaf_translucency", "natural", "leaf", (0.22, 0.48, 0.18), 0.0, 0.40),
    ("sand_ripples", "natural", "ripples", (0.76, 0.68, 0.48), 0.0, 0.70),
    ("wet_mud", "natural", "wet", (0.28, 0.20, 0.12), 0.0, 0.22),
    ("mossy_stone", "natural", "blotch", (0.34, 0.40, 0.28), 0.0, 0.74),
    ("limestone", "natural", "pits", (0.78, 0.76, 0.68), 0.0, 0.58),
    ("packed_dirt", "natural", "aggregate", (0.42, 0.30, 0.18), 0.0, 0.86),
    ("river_rock", "natural", "speckle", (0.45, 0.46, 0.44), 0.0, 0.28),
)

_PRESETS = {entry[0]: entry for entry in _ENTRIES}


def catalog() -> list[dict]:
    """Return the preset catalog."""
    return [
        {"name": name, "family": family, "pattern": pattern, "metallic": metallic > 0.5}
        for name, family, pattern, _color, metallic, _rough in _ENTRIES
    ]


def create(
    output_dir: str,
    *,
    preset: str = "poured_concrete",
    seed: int = 0,
    scale: float = 1.0,
    wear: float = 0.0,
    color: list | None = None,
    resolution: int = 64,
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
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    from blinder.material_publish import check_flags
    check_flags(export=export, create_object=create_object, overwrite=overwrite)
    from blinder.material_graph import check_bake
    check_bake(bake)
    from blinder.material_graph import check_displacement_scale
    if displacement_scale is not None:
        check_displacement_scale(displacement_scale)
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")
    scale = float(scale)
    wear = float(wear)
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError("scale must be a finite number > 0")
    if not math.isfinite(wear) or not 0.0 <= wear <= 1.0:
        raise ValueError("wear must be a finite number from 0 to 1")
    tint = None if color is None else np.asarray(_color(color), dtype=np.float64)

    _name, family, pattern, base, metallic, rough = _PRESETS[preset]
    maps = _maps(pattern, np.asarray(base, dtype=np.float64), rough, resolution, seed, scale, wear, tint)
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
    material = _material(preset, paths, metallic, rough, wear, pattern)
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=False)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'material_library', displacement_scale)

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
        "family": family,
        "pattern": pattern,
        "catalog_size": len(_PRESETS),
        "catalog": [item["name"] for item in catalog()],
        "object": None if target is None else target.name,
        "material": material.name,
        "metallic": metallic,
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "files": {**paths, **exported},
    }


def _maps(pattern, base, rough, resolution, seed, scale, wear, tint):
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    freq = 6.0 * scale
    if pattern == "brushed":
        height = 0.5 + 0.5 * np.sin(v * freq * 18.0)
        mask = 0.15 * np.sin(u * freq * 4.0)
    elif pattern == "weave":
        height = 0.5 + 0.5 * np.sin(u * freq * 24.0) * np.sin(v * freq * 8.0)
        mask = (np.sin(u * freq * 12.0) > 0).astype(np.float64)
    elif pattern == "blotch":
        height = noise
        mask = (noise > 0.62).astype(np.float64)
    elif pattern == "hammer":
        height = 0.5 + 0.5 * np.sin(u * freq * 9.0) * np.cos(v * freq * 9.0)
        mask = (height > 0.72).astype(np.float64)
    elif pattern == "waves":
        height = 0.5 + 0.5 * np.sin((u * 4.0 + np.sin(v * freq * 3.0)) * math.tau)
        mask = height
    elif pattern == "spangle":
        height = 0.5 + 0.5 * np.sin(u * v * freq * 40.0 + noise)
        mask = (height > 0.6).astype(np.float64)
    elif pattern == "veins":
        height = 0.5 + 0.5 * np.sin((u * 2.0 + v * freq) * math.tau)
        mask = (height > 0.75).astype(np.float64)
    elif pattern == "chips":
        height = noise
        mask = (noise > 0.78).astype(np.float64)
    elif pattern == "pits":
        height = 1.0 - (noise > 0.82).astype(np.float64)
        mask = 1.0 - height
    elif pattern == "tile":
        grout = ((u * freq * 2.0 % 1.0) < 0.08) | ((v * freq * 2.0 % 1.0) < 0.08)
        height = np.where(grout, 0.2, 0.8)
        mask = grout.astype(np.float64)
    elif pattern == "aggregate":
        height = noise
        mask = (noise > 0.7).astype(np.float64) * 0.5
    elif pattern == "brick":
        row = np.floor(v * freq * 4.0)
        shift = (row % 2) * 0.5
        mortar = ((v * freq * 4.0 % 1.0) < 0.12) | (((u + shift) * freq * 2.0 % 1.0) < 0.08)
        height = np.where(mortar, 0.25, 0.7 + 0.1 * noise)
        mask = mortar.astype(np.float64)
    elif pattern == "layers":
        height = 0.5 + 0.5 * np.sin(v * freq * 10.0 + noise)
        mask = (height < 0.35).astype(np.float64)
    elif pattern == "grain":
        height = 0.5 + 0.5 * np.sin(v * freq * 16.0 + np.sin(u * 3.0))
        mask = 0.2 * height
    elif pattern == "speckle":
        height = noise
        mask = (noise > 0.55).astype(np.float64)
    elif pattern == "ridges":
        height = 0.5 + 0.5 * np.sin(u * freq * 14.0 + 0.4 * np.sin(v * 6.0))
        mask = height
    elif pattern == "leaf":
        height = 0.5 + 0.5 * np.sin(u * freq * 10.0) * np.exp(-((v - 0.5) ** 2) * 8.0)
        mask = (np.abs(u - 0.5) < 0.04).astype(np.float64)
    elif pattern == "ripples":
        height = 0.5 + 0.5 * np.sin(v * freq * 8.0)
        mask = height
    else:
        height = 0.35 + 0.4 * noise
        mask = (noise < 0.35).astype(np.float64)
    height = np.clip(height, 0.0, 1.0)
    worn = np.clip(mask * (0.35 + 0.65 * wear) + wear * 0.15 * noise, 0.0, 1.0)
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    color = base * (1.0 - 0.35 * worn[..., None])
    if tint is not None:
        color = color * 0.45 + tint * 0.55
    albedo[..., :3] = np.clip(color, 0.0, 1.0)
    albedo[..., 3] = 1.0
    rough_value = np.clip(rough + 0.28 * worn + 0.08 * (height - 0.5), 0.04, 1.0)
    roughness = np.zeros((resolution, resolution, 4), dtype=np.float64)
    roughness[..., :3] = rough_value[..., None]
    roughness[..., 3] = 1.0
    height_map = np.zeros((resolution, resolution, 4), dtype=np.float64)
    height_map[..., :3] = height[..., None]
    height_map[..., 3] = 1.0
    return {"albedo": albedo, "roughness": roughness, "height": height_map, "normal": _normal(height)}


def _material(preset, paths, metallic, rough, wear, pattern):
    import blinder

    material = blinder.data.materials.new(f"Library_{preset}")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    nodes = tree.nodes
    links = tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    if paths.get("albedo"):
        albedo = nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(paths["albedo"])
        rough_node = nodes.new("ShaderNodeTexImage")
        rough_node.image = blinder.data.images.load(paths["roughness"])
        normal = nodes.new("ShaderNodeTexImage")
        normal.image = blinder.data.images.load(paths["normal"])
        normal_map = nodes.new("ShaderNodeNormalMap")
        links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
        links.new(rough_node.outputs["Color"], shader.inputs["Roughness"])
        links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    else:
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if "Metallic" in shader.inputs:
        shader.inputs["Metallic"].default_value = float(metallic)
    if pattern == "leaf" and "Subsurface Weight" in shader.inputs:
        shader.inputs["Subsurface Weight"].default_value = 0.45
        if "Subsurface Radius" in shader.inputs:
            shader.inputs["Subsurface Radius"].default_value = (0.2, 0.8, 0.1)
    if pattern == "wet" and "Coat Weight" in shader.inputs:
        shader.inputs["Coat Weight"].default_value = 0.35
        if "Coat Roughness" in shader.inputs:
            shader.inputs["Coat Roughness"].default_value = 0.12 + 0.2 * (1.0 - wear)
    if "Roughness" in shader.inputs and not shader.inputs["Roughness"].is_linked:
        shader.inputs["Roughness"].default_value = float(rough)
    return material


def _target(name, preset):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return obj
    mesh = blinder.data.meshes.new(f"Library_{preset}")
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


def _color(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("color must be three numbers")
    out = tuple(float(v) for v in value)
    if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in out):
        raise ValueError("color channels must be finite numbers from 0 to 1")
    return out
