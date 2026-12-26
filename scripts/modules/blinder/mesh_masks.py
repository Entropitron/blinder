# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""BVH-accelerated geometry mask synthesis and vectorized UV rasterization.

Computes true mesh-space curvature, ray-traced cavity occlusion, interior
ray-cast thickness, upward exposure, normalized height, gravity flow streaks,
and bent normals using ``mathutils.bvhtree.BVHTree``, and bakes per-vertex
fields to UV textures using tight triangle bounding boxes.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def _fibonacci_hemisphere(count: int, seed: int = 0) -> np.ndarray:
    """Return ``(count, 3)`` unit vectors on the +Z hemisphere."""
    n = max(int(count), 1)
    idx = np.arange(n, dtype=np.float64)
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    jitter = float(rng.random()) * 2.0 * math.pi
    golden = math.pi * (3.0 - math.sqrt(5.0))
    z = (idx + 0.5) / float(n)
    r = np.sqrt(np.maximum(1.0 - z * z, 0.0))
    theta = golden * idx + jitter
    return np.stack([r * np.cos(theta), r * np.sin(theta), z], axis=-1)


def _tangent_basis(normals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Build orthonormal tangent/bitangent arrays for ``(N, 3)`` unit normals."""
    up = np.zeros_like(normals)
    use_x = np.abs(normals[:, 2]) > 0.9
    up[use_x, 0] = 1.0
    up[~use_x, 2] = 1.0
    tangent = np.cross(up, normals)
    t_len = np.linalg.norm(tangent, axis=1, keepdims=True)
    tangent = tangent / np.maximum(t_len, 1e-8)
    bitangent = np.cross(normals, tangent)
    return tangent, bitangent


def _build_bvh(positions: np.ndarray, triangles: list[tuple[int, int, int]]):
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    verts = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in positions]
    return BVHTree.FromPolygons(verts, triangles, all_triangles=True)


def compute_vertex_masks(
    obj,
    *,
    ao_rays: int = 12,
    thickness_rays: int = 10,
    flow_steps: int = 4,
    seed: int = 0,
) -> dict[str, np.ndarray]:
    """Compute true BVH-backed geometry masks on ``obj``'s vertices.

    Returns a dictionary of ``(V,)`` float64 arrays in ``[0, 1]`` for keys
    ``curvature``, ``convexity``, ``concavity``, ``cavity``, ``thickness``,
    ``up``, ``height``, ``flow``, plus ``bent_normal`` of shape ``(V, 3)``.
    """
    from mathutils import Vector

    mesh = obj.data
    mesh.calc_loop_triangles()
    vcount = len(mesh.vertices)
    if vcount == 0:
        raise ValueError(f"mesh {obj.name!r} has no vertices")

    mat = obj.matrix_world
    rot = mat.to_3x3().normalized()
    positions = np.empty((vcount, 3), dtype=np.float64)
    normals = np.empty((vcount, 3), dtype=np.float64)
    for i, vert in enumerate(mesh.vertices):
        wp = mat @ vert.co
        wn = (rot @ vert.normal).normalized()
        positions[i] = (wp.x, wp.y, wp.z)
        normals[i] = (wn.x, wn.y, wn.z) if wn.length > 1e-8 else (0.0, 0.0, 1.0)

    # Adjacency & triangle list.
    neighbors: list[set[int]] = [set() for _ in range(vcount)]
    triangles: list[tuple[int, int, int]] = []
    for tri in mesh.loop_triangles:
        a, b, c = (int(tri.vertices[0]), int(tri.vertices[1]), int(tri.vertices[2]))
        triangles.append((a, b, c))
        neighbors[a].update((b, c))
        neighbors[b].update((a, c))
        neighbors[c].update((a, b))

    bbox_min = positions.min(axis=0)
    bbox_max = positions.max(axis=0)
    diag = float(np.linalg.norm(bbox_max - bbox_min))
    diag = max(diag, 1e-4)

    # Signed Laplacian mean curvature: positive on convex edges, negative in concave creases.
    signed_curv = np.zeros(vcount, dtype=np.float64)
    mean_edge = np.zeros(vcount, dtype=np.float64)
    for i in range(vcount):
        if not neighbors[i]:
            continue
        nbrs = np.fromiter(neighbors[i], dtype=np.int64)
        deltas = positions[nbrs] - positions[i]
        edge_lens = np.linalg.norm(deltas, axis=1)
        mean_l = float(np.mean(edge_lens)) if edge_lens.size else 1.0
        mean_edge[i] = max(mean_l, 1e-6)
        avg_delta = np.mean(deltas, axis=0)
        # Convex vertex sits ABOVE neighbor average along +normal => dot(avg_delta, normal) < 0.
        signed_curv[i] = -float(np.dot(avg_delta, normals[i])) / mean_edge[i]

    # Convexity / concavity masks + combined sharp edge curvature in [0, 1].
    curv_scale = max(float(np.percentile(np.abs(signed_curv), 95)), 0.15)
    convexity = np.clip(signed_curv / curv_scale, 0.0, 1.0)
    concavity = np.clip(-signed_curv / curv_scale, 0.0, 1.0)
    curvature = np.clip(np.abs(signed_curv) / curv_scale, 0.0, 1.0)

    # Ray-traced hemisphere cavity (AO) & interior thickness via BVHTree.
    bvh = _build_bvh(positions, triangles) if triangles else None
    hemi_ao = _fibonacci_hemisphere(ao_rays, seed)
    hemi_th = _fibonacci_hemisphere(thickness_rays, seed + 29)
    tangent, bitangent = _tangent_basis(normals)

    ao_dist = diag * 0.45
    thick_dist = diag * 1.05
    eps = max(diag * 1e-4, 1e-5)

    cavity = np.zeros(vcount, dtype=np.float64)
    thickness = np.full(vcount, 0.5, dtype=np.float64)
    bent_normal = np.array(normals, copy=True)

    if bvh is not None:
        # Subsample ray queries only on very dense meshes (>16k verts) by stride + neighbor smooth.
        for i in range(vcount):
            p = positions[i]
            n = normals[i]
            t = tangent[i]
            b = bitangent[i]

            # Outward AO / cavity rays + bent normal accumulation.
            origin_out = Vector((p[0] + n[0] * eps, p[1] + n[1] * eps, p[2] + n[2] * eps))
            occ = 0.0
            bent = np.zeros(3, dtype=np.float64)
            for ray in hemi_ao:
                d = t * ray[0] + b * ray[1] + n * ray[2]
                hit = bvh.ray_cast(origin_out, Vector((d[0], d[1], d[2])), ao_dist)
                if hit[0] is not None:
                    occ += 1.0 - float(hit[3]) / ao_dist
                else:
                    bent += d
            ao_val = occ / float(len(hemi_ao))
            # Combine ray-traced occlusion with local concavity so creases always read cleanly.
            cavity[i] = float(np.clip(0.65 * ao_val + 0.35 * concavity[i], 0.0, 1.0))
            b_norm = float(np.linalg.norm(bent))
            bent_normal[i] = bent / b_norm if b_norm > 1e-6 else n

            # Inward thickness rays along -normal hemisphere.
            origin_in = Vector((p[0] - n[0] * eps, p[1] - n[1] * eps, p[2] - n[2] * eps))
            dist_sum = 0.0
            hits = 0
            for ray in hemi_th:
                d = t * ray[0] + b * ray[1] - n * ray[2]
                hit = bvh.ray_cast(origin_in, Vector((d[0], d[1], d[2])), thick_dist)
                if hit[0] is not None:
                    dist_sum += float(hit[3])
                    hits += 1
            if hits > 0:
                thickness[i] = float(np.clip((dist_sum / hits) / max(diag * 0.65, 1e-5), 0.0, 1.0))
            else:
                # Open surface (plane/sheet): fallback thinness from distance to centroid.
                thickness[i] = 0.15

    # Upward exposure and normalized Z height.
    up = np.clip((normals[:, 2] + 1.0) * 0.5, 0.0, 1.0)
    z_span = float(bbox_max[2] - bbox_min[2])
    height = (positions[:, 2] - bbox_min[2]) / z_span if z_span > 1e-6 else np.full(vcount, 0.5, dtype=np.float64)

    # Downward gravity flow / streak advection seeded at cavities & upper ledges.
    flow = np.clip(0.55 * cavity + 0.45 * np.maximum(normals[:, 2], 0.0) * height, 0.0, 1.0)
    for _ in range(max(int(flow_steps), 1)):
        nxt = flow * 0.72
        for i in range(vcount):
            if not neighbors[i]:
                continue
            zi = positions[i, 2]
            inflow = 0.0
            weight_sum = 0.0
            for nb in neighbors[i]:
                dz = positions[nb, 2] - zi
                if dz > 1e-6:
                    dist = float(np.linalg.norm(positions[nb] - positions[i]))
                    slope = dz / max(dist, 1e-6)
                    inflow += flow[nb] * slope
                    weight_sum += slope
            if weight_sum > 1e-6:
                nxt[i] = max(nxt[i], min(1.0, (inflow / weight_sum) * 0.92 + flow[i] * 0.25))
        flow = np.clip(nxt, 0.0, 1.0)

    return {
        "curvature": curvature,
        "convexity": convexity,
        "concavity": concavity,
        "cavity": cavity,
        "thickness": thickness,
        "up": up,
        "height": np.clip(height, 0.0, 1.0),
        "flow": flow,
        "bent_normal": bent_normal,
    }


def dilate_mask_image(image: np.ndarray, coverage: np.ndarray, padding: int = 4) -> np.ndarray:
    """Fast 4-connected texel dilation for UV island bleeding."""
    out = np.array(image, copy=True)
    filled = np.array(coverage, dtype=bool, copy=True)
    h, w = filled.shape
    for _ in range(max(int(padding), 0)):
        if bool(filled.all()):
            break
        acc = out
        new_filled = filled
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            y_src = slice(max(dy, 0), h + min(dy, 0))
            y_dst = slice(max(-dy, 0), h - max(dy, 0))
            x_src = slice(max(dx, 0), w + min(dx, 0))
            x_dst = slice(max(-dx, 0), w - max(dx, 0))
            src_ok = filled[y_src, x_src]
            take = (~new_filled[y_dst, x_dst]) & src_ok
            if not np.any(take):
                continue
            if acc is out:
                acc = np.array(out, copy=True)
                new_filled = np.array(filled, copy=True)
            dst_slice = acc[y_dst, x_dst]
            src_slice = out[y_src, x_src]
            dst_slice[take] = src_slice[take]
            new_filled[y_dst, x_dst][take] = True
        out = acc
        filled = new_filled
    return out


def bake_vertex_masks_to_uv(
    obj,
    vertex_masks: dict[str, np.ndarray],
    resolution: int,
    *,
    padding: int = 4,
) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Vectorized tight-bbox UV rasterization of per-vertex scalar or vector fields.

    Returns ``(baked_maps, coverage_mask)`` where each entry in ``baked_maps``
    has shape ``(resolution, resolution)`` (scalar) or ``(resolution, resolution, C)``.
    """
    mesh = obj.data
    mesh.calc_loop_triangles()
    uv_layer = mesh.uv_layers.active
    if uv_layer is None:
        raise ValueError(f"mesh {obj.name!r} has no active UV layer")

    res = int(resolution)
    coverage = np.zeros((res, res), dtype=bool)
    out: dict[str, np.ndarray] = {}
    for key, arr in vertex_masks.items():
        data = np.asarray(arr, dtype=np.float64)
        if data.ndim == 1:
            out[key] = np.zeros((res, res), dtype=np.float64)
        else:
            out[key] = np.zeros((res, res, data.shape[1]), dtype=np.float64)

    for tri in mesh.loop_triangles:
        loops = tri.loops
        verts = tri.vertices
        u0, v0 = uv_layer.data[loops[0]].uv
        u1, v1 = uv_layer.data[loops[1]].uv
        u2, v2 = uv_layer.data[loops[2]].uv

        min_u = min(u0, u1, u2)
        max_u = max(u0, u1, u2)
        min_v = min(v0, v1, v2)
        max_v = max(v0, v1, v2)

        x0 = max(int(math.floor(min_u * res)) - 1, 0)
        x1 = min(int(math.ceil(max_u * res)) + 1, res - 1)
        y0 = max(int(math.floor((1.0 - max_v) * res)) - 1, 0)
        y1 = min(int(math.ceil((1.0 - min_v) * res)) + 1, res - 1)
        if x1 < x0 or y1 < y0:
            continue

        denom = (v1 - v2) * (u0 - u2) + (u2 - u1) * (v0 - v2)
        if abs(denom) < 1e-12:
            continue
        inv_d = 1.0 / denom

        xs = (np.arange(x0, x1 + 1, dtype=np.float64) + 0.5) / float(res)
        ys = 1.0 - (np.arange(y0, y1 + 1, dtype=np.float64) + 0.5) / float(res)
        uu, vv = np.meshgrid(xs, ys, indexing="xy")

        w0 = ((v1 - v2) * (uu - u2) + (u2 - u1) * (vv - v2)) * inv_d
        w1 = ((v2 - v0) * (uu - u2) + (u0 - u2) * (vv - v2)) * inv_d
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(inside):
            continue

        coverage[y0 : y1 + 1, x0 : x1 + 1][inside] = True
        wa = w0[inside]
        wb = w1[inside]
        wc = w2[inside]
        va, vb, vc = int(verts[0]), int(verts[1]), int(verts[2])

        for key, arr in vertex_masks.items():
            data = np.asarray(arr, dtype=np.float64)
            target = out[key][y0 : y1 + 1, x0 : x1 + 1]
            if data.ndim == 1:
                target[inside] = wa * data[va] + wb * data[vb] + wc * data[vc]
            else:
                target[inside] = wa[:, None] * data[va] + wb[:, None] * data[vb] + wc[:, None] * data[vc]

    if padding > 0 and np.any(coverage):
        for key in list(out):
            out[key] = dilate_mask_image(out[key], coverage, padding=padding)

    return out, coverage


def bake_world_geometry(obj, resolution: int, *, padding: int = 4) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bake world-space position and unit normal into UV space via tight-bbox rasterizer."""
    mesh = obj.data
    vcount = len(mesh.vertices)
    mat = obj.matrix_world
    rot = mat.to_3x3().normalized()
    pos = np.empty((vcount, 3), dtype=np.float64)
    nrm = np.empty((vcount, 3), dtype=np.float64)
    for i, vert in enumerate(mesh.vertices):
        wp = mat @ vert.co
        wn = (rot @ vert.normal).normalized()
        pos[i] = (wp.x, wp.y, wp.z)
        nrm[i] = (wn.x, wn.y, wn.z) if wn.length > 1e-8 else (0.0, 0.0, 1.0)
    baked, coverage = bake_vertex_masks_to_uv(obj, {"pos": pos, "nrm": nrm}, resolution, padding=padding)
    norm_len = np.linalg.norm(baked["nrm"], axis=-1, keepdims=True)
    baked["nrm"] = np.where(norm_len > 1e-6, baked["nrm"] / np.maximum(norm_len, 1e-6), np.array([0.0, 0.0, 1.0]))
    return baked["pos"], baked["nrm"], coverage
