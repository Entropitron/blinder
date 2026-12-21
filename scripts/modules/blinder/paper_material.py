# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Paper, print, and packaging materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "corrugated",
    "cotton_paper",
    "watercolor",
    "parchment",
    "bookcloth",
    "foil_stamp",
    "spot_uv",
    "matte_laminate",
    "newsprint",
)


def create(
    output_dir: str,
    *,
    preset: str = "corrugated",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the paper shader, and export glTF plus USDZ."""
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
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    material = _material(preset, paths)
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=False)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'paper_material', displacement_scale)

    baked = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=True)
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
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    albedo[..., 3] = 1.0
    metallic = np.zeros((resolution, resolution), dtype=np.float64)
    ao = np.ones((resolution, resolution), dtype=np.float64)
    fiber = 0.5 + 0.5 * np.sin((u * 48.0 + 0.4 * noise) * math.tau) * np.sin((v * 36.0) * math.tau)

    if preset == "corrugated":
        flute = 0.5 + 0.5 * np.sin(u * 10.0 * math.tau)
        edge = (u < 0.08) | (u > 0.92)
        albedo[..., 0] = np.clip(0.62 + 0.10 * flute - 0.08 * edge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 + 0.08 * flute - 0.06 * edge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.06 * flute, 0.0, 1.0)
        rough = np.clip(0.62 + 0.12 * (1.0 - flute) + 0.04 * noise, 0.0, 1.0)
        height = 0.38 + 0.36 * flute
        height = np.where(edge, 0.28 + 0.40 * flute, height)
        ao = 0.78 + 0.22 * flute
    elif preset == "cotton_paper":
        albedo[..., 0] = np.clip(0.86 + 0.08 * fiber, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.84 + 0.08 * fiber, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.76 + 0.08 * fiber, 0.0, 1.0)
        rough = np.clip(0.58 + 0.14 * fiber + 0.04 * noise, 0.0, 1.0)
        height = 0.52 + 0.10 * fiber
        ao = 0.94 + 0.06 * fiber
    elif preset == "watercolor":
        wash = 0.5 + 0.5 * np.sin((u * 3.0 + v * 2.0 + seed) * math.tau)
        bloom = np.clip(np.exp(-((u - 0.42) ** 2 + (v - 0.55) ** 2) / 0.05), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.78 - 0.28 * wash + 0.08 * bloom, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.70 - 0.10 * wash + 0.12 * bloom, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.62 + 0.18 * wash - 0.10 * bloom, 0.0, 1.0)
        rough = np.clip(0.52 + 0.16 * fiber + 0.08 * bloom, 0.0, 1.0)
        height = 0.50 + 0.08 * fiber + 0.06 * bloom
        ao = 0.93 + 0.05 * fiber
    elif preset == "parchment":
        fox = (noise > 0.88).astype(np.float64)
        bleed = np.clip(np.exp(-((u - 0.35) ** 2) / 0.01) * (0.4 + 0.6 * noise), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.72 - 0.18 * fox - 0.22 * bleed, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.62 - 0.22 * fox - 0.28 * bleed, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.42 - 0.16 * fox - 0.24 * bleed, 0.0, 1.0)
        rough = np.clip(0.55 + 0.12 * fox + 0.10 * bleed + 0.04 * fiber, 0.0, 1.0)
        height = 0.50 + 0.06 * fiber - 0.04 * fox
        ao = 0.92 - 0.10 * fox
    elif preset == "bookcloth":
        weave = 0.5 + 0.5 * np.sin(u * 28.0 * math.tau) * np.sin(v * 28.0 * math.tau)
        albedo[..., 0] = np.clip(0.18 + 0.10 * weave, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.22 + 0.10 * weave, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.10 * weave, 0.0, 1.0)
        rough = np.clip(0.48 + 0.16 * weave + 0.04 * noise, 0.0, 1.0)
        height = 0.48 + 0.16 * weave
        ao = 0.88 + 0.12 * weave
    elif preset == "foil_stamp":
        stamp = ((np.abs(u - 0.5) < 0.22) & (np.abs(v - 0.5) < 0.12)).astype(np.float64)
        weave = 0.5 + 0.5 * np.sin(u * 26.0 * math.tau) * np.sin(v * 26.0 * math.tau)
        albedo[..., 0] = np.clip(0.16 + 0.08 * weave + 0.62 * stamp, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.18 + 0.08 * weave + 0.48 * stamp, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.22 + 0.08 * weave + 0.10 * stamp, 0.0, 1.0)
        metallic = np.clip(0.92 * stamp, 0.0, 1.0)
        rough = np.clip(0.50 - 0.32 * stamp + 0.10 * weave, 0.0, 1.0)
        height = 0.46 + 0.10 * weave + 0.18 * stamp
        ao = 0.90 + 0.08 * weave
    elif preset == "spot_uv":
        gloss = ((np.mod(u * 4.0, 1.0) < 0.45) & (np.mod(v * 3.0, 1.0) < 0.40)).astype(np.float64)
        print_ink = 0.5 + 0.5 * np.sin((u * 6.0 + v * 2.0) * math.tau)
        albedo[..., 0] = np.clip(0.20 + 0.35 * print_ink, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.18 + 0.22 * print_ink, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.22 + 0.18 * print_ink, 0.0, 1.0)
        rough = np.clip(0.48 - 0.36 * gloss + 0.04 * noise, 0.0, 1.0)
        height = 0.52 + 0.06 * gloss
        ao = np.ones_like(u)
    elif preset == "matte_laminate":
        print_ink = 0.5 + 0.5 * np.sin((u * 5.0 + v * 3.0 + seed) * math.tau)
        albedo[..., 0] = np.clip(0.55 + 0.18 * print_ink, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.28 + 0.12 * print_ink, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.22 + 0.10 * print_ink, 0.0, 1.0)
        rough = np.clip(0.58 + 0.10 * fiber + 0.04 * noise, 0.0, 1.0)
        height = 0.54 + 0.04 * fiber
        ao = np.ones_like(u)
    else:
        halftone = ((np.mod(u * 22.0, 1.0) - 0.5) ** 2 + (np.mod(v * 22.0, 1.0) - 0.5) ** 2) < 0.08
        ink = halftone.astype(np.float64) * (0.55 + 0.45 * noise)
        albedo[..., 0] = np.clip(0.78 - 0.55 * ink, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.76 - 0.54 * ink, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.70 - 0.50 * ink, 0.0, 1.0)
        rough = np.clip(0.64 + 0.10 * fiber + 0.06 * ink, 0.0, 1.0)
        height = 0.52 + 0.05 * fiber - 0.04 * ink
        ao = 0.95 - 0.06 * ink

    return {
        "albedo": albedo,
        "roughness": _gray(rough),
        "metallic": _gray(metallic),
        "height": _gray(np.clip(height, 0.0, 1.0)),
        "ao": _gray(np.clip(ao, 0.0, 1.0)),
        "normal": _normal(np.clip(height, 0.0, 1.0)),
    }


def _material(preset: str, paths: dict):
    import blinder

    material = blinder.data.materials.new(f"Paper_{preset}")
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    if paths.get("albedo"):
        albedo = nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(paths["albedo"])
        rough = nodes.new("ShaderNodeTexImage")
        rough.image = _data_image(paths["roughness"])
        metal = nodes.new("ShaderNodeTexImage")
        metal.image = _data_image(paths["metallic"])
        normal = nodes.new("ShaderNodeTexImage")
        normal.image = _data_image(paths["normal"])
        normal_map = nodes.new("ShaderNodeNormalMap")
        links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
        links.new(rough.outputs["Color"], shader.inputs["Roughness"])
        links.new(metal.outputs["Color"], shader.inputs["Metallic"])
        links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    else:
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    if preset in {"cotton_paper", "watercolor", "parchment", "newsprint", "corrugated"}:
        _set(shader, "Sheen Weight", 0.35)
        _set(shader, "Subsurface Weight", 0.12)
    elif preset == "bookcloth":
        _set(shader, "Sheen Weight", 0.55)
    elif preset == "foil_stamp":
        _set(shader, "Metallic", 0.4)
        _set(shader, "Coat Weight", 0.25)
        _set(shader, "Coat Roughness", 0.08)
    elif preset == "spot_uv":
        _set(shader, "Coat Weight", 0.85)
        _set(shader, "Coat Roughness", 0.04)
    else:
        _set(shader, "Coat Weight", 0.15)
        _set(shader, "Coat Roughness", 0.45)
        _set(shader, "Sheen Weight", 0.2)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Coat Weight", "Metallic", "Sheen Weight", "Subsurface Weight"):
        if key not in shader.inputs:
            continue
        value = shader.inputs[key].default_value
        linked = bool(shader.inputs[key].links)
        if linked or (not hasattr(value, "__len__") and float(value) > 0.0):
            names.append(key)
    return names


def _target(name: str | None, preset: str):
    import blinder

    if name:
        target = blinder.data.objects.get(name)
        if target is None or target.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return target
    mesh = blinder.data.meshes.new(f"Paper_{preset}")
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


def _data_image(path: str):
    import blinder

    image = blinder.data.images.load(path)
    image.colorspace_settings.name = "Non-Color"
    return image


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(
            np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel()
        )
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)
