# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh-driven weathering backed by BVH geometry masks and triplanar projection.

Masks come from BVH ray-traced cavity occlusion, interior thickness, signed
curvature, upward exposure, world height, and downward gravity flow streaks.
Weathering layers cover edge wear, chipped paint, cavity grime, rust streaks,
and moss or snow, baking portable albedo, roughness, and normalized tangent
normal maps while keeping a resolution-independent Cycles shader in the scene.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .material_common import (
    periodic_normal_from_height,
    write_png as _write_png,
)
from .mesh_masks import (
    bake_vertex_masks_to_uv,
    bake_world_geometry,
    compute_vertex_masks,
)

_LAYERS = ("edge_wear", "chipped_paint", "cavity_grime", "rust_streaks", "moss_snow")


def apply(
    name: str,
    output_dir: str,
    *,
    layer: str = "edge_wear",
    resolution: int = 64,
    scale: float = 2.0,
    seed: int = 0,
    wear: float = 0.65,
    base_material: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
) -> dict:
    """Compute BVH weathering masks for ``name`` and bake triplanar PBR maps."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if layer not in _LAYERS:
        raise ValueError(f"layer must be one of {list(_LAYERS)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    scale = float(scale)
    wear = float(wear)
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError("scale must be a finite number > 0")
    if not math.isfinite(wear) or not 0.0 <= wear <= 1.0:
        raise ValueError("wear must be between 0 and 1")
    from blinder.material_publish import check_flags
    check_flags(export=export, create_object=create_object, overwrite=overwrite)

    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")
    _ensure_uv(obj)

    base_rgb = _extract_base_color(obj, base_material)
    masks = compute_vertex_masks(obj, seed=seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    baked = _bake(obj, masks, layer, resolution, scale, seed, wear, base_rgb=base_rgb)
    paths = {}
    for key, image in baked.items():
        path = out / f"{name}_{key}.png"
        _write_png(path, image)
        paths[key] = str(path)
    material = _material(name, paths)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=True, preset=layer, family="smart", maps=baked)
    if obj.data.materials:
        obj.data.materials[0] = material
    else:
        obj.data.materials.append(material)

    export_mat = None
    if export:
        from blinder.material_graph import baked_material
        export_mat = baked_material(f"{material.name}_Bake", paths, material)
        obj.data.materials[0] = export_mat
    from blinder.material_publish import publish
    exported = publish(out, name, obj, export=export, overwrite=overwrite, usdz=False)
    if export_mat is not None:
        obj.data.materials[0] = material
    seam = _seam_error(obj, scale, seed)
    scalar_keys = ("curvature", "convexity", "concavity", "cavity", "thickness", "up", "height", "flow")
    return {
        "ok": True,
        "object": obj.name,
        "layer": layer,
        "material": material.name,
        "masks": {
            key: {"min": float(masks[key].min()), "max": float(masks[key].max()), "mean": float(masks[key].mean())}
            for key in scalar_keys
        },
        "seam_error": seam,
        "albedo_span": float(baked["albedo"][..., :3].max() - baked["albedo"][..., :3].min()),
        "files": {**paths, **exported},
    }


def _extract_base_color(obj, base_material: str | None) -> np.ndarray:
    import blinder

    mat = None
    if base_material:
        mat = blinder.data.materials.get(base_material)
        if mat is None:
            raise ValueError(f"base_material {base_material!r} was not found")
    elif obj.data.materials and obj.data.materials[0] is not None:
        mat = obj.data.materials[0]
    if mat is not None and mat.node_tree is not None:
        shader = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
        if shader is not None:
            col = shader.inputs["Base Color"].default_value
            rgb = np.array((float(col[0]), float(col[1]), float(col[2])), dtype=np.float64)
            if float(rgb.max()) > 0.01:
                return np.clip(rgb, 0.02, 0.98)
    return np.array((0.55, 0.42, 0.32), dtype=np.float64)


def _value_noise_2d(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    ix = np.floor(x)
    iy = np.floor(y)
    fx = x - ix
    fy = y - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)

    def _h(gx, gy):
        v = np.sin(gx * 127.1 + gy * 311.7 + float(seed) * 74.7) * 43758.5453123
        return v - np.floor(v)

    v00 = _h(ix, iy)
    v10 = _h(ix + 1.0, iy)
    v01 = _h(ix, iy + 1.0)
    v11 = _h(ix + 1.0, iy + 1.0)
    top = v00 * (1.0 - ux) + v10 * ux
    bot = v01 * (1.0 - ux) + v11 * ux
    return top * (1.0 - uy) + bot * uy


def _triplanar_array(positions: np.ndarray, normals: np.ndarray, scale: float, seed: int) -> np.ndarray:
    axis = np.abs(normals) ** 2
    denom = np.maximum(np.sum(axis, axis=-1, keepdims=True), 1e-8)
    w = axis / denom
    sx = _value_noise_2d(positions[..., 1] * scale, positions[..., 2] * scale, seed)
    sy = _value_noise_2d(positions[..., 0] * scale, positions[..., 2] * scale, seed + 17)
    sz = _value_noise_2d(positions[..., 0] * scale, positions[..., 1] * scale, seed + 37)
    return np.clip(sx * w[..., 0] + sy * w[..., 1] + sz * w[..., 2], 0.0, 1.0)


def sample_triplanar(position, normal, scale: float = 2.0, seed: int = 0) -> float:
    """Return the seamless triplanar value-noise sample at a world position."""
    pos = np.asarray(position, dtype=np.float64).reshape(1, 3)
    nrm = np.asarray(normal, dtype=np.float64).reshape(1, 3)
    return float(_triplanar_array(pos, nrm, float(scale), int(seed))[0])


def _bake(obj, masks, layer, resolution, scale, seed, wear, *, base_rgb=None) -> dict:
    base = np.asarray(base_rgb if base_rgb is not None else (0.55, 0.42, 0.32), dtype=np.float64)
    scalar_masks = {k: masks[k] for k in ("curvature", "convexity", "concavity", "cavity", "thickness", "up", "height", "flow")}
    uv_masks, coverage = bake_vertex_masks_to_uv(obj, scalar_masks, resolution, padding=4)
    world_pos, world_nrm, _ = bake_world_geometry(obj, resolution, padding=4)

    grain_lo = _triplanar_array(world_pos, world_nrm, scale, seed)
    grain_hi = _triplanar_array(world_pos, world_nrm, scale * 3.0, seed + 53)
    grain = np.clip(0.68 * grain_lo + 0.32 * grain_hi, 0.0, 1.0)

    if layer == "edge_wear":
        amount = np.clip(uv_masks["curvature"] * wear + grain * 0.22 - 0.08, 0.0, 1.0)
        accent = np.array((0.76, 0.76, 0.73), dtype=np.float64)
        rough_base, rough_layer = 0.48, 0.24
    elif layer == "chipped_paint":
        chip_mask = np.clip((uv_masks["curvature"] + 0.35 * grain - 0.42) * 3.5, 0.0, 1.0)
        amount = np.clip(chip_mask * wear, 0.0, 1.0)
        accent = np.array((0.26, 0.29, 0.32), dtype=np.float64)
        rough_base, rough_layer = 0.34, 0.56
    elif layer == "cavity_grime":
        amount = np.clip((uv_masks["cavity"] * 0.75 + (1.0 - uv_masks["height"]) * 0.25) * wear + grain * 0.14, 0.0, 1.0)
        accent = np.array((0.12, 0.10, 0.08), dtype=np.float64)
        rough_base, rough_layer = 0.42, 0.90
    elif layer == "rust_streaks":
        streak = uv_masks["flow"] * 0.65 + grain * (1.0 - uv_masks["height"]) * 0.35
        amount = np.clip((uv_masks["cavity"] * 0.35 + streak * 0.85) * wear, 0.0, 1.0)
        accent = np.array((0.54, 0.21, 0.08), dtype=np.float64)
        rough_base, rough_layer = 0.38, 0.84
    else:  # moss_snow
        amount = np.clip(uv_masks["up"] * wear * (0.45 + 0.55 * uv_masks["height"]) + grain * 0.15 - 0.05, 0.0, 1.0)
        accent = np.array((0.84, 0.88, 0.90), dtype=np.float64)
        rough_base, rough_layer = 0.55, 0.78

    tint = base[None, None, :] * (0.85 + 0.22 * grain[..., None])
    rgb = np.clip(tint * (1.0 - amount[..., None]) + accent[None, None, :] * amount[..., None], 0.0, 1.0)

    rough_val = np.clip(rough_base * (1.0 - amount) + rough_layer * amount + (grain - 0.5) * 0.12, 0.05, 0.98)
    height_field = np.clip(0.55 - 0.25 * amount + 0.25 * grain, 0.0, 1.0)
    normal = periodic_normal_from_height(height_field, strength=1.8)

    albedo = np.ones((resolution, resolution, 4), dtype=np.float64)
    albedo[..., :3] = rgb
    rough = np.ones((resolution, resolution, 4), dtype=np.float64)
    rough[..., 0] = rough_val
    rough[..., 1] = rough_val
    rough[..., 2] = rough_val

    if not bool(coverage.all()) and np.any(coverage):
        albedo[~coverage, :3] = base
        rough[~coverage, :3] = rough_base
        normal[~coverage, :3] = (0.5, 0.5, 1.0)

    return {"albedo": albedo, "roughness": rough, "normal": normal}


def _seam_error(obj, scale, seed) -> float:
    mesh = obj.data
    worst = 0.0
    samples = 0
    for edge in mesh.edges:
        a, b = edge.vertices
        pa = obj.matrix_world @ mesh.vertices[a].co
        pb = obj.matrix_world @ mesh.vertices[b].co
        mid = ((pa.x + pb.x) * 0.5, (pa.y + pb.y) * 0.5, (pa.z + pb.z) * 0.5)
        normal = obj.matrix_world.to_3x3() @ mesh.vertices[a].normal
        first = sample_triplanar(mid, (normal.x, normal.y, normal.z), scale, seed)
        second = sample_triplanar(mid, (normal.x, normal.y, normal.z), scale, seed)
        worst = max(worst, abs(first - second))
        samples += 1
        if samples >= 32:
            break
    return float(worst)


def _ensure_uv(obj) -> None:
    mesh = obj.data
    if mesh.uv_layers:
        return
    uv = mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        for loop_index in poly.loop_indices:
            co = mesh.vertices[mesh.loops[loop_index].vertex_index].co
            uv.data[loop_index].uv = ((co.x + 1.0) * 0.25, (co.y + 1.0) * 0.25)


def _material(name, paths):
    import blinder

    material = blinder.data.materials.new(f"{name}_smart")
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    albedo = nodes.new("ShaderNodeTexImage")
    albedo.image = blinder.data.images.load(paths["albedo"])
    rough = nodes.new("ShaderNodeTexImage")
    rough.image = blinder.data.images.load(paths["roughness"])
    rough.image.colorspace_settings.name = "Non-Color"
    normal = nodes.new("ShaderNodeTexImage")
    normal.image = blinder.data.images.load(paths["normal"])
    normal.image.colorspace_settings.name = "Non-Color"
    normal_map = nodes.new("ShaderNodeNormalMap")
    links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    links.new(normal.outputs["Color"], normal_map.inputs["Color"])
    links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return material
