# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Seam-free projection of tileable PBR surfaces onto a mesh UV atlas."""

from __future__ import annotations

import os
import tempfile
from typing import Any

import numpy as np

from . import api, surfaces
from .textures import _read_png


def _resolve_source_files(surface_dir: str | None, files: dict[str, str] | None) -> dict[str, str]:
    if surface_dir is not None and files is not None:
        raise ValueError("Supply surface_dir or files, not both")
    if surface_dir is None and files is None:
        raise ValueError("Supply either surface_dir or files")
    required = ("base_color", "metallic", "roughness", "height")
    optional = ("normal", "ao")
    resolved: dict[str, str] = {}
    if surface_dir is not None:
        if not isinstance(surface_dir, str) or not os.path.isdir(surface_dir):
            raise ValueError(f"surface_dir must be an existing directory, got {surface_dir!r}")
        for role in required:
            path = os.path.join(surface_dir, f"{role}.png")
            if not os.path.isfile(path):
                raise FileNotFoundError(f"Missing required surface map: {path}")
            resolved[role] = path
        for role in optional:
            path = os.path.join(surface_dir, f"{role}.png")
            if os.path.isfile(path):
                resolved[role] = path
        return resolved

    if not isinstance(files, dict):
        raise TypeError("files must be a mapping of map roles to PNG paths")
    for role in required:
        path = files.get(role)
        if not isinstance(path, str) or not os.path.isfile(path):
            raise ValueError(f"files.{role} must be an existing PNG path, got {path!r}")
        resolved[role] = path
    for role in optional:
        path = files.get(role)
        if path is not None:
            if not isinstance(path, str) or not os.path.isfile(path):
                raise ValueError(f"files.{role} must be an existing PNG path, got {path!r}")
            resolved[role] = path
    return resolved


def _srgb_to_linear(img: np.ndarray) -> np.ndarray:
    c = np.clip(img.astype(np.float32, copy=False), np.float32(0.0), np.float32(1.0))
    return np.where(
        c <= np.float32(0.04045),
        c * np.float32(1.0 / 12.92),
        np.power((c + np.float32(0.055)) * np.float32(1.0 / 1.055), np.float32(2.4)),
    )


def _tile_periods(img: np.ndarray) -> tuple[int, int]:
    h, w = img.shape[:2]
    py = h - 1 if (h > 1 and np.array_equal(img[0], img[-1])) else h
    px = w - 1 if (w > 1 and np.array_equal(img[:, 0], img[:, -1])) else w
    return py, px


def _sample_tileable(img: np.ndarray, periods: tuple[int, int], u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Bilinear periodic sample with OpenGL UV orientation (v=1 at row 0, v=0 at bottom)."""
    py, px = periods
    fx_coord = np.mod(u, np.float32(1.0)) * np.float32(px)
    fy_coord = np.mod(np.float32(1.0) - np.mod(v, np.float32(1.0)), np.float32(1.0)) * np.float32(py)
    x0 = np.floor(fx_coord).astype(np.int32)
    y0 = np.floor(fy_coord).astype(np.int32)
    tx = (fx_coord - x0).astype(np.float32)
    ty = (fy_coord - y0).astype(np.float32)
    x0 %= px
    y0 %= py
    x1 = (x0 + 1) % px
    y1 = (y0 + 1) % py
    if img.ndim == 3:
        tx = tx[:, None]
        ty = ty[:, None]
    w00 = (np.float32(1.0) - tx) * (np.float32(1.0) - ty)
    w01 = tx * (np.float32(1.0) - ty)
    w10 = (np.float32(1.0) - tx) * ty
    w11 = tx * ty
    return img[y0, x0] * w00 + img[y0, x1] * w01 + img[y1, x0] * w10 + img[y1, x1] * w11


def _extract_mesh_triangles(target: Any, uv_layer: str | None, material_slot: int | str | None):
    import blinder

    api.sync()
    graph = blinder.context.evaluated_depsgraph_get()
    obj = api.get_object(target).evaluated_get(graph)
    if obj.type != "MESH":
        raise ValueError(f"Target {obj.name!r} is not a mesh")
    mesh = obj.data
    mesh.calc_loop_triangles()
    ntris = len(mesh.loop_triangles)
    if ntris == 0:
        raise ValueError(f"Mesh {obj.name!r} has no triangles")
    if not mesh.uv_layers:
        raise ValueError(f"Mesh {obj.name!r} has no UV layers")
    if uv_layer is None:
        uv_set = mesh.uv_layers.active
        if uv_set is None:
            raise ValueError(f"Mesh {obj.name!r} has no active UV layer")
    else:
        if not isinstance(uv_layer, str) or not uv_layer:
            raise TypeError("uv_layer must be a non-empty string or None")
        uv_set = mesh.uv_layers.get(uv_layer)
        if uv_set is None:
            raise ValueError(f"Mesh {obj.name!r} has no UV layer {uv_layer!r}")

    slot_index: int | None = None
    if material_slot is not None:
        if isinstance(material_slot, bool):
            raise TypeError("material_slot must be a slot index or material name")
        if isinstance(material_slot, int):
            if material_slot < 0 or material_slot >= len(obj.material_slots):
                raise ValueError(
                    f"material_slot {material_slot} out of range for {obj.name!r} ({len(obj.material_slots)} slots)"
                )
            slot_index = material_slot
        elif isinstance(material_slot, str):
            for idx, slot in enumerate(obj.material_slots):
                if slot.material is not None and slot.material.name == material_slot:
                    slot_index = idx
                    break
            if slot_index is None:
                raise ValueError(f"Material slot {material_slot!r} not found on {obj.name!r}")
        else:
            raise TypeError("material_slot must be a slot index or material name")

    vert_indices = np.empty((ntris, 3), dtype=np.int32)
    loop_indices = np.empty((ntris, 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", vert_indices.ravel())
    mesh.loop_triangles.foreach_get("loops", loop_indices.ravel())
    if slot_index is not None:
        mat_indices = np.empty(ntris, dtype=np.int32)
        mesh.loop_triangles.foreach_get("material_index", mat_indices)
        keep = mat_indices == slot_index
        if not np.any(keep):
            raise ValueError(f"No triangles on {obj.name!r} belong to material_slot {material_slot!r}")
        vert_indices = vert_indices[keep]
        loop_indices = loop_indices[keep]
        poly_mats = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("material_index", poly_mats)
        face_count = int(np.sum(poly_mats == slot_index))
    else:
        face_count = len(mesh.polygons)

    nverts = len(mesh.vertices)
    verts = np.empty((nverts, 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", verts.ravel())
    matrix = np.asarray(obj.matrix_world, dtype=np.float64)
    rot_scale = matrix[:3, :3]
    world_pts = (verts.astype(np.float64) @ rot_scale.T + matrix[:3, 3]).astype(np.float32)

    det = float(np.linalg.det(rot_scale))
    normal_mat = np.linalg.inv(rot_scale).T if abs(det) > 1e-12 else rot_scale

    nloops = len(mesh.loops)
    if hasattr(mesh, "corner_normals") and len(mesh.corner_normals) == nloops:
        loop_nrm = np.empty((nloops, 3), dtype=np.float32)
        mesh.corner_normals.foreach_get("vector", loop_nrm.ravel())
        world_nrm = (loop_nrm.astype(np.float64) @ normal_mat.T).astype(np.float32)
        tri_nrm = world_nrm[loop_indices]
    else:
        v_nrm = np.empty((nverts, 3), dtype=np.float32)
        mesh.vertices.foreach_get("normal", v_nrm.ravel())
        world_nrm = (v_nrm.astype(np.float64) @ normal_mat.T).astype(np.float32)
        tri_nrm = world_nrm[vert_indices]
    nrm_len = np.linalg.norm(tri_nrm, axis=-1, keepdims=True)
    tri_nrm = np.where(nrm_len > 1e-8, tri_nrm / np.maximum(nrm_len, 1e-8), np.array([0.0, 0.0, 1.0], dtype=np.float32))

    all_uv = np.empty((nloops, 2), dtype=np.float32)
    uv_set.data.foreach_get("uv", all_uv.ravel())
    if not np.isfinite(all_uv).all():
        raise ValueError(f"UV layer {uv_set.name!r} on {obj.name!r} contains non-finite values")
    tri_uv = all_uv[loop_indices]
    tri_pos = world_pts[vert_indices]

    # Per-triangle UV tangent & bitangent vectors in world space.
    e1 = tri_pos[:, 1] - tri_pos[:, 0]
    e2 = tri_pos[:, 2] - tri_pos[:, 0]
    du1 = tri_uv[:, 1, 0] - tri_uv[:, 0, 0]
    dv1 = tri_uv[:, 1, 1] - tri_uv[:, 0, 1]
    du2 = tri_uv[:, 2, 0] - tri_uv[:, 0, 0]
    dv2 = tri_uv[:, 2, 1] - tri_uv[:, 0, 1]
    uv_det = du1 * dv2 - du2 * dv1
    safe_det = np.where(np.abs(uv_det) > 1e-12, uv_det, np.float32(1.0))
    inv_det = np.where(np.abs(uv_det) > 1e-12, np.float32(1.0) / safe_det, np.float32(0.0))
    tri_t = (dv2[:, None] * e1 - dv1[:, None] * e2) * inv_det[:, None]
    tri_b = (-du2[:, None] * e1 + du1[:, None] * e2) * inv_det[:, None]

    return tri_uv, tri_pos, tri_nrm, tri_t, tri_b, uv_set.name, face_count


def _rasterize_uv(tri_uv: np.ndarray, resolution: int) -> tuple[np.ndarray, np.ndarray]:
    """Rasterize UV triangles into a top-down (row 0 = V=1) atlas buffer."""
    px_x = tri_uv[:, :, 0] * np.float32(resolution)
    px_y = (np.float32(1.0) - tri_uv[:, :, 1]) * np.float32(resolution)
    x0, x1, x2 = px_x[:, 0], px_x[:, 1], px_x[:, 2]
    y0, y1, y2 = px_y[:, 0], px_y[:, 1], px_y[:, 2]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)

    left = np.maximum(np.floor(px_x.min(axis=1)).astype(np.int32), 0)
    right = np.minimum(np.ceil(px_x.max(axis=1)).astype(np.int32), resolution)
    top = np.maximum(np.floor(px_y.min(axis=1)).astype(np.int32), 0)
    bottom = np.minimum(np.ceil(px_y.max(axis=1)).astype(np.int32), resolution)

    valid = np.flatnonzero((np.abs(area) > 1e-8) & (right > left) & (bottom > top))
    owner = np.full((resolution, resolution), -1, dtype=np.int32)
    bary = np.zeros((resolution, resolution, 3), dtype=np.float32)

    eps = np.float32(-1e-5)
    for idx in valid:
        l, r, t, b = int(left[idx]), int(right[idx]), int(top[idx]), int(bottom[idx])
        ax, ay = float(x0[idx]), float(y0[idx])
        bx, by = float(x1[idx]), float(y1[idx])
        cx, cy = float(x2[idx]), float(y2[idx])
        inv_a = np.float32(1.0 / float(area[idx]))
        xs = np.arange(l, r, dtype=np.float32)[None, :] + np.float32(0.5)
        ys = np.arange(t, b, dtype=np.float32)[:, None] + np.float32(0.5)
        w0 = ((cx - bx) * (ys - by) - (cy - by) * (xs - bx)) * inv_a
        w1 = ((ax - cx) * (ys - cy) - (ay - cy) * (xs - cx)) * inv_a
        w2 = np.float32(1.0) - w0 - w1
        inside = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
        if not np.any(inside):
            continue
        rr, cc = np.nonzero(inside)
        rows = rr + t
        cols = cc + l
        owner[rows, cols] = int(idx)
        w0i = np.clip(w0[inside], np.float32(0.0), np.float32(1.0))
        w1i = np.clip(w1[inside], np.float32(0.0), np.float32(1.0))
        w2i = np.clip(w2[inside], np.float32(0.0), np.float32(1.0))
        wsum = np.maximum(w0i + w1i + w2i, np.float32(1e-8))
        bary[rows, cols, 0] = w0i / wsum
        bary[rows, cols, 1] = w1i / wsum
        bary[rows, cols, 2] = w2i / wsum

    if not np.any(owner >= 0):
        raise ValueError("No covered UV texels at this resolution")
    return owner, bary


def _fallback_tangent(nrm: np.ndarray) -> np.ndarray:
    use_x = np.abs(nrm[:, 0]) < np.float32(0.9)
    axis = np.zeros_like(nrm)
    axis[use_x, 0] = np.float32(1.0)
    axis[~use_x, 1] = np.float32(1.0)
    t = np.cross(nrm, axis)
    return t / np.maximum(np.linalg.norm(t, axis=1, keepdims=True), np.float32(1e-8))


def project_surface_to_atlas(
    target: Any,
    output_dir: str,
    *,
    surface_dir: str | None = None,
    files: dict[str, str] | None = None,
    resolution: int = 1024,
    uv_layer: str | None = None,
    projection: str = "triplanar",
    world_scale_m: float = 0.25,
    material_slot: int | str | None = None,
    gutter_px: int = 8,
    normal_strength: float | None = None,
    height_scale: float | None = None,
    depth: int = 8,
    pack: str | None = None,
) -> dict[str, Any]:
    """Project a tileable PBR surface onto a mesh's UV atlas without seam artifacts."""
    resolution = surfaces._require_int("resolution", resolution, 16, 4096)
    gutter_px = surfaces._require_int("gutter_px", gutter_px, 0, 64)
    depth = surfaces._require_int("depth", depth, 8, 16)
    if depth not in (8, 16):
        raise ValueError(f"depth must be 8 or 16, got {depth!r}")
    if pack is not None and pack not in surfaces.PACKS:
        raise ValueError(f"pack must be one of {list(surfaces.PACKS)} or None, got {pack!r}")
    if projection not in ("triplanar", "uv"):
        raise ValueError(f"projection must be 'triplanar' or 'uv', got {projection!r}")
    if isinstance(world_scale_m, bool) or not isinstance(world_scale_m, (int, float)):
        raise TypeError(f"world_scale_m must be a positive number, got {world_scale_m!r}")
    world_scale = float(world_scale_m)
    if not np.isfinite(world_scale) or world_scale <= 0.0:
        raise ValueError(f"world_scale_m must be positive and finite, got {world_scale_m!r}")
    if normal_strength is not None:
        if isinstance(normal_strength, bool) or not isinstance(normal_strength, (int, float)):
            raise TypeError(f"normal_strength must be a non-negative number, got {normal_strength!r}")
        normal_strength = float(normal_strength)
        if not np.isfinite(normal_strength) or normal_strength < 0.0:
            raise ValueError(f"normal_strength must be non-negative and finite, got {normal_strength!r}")
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise TypeError("output_dir must be a non-empty path")
    relief_opts = surfaces._relief_options(height_scale)

    src_paths = _resolve_source_files(surface_dir, files)
    raw_base = _read_png(src_paths["base_color"])
    src_base = _srgb_to_linear(raw_base[..., :3])
    p_base = _tile_periods(raw_base)
    raw_metal = _read_png(src_paths["metallic"])
    src_metal = raw_metal[..., 0].astype(np.float32)
    p_metal = _tile_periods(raw_metal)
    raw_rough = _read_png(src_paths["roughness"])
    src_rough_sq = np.square(raw_rough[..., 0].astype(np.float32))
    p_rough = _tile_periods(raw_rough)
    raw_height = _read_png(src_paths["height"])
    src_height = raw_height[..., 0].astype(np.float32)
    p_height = _tile_periods(raw_height)

    use_sampled_normal = "normal" in src_paths and normal_strength is None
    src_normal = None
    p_normal = (1, 1)
    if use_sampled_normal:
        raw_nrm = _read_png(src_paths["normal"])
        nrm_vec = raw_nrm[..., :3].astype(np.float32) * np.float32(2.0) - np.float32(1.0)
        nrm_len = np.linalg.norm(nrm_vec, axis=-1, keepdims=True)
        src_normal = nrm_vec / np.maximum(nrm_len, np.float32(1e-6))
        p_normal = _tile_periods(raw_nrm)

    use_sampled_ao = "ao" in src_paths and use_sampled_normal
    src_ao = None
    p_ao = (1, 1)
    if use_sampled_ao:
        raw_ao = _read_png(src_paths["ao"])
        src_ao = raw_ao[..., 0].astype(np.float32)
        p_ao = _tile_periods(raw_ao)

    tri_uv, tri_pos, tri_nrm, tri_t, tri_b, resolved_uv, face_count = _extract_mesh_triangles(target, uv_layer, material_slot)
    owner, bary = _rasterize_uv(tri_uv, resolution)
    mapped = owner >= 0
    rows, cols = np.nonzero(mapped)
    n_mapped = len(rows)

    albedo = np.zeros((resolution, resolution, 3), dtype=np.float32)
    metallic = np.zeros((resolution, resolution), dtype=np.float32)
    roughness = np.full((resolution, resolution), np.float32(0.5), dtype=np.float32)
    height = np.full((resolution, resolution), np.float32(0.5), dtype=np.float32)
    normal = np.zeros((resolution, resolution, 3), dtype=np.float32)
    normal[..., 0] = np.float32(0.5)
    normal[..., 1] = np.float32(0.5)
    normal[..., 2] = np.float32(1.0)
    ao = np.ones((resolution, resolution), dtype=np.float32)

    inv_scale = np.float32(1.0 / world_scale)
    inv_res = np.float32(1.0 / float(resolution))
    chunk = 262144

    for start in range(0, n_mapped, chunk):
        end = min(n_mapped, start + chunk)
        rr = rows[start:end]
        cc = cols[start:end]

        if projection == "uv":
            u = (cc.astype(np.float32) + np.float32(0.5)) * inv_res * inv_scale
            v = (np.float32(1.0) - (rr.astype(np.float32) + np.float32(0.5)) * inv_res) * inv_scale
            albedo[rr, cc] = _sample_tileable(src_base, p_base, u, v)
            metallic[rr, cc] = _sample_tileable(src_metal, p_metal, u, v)
            roughness[rr, cc] = np.sqrt(np.clip(_sample_tileable(src_rough_sq, p_rough, u, v), 0.0, 1.0))
            height[rr, cc] = _sample_tileable(src_height, p_height, u, v)
            if use_sampled_normal and src_normal is not None:
                ns = _sample_tileable(src_normal, p_normal, u, v)
                ns /= np.maximum(np.linalg.norm(ns, axis=-1, keepdims=True), np.float32(1e-6))
                normal[rr, cc] = np.clip(ns * np.float32(0.5) + np.float32(0.5), 0.0, 1.0)
            if use_sampled_ao and src_ao is not None:
                ao[rr, cc] = _sample_tileable(src_ao, p_ao, u, v)
            continue

        tids = owner[rr, cc]
        w = bary[rr, cc]
        w0, w1, w2 = w[:, 0:1], w[:, 1:2], w[:, 2:3]
        pos = w0 * tri_pos[tids, 0] + w1 * tri_pos[tids, 1] + w2 * tri_pos[tids, 2]
        nrm = w0 * tri_nrm[tids, 0] + w1 * tri_nrm[tids, 1] + w2 * tri_nrm[tids, 2]
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), np.float32(1e-8))

        tw = np.power(np.abs(nrm), np.float32(4.0))
        tw /= np.maximum(tw.sum(axis=1, keepdims=True), np.float32(1e-8))
        wx, wy, wz = tw[:, 0], tw[:, 1], tw[:, 2]

        ux, vx = pos[:, 1] * inv_scale, pos[:, 2] * inv_scale
        uy, vy = pos[:, 0] * inv_scale, pos[:, 2] * inv_scale
        uz, vz = pos[:, 0] * inv_scale, pos[:, 1] * inv_scale

        albedo[rr, cc] = (
            _sample_tileable(src_base, p_base, ux, vx) * wx[:, None]
            + _sample_tileable(src_base, p_base, uy, vy) * wy[:, None]
            + _sample_tileable(src_base, p_base, uz, vz) * wz[:, None]
        )
        metallic[rr, cc] = (
            _sample_tileable(src_metal, p_metal, ux, vx) * wx
            + _sample_tileable(src_metal, p_metal, uy, vy) * wy
            + _sample_tileable(src_metal, p_metal, uz, vz) * wz
        )
        r_sq = (
            _sample_tileable(src_rough_sq, p_rough, ux, vx) * wx
            + _sample_tileable(src_rough_sq, p_rough, uy, vy) * wy
            + _sample_tileable(src_rough_sq, p_rough, uz, vz) * wz
        )
        roughness[rr, cc] = np.sqrt(np.clip(r_sq, np.float32(0.0), np.float32(1.0)))
        height[rr, cc] = (
            _sample_tileable(src_height, p_height, ux, vx) * wx
            + _sample_tileable(src_height, p_height, uy, vy) * wy
            + _sample_tileable(src_height, p_height, uz, vz) * wz
        )

        if use_sampled_ao and src_ao is not None:
            ao[rr, cc] = (
                _sample_tileable(src_ao, p_ao, ux, vx) * wx
                + _sample_tileable(src_ao, p_ao, uy, vy) * wy
                + _sample_tileable(src_ao, p_ao, uz, vz) * wz
            )

        if use_sampled_normal and src_normal is not None:
            nx_s = _sample_tileable(src_normal, p_normal, ux, vx)
            ny_s = _sample_tileable(src_normal, p_normal, uy, vy)
            nz_s = _sample_tileable(src_normal, p_normal, uz, vz)
            inv_zx = np.float32(1.0) / np.maximum(nx_s[:, 2], np.float32(0.15))
            inv_zy = np.float32(1.0) / np.maximum(ny_s[:, 2], np.float32(0.15))
            inv_zz = np.float32(1.0) / np.maximum(nz_s[:, 2], np.float32(0.15))
            sx_x, sy_x = nx_s[:, 0] * inv_zx, nx_s[:, 1] * inv_zx
            sx_y, sy_y = ny_s[:, 0] * inv_zy, ny_s[:, 1] * inv_zy
            sx_z, sy_z = nz_s[:, 0] * inv_zz, nz_s[:, 1] * inv_zz

            perturb = np.stack(
                (wy * sx_y + wz * sx_z, wx * sx_x + wz * sy_z, wx * sy_x + wy * sy_y),
                axis=-1,
            )
            perturb -= np.sum(perturb * nrm, axis=1, keepdims=True) * nrm
            nw = nrm + perturb
            nw /= np.maximum(np.linalg.norm(nw, axis=1, keepdims=True), np.float32(1e-8))

            # Orthonormal per-texel UV tangent frame (T, B, N) for OpenGL tangent-space output.
            t_vec = tri_t[tids]
            b_raw = tri_b[tids]
            t_vec = t_vec - np.sum(t_vec * nrm, axis=1, keepdims=True) * nrm
            t_len = np.linalg.norm(t_vec, axis=1, keepdims=True)
            bad_t = (t_len[:, 0] < np.float32(1e-6))
            if np.any(bad_t):
                t_vec[bad_t] = _fallback_tangent(nrm[bad_t])
                t_len = np.linalg.norm(t_vec, axis=1, keepdims=True)
            t_vec /= np.maximum(t_len, np.float32(1e-8))
            bitan = np.cross(nrm, t_vec)
            handed = np.where(np.sum(bitan * b_raw, axis=1, keepdims=True) >= np.float32(0.0), np.float32(1.0), np.float32(-1.0))
            b_vec = bitan * handed

            tnx = np.sum(nw * t_vec, axis=1)
            tny = np.sum(nw * b_vec, axis=1)
            tnz = np.maximum(np.sum(nw * nrm, axis=1), np.float32(0.01))
            t_norm = np.stack((tnx, tny, tnz), axis=-1)
            t_norm /= np.maximum(np.linalg.norm(t_norm, axis=1, keepdims=True), np.float32(1e-8))
            normal[rr, cc] = np.clip(t_norm * np.float32(0.5) + np.float32(0.5), np.float32(0.0), np.float32(1.0))

    fields: dict[str, np.ndarray] = {
        "albedo": np.clip(albedo, np.float32(0.0), np.float32(1.0)),
        "metallic": np.clip(metallic, np.float32(0.0), np.float32(1.0)),
        "roughness": np.clip(roughness, np.float32(0.0), np.float32(1.0)),
        "height": np.clip(height, np.float32(0.0), np.float32(1.0)),
    }

    effective_strength = 5.0 if normal_strength is None else normal_strength
    if use_sampled_normal:
        fields["normal"] = normal
        if use_sampled_ao:
            fields["ao"] = np.clip(ao, np.float32(0.0), np.float32(1.0))
        else:
            # Derive AO cleanly with height extended into border first.
            owner_nb, dist = surfaces._atlas_neighbors(mapped, max(gutter_px, 4))
            h_ext = fields["height"].copy()
            border = (~mapped) & (dist <= 16)
            h_ext[border] = h_ext.ravel()[owner_nb[border]]
            _, fields["ao"] = surfaces._clamped_relief(h_ext, effective_strength)
        if gutter_px > 0:
            owner_nb, dist = surfaces._atlas_neighbors(mapped, gutter_px)
            gutter_mask = (~mapped) & (dist <= gutter_px * gutter_px)
            origins = owner_nb[gutter_mask]
            for field in fields.values():
                field[gutter_mask] = field.reshape((-1, *field.shape[2:]))[origins]
            gutter_info = {
                "radius_px": gutter_px,
                "mapped_texels": int(n_mapped),
                "padded_texels": int(len(origins)),
            }
        else:
            gutter_info = {"radius_px": 0, "mapped_texels": int(n_mapped), "padded_texels": 0}
    else:
        if gutter_px > 0:
            gutter_info = surfaces._pad_atlas(fields, mapped, gutter_px, effective_strength)
        else:
            fields["normal"], fields["ao"] = surfaces._clamped_relief(fields["height"], effective_strength)
            gutter_info = {"radius_px": 0, "mapped_texels": int(n_mapped), "padded_texels": 0}

    opts = {
        "projection": projection,
        "world_scale_m": world_scale,
        "uv_layer": resolved_uv,
        "material_slot": material_slot,
        "gutter_px": gutter_px,
        "gutter": gutter_info,
        "normal_strength": normal_strength,
        "depth": depth,
        "pack": pack,
        **relief_opts,
    }
    directory = os.path.abspath(output_dir)
    os.makedirs(os.path.dirname(directory), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(directory), prefix=".atlas-") as temp:
        result = surfaces._write_surface(
            directory,
            fields,
            staging=temp,
            tileable=False,
            depth=depth,
            pack=pack,
            strength=effective_strength,
            preset="projected",
            seed=None,
            layers=[],
            options=opts,
        )
        os.rename(temp, directory)
    result["projection"] = projection
    result["gutter"] = gutter_info
    result["stats"]["mapped_texels"] = int(n_mapped)
    result["stats"]["face_count"] = int(face_count)
    return result
