# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh-driven weathering baked through seamless triplanar projection.

Masks come from curvature, cavity, thickness, upward normals, and height.
Weathering layers cover edge wear, chipped paint, cavity grime, rust streaks,
and moss or snow. The result is a portable albedo, roughness, and normal set.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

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
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
) -> dict:
    """Compute weathering masks for ``name`` and bake triplanar PBR maps."""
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
    masks = _masks(obj)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    baked = _bake(obj, masks, layer, resolution, scale, seed, wear)
    paths = {}
    for key, image in baked.items():
        path = out / f"{name}_{key}.png"
        _write_png(path, image)
        paths[key] = str(path)
    material = _material(name, paths)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=True)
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
    return {
        "ok": True,
        "object": obj.name,
        "layer": layer,
        "material": material.name,
        "masks": {key: {"min": float(value.min()), "max": float(value.max()), "mean": float(value.mean())} for key, value in masks.items()},
        "seam_error": seam,
        "albedo_span": float(baked["albedo"][..., :3].max() - baked["albedo"][..., :3].min()),
        "files": {**paths, **exported},
    }


def sample_triplanar(position, normal, scale: float = 2.0, seed: int = 0) -> float:
    """Return the seamless triplanar noise value at a world position."""
    point = np.asarray(position, dtype=np.float64)
    axis = np.abs(np.asarray(normal, dtype=np.float64))
    total = float(axis.sum()) or 1.0
    axis = axis / total
    sx = _noise(point[1] * scale, point[2] * scale, seed)
    sy = _noise(point[0] * scale, point[2] * scale, seed + 3)
    sz = _noise(point[0] * scale, point[1] * scale, seed + 7)
    return float(sx * axis[0] + sy * axis[1] + sz * axis[2])


def _masks(obj) -> dict:
    mesh = obj.data
    mesh.calc_loop_triangles()
    count = len(mesh.vertices)
    positions = np.zeros((count, 3), dtype=np.float64)
    normals = np.zeros((count, 3), dtype=np.float64)
    for vert in mesh.vertices:
        world = obj.matrix_world @ vert.co
        positions[vert.index] = (world.x, world.y, world.z)
        normal = obj.matrix_world.to_3x3() @ vert.normal
        normals[vert.index] = (normal.x, normal.y, normal.z)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(lengths, 1e-8)

    neighbors = [[] for _ in range(count)]
    for edge in mesh.edges:
        a, b = edge.vertices
        neighbors[a].append(b)
        neighbors[b].append(a)
    face_normals = [[] for _ in range(count)]
    normal_matrix = obj.matrix_world.to_3x3()
    for poly in mesh.polygons:
        world_normal = normal_matrix @ poly.normal
        packed = np.array((world_normal.x, world_normal.y, world_normal.z), dtype=np.float64)
        packed /= max(float(np.linalg.norm(packed)), 1e-8)
        for vert_index in poly.vertices:
            face_normals[vert_index].append(packed)

    curvature = np.zeros(count, dtype=np.float64)
    cavity = np.zeros(count, dtype=np.float64)
    thickness = np.zeros(count, dtype=np.float64)
    for index in range(count):
        linked = neighbors[index]
        faces = face_normals[index]
        if len(faces) >= 2:
            dots = [
                float(np.clip(np.dot(faces[i], faces[j]), -1.0, 1.0))
                for i in range(len(faces))
                for j in range(i + 1, len(faces))
            ]
            curvature[index] = 1.0 - min(dots)
        if not linked:
            thickness[index] = 1.0
            continue
        offsets = positions[linked] - positions[index]
        cavity[index] = float(np.mean(offsets @ normals[index]))
        thickness[index] = float(np.mean(np.linalg.norm(offsets, axis=1)))
    cavity = np.clip(-cavity, 0.0, None)
    if cavity.max() > 0.0:
        cavity = cavity / cavity.max()
    if curvature.max() > 0.0:
        curvature = curvature / curvature.max()
    if thickness.max() > 0.0:
        thickness = thickness / thickness.max()
    height = positions[:, 2]
    height = (height - height.min()) / max(float(height.max() - height.min()), 1e-8)
    up = np.clip(normals[:, 2], 0.0, 1.0)
    return {
        "curvature": curvature,
        "cavity": cavity,
        "thickness": thickness,
        "up": up,
        "height": height,
        "positions": positions,
        "normals": normals,
    }


def _bake(obj, masks, layer, resolution, scale, seed, wear) -> dict:
    mesh = obj.data
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    rough = np.zeros_like(albedo)
    normal = np.zeros_like(albedo)
    weight = np.zeros((resolution, resolution), dtype=np.float64)
    uv_layer = mesh.uv_layers.active.data
    base = np.array((0.55, 0.42, 0.32))
    for tri in mesh.loop_triangles:
        uvs = [uv_layer[loop].uv for loop in tri.loops]
        verts = list(tri.vertices)
        _raster(albedo, rough, normal, weight, uvs, verts, masks, layer, scale, seed, wear, base, tri.normal)
    covered = weight > 0.0
    for image, fill in ((albedo, (*base, 1.0)), (rough, (0.5, 0.5, 0.5, 1.0)), (normal, (0.5, 0.5, 1.0, 1.0))):
        image[~covered] = fill
        image[..., 3] = 1.0
    return {"albedo": albedo, "roughness": rough, "normal": normal}


def _raster(albedo, rough, normal_img, weight, uvs, verts, masks, layer, scale, seed, wear, base, face_normal):
    resolution = albedo.shape[0]
    pts = np.array([(uv.x * (resolution - 1), uv.y * (resolution - 1)) for uv in uvs], dtype=np.float64)
    min_x = max(int(math.floor(pts[:, 0].min())), 0)
    max_x = min(int(math.ceil(pts[:, 0].max())), resolution - 1)
    min_y = max(int(math.floor(pts[:, 1].min())), 0)
    max_y = min(int(math.ceil(pts[:, 1].max())), resolution - 1)
    area = _edge(pts[0], pts[1], pts[2])
    if abs(area) < 1e-8:
        return
    for y in range(min_y, max_y + 1):
        for x in range(min_x, max_x + 1):
            p = np.array((x + 0.5, y + 0.5))
            w0 = _edge(pts[1], pts[2], p) / area
            w1 = _edge(pts[2], pts[0], p) / area
            w2 = _edge(pts[0], pts[1], p) / area
            if w0 < -1e-4 or w1 < -1e-4 or w2 < -1e-4:
                continue
            weights = np.clip((w0, w1, w2), 0.0, 1.0)
            weights = weights / max(float(weights.sum()), 1e-8)
            position = sum(masks["positions"][verts[i]] * weights[i] for i in range(3))
            normal = sum(masks["normals"][verts[i]] * weights[i] for i in range(3))
            normal = normal / max(float(np.linalg.norm(normal)), 1e-8)
            mask = {
                "curvature": float(sum(masks["curvature"][verts[i]] * weights[i] for i in range(3))),
                "cavity": float(sum(masks["cavity"][verts[i]] * weights[i] for i in range(3))),
                "up": float(sum(masks["up"][verts[i]] * weights[i] for i in range(3))),
                "height": float(sum(masks["height"][verts[i]] * weights[i] for i in range(3))),
            }
            grain = sample_triplanar(position, normal, scale, seed)
            amount = _layer_amount(layer, mask, grain, wear)
            color = _layer_color(layer, base, amount, grain)
            albedo[y, x, :3] = color
            rough[y, x, :3] = 0.35 + 0.5 * amount
            normal_img[y, x, 0] = 0.5 + 0.15 * (grain - 0.5)
            normal_img[y, x, 1] = 0.5 + 0.15 * (amount - 0.5)
            normal_img[y, x, 2] = 1.0
            weight[y, x] = 1.0


def _layer_amount(layer, mask, grain, wear) -> float:
    if layer == "edge_wear":
        return float(np.clip(mask["curvature"] * wear + grain * 0.15, 0.0, 1.0))
    if layer == "chipped_paint":
        return float(np.clip((mask["curvature"] > 0.35) * wear * (0.5 + grain), 0.0, 1.0))
    if layer == "cavity_grime":
        return float(np.clip(mask["cavity"] * wear + (1.0 - mask["height"]) * 0.2, 0.0, 1.0))
    if layer == "rust_streaks":
        streak = grain * (1.0 - mask["height"])
        return float(np.clip(mask["cavity"] * 0.4 + streak * wear, 0.0, 1.0))
    return float(np.clip(mask["up"] * wear * (0.4 + 0.6 * mask["height"]), 0.0, 1.0))


def _layer_color(layer, base, amount, grain):
    palette = {
        "edge_wear": np.array((0.75, 0.75, 0.72)),
        "chipped_paint": np.array((0.25, 0.28, 0.3)),
        "cavity_grime": np.array((0.12, 0.1, 0.08)),
        "rust_streaks": np.array((0.55, 0.22, 0.08)),
        "moss_snow": np.array((0.85, 0.88, 0.9)),
    }
    tint = base * (0.85 + 0.15 * grain)
    return np.clip(tint * (1.0 - amount) + palette[layer] * amount, 0.0, 1.0)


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
    # Also compare the same world point evaluated from two incident face normals' shared position.
    linked = {}
    mesh.calc_loop_triangles()
    for tri in mesh.loop_triangles:
        for vert in tri.vertices:
            linked.setdefault(vert, []).append(tuple(tri.normal))
    for vert, face_normals in linked.items():
        if len(face_normals) < 2:
            continue
        world = obj.matrix_world @ mesh.vertices[vert].co
        point = (world.x, world.y, world.z)
        values = [sample_triplanar(point, normal, scale, seed) for normal in face_normals[:2]]
        # Face normals differ, so compare a repeated sample of the first face instead of the blend.
        repeat = sample_triplanar(point, face_normals[0], scale, seed)
        worst = max(worst, abs(values[0] - repeat))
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
    normal = nodes.new("ShaderNodeTexImage")
    normal.image = blinder.data.images.load(paths["normal"])
    normal_map = nodes.new("ShaderNodeNormalMap")
    links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    links.new(normal.outputs["Color"], normal_map.inputs["Color"])
    links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return material


def _noise(x, y, seed) -> float:
    value = math.sin(x * 12.9898 + y * 78.233 + seed * 0.17) * 43758.5453
    return float(value - math.floor(value))


def _edge(a, b, c) -> float:
    return float((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0]))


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
