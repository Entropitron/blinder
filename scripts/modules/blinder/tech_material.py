# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Architectural glass and tech composite materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "fluted_glass",
    "reeded_glass",
    "shattered_glass",
    "wire_glass",
    "smudged_glass",
    "pcb",
    "forged_carbon",
    "kevlar",
    "tire_rubber",
    "silicone",
    "acoustic_foam",
    "holographic_foil",
    "retroreflective",
)


def create(
    output_dir: str,
    *,
    preset: str = "fluted_glass",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the tech shader, and export glTF plus USDZ."""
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
    apply_displacement(material, 'tech_material', displacement_scale)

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

    if preset == "fluted_glass":
        flute = 0.5 + 0.5 * np.sin(u * 10.0 * math.tau)
        albedo[..., 0] = np.clip(0.62 + 0.18 * flute, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.70 + 0.14 * flute, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.76 + 0.12 * flute, 0.0, 1.0)
        rough = np.clip(0.04 + 0.10 * (1.0 - flute) + 0.02 * noise, 0.0, 1.0)
        height = 0.38 + 0.48 * flute
        ao = 0.82 + 0.18 * flute
    elif preset == "reeded_glass":
        reed = 0.5 + 0.5 * np.sin(u * 18.0 * math.tau)
        albedo[..., 0] = np.clip(0.58 + 0.16 * reed, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.66 + 0.14 * reed, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.72 + 0.12 * reed, 0.0, 1.0)
        rough = np.clip(0.06 + 0.12 * (1.0 - reed) + 0.02 * noise, 0.0, 1.0)
        height = 0.40 + 0.42 * reed
        ao = 0.84 + 0.16 * reed
    elif preset == "shattered_glass":
        f1, f2, cid = _voronoi(u, v, 8.0, seed)
        crack = np.clip(1.0 - (f2 - f1) / 0.035, 0.0, 1.0)
        shard = 0.55 + 0.45 * cid
        albedo[..., 0] = np.clip(0.70 + 0.12 * shard - 0.28 * crack, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.78 + 0.10 * shard - 0.22 * crack, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.84 + 0.08 * shard - 0.16 * crack, 0.0, 1.0)
        rough = np.clip(0.05 + 0.35 * crack + 0.04 * noise, 0.0, 1.0)
        height = 0.62 - 0.38 * crack + 0.08 * shard
        ao = 1.0 - 0.40 * crack
    elif preset == "wire_glass":
        wire_u = (np.abs(np.mod(u * 6.0, 1.0) - 0.5) < 0.04).astype(np.float64)
        wire_v = (np.abs(np.mod(v * 6.0, 1.0) - 0.5) < 0.04).astype(np.float64)
        wire = np.clip(wire_u + wire_v, 0.0, 1.0)
        albedo[..., 0] = np.where(wire > 0.5, 0.42, 0.68)
        albedo[..., 1] = np.where(wire > 0.5, 0.43, 0.74)
        albedo[..., 2] = np.where(wire > 0.5, 0.45, 0.80)
        metallic = wire * 0.85
        rough = np.where(wire > 0.5, 0.28 + 0.06 * noise, 0.06 + 0.03 * noise)
        height = 0.52 + 0.22 * wire
        ao = 1.0 - 0.18 * wire
    elif preset == "smudged_glass":
        smear = 0.5 + 0.5 * np.sin((u * 4.0 + 0.6 * np.sin(v * 7.0 + seed)) * math.tau)
        print_ = (noise > 0.78).astype(np.float64) * smear
        albedo[..., 0] = np.clip(0.64 + 0.10 * smear - 0.12 * print_, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.70 + 0.08 * smear - 0.10 * print_, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.76 + 0.06 * smear - 0.08 * print_, 0.0, 1.0)
        rough = np.clip(0.05 + 0.28 * print_ + 0.10 * smear + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.08 * print_
        ao = 1.0 - 0.12 * print_
    elif preset == "pcb":
        trace_u = (np.abs(np.mod(u * 8.0 + 0.15 * np.sin(v * 12.0), 1.0) - 0.5) < 0.06).astype(np.float64)
        trace_v = (np.abs(np.mod(v * 10.0, 1.0) - 0.5) < 0.05).astype(np.float64)
        pad = ((np.mod(u * 8.0, 1.0) - 0.5) ** 2 + (np.mod(v * 10.0, 1.0) - 0.5) ** 2) < 0.012
        copper = np.clip(trace_u + trace_v + pad.astype(np.float64), 0.0, 1.0)
        albedo[..., 0] = np.where(copper > 0.5, 0.72, 0.08)
        albedo[..., 1] = np.where(copper > 0.5, 0.48, 0.32)
        albedo[..., 2] = np.where(copper > 0.5, 0.18, 0.14)
        metallic = copper
        rough = np.where(copper > 0.5, 0.22 + 0.06 * noise, 0.42 + 0.08 * noise)
        height = 0.48 + 0.22 * copper
        ao = 1.0 - 0.12 * copper
    elif preset == "forged_carbon":
        f1, _f2, cid = _voronoi(u * 1.4, v * 0.7, 11.0, seed)
        flake = np.clip(1.0 - f1 * 1.6, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.06 + 0.10 * flake + 0.04 * cid, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.06 + 0.10 * flake + 0.04 * cid, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.07 + 0.11 * flake + 0.04 * cid, 0.0, 1.0)
        metallic = 0.15 * flake
        rough = np.clip(0.18 + 0.16 * (1.0 - flake) + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.18 * flake
        ao = 0.88 + 0.12 * flake
    elif preset == "kevlar":
        weave_u = 0.5 + 0.5 * np.sin(u * 16.0 * math.tau)
        weave_v = 0.5 + 0.5 * np.sin(v * 16.0 * math.tau)
        over = (np.floor(u * 16.0) + np.floor(v * 16.0)) % 2.0
        yarn = np.where(over > 0.5, weave_u, weave_v)
        albedo[..., 0] = np.clip(0.62 + 0.16 * yarn, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.52 + 0.14 * yarn, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.18 + 0.08 * yarn, 0.0, 1.0)
        rough = np.clip(0.38 + 0.16 * (1.0 - yarn) + 0.04 * noise, 0.0, 1.0)
        height = 0.42 + 0.32 * yarn
        ao = 0.80 + 0.20 * yarn
    elif preset == "tire_rubber":
        tread = (np.mod(v * 8.0, 1.0) < 0.35).astype(np.float64)
        groove = 1.0 - tread
        albedo[..., 0] = np.clip(0.05 + 0.10 * tread + 0.03 * noise, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.05 + 0.10 * tread + 0.03 * noise, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.05 + 0.10 * tread + 0.03 * noise, 0.0, 1.0)
        rough = np.clip(0.72 + 0.12 * groove + 0.04 * noise, 0.0, 1.0)
        height = 0.38 + 0.36 * tread
        ao = 1.0 - 0.28 * groove
    elif preset == "silicone":
        speck = 0.5 + 0.5 * np.sin(u * 22.0 + v * 17.0 + noise)
        albedo[..., 0] = np.clip(0.78 + 0.08 * speck, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.80 + 0.08 * speck, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.82 + 0.08 * speck, 0.0, 1.0)
        rough = np.clip(0.32 + 0.10 * speck + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.06 * speck
        ao = np.ones_like(u)
    elif preset == "acoustic_foam":
        cell = max(2, resolution // 6)
        px = (xx % cell) - cell * 0.5
        py = (yy % cell) - cell * 0.5
        wedge = np.clip(1.0 - np.maximum(np.abs(px), np.abs(py)) / (cell * 0.48), 0.0, 1.0)
        albedo[..., 0] = np.clip(0.12 + 0.08 * wedge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.12 + 0.08 * wedge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.13 + 0.08 * wedge, 0.0, 1.0)
        rough = np.clip(0.78 + 0.10 * (1.0 - wedge) + 0.03 * noise, 0.0, 1.0)
        height = 0.28 + 0.52 * wedge
        ao = 0.62 + 0.38 * wedge
    elif preset == "holographic_foil":
        shift = 0.5 + 0.5 * np.sin((u * 6.0 + v * 4.0 + seed) * math.tau)
        bands = 0.5 + 0.5 * np.sin((u * 28.0 + shift * 4.0) * math.tau)
        albedo[..., 0] = np.clip(0.35 + 0.55 * shift, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.30 + 0.50 * np.sin(shift * math.pi), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.40 + 0.50 * (1.0 - shift), 0.0, 1.0)
        metallic = 0.55 + 0.30 * bands
        rough = np.clip(0.08 + 0.10 * bands + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.08 * bands
        ao = 0.94 + 0.06 * bands
    else:
        bead = (noise > 0.55).astype(np.float64)
        sparkle = bead * (0.6 + 0.4 * rng.random((resolution, resolution)))
        albedo[..., 0] = np.clip(0.55 + 0.40 * sparkle, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.55 + 0.40 * sparkle, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.58 + 0.38 * sparkle, 0.0, 1.0)
        metallic = 0.35 + 0.55 * bead
        rough = np.clip(0.12 + 0.18 * (1.0 - bead) + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.22 * bead
        ao = 0.90 + 0.10 * bead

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

    material = blinder.data.materials.new(f"Tech_{preset}")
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

    if preset in {"fluted_glass", "reeded_glass", "shattered_glass", "wire_glass", "smudged_glass"}:
        _set(shader, "Transmission Weight", 0.88)
        _set(shader, "IOR", 1.5)
        _set(shader, "Coat Weight", 0.2)
        _set(shader, "Coat Roughness", 0.04)
    elif preset == "pcb":
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.18)
    elif preset == "forged_carbon":
        _set(shader, "Coat Weight", 0.7)
        _set(shader, "Coat Roughness", 0.08)
    elif preset == "kevlar":
        _set(shader, "Sheen Weight", 0.35)
        _set(shader, "Sheen Roughness", 0.4)
    elif preset == "tire_rubber":
        _set(shader, "Roughness", 0.82)
    elif preset == "silicone":
        _set(shader, "Subsurface Weight", 0.35)
        _set(shader, "Subsurface Radius", (1.0, 0.9, 0.8))
        _set(shader, "Coat Weight", 0.25)
        _set(shader, "Coat Roughness", 0.2)
    elif preset == "acoustic_foam":
        _set(shader, "Roughness", 0.88)
    elif preset == "holographic_foil":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.04)
        _set(shader, "Metallic", 0.7)
    else:
        _set(shader, "Coat Weight", 0.55)
        _set(shader, "Coat Roughness", 0.1)
        _set(shader, "Metallic", 0.6)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Subsurface Weight", "Coat Weight", "Metallic", "Sheen Weight", "Transmission Weight"):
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
    mesh = blinder.data.meshes.new(f"Tech_{preset}")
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
