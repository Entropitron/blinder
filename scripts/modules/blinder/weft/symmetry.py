# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exact X=0 half-mesh symmetry for Weft v6.2.

``off`` leaves the mesh whole. ``auto`` uses the half-mesh path only when the
mesh is already symmetric about X=0. ``exact`` requires that check. ``force``
rotates the detected plane onto X=0, solves the half, then restores the pose.
"""

from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np
from scipy.spatial import cKDTree


def check_exact_x_symmetry(V: np.ndarray, T: np.ndarray, hausdorff_frac: float = 0.005, overlap_min: float = 0.98):
    """Strict X=0 bilateral symmetry test. Returns (ok, stats)."""
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    if diag <= 1e-12:
        return False, {"reason": "degenerate bbox"}
    C = V[T].mean(axis=1)
    C_ref = C.copy()
    C_ref[:, 0] = -C_ref[:, 0]
    d_c, _ = cKDTree(C).query(C_ref, k=1)
    V_ref = V.copy()
    V_ref[:, 0] = -V_ref[:, 0]
    d_v, _ = cKDTree(V).query(V_ref, k=1)
    tol = hausdorff_frac * diag
    p99_v = float(np.percentile(d_v, 99.0)) / diag
    max_v = float(d_v.max()) / diag
    overlap_v = float((d_v <= tol).mean())
    overlap_c = float((d_c <= max(tol, 0.012 * diag)).mean())
    span_x = float(V[:, 0].max() - V[:, 0].min())
    center_x_err = abs(float(V[:, 0].max() + V[:, 0].min()) * 0.5) / diag
    # Vertex overlap is the decision. Triangle-centroid overlap is reported, but Blender
    # splits quads on a diagonal that is not mirror-symmetric, so centroids of a symmetric
    # quad mesh can miss the centroid cloud while every vertex has a mirror.
    ok = (
        span_x > 0.05 * diag
        and center_x_err < 0.005
        and p99_v < hausdorff_frac
        and overlap_v >= overlap_min
    )
    return ok, {
        "exact_sym_detected": bool(ok),
        "p99_v_diag_pct": round(p99_v * 100.0, 4),
        "max_v_diag_pct": round(max_v * 100.0, 4),
        "overlap_v_pct": round(overlap_v * 100.0, 2),
        "overlap_c_pct": round(overlap_c * 100.0, 2),
        "center_x_err_pct": round(center_x_err * 100.0, 4),
    }


def slice_half_mesh_x_ge_0(V: np.ndarray, T: np.ndarray, eps: float = 1e-6):
    """Clip to X >= 0, splitting triangles that cross X=0."""
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    snap_tol = eps * diag
    V = V.astype(np.float64).copy()
    V[np.abs(V[:, 0]) <= snap_tol, 0] = 0.0
    out_verts = list(V)
    edge_cache = {}

    def get_cut_vert(a, b):
        key = (min(a, b), max(a, b))
        if key in edge_cache:
            return edge_cache[key]
        va, vb = V[a], V[b]
        t = (0.0 - va[0]) / (vb[0] - va[0])
        p = va + t * (vb - va)
        p[0] = 0.0
        idx = len(out_verts)
        out_verts.append(p)
        edge_cache[key] = idx
        return idx

    out_tris = []
    for f in T:
        i0, i1, i2 = int(f[0]), int(f[1]), int(f[2])
        x0, x1, x2 = V[i0, 0], V[i1, 0], V[i2, 0]
        pos = [x0 >= 0.0, x1 >= 0.0, x2 >= 0.0]
        n_pos = sum(pos)
        if n_pos == 0:
            continue
        if n_pos == 3:
            if x0 == 0.0 and x1 == 0.0 and x2 == 0.0:
                continue
            out_tris.append((i0, i1, i2))
        elif n_pos == 1:
            vs = [i0, i1, i2]
            k = pos.index(True)
            a, b, c = vs[k], vs[(k + 1) % 3], vs[(k + 2) % 3]
            if V[a, 0] == 0.0:
                continue
            out_tris.append((a, get_cut_vert(a, b), get_cut_vert(a, c)))
        else:
            vs = [i0, i1, i2]
            k = pos.index(False)
            a, b, c = vs[k], vs[(k + 1) % 3], vs[(k + 2) % 3]
            ab = get_cut_vert(a, b)
            ac = get_cut_vert(a, c)
            out_tris.append((ab, b, c))
            out_tris.append((ab, c, ac))
    out_verts = np.asarray(out_verts, dtype=np.float64)
    out_tris = np.asarray(out_tris, dtype=np.int64)
    if len(out_tris) == 0:
        return out_verts[:0], out_tris.reshape(0, 3)
    p0, p1, p2 = out_verts[out_tris[:, 0]], out_verts[out_tris[:, 1]], out_verts[out_tris[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    out_tris = out_tris[area > 1e-12 * (diag ** 2)]
    used, inv = np.unique(out_tris, return_inverse=True)
    return out_verts[used], inv.reshape(-1, 3)


def weld_coincident(V: np.ndarray, F: np.ndarray, tol: float):
    """Merge vertices closer than ``tol``. Returns (V, F, merged_count)."""
    key = np.round(np.asarray(V, dtype=np.float64) / tol).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inv = np.asarray(inv).reshape(-1)
    V_new = np.asarray(V, dtype=np.float64)[first]
    F_new = inv[np.asarray(F)]
    if len(F_new) == 0:
        return V_new, F_new, int(len(V) - len(V_new))
    ok = np.array([len(set(map(int, f))) == len(f) for f in F_new], dtype=bool)
    return V_new, F_new[ok], int(len(V) - len(V_new))


def clean_half_mesh(V: np.ndarray, T: np.ndarray, diag: float):
    """Drop tiny islands and fill grazing holes that lie on X=0."""
    V = np.asarray(V, dtype=np.float64).copy()
    T = np.asarray(T, dtype=np.int64).copy()
    V, T, _ = weld_coincident(V, T, 1e-7 * diag)
    ef = defaultdict(list)
    for fi, f in enumerate(T):
        for k in range(3):
            a, b = int(f[k]), int(f[(k + 1) % 3])
            ef[(min(a, b), max(a, b))].append(fi)
    par = list(range(len(T)))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for fl in ef.values():
        for o in fl[1:]:
            ra, rb = find(fl[0]), find(o)
            if ra != rb:
                par[ra] = rb
    groups = defaultdict(list)
    for i in range(len(T)):
        groups[find(i)].append(i)
    dropped_islands = 0
    if len(groups) > 1:
        max_sz = max(len(g) for g in groups.values())
        keep_f = []
        for g in groups.values():
            if len(g) == max_sz or len(g) >= 0.005 * len(T):
                keep_f.extend(g)
            else:
                dropped_islands += 1
        if dropped_islands:
            T = T[sorted(keep_f)]
            used, inv = np.unique(T, return_inverse=True)
            V = V[used]
            T = inv.reshape(-1, 3)

    dir_edges = set()
    undir_cnt = defaultdict(int)
    for f in T:
        for k in range(3):
            a, b = int(f[k]), int(f[(k + 1) % 3])
            dir_edges.add((a, b))
            undir_cnt[(min(a, b), max(a, b))] += 1
    hole_next = defaultdict(list)
    for (a, b) in dir_edges:
        if undir_cnt[(min(a, b), max(a, b))] == 1:
            hole_next[b].append(a)
    used_he = set()
    loops = []
    for start_u, nbs in list(hole_next.items()):
        for start_v in nbs:
            if (start_u, start_v) in used_he:
                continue
            cyc = [start_u]
            used_he.add((start_u, start_v))
            cur = start_v
            steps = 0
            closed = False
            while steps < 200000:
                steps += 1
                if cur == start_u:
                    closed = True
                    break
                cyc.append(cur)
                nxt = None
                for cand in hole_next.get(cur, ()):
                    if (cur, cand) not in used_he:
                        nxt = cand
                        break
                if nxt is None:
                    break
                used_he.add((cur, nxt))
                cur = nxt
            if closed and len(cyc) >= 3:
                loops.append(cyc)

    filled_loops = 0
    if len(loops) > 1:
        loops.sort(key=len, reverse=True)
        max_len = len(loops[0])
        V_list = list(V)
        new_tris = []
        for lp in loops[1:]:
            pts = V[lp]
            max_x = float(np.abs(pts[:, 0]).max())
            lp_diag = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
            if max_x <= 2e-3 * diag and (lp_diag <= 0.04 * diag or (len(lp) <= 60 and len(lp) < 0.25 * max_len)):
                c = pts.mean(axis=0)
                c[0] = max(float(c[0]), 1e-4 * diag)
                c_idx = len(V_list)
                V_list.append(c)
                m = len(lp)
                for i in range(m):
                    new_tris.append((lp[i], lp[(i + 1) % m], c_idx))
                filled_loops += 1
        if new_tris:
            V = np.asarray(V_list, dtype=np.float64)
            T = np.vstack([T, np.asarray(new_tris, dtype=np.int64)])
            V, T, _ = weld_coincident(V, T, 1e-7 * diag)
    ec = defaultdict(int)
    for f in T:
        for k in range(3):
            a, b = int(f[k]), int(f[(k + 1) % 3])
            ec[(min(a, b), max(a, b))] += 1
    return V, T, {
        "dropped_islands": int(dropped_islands),
        "grazing_loops_filled": int(filled_loops),
        "loops_before": int(len(loops)),
        "remaining_boundary_edges": int(sum(1 for c in ec.values() if c == 1)),
        "remaining_nonmanifold_edges": int(sum(1 for c in ec.values() if c > 2)),
    }


def transfer_field_to_half(V_full, T_full, direction, density, confidence, V_half, T_half):
    """Nearest-centroid copy of a full-mesh field onto the X>=0 half, projected tangent."""
    C_full = V_full[T_full].mean(axis=1)
    C_half = V_half[T_half].mean(axis=1)
    _, idx = cKDTree(C_full).query(C_half, k=1)
    p0, p1, p2 = V_half[T_half[:, 0]], V_half[T_half[:, 1]], V_half[T_half[:, 2]]
    nh = np.cross(p1 - p0, p2 - p0)
    nh /= np.maximum(np.linalg.norm(nh, axis=1, keepdims=True), 1e-12)
    u = np.asarray(direction, dtype=np.float64)[idx]
    u = u - np.sum(u * nh, axis=1, keepdims=True) * nh
    un = np.linalg.norm(u, axis=1, keepdims=True)
    bad = un[:, 0] < 1e-8
    if np.any(bad):
        e0 = p1[bad] - p0[bad]
        e0 /= np.maximum(np.linalg.norm(e0, axis=1, keepdims=True), 1e-12)
        u[bad] = e0
        un[bad] = 1.0
    u = u / un
    return (
        u.astype(np.float32),
        np.asarray(density, dtype=np.float32)[idx],
        np.asarray(confidence, dtype=np.float32)[idx],
    )


def rotation_align(a_vec: np.ndarray, b_vec: np.ndarray) -> np.ndarray:
    """Rotation taking unit vector ``a_vec`` to unit vector ``b_vec``."""
    a_vec = a_vec / np.linalg.norm(a_vec)
    b_vec = b_vec / np.linalg.norm(b_vec)
    v = np.cross(a_vec, b_vec)
    c = float(np.dot(a_vec, b_vec))
    if np.linalg.norm(v) < 1e-12:
        if c > 0:
            return np.eye(3)
        tmp = np.array([1.0, 0.0, 0.0]) if abs(a_vec[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(a_vec, tmp)
        axis /= np.linalg.norm(axis)
        return 2.0 * np.outer(axis, axis) - np.eye(3)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]], dtype=np.float64)
    return np.eye(3) + vx + vx @ vx * (1.0 / (1.0 + c))


def auto_center_transform(V: np.ndarray, T: np.ndarray):
    """Rigid transform mapping the detected symmetry plane onto X=0. Returns (R, t, info)."""
    from .mesh_features import compute_triangle_features
    from .partial_symmetry import detect_partial_symmetry_plane

    feats = compute_triangle_features(V, T, smooth_iters=1)
    Vf = feats["V"].astype(np.float64)
    n_p, d_p, inlier = detect_partial_symmetry_plane(Vf, feats["T"], feats["normals"])
    sc = float(np.median((Vf.max(0) - Vf.min(0)) / np.maximum(V.max(0) - V.min(0), 1e-12)))
    bc_in = (V.min(0) + V.max(0)) / 2.0
    bc_ft = (Vf.min(0) + Vf.max(0)) / 2.0
    n_in = n_p / np.linalg.norm(n_p)
    p_in = (d_p * n_in - bc_ft) / sc + bc_in
    if np.dot(n_in, np.array([1.0, 0.0, 0.0])) < 0 and abs(np.dot(n_in, np.array([1.0, 0.0, 0.0]))) > 0.5:
        n_in = -n_in
    R = rotation_align(n_in, np.array([1.0, 0.0, 0.0]))
    t = -(R @ p_in)
    t[1] = 0.0
    t[2] = 0.0
    Vr = (R @ V.T).T + t
    t[1] -= 0.5 * (Vr[:, 1].min() + Vr[:, 1].max())
    t[2] -= 0.5 * (Vr[:, 2].min() + Vr[:, 2].max())
    return R, t, {
        "plane_normal_input": [round(float(x), 6) for x in n_in],
        "inlier_frac": round(float(inlier), 4),
    }


def restore_pose(V: np.ndarray, R: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Inverse of ``V' = R @ V + t``."""
    return (R.T @ (np.asarray(V, dtype=np.float64) - t).T).T


def _mirror_report(V_full, faces_full, seam_count, n_planar, half_count, key):
    ec2 = Counter()
    adj = [[] for _ in range(len(V_full))]
    for f in faces_full:
        k = len(f)
        for i in range(k):
            a, b = int(f[i]), int(f[(i + 1) % k])
            ec2[(min(a, b), max(a, b))] += 1
            adj[a].append(b)
            adj[b].append(a)
    open_edges = sum(1 for c in ec2.values() if c == 1)
    nonmanifold_edges = sum(1 for c in ec2.values() if c > 2)
    vis = np.zeros(len(V_full), dtype=bool)
    n_comp = 0
    for i in range(len(V_full)):
        if not vis[i] and adj[i]:
            n_comp += 1
            stack = [i]
            vis[i] = True
            while stack:
                u = stack.pop()
                for nb in adj[u]:
                    if not vis[nb]:
                        vis[nb] = True
                        stack.append(nb)
    return {
        key: int(half_count),
        "full_faces": int(len(faces_full)),
        "seam_verts": int(seam_count),
        "planar_seam_membrane_faces_removed": int(n_planar),
        "open_edges": int(open_edges),
        "nonmanifold_edges": int(nonmanifold_edges),
        "watertight": bool(open_edges == 0 and nonmanifold_edges == 0),
        "components": int(n_comp),
    }


def mirror_and_weld_quads(V_h: np.ndarray, Q_h: np.ndarray, diag: float):
    """Mirror quads across X=0 and weld the centerline."""
    V_h = V_h.astype(np.float64).copy()
    Q_h = Q_h.astype(np.int64).copy()
    ec = Counter()
    for q in Q_h:
        for k in range(4):
            a, b = int(q[k]), int(q[(k + 1) % 4])
            ec[(min(a, b), max(a, b))] += 1
    bverts = {v for (a, b), cnt in ec.items() if cnt == 1 for v in (a, b)}
    seam_mask = np.zeros(len(V_h), dtype=bool)
    for vi in bverts:
        if abs(V_h[vi, 0]) <= 0.015 * diag:
            seam_mask[vi] = True
            V_h[vi, 0] = 0.0
    seam_mask |= np.abs(V_h[:, 0]) <= 1e-6 * diag
    V_h[seam_mask, 0] = 0.0
    V_list = list(V_h)
    mirror_map = np.full(len(V_h), -1, dtype=np.int64)
    for i in range(len(V_h)):
        if seam_mask[i]:
            mirror_map[i] = i
        else:
            p = V_h[i].copy()
            p[0] = -p[0]
            mirror_map[i] = len(V_list)
            V_list.append(p)
    Q_mir = mirror_map[Q_h[:, [0, 3, 2, 1]]]
    V_full = np.asarray(V_list, dtype=np.float64)
    Q_full = np.vstack([Q_h, Q_mir])
    on_plane = np.abs(V_full[:, 0]) <= 1e-12 * max(diag, 1e-12)
    planar = np.array([bool(np.all(on_plane[q])) for q in Q_full], dtype=bool)
    n_planar = int(planar.sum())
    if n_planar:
        Q_full = Q_full[~planar]
    faces = [list(map(int, q)) for q in Q_full]
    report = _mirror_report(V_full, faces, int(seam_mask.sum()), n_planar, len(Q_h), "half_quads")
    report["full_quads"] = report["full_faces"]
    return V_full, Q_full, report


def mirror_and_weld_polygons(V_h: np.ndarray, faces_h, diag: float):
    """Mirror general polygons across X=0 and weld seam vertices."""
    V_h = np.asarray(V_h, dtype=np.float64).copy()
    ec = Counter()
    for f in faces_h:
        k = len(f)
        for i in range(k):
            a, b = int(f[i]), int(f[(i + 1) % k])
            ec[(min(a, b), max(a, b))] += 1
    bnd = {v for (a, b), c in ec.items() if c == 1 for v in (a, b)}
    seam_tol = 0.004 * diag
    seam_mask = np.zeros(len(V_h), dtype=bool)
    for v in bnd:
        if abs(V_h[v, 0]) <= seam_tol:
            seam_mask[v] = True
            V_h[v, 0] = 0.0
    V_h[np.abs(V_h[:, 0]) <= 1e-6 * diag, 0] = 0.0
    seam_mask |= np.abs(V_h[:, 0]) == 0.0
    mirror_map = np.empty(len(V_h), dtype=np.int64)
    V_list = list(V_h)
    for i in range(len(V_h)):
        if seam_mask[i]:
            mirror_map[i] = i
        else:
            mirror_map[i] = len(V_list)
            p = V_h[i].copy()
            p[0] = -p[0]
            V_list.append(p)
    V_full = np.asarray(V_list, dtype=np.float64)
    faces_full = [list(map(int, f)) for f in faces_h]
    for f in faces_h:
        faces_full.append([int(mirror_map[v]) for v in reversed(f)])
    on_plane = np.abs(V_full[:, 0]) <= 1e-12 * max(diag, 1e-12)
    filtered = [f for f in faces_full if not all(on_plane[v] for v in f)]
    n_planar = len(faces_full) - len(filtered)
    report = _mirror_report(V_full, filtered, int(seam_mask.sum()), n_planar, len(faces_h), "half_faces")
    return V_full, filtered, report
