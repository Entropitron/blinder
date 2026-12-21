# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Wood and metal finish materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "oiled_wood",
    "lacquered_wood",
    "stained_wood",
    "chrome",
    "titanium",
    "verdigris",
    "gunmetal",
    "heat_tinted",
    "knurled",
    "diamond_plate",
    "perforated",
    "weld_seams",
    "metallic_flake",
    "pearlescent",
)


def create(
    output_dir: str,
    *,
    preset: str = "oiled_wood",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the finish shader, and export glTF plus USDZ."""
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
    promote_procedural(material, seed, wear=preset == "verdigris")
    from blinder.material_graph import apply_displacement
    apply_displacement(material, 'finish_material', displacement_scale)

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
    grain = 0.5 + 0.5 * np.sin((u * 26.0 + 1.6 * np.sin(v * 8.0 + seed)) * math.tau)

    if preset == "oiled_wood":
        albedo[..., 0] = np.clip(0.42 + 0.18 * grain, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.26 + 0.12 * grain, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.12 + 0.06 * grain, 0.0, 1.0)
        rough = np.clip(0.38 + 0.12 * (1.0 - grain) + 0.04 * noise, 0.0, 1.0)
        height = 0.52 + 0.16 * grain
        ao = 0.92 + 0.08 * grain
    elif preset == "lacquered_wood":
        albedo[..., 0] = np.clip(0.48 + 0.16 * grain, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.22 + 0.10 * grain, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.10 + 0.05 * grain, 0.0, 1.0)
        rough = np.clip(0.10 + 0.08 * (1.0 - grain) + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.10 * grain
        ao = 0.95 + 0.05 * grain
    elif preset == "stained_wood":
        pore = (noise > 0.84).astype(np.float64)
        albedo[..., 0] = np.clip(0.22 + 0.14 * grain - 0.08 * pore, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.12 + 0.08 * grain - 0.05 * pore, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.07 + 0.04 * grain, 0.0, 1.0)
        rough = np.clip(0.46 + 0.16 * pore + 0.08 * (1.0 - grain), 0.0, 1.0)
        height = 0.48 + 0.14 * grain - 0.16 * pore
        ao = 1.0 - 0.22 * pore
    elif preset == "chrome":
        scratch = (noise > 0.93).astype(np.float64)
        albedo[..., 0] = np.clip(0.90 - 0.12 * scratch, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.91 - 0.12 * scratch, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.93 - 0.10 * scratch, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.04 + 0.18 * scratch + 0.02 * noise, 0.0, 1.0)
        height = 0.70 - 0.12 * scratch
        ao = 1.0 - 0.10 * scratch
    elif preset == "titanium":
        brush = 0.5 + 0.5 * np.sin(v * 90.0 + noise * 2.0)
        albedo[..., 0] = np.clip(0.56 + 0.08 * brush, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.54 + 0.07 * brush, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.50 + 0.06 * brush, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.22 + 0.16 * brush + 0.03 * noise, 0.0, 1.0)
        height = 0.60 + 0.08 * brush
        ao = 0.94 + 0.06 * brush
    elif preset == "verdigris":
        f1, f2, _cid = _voronoi(u, v, 8.0, seed)
        patina = np.clip(1.0 - (f2 - f1) / 0.12, 0.0, 1.0) * (0.45 + 0.55 * noise)
        copper = 1.0 - patina
        albedo[..., 0] = np.clip(0.18 + 0.55 * copper, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.42 + 0.22 * copper + 0.18 * patina, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.10 * copper + 0.12 * patina, 0.0, 1.0)
        metallic = np.clip(0.85 * copper + 0.08 * patina, 0.0, 1.0)
        rough = np.clip(0.22 + 0.48 * patina + 0.05 * noise, 0.0, 1.0)
        height = 0.52 + 0.18 * patina
        ao = 1.0 - 0.22 * patina
    elif preset == "gunmetal":
        pit = (noise > 0.88).astype(np.float64)
        albedo[..., 0] = np.clip(0.22 - 0.06 * pit, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.23 - 0.06 * pit, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.25 - 0.05 * pit, 0.0, 1.0)
        metallic = np.clip(0.95 - 0.15 * pit, 0.0, 1.0)
        rough = np.clip(0.34 + 0.22 * pit + 0.05 * noise, 0.0, 1.0)
        height = 0.58 - 0.18 * pit
        ao = 1.0 - 0.20 * pit
    elif preset == "heat_tinted":
        heat = np.clip(v + 0.08 * np.sin(u * 12.0) + 0.06 * noise, 0.0, 1.0)
        straw = np.clip(1.0 - np.abs(heat - 0.22) / 0.18, 0.0, 1.0)
        purple = np.clip(1.0 - np.abs(heat - 0.52) / 0.18, 0.0, 1.0)
        blue = np.clip(1.0 - np.abs(heat - 0.82) / 0.18, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.55 + 0.30 * straw - 0.20 * blue, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.42 + 0.18 * straw - 0.10 * purple, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.35 * purple + 0.50 * blue, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.16 + 0.10 * heat + 0.04 * noise, 0.0, 1.0)
        height = 0.62 + 0.04 * heat
        ao = np.ones_like(u)
    elif preset == "knurled":
        a = np.sin((u + v) * 36.0 * math.tau / 6.0)
        b = np.sin((u - v) * 36.0 * math.tau / 6.0)
        knurl = np.clip(0.5 + 0.5 * a * b, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.48 + 0.16 * knurl, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 + 0.16 * knurl, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.50 + 0.14 * knurl, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.28 + 0.18 * (1.0 - knurl) + 0.03 * noise, 0.0, 1.0)
        height = 0.38 + 0.42 * knurl
        ao = 0.78 + 0.22 * knurl
    elif preset == "diamond_plate":
        plate, edge = _diamonds(u, v, 6.0, 8.0)
        albedo[..., 0] = np.clip(0.42 + 0.18 * plate - 0.10 * edge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.43 + 0.18 * plate - 0.10 * edge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.45 + 0.16 * plate - 0.08 * edge, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.26 + 0.20 * edge + 0.04 * noise, 0.0, 1.0)
        height = 0.40 + 0.38 * plate - 0.12 * edge
        ao = 1.0 - 0.28 * edge
    elif preset == "perforated":
        hole = _holes(u, v, 8.0, 8.0, 0.28)
        albedo[..., 0] = np.where(hole, 0.08, 0.55)
        albedo[..., 1] = np.where(hole, 0.08, 0.56)
        albedo[..., 2] = np.where(hole, 0.09, 0.58)
        metallic = np.where(hole, 0.15, 1.0)
        rough = np.where(hole, 0.72, 0.28 + 0.05 * noise)
        height = np.where(hole, 0.18, 0.68)
        ao = np.where(hole, 0.42, 1.0)
    elif preset == "weld_seams":
        bead = np.exp(-((v - 0.5) * 16.0) ** 2) * (0.72 + 0.28 * np.sin(u * 34.0 + noise))
        heat = np.exp(-((v - 0.5) * 7.0) ** 2)
        albedo[..., 0] = np.clip(0.38 + 0.22 * bead + 0.18 * heat, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.38 + 0.16 * bead + 0.08 * heat, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.40 + 0.10 * bead - 0.06 * heat, 0.0, 1.0)
        metallic = np.clip(0.92 - 0.20 * bead, 0.0, 1.0)
        rough = np.clip(0.24 + 0.28 * bead + 0.10 * heat + 0.04 * noise, 0.0, 1.0)
        height = 0.50 + 0.36 * bead
        ao = 1.0 - 0.18 * heat
    elif preset == "metallic_flake":
        flake = (noise > 0.78).astype(np.float64)
        sparkle = flake * (0.55 + 0.45 * rng.random((resolution, resolution)))
        albedo[..., 0] = np.clip(0.08 + 0.55 * sparkle, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.10 + 0.22 * sparkle, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.28 + 0.40 * sparkle, 0.0, 1.0)
        metallic = np.clip(0.35 + 0.60 * flake, 0.0, 1.0)
        rough = np.clip(0.18 + 0.16 * (1.0 - flake) + 0.04 * noise, 0.0, 1.0)
        height = 0.55 + 0.12 * flake
        ao = 0.94 + 0.06 * flake
    else:
        shift = 0.5 + 0.5 * np.sin((u * 5.0 + v * 3.0 + seed) * math.tau)
        albedo[..., 0] = np.clip(0.62 + 0.22 * shift, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.58 + 0.18 * np.sin(shift * math.pi), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.70 + 0.20 * (1.0 - shift), 0.0, 1.0)
        metallic = 0.25 + 0.20 * shift
        rough = np.clip(0.12 + 0.08 * shift + 0.03 * noise, 0.0, 1.0)
        height = 0.60 + 0.06 * shift
        ao = np.ones_like(u)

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

    material = blinder.data.materials.new(f"Finish_{preset}")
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

    if preset == "oiled_wood":
        _set(shader, "Coat Weight", 0.35)
        _set(shader, "Coat Roughness", 0.22)
    elif preset == "lacquered_wood":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.04)
    elif preset == "stained_wood":
        _set(shader, "Coat Weight", 0.2)
        _set(shader, "Coat Roughness", 0.3)
    elif preset in {"chrome", "titanium", "gunmetal", "heat_tinted", "knurled", "diamond_plate"}:
        _set(shader, "Metallic", 1.0)
    elif preset == "verdigris":
        _set(shader, "Coat Weight", 0.15)
        _set(shader, "Coat Roughness", 0.4)
    elif preset == "perforated":
        _set(shader, "Metallic", 0.9)
    elif preset == "weld_seams":
        _set(shader, "Metallic", 0.85)
    elif preset == "metallic_flake":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.03)
        _set(shader, "Metallic", 0.7)
    else:
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.05)
        _set(shader, "Coat Tint", (0.85, 0.9, 1.0, 1.0))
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
    mesh = blinder.data.meshes.new(f"Finish_{preset}")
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


def _diamonds(u, v, cols, rows):
    row = np.floor(v * rows)
    stagger = (row % 2.0) * 0.5
    su = np.mod(u * cols + stagger, 1.0) - 0.5
    sv = np.mod(v * rows, 1.0) - 0.5
    dist = np.abs(su) / 0.38 + np.abs(sv) / 0.28
    plate = np.clip(1.0 - dist, 0.0, 1.0)
    edge = np.clip(1.0 - plate * 2.6, 0.0, 1.0)
    return plate, edge


def _holes(u, v, cols, rows, radius):
    su = np.mod(u * cols, 1.0) - 0.5
    sv = np.mod(v * rows, 1.0) - 0.5
    return (su * su + sv * sv) < (radius * radius)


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
