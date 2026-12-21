# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parametric tile, masonry, and game trim-sheet materials.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "herringbone",
    "chevron",
    "hex",
    "zellige",
    "cobblestone",
    "ashlar",
    "trim_panels",
    "trim_rivets",
    "trim_vents",
)


def create(
    output_dir: str,
    *,
    preset: str = "herringbone",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the pattern shader, and export glTF plus USDZ."""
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
    apply_displacement(material, 'pattern_material', displacement_scale)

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

    if preset in {"herringbone", "chevron", "hex", "zellige", "cobblestone", "ashlar"}:
        tile, mortar, tint, tilt = _masonry(preset, u, v, seed)
        bloom = np.clip(mortar * (0.35 + 0.65 * noise), 0.0, 1.0)
        if preset == "zellige":
            albedo[..., 0] = np.clip(0.18 + 0.22 * tint + 0.55 * mortar, 0.0, 1.0)
            albedo[..., 1] = np.clip(0.38 + 0.28 * tint + 0.50 * mortar, 0.0, 1.0)
            albedo[..., 2] = np.clip(0.42 + 0.30 * (1.0 - tint) + 0.48 * mortar, 0.0, 1.0)
            rough = np.clip(0.16 + 0.18 * tint + 0.40 * mortar, 0.0, 1.0)
        elif preset == "cobblestone":
            albedo[..., 0] = np.clip(0.34 + 0.16 * tint + 0.18 * mortar, 0.0, 1.0)
            albedo[..., 1] = np.clip(0.32 + 0.14 * tint + 0.16 * mortar, 0.0, 1.0)
            albedo[..., 2] = np.clip(0.28 + 0.12 * tint + 0.14 * mortar, 0.0, 1.0)
            rough = np.clip(0.48 + 0.18 * tint + 0.16 * mortar, 0.0, 1.0)
        else:
            albedo[..., 0] = np.clip(0.52 + 0.16 * tint + 0.10 * mortar + 0.08 * bloom, 0.0, 1.0)
            albedo[..., 1] = np.clip(0.40 + 0.12 * tint + 0.12 * mortar + 0.10 * bloom, 0.0, 1.0)
            albedo[..., 2] = np.clip(0.30 + 0.10 * tint + 0.14 * mortar + 0.12 * bloom, 0.0, 1.0)
            rough = np.clip(0.42 + 0.16 * tint + 0.18 * mortar, 0.0, 1.0)
        height = 0.62 * tile + 0.28 * mortar + 0.08 * tilt
        ao = 1.0 - 0.28 * mortar
    elif preset == "trim_panels":
        panel_u = np.mod(u * 4.0, 1.0)
        panel_v = np.mod(v * 3.0, 1.0)
        seam = ((panel_u < 0.06) | (panel_v < 0.06)).astype(np.float64)
        albedo[..., 0] = np.clip(0.42 - 0.12 * seam + 0.04 * noise, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.44 - 0.12 * seam + 0.04 * noise, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.46 - 0.10 * seam, 0.0, 1.0)
        metallic = np.full(u.shape, 0.85)
        rough = np.clip(0.28 + 0.22 * seam + 0.04 * noise, 0.0, 1.0)
        height = 0.64 - 0.22 * seam
        ao = 1.0 - 0.24 * seam
    elif preset == "trim_rivets":
        rivet = _rivets(u, v, 8.0, 6.0, 0.16)
        seam = ((np.mod(u * 4.0, 1.0) < 0.05) | (np.mod(v * 3.0, 1.0) < 0.05)).astype(np.float64)
        albedo[..., 0] = np.clip(0.48 + 0.16 * rivet - 0.10 * seam, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.49 + 0.16 * rivet - 0.10 * seam, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.52 + 0.14 * rivet - 0.08 * seam, 0.0, 1.0)
        metallic = np.full(u.shape, 1.0)
        rough = np.clip(0.22 + 0.18 * seam + 0.08 * rivet + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.22 * rivet - 0.16 * seam
        ao = 1.0 - 0.18 * seam
    else:
        vent_u = np.mod(u * 6.0, 1.0)
        vent = ((vent_u > 0.22) & (vent_u < 0.78) & (np.mod(v * 8.0, 1.0) < 0.55)).astype(np.float64)
        frame = 1.0 - vent
        albedo[..., 0] = np.clip(0.18 + 0.28 * frame, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.18 + 0.28 * frame, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.20 + 0.28 * frame, 0.0, 1.0)
        metallic = np.clip(0.35 + 0.55 * frame, 0.0, 1.0)
        rough = np.clip(0.55 - 0.22 * frame + 0.04 * noise, 0.0, 1.0)
        height = 0.28 + 0.40 * frame
        ao = 0.55 + 0.45 * frame

    return {
        "albedo": albedo,
        "roughness": _gray(rough),
        "metallic": _gray(metallic),
        "height": _gray(np.clip(height, 0.0, 1.0)),
        "ao": _gray(np.clip(ao, 0.0, 1.0)),
        "normal": _normal(np.clip(height, 0.0, 1.0)),
    }


def _masonry(preset: str, u, v, seed: int):
    if preset == "herringbone":
        row = np.floor(v * 8.0)
        local_u = np.mod(u * 8.0 + np.where(row.astype(np.int32) % 2 == 0, 0.0, 0.5), 1.0)
        local_v = np.mod(v * 8.0, 1.0)
        diag = np.mod(local_u + local_v, 1.0)
        mortar = ((diag < 0.10) | (local_v < 0.08)).astype(np.float64)
        ids = row * 17.0 + np.floor(u * 8.0)
    elif preset == "chevron":
        band = np.floor(v * 6.0)
        local_u = np.mod(u * 6.0, 1.0)
        local_v = np.mod(v * 6.0, 1.0)
        zig = np.where(band.astype(np.int32) % 2 == 0, local_u, 1.0 - local_u)
        mortar = ((np.abs(zig - local_v) < 0.08) | (local_u < 0.06)).astype(np.float64)
        ids = band * 13.0 + np.floor(u * 6.0)
    elif preset == "hex":
        ids, mortar = _hex_ids(u, v, 7.0)
        mortar = mortar.astype(np.float64)
    elif preset == "zellige":
        cell_u = np.floor(u * 8.0)
        cell_v = np.floor(v * 8.0)
        local_u = np.mod(u * 8.0, 1.0)
        local_v = np.mod(v * 8.0, 1.0)
        star = np.minimum(np.abs(local_u - 0.5), np.abs(local_v - 0.5))
        mortar = ((local_u < 0.08) | (local_v < 0.08) | (star < 0.06)).astype(np.float64)
        ids = cell_u + 19.0 * cell_v
    elif preset == "cobblestone":
        f1, f2, cid = _voronoi(u, v, 8.0, seed)
        mortar = np.clip(1.0 - (f2 - f1) / 0.10, 0.0, 1.0)
        ids = cid * 40.0
        tile = 1.0 - mortar
        tint = _hash(ids, ids * 0.37, seed)
        tilt = _hash(ids, ids * 0.91, seed + 5)
        return tile, mortar, tint, tilt
    else:
        row = np.floor(v * 6.0)
        shift = np.where(row.astype(np.int32) % 2 == 0, 0.0, 0.5)
        local_u = np.mod(u * 5.0 + shift, 1.0)
        local_v = np.mod(v * 6.0, 1.0)
        mortar = ((local_u < 0.08) | (local_v < 0.10)).astype(np.float64)
        ids = row * 11.0 + np.floor(u * 5.0 + shift)
    tile = 1.0 - mortar
    tint = _hash(ids, ids * 0.41, seed)
    tilt = _hash(ids, ids * 0.73, seed + 7)
    return tile, mortar, tint, tilt


def _hex_ids(u, v, scale: float):
    x = u * scale
    y = v * scale * 1.1547
    row = np.floor(y)
    col = np.floor(x + 0.5 * np.mod(row, 2.0))
    local_x = np.mod(x + 0.5 * np.mod(row, 2.0), 1.0) - 0.5
    local_y = np.mod(y, 1.0) - 0.5
    dist = np.maximum(np.abs(local_x) * 1.1547, np.abs(local_y) + np.abs(local_x) * 0.577)
    mortar = dist > 0.42
    return col + 23.0 * row, mortar


def _rivets(u, v, cols: float, rows: float, radius: float):
    local_u = np.mod(u * cols, 1.0) - 0.5
    local_v = np.mod(v * rows, 1.0) - 0.5
    return (np.sqrt(local_u * local_u + local_v * local_v) < radius).astype(np.float64)


def _material(preset: str, paths: dict):
    import blinder

    material = blinder.data.materials.new(f"Pattern_{preset}")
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

    if preset == "zellige":
        _set(shader, "Coat Weight", 0.7)
        _set(shader, "Coat Roughness", 0.06)
    elif preset in {"trim_panels", "trim_rivets", "trim_vents"}:
        _set(shader, "Metallic", 0.85)
    else:
        _set(shader, "Coat Weight", 0.08)
        _set(shader, "Coat Roughness", 0.4)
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
    mesh = blinder.data.meshes.new(f"Pattern_{preset}")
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


def _hash(x, y, seed: int):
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
