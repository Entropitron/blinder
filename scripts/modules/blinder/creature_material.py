# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scales, feathers, chitin, nacre, keratin, amphibian skin, and exotic leather.

Each preset writes albedo, roughness, metallic, height, AO, and normal maps,
wires a Principled BSDF, and exports glTF, USD, and USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .material_common import (
    data_image as _data_image,
    gray_rgba as _gray,
    make_swatch_target,
    normal_from_height as _normal,
    set_shader_input as _set,
    voronoi2d as _voronoi,
    write_png as _write_png,
)

_PRESETS = (
    "reptile_scales",
    "dragon_scales",
    "fish_scales",
    "feathers",
    "beetle_chitin",
    "nacre",
    "bone",
    "ivory",
    "horn",
    "antler",
    "amphibian_skin",
    "exotic_leather",
)
_UV_PATTERN_PRESETS = frozenset(
    {
        "reptile_scales",
        "dragon_scales",
        "fish_scales",
        "feathers",
        "beetle_chitin",
        "nacre",
        "amphibian_skin",
        "exotic_leather",
    }
)
_DISPLACEMENT_MODES = ("BUMP", "BOTH", "DISPLACEMENT")
_DEFAULT_DISPLACEMENT_SCALE = 0.005


def _apply_coordinates(material, target, coordinates: str | None, *, default_uv: bool) -> str:
    if coordinates is not None:
        if not isinstance(coordinates, str) or coordinates.strip().upper() not in {"UV", "OBJECT"}:
            raise ValueError("coordinates must be 'UV' or 'OBJECT'")
        mode = coordinates.strip().upper()
    elif default_uv:
        has_uv = (
            target is not None
            and getattr(target, "type", None) == "MESH"
            and bool(getattr(target.data, "uv_layers", None))
        )
        mode = "UV" if has_uv else "OBJECT"
    else:
        mode = "OBJECT"

    tree = material.node_tree
    if tree is None:
        return mode
    if mode == "UV":
        for node in tree.nodes:
            if node.bl_idname == "ShaderNodeTexCoord":
                obj_out = node.outputs.get("Object")
                uv_out = node.outputs.get("UV")
                if obj_out is not None and uv_out is not None:
                    for link in list(obj_out.links):
                        to_sock = link.to_socket
                        tree.links.remove(link)
                        tree.links.new(uv_out, to_sock)
            elif node.bl_idname == "ShaderNodeTexWave":
                if getattr(node, "bands_direction", None) == "Z":
                    node.bands_direction = "Y"
                if getattr(node, "rings_direction", None) == "Z":
                    node.rings_direction = "SPHERICAL"
            elif node.bl_idname == "ShaderNodeTexVoronoi":
                if getattr(node, "voronoi_dimensions", None) == "3D":
                    node.voronoi_dimensions = "2D"
                    rand_in = node.inputs.get("Randomness")
                    if rand_in is not None and not rand_in.is_linked and float(rand_in.default_value) < 0.2:
                        rand_in.default_value = 0.55
    return mode


def create(
    output_dir: str,
    *,
    preset: str = "reptile_scales",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
    displacement_mode: str = "BUMP",
    coordinates: str | None = None,
) -> dict:
    """Generate ``preset`` maps, assign the creature shader, and export glTF plus USDZ."""
    import blinder

    from blinder.material_common import check_preset_create
    check_preset_create(
        output_dir, preset, _PRESETS,
        resolution=resolution, seed=seed,
        export=export, create_object=create_object, overwrite=overwrite,
        bake=bake, displacement_scale=displacement_scale,
    )
    if not isinstance(displacement_mode, str) or displacement_mode.upper() not in _DISPLACEMENT_MODES:
        raise ValueError(f"displacement_mode must be one of {list(_DISPLACEMENT_MODES)}")
    disp_mode = displacement_mode.upper()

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
    promote_procedural(material, seed, wear=False, preset=preset, family="creature", maps=maps)
    coord_mode = _apply_coordinates(
        material,
        target,
        coordinates,
        default_uv=(preset in _UV_PATTERN_PRESETS),
    )
    from blinder.material_graph import apply_displacement
    if disp_mode == "BUMP" and (displacement_scale is None or displacement_scale == 0.0):
        apply_displacement(material, "creature_material", 0.0)
    else:
        eff_scale = _DEFAULT_DISPLACEMENT_SCALE if displacement_scale is None else float(displacement_scale)
        apply_displacement(material, "creature_material", eff_scale)
        if eff_scale > 0.0 and disp_mode in ("BOTH", "DISPLACEMENT"):
            material.displacement_method = disp_mode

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
        "coordinates": coord_mode,
        "displacement_mode": material.displacement_method,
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

    if preset == "reptile_scales":
        plate, edge, ridge = _scales(u, v, 8.0, 10.0, 0.62, 0.78)
        tint = 0.5 + 0.5 * np.sin((u * 5.0 + v * 3.0 + seed) * math.tau)
        albedo[..., 0] = np.clip(0.18 + 0.22 * plate + 0.08 * tint - 0.10 * edge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.28 + 0.30 * plate + 0.06 * tint - 0.12 * edge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.12 + 0.10 * plate - 0.06 * edge, 0.0, 1.0)
        rough = np.clip(0.28 + 0.22 * edge + 0.08 * (1.0 - ridge) + 0.04 * noise, 0.0, 1.0)
        height = 0.38 + 0.42 * plate + 0.12 * ridge - 0.18 * edge
        ao = 1.0 - 0.38 * edge
    elif preset == "dragon_scales":
        plate, edge, ridge = _scales(u, v, 5.0, 6.0, 0.70, 0.86)
        keel = np.clip(1.0 - np.abs(ridge - 0.55) * 3.2, 0.0, 1.0) * plate
        albedo[..., 0] = np.clip(0.22 + 0.38 * plate + 0.12 * keel - 0.14 * edge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.10 + 0.16 * plate + 0.08 * keel - 0.08 * edge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.08 + 0.10 * plate - 0.05 * edge, 0.0, 1.0)
        metallic = 0.18 * plate
        rough = np.clip(0.22 + 0.28 * edge - 0.08 * keel + 0.05 * noise, 0.0, 1.0)
        height = 0.32 + 0.48 * plate + 0.16 * keel - 0.20 * edge
        ao = 1.0 - 0.42 * edge
    elif preset == "fish_scales":
        plate, edge, ridge = _scales(u, v, 10.0, 12.0, 0.78, 0.70)
        silver = 0.55 + 0.45 * ridge
        albedo[..., 0] = np.clip(0.42 + 0.38 * silver * plate - 0.16 * edge, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.48 + 0.36 * silver * plate - 0.14 * edge, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.52 + 0.34 * silver * plate - 0.10 * edge, 0.0, 1.0)
        metallic = 0.35 * plate
        rough = np.clip(0.16 + 0.24 * edge + 0.06 * noise, 0.0, 1.0)
        height = 0.40 + 0.38 * plate - 0.16 * edge
        ao = 1.0 - 0.32 * edge
    elif preset == "feathers":
        rachis = np.clip(1.0 - np.abs(u - 0.5) / 0.035, 0.0, 1.0)
        barb = 0.5 + 0.5 * np.sin((v * 42.0 + (u - 0.5) * 18.0) * math.tau)
        vane = np.clip(1.0 - np.abs(u - 0.5) * 1.6, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.18 + 0.42 * vane * barb + 0.22 * rachis, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.22 + 0.28 * vane * barb + 0.18 * rachis, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.38 + 0.40 * vane * (1.0 - barb) + 0.12 * rachis, 0.0, 1.0)
        rough = np.clip(0.42 + 0.18 * (1.0 - barb) - 0.10 * rachis + 0.04 * noise, 0.0, 1.0)
        height = 0.40 + 0.28 * vane * barb + 0.22 * rachis
        ao = 1.0 - 0.18 * (1.0 - vane) - 0.10 * (1.0 - barb)
    elif preset == "beetle_chitin":
        f1, f2, cid = _voronoi(u, v, 7.0, seed)
        plate = np.clip((f2 - f1) / 0.08, 0.0, 1.0)
        iridescence = 0.5 + 0.5 * np.sin(cid * 14.0 + u * 18.0 + v * 9.0)
        albedo[..., 0] = np.clip(0.04 + 0.18 * iridescence + 0.08 * plate, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.10 + 0.42 * np.sin(iridescence * math.pi) + 0.06 * plate, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.08 + 0.55 * (1.0 - iridescence) + 0.05 * plate, 0.0, 1.0)
        metallic = 0.45 + 0.25 * iridescence
        rough = np.clip(0.08 + 0.16 * (1.0 - plate) + 0.04 * noise, 0.0, 1.0)
        height = 0.55 + 0.22 * plate + 0.08 * iridescence
        ao = 0.82 + 0.18 * plate
    elif preset == "nacre":
        bands = 0.5 + 0.5 * np.sin((u * 7.0 + 0.4 * np.sin(v * 11.0 + seed)) * math.tau)
        layer = 0.5 + 0.5 * np.sin((v * 16.0 + bands * 3.0) * math.tau)
        albedo[..., 0] = np.clip(0.72 + 0.18 * bands - 0.08 * layer, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.70 + 0.16 * layer + 0.08 * np.sin(bands * math.pi), 0.0, 1.0)
        albedo[..., 2] = np.clip(0.78 + 0.16 * (1.0 - bands) + 0.06 * layer, 0.0, 1.0)
        metallic = 0.12 + 0.10 * bands
        rough = np.clip(0.10 + 0.08 * layer + 0.03 * noise, 0.0, 1.0)
        height = 0.58 + 0.10 * bands + 0.06 * layer
        ao = 0.94 + 0.06 * bands
    elif preset == "bone":
        pores = (noise > 0.82).astype(np.float64)
        grain = 0.5 + 0.5 * np.sin(u * 28.0 + v * 6.0 + noise)
        albedo[..., 0] = np.clip(0.78 + 0.08 * grain - 0.18 * pores, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.72 + 0.06 * grain - 0.16 * pores, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.60 + 0.05 * grain - 0.12 * pores, 0.0, 1.0)
        rough = np.clip(0.48 + 0.22 * pores + 0.08 * grain, 0.0, 1.0)
        height = 0.55 + 0.12 * grain - 0.28 * pores
        ao = 1.0 - 0.30 * pores
    elif preset == "ivory":
        rings = 0.5 + 0.5 * np.sin((np.sqrt((u - 0.5) ** 2 + (v - 0.5) ** 2) * 22.0 + seed) * math.tau)
        albedo[..., 0] = np.clip(0.90 + 0.05 * rings, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.84 + 0.06 * rings, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.68 + 0.08 * rings, 0.0, 1.0)
        rough = np.clip(0.28 + 0.08 * rings + 0.03 * noise, 0.0, 1.0)
        height = 0.62 + 0.08 * rings
        ao = 0.96 + 0.04 * rings
    elif preset == "horn":
        ridges = 0.5 + 0.5 * np.sin(u * 26.0 + 0.6 * np.sin(v * 8.0))
        layers = 0.5 + 0.5 * np.sin(v * 18.0 + ridges)
        albedo[..., 0] = np.clip(0.28 + 0.16 * ridges + 0.08 * layers, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.20 + 0.10 * ridges + 0.05 * layers, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.12 + 0.06 * ridges, 0.0, 1.0)
        rough = np.clip(0.32 + 0.18 * (1.0 - ridges) + 0.05 * noise, 0.0, 1.0)
        height = 0.42 + 0.32 * ridges + 0.08 * layers
        ao = 1.0 - 0.22 * (1.0 - ridges)
    elif preset == "antler":
        pores = (noise > 0.74).astype(np.float64)
        velvet = 0.5 + 0.5 * np.sin(u * 34.0 + v * 21.0)
        albedo[..., 0] = np.clip(0.42 + 0.10 * velvet - 0.14 * pores, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.32 + 0.08 * velvet - 0.10 * pores, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.20 + 0.05 * velvet - 0.06 * pores, 0.0, 1.0)
        rough = np.clip(0.62 + 0.18 * pores + 0.08 * velvet, 0.0, 1.0)
        height = 0.48 + 0.14 * velvet - 0.24 * pores
        ao = 1.0 - 0.28 * pores
    elif preset == "amphibian_skin":
        f1, _f2, cid = _voronoi(u, v, 12.0, seed + 4)
        bump = np.clip(1.0 - f1 * 1.8, 0.0, 1.0)
        mucus = 0.5 + 0.5 * np.sin(cid * 9.0 + noise * 4.0)
        albedo[..., 0] = np.clip(0.16 + 0.18 * bump + 0.08 * mucus, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.34 + 0.28 * bump + 0.10 * mucus, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.14 + 0.10 * bump, 0.0, 1.0)
        rough = np.clip(0.12 + 0.16 * (1.0 - bump) + 0.05 * noise, 0.0, 1.0)
        height = 0.40 + 0.38 * bump
        ao = 1.0 - 0.20 * (1.0 - bump)
    else:
        f1, f2, _cid = _voronoi(u, v, 16.0, seed + 8)
        pebble = np.clip(1.0 - f1 * 2.2, 0.0, 1.0)
        crease = np.clip(1.0 - (f2 - f1) / 0.05, 0.0, 1.0)
        albedo[..., 0] = np.clip(0.28 + 0.16 * pebble - 0.12 * crease, 0.0, 1.0)
        albedo[..., 1] = np.clip(0.14 + 0.08 * pebble - 0.06 * crease, 0.0, 1.0)
        albedo[..., 2] = np.clip(0.10 + 0.05 * pebble - 0.04 * crease, 0.0, 1.0)
        rough = np.clip(0.38 + 0.22 * crease + 0.08 * (1.0 - pebble) + 0.04 * noise, 0.0, 1.0)
        height = 0.46 + 0.28 * pebble - 0.22 * crease
        ao = 1.0 - 0.30 * crease - 0.08 * (1.0 - pebble)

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

    material = blinder.data.materials.new(f"Creature_{preset}")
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

    if preset in {"reptile_scales", "dragon_scales", "fish_scales"}:
        _set(shader, "Coat Weight", 0.55)
        _set(shader, "Coat Roughness", 0.12)
    elif preset == "feathers":
        _set(shader, "Sheen Weight", 0.55)
        _set(shader, "Sheen Roughness", 0.35)
    elif preset == "beetle_chitin":
        _set(shader, "Coat Weight", 1.0)
        _set(shader, "Coat Roughness", 0.04)
        _set(shader, "Coat IOR", 1.6)
    elif preset == "nacre":
        _set(shader, "Coat Weight", 0.9)
        _set(shader, "Coat Roughness", 0.05)
        _set(shader, "Specular IOR Level", 0.6)
    elif preset in {"bone", "ivory"}:
        _set(shader, "Subsurface Weight", 0.28)
        _set(shader, "Subsurface Radius", (1.0, 0.55, 0.35))
    elif preset in {"horn", "antler"}:
        _set(shader, "Subsurface Weight", 0.16)
        _set(shader, "Subsurface Radius", (0.8, 0.4, 0.2))
    elif preset == "amphibian_skin":
        _set(shader, "Coat Weight", 0.85)
        _set(shader, "Coat Roughness", 0.06)
        _set(shader, "Subsurface Weight", 0.22)
        _set(shader, "Subsurface Radius", (0.6, 1.0, 0.4))
    else:
        _set(shader, "Sheen Weight", 0.25)
        _set(shader, "Coat Weight", 0.2)
        _set(shader, "Coat Roughness", 0.28)
    return material


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Subsurface Weight", "Coat Weight", "Metallic", "Sheen Weight"):
        if key not in shader.inputs:
            continue
        value = shader.inputs[key].default_value
        linked = bool(shader.inputs[key].links)
        if linked or (not hasattr(value, "__len__") and float(value) > 0.0):
            names.append(key)
    return names


def _target(name: str | None, preset: str):
    return make_swatch_target(name, "Creature", preset)


def _scales(u, v, cols, rows, width, height):
    row = np.floor(v * rows)
    stagger = (row % 2.0) * 0.5
    su = np.mod(u * cols + stagger, 1.0)
    sv = np.mod(v * rows, 1.0)
    dx = (su - 0.5) / width
    dy = (sv - 0.42) / height
    dist = np.sqrt(dx * dx + dy * dy)
    plate = np.clip(1.0 - dist, 0.0, 1.0)
    edge = np.clip(1.0 - plate * 2.4, 0.0, 1.0)
    ridge = np.clip(1.0 - np.abs(su - 0.5) * 2.2, 0.0, 1.0) * plate
    return plate, edge, ridge
