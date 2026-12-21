# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Glazed ceramics, cracked porcelain, and kintsugi.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "cracked_porcelain",
    "celadon_craquelure",
    "kintsugi",
    "terracotta",
    "stoneware",
    "raku",
    "enamelware",
)


def create(
    output_dir: str,
    *,
    preset: str = "cracked_porcelain",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the ceramic shader, and export glTF plus USDZ."""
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
    apply_displacement(material, 'ceramic_material', displacement_scale)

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
        "crack_coverage": float(maps["height"][..., 0].min()),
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

    if preset == "cracked_porcelain":
        f1, f2, _cid = _voronoi(u, v, 7.0, seed)
        crack = np.clip(1.0 - (f2 - f1) / 0.045, 0.0, 1.0)
        stain = crack * (0.35 + 0.4 * noise)
        albedo[..., 0] = np.clip(0.93 - stain * 0.28, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.91 - stain * 0.30, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.88 - stain * 0.26, 0.0, 1.0)
        rough = np.clip(0.12 + 0.35 * crack + 0.04 * noise, 0.0, 1.0)
        height = 0.72 - 0.55 * crack
        ao = 1.0 - 0.45 * crack
    elif preset == "celadon_craquelure":
        f1, f2, _cid = _voronoi(u, v, 14.0, seed + 3)
        crack = np.clip(1.0 - (f2 - f1) / 0.028, 0.0, 1.0)
        wash = 0.5 + 0.5 * np.sin(u * 9.0 + v * 4.0)
        albedo[..., 0] = np.clip(0.42 + 0.08 * wash - 0.18 * crack, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.62 + 0.10 * wash - 0.22 * crack, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.52 + 0.06 * wash - 0.12 * crack, 0.0, 1.0)
        albedo[..., 0] = np.where(crack > 0.55, albedo[..., 0] * 0.55 + 0.18, albedo[..., 0])
        albedo[..., 1] = np.where(crack > 0.55, albedo[..., 1] * 0.45 + 0.12, albedo[..., 1])
        rough = np.clip(0.16 + 0.28 * crack + 0.05 * noise, 0.0, 1.0)
        height = 0.70 - 0.48 * crack
        ao = 1.0 - 0.40 * crack
    elif preset == "kintsugi":
        f1, f2, _cid = _voronoi(u, v, 6.0, seed + 7)
        crack = np.clip(1.0 - (f2 - f1) / 0.055, 0.0, 1.0)
        gold = crack > 0.42
        albedo[..., 0] = np.where(gold, 0.83, 0.90)
        albedo[..., 1] = np.where(gold, 0.66, 0.88)
        albedo[..., 2] = np.where(gold, 0.28, 0.84)
        metallic = gold.astype(np.float64)
        rough = np.where(gold, 0.22 + 0.08 * noise, 0.14 + 0.06 * noise)
        height = np.where(gold, 0.82, 0.62)
        ao = np.where(gold, 0.92, 1.0)
    elif preset == "terracotta":
        pores = (noise > 0.78).astype(np.float64)
        grit = 0.5 + 0.5 * np.sin(u * 46.0 + noise * 3.0) * np.sin(v * 39.0)
        albedo[..., 0] = np.clip(0.62 + 0.10 * grit - 0.08 * pores, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.32 + 0.06 * grit - 0.05 * pores, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.18 + 0.04 * grit, 0.0, 1.0)
        rough = np.clip(0.72 + 0.16 * pores + 0.06 * grit, 0.0, 1.0)
        height = 0.45 + 0.25 * grit - 0.20 * pores
        ao = 1.0 - 0.25 * pores
    elif preset == "stoneware":
        speck = (noise > 0.86).astype(np.float64)
        kiln = 0.5 + 0.5 * np.sin((u + v) * 18.0 + noise)
        albedo[..., 0] = np.clip(0.48 + 0.10 * kiln - 0.22 * speck, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.40 + 0.08 * kiln - 0.16 * speck, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.32 + 0.06 * kiln - 0.10 * speck, 0.0, 1.0)
        rough = np.clip(0.34 + 0.18 * speck + 0.08 * kiln, 0.0, 1.0)
        height = 0.55 + 0.12 * kiln - 0.18 * speck
        ao = 1.0 - 0.18 * speck
    elif preset == "raku":
        f1, f2, cid = _voronoi(u, v, 9.0, seed + 11)
        crack = np.clip(1.0 - (f2 - f1) / 0.04, 0.0, 1.0)
        iridescence = 0.5 + 0.5 * np.sin(cid * 12.0 + u * 20.0)
        albedo[..., 0] = np.clip(0.08 + 0.55 * iridescence - 0.05 * crack, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.10 + 0.35 * np.sin(iridescence * math.pi) - 0.04 * crack, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.16 + 0.60 * (1.0 - iridescence) - 0.05 * crack, 0.0, 1.0)
        metallic = 0.35 + 0.25 * iridescence
        rough = np.clip(0.10 + 0.22 * crack + 0.06 * noise, 0.0, 1.0)
        height = 0.68 - 0.40 * crack + 0.08 * iridescence
        ao = 1.0 - 0.30 * crack
    else:
        chips = noise > 0.84
        rim = (u < 0.06) | (u > 0.94) | (v < 0.06) | (v > 0.94)
        exposed = chips | rim
        albedo[..., 0] = np.where(exposed, 0.22, 0.86)
        albedo[..., 1] = np.where(exposed, 0.23, 0.88)
        albedo[..., 2] = np.where(exposed, 0.25, 0.90)
        metallic = exposed.astype(np.float64)
        rough = np.where(exposed, 0.38 + 0.10 * noise, 0.18 + 0.05 * noise)
        height = np.where(exposed, 0.38, 0.70)
        ao = np.where(exposed, 0.72, 1.0)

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

    material = blinder.data.materials.new(f"Ceramic_{preset}")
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

    if preset in {"cracked_porcelain", "celadon_craquelure"}:
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.04)
        _set(shader, "Subsurface Weight", 0.18)
        _set(shader, "Subsurface Radius", (1.0, 0.4, 0.25))
        _set(shader, "IOR", 1.5)
    elif preset == "kintsugi":
        _set(shader, "Coat Weight", 0.85)
        _set(shader, "Coat Roughness", 0.06)
        _set(shader, "Subsurface Weight", 0.08)
    elif preset == "terracotta":
        _set(shader, "Roughness", 0.82)
        _set(shader, "Subsurface Weight", 0.12)
    elif preset == "stoneware":
        _set(shader, "Coat Weight", 0.45)
        _set(shader, "Coat Roughness", 0.18)
    elif preset == "raku":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.03)
        _set(shader, "Coat IOR", 1.6)
    else:
        _set(shader, "Coat Weight", 0.7)
        _set(shader, "Coat Roughness", 0.08)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Subsurface Weight", "Coat Weight", "Metallic"):
        if key not in shader.inputs:
            continue
        value = shader.inputs[key].default_value
        linked = bool(shader.inputs[key].links)
        if linked or float(value) > 0.0:
            names.append(key)
    return names


def _target(name: str | None, preset: str):
    import blinder

    if name:
        target = blinder.data.objects.get(name)
        if target is None or target.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return target
    mesh = blinder.data.meshes.new(f"Ceramic_{preset}")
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


def _voronoi(u: np.ndarray, v: np.ndarray, scale: float, seed: int):
    x = u * scale
    y = v * scale
    ix = np.floor(x).astype(np.int32)
    iy = np.floor(y).astype(np.int32)
    f1 = np.full(u.shape, 1.0e9, dtype=np.float64)
    f2 = np.full(u.shape, 1.0e9, dtype=np.float64)
    cid = np.zeros(u.shape, dtype=np.float64)
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            cx = ix + ox
            cy = iy + oy
            jitter_x = _hash(cx, cy, seed)
            jitter_y = _hash(cx, cy, seed + 19)
            dx = x - (cx + jitter_x)
            dy = y - (cy + jitter_y)
            dist = np.sqrt(dx * dx + dy * dy)
            closer = dist < f1
            f2 = np.where(closer, f1, np.minimum(f2, dist))
            cid = np.where(closer, jitter_x + 2.0 * jitter_y, cid)
            f1 = np.where(closer, dist, f1)
    return f1, f2, cid


def _hash(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    n = np.sin(x * 127.1 + y * 311.7 + seed * 74.7) * 43758.5453
    return n - np.floor(n)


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
