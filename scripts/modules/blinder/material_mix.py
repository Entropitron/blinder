# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural material layering and mixer.

Height-blend two or three generated base materials with a procedural mask,
then apply a universal finish. Writes albedo, roughness, metallic, height,
AO, and normal maps and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_BASES = ("stone", "metal", "paint", "rust", "dirt", "moss", "wood", "rubber")
_MASKS = ("height", "noise", "edges", "cavities")
_FINISHES = ("natural", "matte", "gloss", "wet", "dusty")
_PRESETS = {
    "rust_over_paint": (("paint", "rust"), "height", "natural"),
    "dirt_in_cavities": (("stone", "dirt"), "cavities", "dusty"),
    "moss_on_stone": (("stone", "moss"), "height", "natural"),
    "worn_edges": (("paint", "metal"), "edges", "matte"),
    "layered_three": (("wood", "paint", "dirt"), "noise", "gloss"),
    "wet_rubber": (("rubber", "dirt"), "cavities", "wet"),
}


def create(
    output_dir: str,
    *,
    preset: str = "rust_over_paint",
    layers: list[str] | tuple[str, ...] | None = None,
    mask: str | None = None,
    finish: str | None = None,
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Height-blend ``layers``, apply ``finish``, and export glTF plus USDZ."""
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

    default_layers, default_mask, default_finish = _PRESETS[preset]
    chosen = tuple(layers) if layers is not None else default_layers
    if not 2 <= len(chosen) <= 3:
        raise ValueError("layers must contain 2 or 3 base materials")
    for layer in chosen:
        if layer not in _BASES:
            raise ValueError(f"layer must be one of {list(_BASES)}")
    mask_name = default_mask if mask is None else mask
    finish_name = default_finish if finish is None else finish
    if mask_name not in _MASKS:
        raise ValueError(f"mask must be one of {list(_MASKS)}")
    if finish_name not in _FINISHES:
        raise ValueError(f"finish must be one of {list(_FINISHES)}")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    maps = _mix(chosen, mask_name, finish_name, resolution, seed)
    paths = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    material = _material(preset, finish_name, paths)
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=preset in {"rust_over_paint", "dirt_in_cavities", "worn_edges"})
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'material_mix', displacement_scale)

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
        "layers": list(chosen),
        "mask": mask_name,
        "finish": finish_name,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "inputs": _wired_inputs(material),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _mix(layers, mask_name: str, finish: str, resolution: int, seed: int) -> dict:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    stacked = [_base(layer, u, v, noise, seed + index * 17) for index, layer in enumerate(layers)]
    mixed = stacked[0]
    for overlay in stacked[1:]:
        weight = _mask(mask_name, mixed["height"], overlay["height"], u, v, noise)
        mixed = _height_blend(mixed, overlay, weight)
    mixed = _finish(mixed, finish, noise)
    height = np.clip(mixed["height"], 0.0, 1.0)
    return {
        "albedo": mixed["albedo"],
        "roughness": _gray(np.clip(mixed["roughness"], 0.0, 1.0)),
        "metallic": _gray(np.clip(mixed["metallic"], 0.0, 1.0)),
        "height": _gray(height),
        "ao": _gray(np.clip(mixed["ao"], 0.0, 1.0)),
        "normal": _normal(height),
    }


def _base(name: str, u, v, noise, seed: int) -> dict:
    albedo = np.zeros(u.shape + (4,), dtype=np.float64)
    albedo[..., 3] = 1.0
    grain = 0.5 + 0.5 * np.sin((u * 18.0 + v * 7.0 + seed) * math.tau)
    if name == "stone":
        f1, _f2, cid = _voronoi(u, v, 8.0, seed)
        albedo[..., 0] = np.clip(0.42 + 0.12 * cid + 0.06 * grain, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.40 + 0.10 * cid + 0.05 * grain, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.36 + 0.08 * cid, 0.0, 1.0)
        roughness = np.clip(0.62 + 0.12 * f1, 0.0, 1.0)
        metallic = np.zeros_like(u)
        height = 0.48 + 0.22 * (1.0 - f1)
        ao = 0.88 + 0.12 * (1.0 - f1)
    elif name == "metal":
        scratch = (noise > 0.9).astype(np.float64)
        albedo[..., 0] = np.clip(0.62 - 0.10 * scratch, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.63 - 0.10 * scratch, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.66 - 0.08 * scratch, 0.0, 1.0)
        roughness = np.clip(0.22 + 0.18 * scratch + 0.04 * grain, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        height = 0.62 - 0.10 * scratch
        ao = 1.0 - 0.08 * scratch
    elif name == "paint":
        albedo[..., 0] = np.clip(0.18 + 0.06 * grain, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.32 + 0.08 * grain, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.55 + 0.10 * grain, 0.0, 1.0)
        roughness = np.clip(0.28 + 0.08 * grain, 0.0, 1.0)
        metallic = np.zeros_like(u)
        height = 0.58 + 0.04 * grain
        ao = np.ones_like(u)
    elif name == "rust":
        flake = (noise > 0.55).astype(np.float64)
        albedo[..., 0] = np.clip(0.42 + 0.22 * flake, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.18 + 0.10 * flake, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.08 + 0.04 * flake, 0.0, 1.0)
        roughness = np.clip(0.55 + 0.22 * flake, 0.0, 1.0)
        metallic = np.clip(0.35 - 0.25 * flake, 0.0, 1.0)
        height = 0.42 + 0.28 * flake
        ao = 1.0 - 0.22 * flake
    elif name == "dirt":
        albedo[..., 0] = np.clip(0.28 + 0.18 * noise, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.20 + 0.12 * noise, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.12 + 0.08 * noise, 0.0, 1.0)
        roughness = np.clip(0.72 + 0.12 * noise, 0.0, 1.0)
        metallic = np.zeros_like(u)
        height = 0.36 + 0.16 * noise
        ao = 0.78 + 0.12 * noise
    elif name == "moss":
        clump = (noise > 0.48).astype(np.float64)
        albedo[..., 0] = np.clip(0.16 + 0.10 * clump, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.32 + 0.22 * clump, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.10 + 0.08 * clump, 0.0, 1.0)
        roughness = np.clip(0.68 + 0.12 * clump, 0.0, 1.0)
        metallic = np.zeros_like(u)
        height = 0.40 + 0.30 * clump
        ao = 0.84 + 0.10 * clump
    elif name == "wood":
        rings = 0.5 + 0.5 * np.sin((u * 22.0 + 1.4 * np.sin(v * 6.0)) * math.tau)
        albedo[..., 0] = np.clip(0.40 + 0.16 * rings, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.24 + 0.10 * rings, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.12 + 0.05 * rings, 0.0, 1.0)
        roughness = np.clip(0.46 + 0.12 * rings, 0.0, 1.0)
        metallic = np.zeros_like(u)
        height = 0.50 + 0.14 * rings
        ao = 0.92 + 0.08 * rings
    else:
        albedo[..., 0] = np.clip(0.06 + 0.10 * grain, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.06 + 0.10 * grain, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.07 + 0.10 * grain, 0.0, 1.0)
        roughness = np.clip(0.70 + 0.10 * grain, 0.0, 1.0)
        metallic = np.zeros_like(u)
        height = 0.52 + 0.08 * grain
        ao = np.ones_like(u)
    return {
        "albedo": albedo,
        "roughness": roughness,
        "metallic": metallic,
        "height": height,
        "ao": ao,
    }


def _mask(name: str, base_h, overlay_h, u, v, noise):
    if name == "height":
        return np.clip((overlay_h - base_h + 0.18) / 0.36, 0.0, 1.0)
    if name == "noise":
        return np.clip(0.25 + 0.75 * noise, 0.0, 1.0)
    if name == "edges":
        dx = np.zeros_like(base_h)
        dy = np.zeros_like(base_h)
        dx[:, 1:-1] = np.abs(base_h[:, 2:] - base_h[:, :-2])
        dy[1:-1, :] = np.abs(base_h[2:, :] - base_h[:-2, :])
        return np.clip((dx + dy) * 6.0, 0.0, 1.0)
    cavity = np.clip(0.62 - base_h, 0.0, 1.0)
    return np.clip(cavity * (0.55 + 0.45 * noise) * 2.2, 0.0, 1.0)


def _height_blend(base: dict, overlay: dict, weight) -> dict:
    w = weight[..., None]
    return {
        "albedo": base["albedo"] * (1.0 - w) + overlay["albedo"] * w,
        "roughness": base["roughness"] * (1.0 - weight) + overlay["roughness"] * weight,
        "metallic": base["metallic"] * (1.0 - weight) + overlay["metallic"] * weight,
        "height": np.maximum(base["height"], overlay["height"] * weight + base["height"] * (1.0 - weight)),
        "ao": base["ao"] * (1.0 - weight) + overlay["ao"] * weight,
    }


def _finish(mixed: dict, finish: str, noise) -> dict:
    albedo = mixed["albedo"].copy()
    roughness = mixed["roughness"].copy()
    if finish == "matte":
        roughness = np.clip(roughness + 0.22, 0.0, 1.0)
    elif finish == "gloss":
        roughness = np.clip(roughness * 0.45, 0.0, 1.0)
    elif finish == "wet":
        albedo[..., :3] *= 0.82
        roughness = np.clip(roughness * 0.35, 0.0, 1.0)
    elif finish == "dusty":
        dust = 0.18 + 0.12 * noise
        albedo[..., :3] = np.clip(albedo[..., :3] * (1.0 - dust[..., None]) + 0.55 * dust[..., None], 0.0, 1.0)
        roughness = np.clip(roughness + 0.16, 0.0, 1.0)
    mixed = dict(mixed)
    mixed["albedo"] = albedo
    mixed["roughness"] = roughness
    return mixed


def _material(preset: str, finish: str, paths: dict):
    import blinder

    material = blinder.data.materials.new(f"Mix_{preset}")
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
    if finish == "gloss":
        _set(shader, "Coat Weight", 0.7)
        _set(shader, "Coat Roughness", 0.06)
    elif finish == "wet":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.04)
    elif finish == "natural":
        _set(shader, "Coat Weight", 0.15)
        _set(shader, "Coat Roughness", 0.25)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Coat Weight", "Metallic"):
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
    mesh = blinder.data.meshes.new(f"Mix_{preset}")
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
