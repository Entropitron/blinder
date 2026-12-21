# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Machined, molded, and product-design surface materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "fly_cut",
    "lathe_turned",
    "guilloche",
    "die_cast",
    "sand_cast",
    "edm_vdi",
    "injection_molded",
    "laser_etched",
    "micro_scratch",
    "fingerprint",
)


def create(
    output_dir: str,
    *,
    preset: str = "fly_cut",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the machined shader, and export glTF plus USDZ."""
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
    apply_displacement(material, 'machined_material', displacement_scale)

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
    dx = u - 0.5
    dy = v - 0.5
    radius = np.sqrt(dx * dx + dy * dy)
    angle = np.arctan2(dy, dx)

    if preset == "fly_cut":
        swirl = 0.5 + 0.5 * np.sin((radius * 28.0 + 0.35 * np.sin(angle * 6.0 + seed)) * math.tau)
        albedo[..., 0] = np.clip(0.58 + 0.16 * swirl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.59 + 0.15 * swirl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.62 + 0.14 * swirl, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.14 + 0.18 * swirl + 0.03 * noise, 0.0, 1.0)
        height = 0.52 + 0.18 * swirl
        ao = 0.90 + 0.10 * swirl
    elif preset == "lathe_turned":
        rings = 0.5 + 0.5 * np.sin(radius * 42.0 * math.tau)
        albedo[..., 0] = np.clip(0.54 + 0.18 * rings, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.52 + 0.16 * rings, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.48 + 0.14 * rings, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.16 + 0.20 * rings + 0.03 * noise, 0.0, 1.0)
        height = 0.50 + 0.16 * rings
        ao = 0.92 + 0.08 * rings
    elif preset == "guilloche":
        rose = 0.5 + 0.5 * np.sin((radius * 18.0 + 0.22 * np.sin(angle * 12.0)) * math.tau)
        weave = 0.5 + 0.5 * np.sin((u * 16.0 + v * 9.0) * math.tau) * np.sin((v * 16.0 - u * 9.0) * math.tau)
        mark = np.clip(0.55 * rose + 0.45 * weave, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.72 + 0.16 * mark, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.62 + 0.14 * mark, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.10 * mark, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.10 + 0.16 * (1.0 - mark) + 0.03 * noise, 0.0, 1.0)
        height = 0.46 + 0.28 * mark
        ao = 0.86 + 0.14 * mark
    elif preset == "die_cast":
        f1, _f2, cid = _voronoi(u, v, 14.0, seed)
        grain = np.clip(0.35 + 0.65 * cid, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.48 + 0.14 * grain - 0.08 * f1, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.49 + 0.13 * grain - 0.08 * f1, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.51 + 0.12 * grain - 0.06 * f1, 0.0, 1.0)
        metallic = np.clip(0.82 + 0.12 * grain, 0.0, 1.0)
        rough = np.clip(0.38 + 0.22 * f1 + 0.06 * noise, 0.0, 1.0)
        height = 0.50 + 0.16 * grain - 0.10 * f1
        ao = 0.88 + 0.12 * (1.0 - f1)
    elif preset == "sand_cast":
        f1, _f2, cid = _voronoi(u, v, 9.0, seed + 3)
        pit = (noise > 0.78).astype(np.float64)
        albedo[..., 0] = np.clip(0.36 + 0.16 * cid - 0.10 * pit, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.34 + 0.14 * cid - 0.08 * pit, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.30 + 0.12 * cid - 0.06 * pit, 0.0, 1.0)
        metallic = np.clip(0.70 - 0.18 * pit, 0.0, 1.0)
        rough = np.clip(0.52 + 0.22 * f1 + 0.10 * pit, 0.0, 1.0)
        height = 0.42 + 0.22 * cid - 0.18 * pit
        ao = 0.80 + 0.16 * cid - 0.18 * pit
    elif preset == "edm_vdi":
        spark = (noise > 0.55).astype(np.float64)
        crater = np.clip(0.4 * spark + 0.6 * noise, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.42 + 0.12 * crater, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.42 + 0.12 * crater, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.44 + 0.10 * crater, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.48 + 0.28 * crater, 0.0, 1.0)
        height = 0.46 + 0.18 * crater
        ao = 0.86 + 0.10 * crater
    elif preset == "injection_molded":
        flow = 0.5 + 0.5 * np.sin((u * 7.0 + 0.4 * np.sin(v * 5.0 + seed)) * math.tau)
        pebble = 0.5 + 0.5 * np.sin((u * 34.0 + noise) * math.tau) * np.sin((v * 34.0) * math.tau)
        albedo[..., 0] = np.clip(0.18 + 0.10 * flow + 0.06 * pebble, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.20 + 0.10 * flow + 0.06 * pebble, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.22 + 0.10 * flow + 0.05 * pebble, 0.0, 1.0)
        rough = np.clip(0.42 + 0.16 * pebble + 0.06 * flow, 0.0, 1.0)
        height = 0.54 + 0.10 * pebble + 0.04 * flow
        ao = 0.94 + 0.06 * pebble
    elif preset == "laser_etched":
        hatch = ((np.mod(u * 18.0 + v * 2.0, 1.0) < 0.18) | (np.mod(v * 18.0, 1.0) < 0.10)).astype(np.float64)
        albedo[..., 0] = np.clip(0.62 - 0.28 * hatch, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.63 - 0.28 * hatch, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.66 - 0.26 * hatch, 0.0, 1.0)
        metallic = np.clip(1.0 - 0.35 * hatch, 0.0, 1.0)
        rough = np.clip(0.16 + 0.42 * hatch + 0.03 * noise, 0.0, 1.0)
        height = 0.64 - 0.22 * hatch
        ao = 1.0 - 0.24 * hatch
    elif preset == "micro_scratch":
        scratch = ((noise > 0.92) | (np.mod(u * 40.0 + v * 3.0 + seed, 1.0) < 0.03)).astype(np.float64)
        albedo[..., 0] = np.clip(0.70 - 0.16 * scratch, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.71 - 0.16 * scratch, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.74 - 0.14 * scratch, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.08 + 0.28 * scratch + 0.02 * noise, 0.0, 1.0)
        height = 0.68 - 0.14 * scratch
        ao = 1.0 - 0.12 * scratch
    else:
        ridge = 0.5 + 0.5 * np.sin((radius * 22.0 + 0.8 * angle + seed) * math.tau)
        smudge = np.clip(np.exp(-((u - 0.55) ** 2 + (v - 0.48) ** 2) / 0.06) * ridge, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.58 - 0.18 * smudge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.56 - 0.16 * smudge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.50 - 0.12 * smudge, 0.0, 1.0)
        metallic = np.clip(0.85 - 0.25 * smudge, 0.0, 1.0)
        rough = np.clip(0.12 + 0.38 * smudge + 0.03 * noise, 0.0, 1.0)
        height = 0.62 - 0.08 * smudge
        ao = 1.0 - 0.16 * smudge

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

    material = blinder.data.materials.new(f"Machined_{preset}")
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

    if preset in {"fly_cut", "lathe_turned", "guilloche", "micro_scratch"}:
        _set(shader, "Metallic", 1.0)
        _set(shader, "Anisotropic", 0.65 if preset != "micro_scratch" else 0.25)
    elif preset in {"die_cast", "sand_cast", "edm_vdi", "laser_etched"}:
        _set(shader, "Metallic", 0.9)
    elif preset == "injection_molded":
        _set(shader, "Coat Weight", 0.2)
        _set(shader, "Coat Roughness", 0.35)
    else:
        _set(shader, "Coat Weight", 0.45)
        _set(shader, "Coat Roughness", 0.18)
        _set(shader, "Metallic", 0.7)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Coat Weight", "Metallic", "Anisotropic"):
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
    mesh = blinder.data.meshes.new(f"Machined_{preset}")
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
