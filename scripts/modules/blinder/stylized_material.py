# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Toon, painterly, halftone, ink-outline, and dither materials.

Each preset bakes a stylized albedo and exports glTF plus a USDZ package.
The ink preset also builds an inverted-hull outline shell.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

_PRESETS = ("toon_ramp", "gouache", "halftone", "ink_outline", "dither")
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
    """Create ``preset`` and export glTF and USDZ."""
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
    material = _material(preset, None if albedo_path is None else str(albedo_path))
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=False, tint=tint)
    outline = _outline(target) if preset == "ink_outline" and target is not None else None

    baked = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=True, extra_objects=(() if outline is None else (outline,)))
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
        "files": {**paths, **exported},
    }


def _albedo(preset, tint, resolution, seed):
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    image = np.zeros((resolution, resolution, 4), dtype=np.float64)
    bands = 0
    binary = False
    if preset == "toon_ramp":
        light = np.clip(0.15 + 0.85 * v, 0.0, 1.0)
        steps = np.floor(light * 4.0) / 3.0
        image[..., :3] = tint * steps[..., None]
        bands = int(len(np.unique(np.round(steps, 3))))
    elif preset == "gouache":
        stroke = 0.5 + 0.5 * np.sin((u * 3.0 + v * 18.0) * np.pi + rng.random() * 0.2)
        bristle = 0.5 + 0.5 * np.sin(u * 40.0)
        image[..., :3] = tint * (0.65 + 0.35 * stroke * bristle)[..., None]
        bands = 8
    elif preset == "halftone":
        dots = ((np.sin(u * np.pi * 14.0) > 0.2) & (np.sin(v * np.pi * 14.0) > 0.2)).astype(np.float64)
        shadow = v < 0.65
        tone = np.where(shadow, dots, 1.0)
        image[..., :3] = tint * tone[..., None]
        bands = 2
    elif preset == "ink_outline":
        image[..., :3] = tint
        bands = 1
    else:
        light = 0.2 + 0.8 * v
        tone = (light > _BAYER[yy % 4, xx % 4]).astype(np.float64)
        image[..., :3] = tint * tone[..., None]
        bands = 2
        binary = bool(np.all((tone == 0.0) | (tone == 1.0)))
    image[..., 3] = 1.0
    image = np.clip(image, 0.0, 1.0)
    return image, bands, binary


def _outline(source):
    import blinder

    mesh = source.data.copy()
    mesh.name = f"{source.name}_Hull"
    center = sum((vertex.co for vertex in mesh.vertices), mesh.vertices[0].co * 0.0) / len(mesh.vertices)
    for vertex in mesh.vertices:
        vertex.co = center + (vertex.co - center) * 1.12
    mesh.flip_normals()
    mesh.materials.clear()
    obj = blinder.data.objects.new(f"{source.name}_Outline", mesh)
    blinder.context.scene.collection.objects.link(obj)
    material = blinder.data.materials.new(f"{source.name}_Ink")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = (0.01, 0.01, 0.01, 1.0)
    shader.inputs["Roughness"].default_value = 1.0
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    mesh.materials.append(material)
    return obj


def _material(preset, albedo_path: str | None):
    import blinder

    material = blinder.data.materials.new(f"Stylized_{preset}")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    if albedo_path:
        albedo = tree.nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(albedo_path)
        tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if "Roughness" in shader.inputs:
        shader.inputs["Roughness"].default_value = 0.85 if preset != "toon_ramp" else 0.55
    return material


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
