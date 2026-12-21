#!/usr/bin/env python3
"""Post-extraction planar flat-area simplification for Weft quad meshes.

Supports two simplification modes (plus 'off'):
  - 'quads': Pure-quad, T-junction-free, watertight flat-area reduction using
             inward 3-to-1 step-down rings + giant interior quads (and convex
             sub-patch decomposition for non-convex / multi-hole planar patches).
  - 'ngons': Minimal planar n-gon dissolve for game meshes, handling patches
             with holes/islands via non-intersecting double-bridge splits so
             every emitted face is a simple polygon with no repeated vertices.

Only numpy is required (matching /opt/weft/quad_cleanup.py).
"""
from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np


# ---------------------------------------------------------------------------
# OBJ I/O (supports triangles, quads, and general n-gons)
# ---------------------------------------------------------------------------

def read_obj_polygons(path: str | Path) -> Tuple[np.ndarray, List[List[int]]]:
    verts: List[List[float]] = []
    faces: List[List[int]] = []
    with open(path, "r") as f:
        for line in f:
            if line.startswith("v "):
                parts = line.split()
                verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
            elif line.startswith("f "):
                idx = [int(t.split("/")[0]) - 1 for t in line.split()[1:]]
                if len(idx) >= 3:
                    faces.append(idx)
    return np.asarray(verts, dtype=np.float64), faces


def compact_mesh(V: np.ndarray, faces: Sequence[Sequence[int]]) -> Tuple[np.ndarray, List[List[int]]]:
    used: Set[int] = set()
    for f in faces:
        for v in f:
            used.add(int(v))
    if len(used) == len(V):
        return V, [list(map(int, f)) for f in faces]
    order = sorted(used)
    remap = {old: new for new, old in enumerate(order)}
    Vc = V[order].copy()
    Fc = [[remap[int(v)] for v in f] for f in faces]
    return Vc, Fc


def write_obj_polygons(path: str | Path, V: np.ndarray, faces: Sequence[Sequence[int]], compact: bool = True) -> None:
    if compact:
        V, faces = compact_mesh(V, faces)
    with open(path, "w") as f:
        for x, y, z in V:
            f.write(f"v {x:.8f} {y:.8f} {z:.8f}\n")
        for face in faces:
            f.write("f " + " ".join(str(int(i) + 1) for i in face) + "\n")


# ---------------------------------------------------------------------------
# Topology & Quality Metrics
# ---------------------------------------------------------------------------

def mesh_topology_stats(faces: Sequence[Sequence[int]]) -> Dict[str, object]:
    ec: Counter[Tuple[int, int]] = Counter()
    val: Counter[int] = Counter()
    adj: Dict[int, List[int]] = defaultdict(list)
    n_quads = 0
    n_tris = 0
    n_ngons = 0
    tri_count = 0
    for f in faces:
        k = len(f)
        if k == 4:
            n_quads += 1
        elif k == 3:
            n_tris += 1
        elif k > 4:
            n_ngons += 1
        if k >= 3:
            tri_count += k - 2
        for i in range(k):
            a, b = int(f[i]), int(f[(i + 1) % k])
            e = (a, b) if a < b else (b, a)
            ec[e] += 1
    for (a, b), c in ec.items():
        val[a] += 1
        val[b] += 1
        adj[a].append(b)
        adj[b].append(a)
    bnd = sum(1 for c in ec.values() if c == 1)
    nm = sum(1 for c in ec.values() if c > 2)
    vis: Set[int] = set()
    comps = 0
    for v in adj:
        if v not in vis:
            comps += 1
            st = [v]
            vis.add(v)
            while st:
                u = st.pop()
                for nb in adj[u]:
                    if nb not in vis:
                        vis.add(nb)
                        st.append(nb)
    return {
        "faces": len(faces),
        "quads": n_quads,
        "tris": n_tris,
        "ngons": n_ngons,
        "triangulated_tris": tri_count,
        "used_verts": len(adj),
        "boundary_edges": bnd,
        "nonmanifold_edges": nm,
        "watertight": bool(bnd == 0 and nm == 0),
        "components": comps,
        "max_valence": max(val.values()) if val else 0,
    }


def quad_scaled_jacobian_3d(V: np.ndarray, Q: np.ndarray) -> np.ndarray:
    if len(Q) == 0:
        return np.zeros(0, dtype=np.float64)
    p = V[Q]  # (N, 4, 3)
    fn = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = fn / np.maximum(fn_len, 1e-15)
    min_sj = np.full(len(Q), 2.0, dtype=np.float64)
    for k in range(4):
        e1 = p[:, (k + 1) % 4] - p[:, k]
        e2 = p[:, (k - 1) % 4] - p[:, k]
        c = np.cross(e1, e2)
        denom = np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1)
        sj = np.sum(c * fn, axis=1) / np.maximum(denom, 1e-15)
        min_sj = np.minimum(min_sj, sj)
    return min_sj


def quad_scaled_jacobian_2d(P: np.ndarray, quads: Sequence[Tuple[int, int, int, int]]) -> np.ndarray:
    if not quads:
        return np.zeros(0, dtype=np.float64)
    Q = np.asarray(quads, dtype=np.int64)
    p = P[Q]  # (N, 4, 2)
    min_sj = np.full(len(Q), 2.0, dtype=np.float64)
    for k in range(4):
        e1 = p[:, (k + 1) % 4] - p[:, k]
        e2 = p[:, (k - 1) % 4] - p[:, k]
        cross = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        denom = np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1)
        sj = cross / np.maximum(denom, 1e-15)
        min_sj = np.minimum(min_sj, sj)
    return min_sj


# ---------------------------------------------------------------------------
# 2D Plane Frame & Geometry Helpers
# ---------------------------------------------------------------------------

def build_plane_frame(origin: np.ndarray, normal: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = normal / max(float(np.linalg.norm(normal)), 1e-15)
    ref = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(n, ref)
    u /= max(float(np.linalg.norm(u)), 1e-15)
    v = np.cross(n, u)
    v /= max(float(np.linalg.norm(v)), 1e-15)
    return origin, u, v


def project_2d(pts3d: np.ndarray, origin: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    rel = pts3d - origin
    return np.column_stack([rel @ u, rel @ v])


def unproject_3d(pts2d: np.ndarray, origin: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    return origin[None, :] + pts2d[:, 0:1] * u[None, :] + pts2d[:, 1:2] * v[None, :]


def signed_area_2d(poly: np.ndarray) -> float:
    x = poly[:, 0]
    y = poly[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _orient2d(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))


def _point_in_poly_2d(pt: np.ndarray, poly: np.ndarray) -> bool:
    x, y = float(pt[0]), float(pt[1])
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = float(poly[i, 0]), float(poly[i, 1])
        x2, y2 = float(poly[(i + 1) % n, 0]), float(poly[(i + 1) % n, 1])
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-30) + x1):
            inside = not inside
    return inside


def _segments_intersect_proper(a: np.ndarray, b: np.ndarray, c: np.ndarray, d: np.ndarray, eps: float = 1e-10) -> bool:
    if (
        np.linalg.norm(a - c) < eps or np.linalg.norm(a - d) < eps
        or np.linalg.norm(b - c) < eps or np.linalg.norm(b - d) < eps
    ):
        return False
    o1 = _orient2d(a, b, c)
    o2 = _orient2d(a, b, d)
    o3 = _orient2d(c, d, a)
    o4 = _orient2d(c, d, b)
    if (o1 * o2 < -eps) and (o3 * o4 < -eps):
        return True
    def _on_seg(p, q, r):
        return (
            min(p[0], r[0]) - eps <= q[0] <= max(p[0], r[0]) + eps
            and min(p[1], r[1]) - eps <= q[1] <= max(p[1], r[1]) + eps
        )
    if abs(o1) <= eps and _on_seg(a, c, b):
        return True
    if abs(o2) <= eps and _on_seg(a, d, b):
        return True
    if abs(o3) <= eps and _on_seg(c, a, d):
        return True
    if abs(o4) <= eps and _on_seg(c, b, d):
        return True
    return False


# ---------------------------------------------------------------------------
# Planar Patch Detection
# ---------------------------------------------------------------------------

def detect_planar_patches(
    V: np.ndarray,
    Q: np.ndarray,
    planar_angle_deg: float = 1.5,
    plane_tol_frac: float = 1e-4,
    min_patch_quads: int = 25,
    min_interior_verts: int = 1,
    locked_vertices: Optional[Set[int]] = None,
) -> List[Dict[str, object]]:
    """Group connected coplanar quads into maximal planar patches."""
    if len(Q) == 0:
        return []
    locked = locked_vertices or set()
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    if diag <= 1e-12:
        return []
    plane_tol = plane_tol_frac * diag
    cos_thr = math.cos(math.radians(planar_angle_deg))

    v0, v1, v2, v3 = V[Q[:, 0]], V[Q[:, 1]], V[Q[:, 2]], V[Q[:, 3]]
    fn_raw = np.cross(v2 - v0, v3 - v1)
    area = 0.5 * np.linalg.norm(fn_raw, axis=1)
    fn = fn_raw / np.maximum(np.linalg.norm(fn_raw, axis=1, keepdims=True), 1e-15)
    cents = 0.25 * (v0 + v1 + v2 + v3)

    q_warp = np.max(np.abs(np.einsum("ijk,ik->ij", V[Q] - cents[:, None, :], fn)), axis=1)
    is_flat = (area > 1e-14 * diag * diag) & (q_warp <= plane_tol)

    ef: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for fi, q in enumerate(Q):
        for k in range(4):
            a, b = int(q[k]), int(q[(k + 1) % 4])
            ef[(a, b) if a < b else (b, a)].append(fi)
    adj: List[List[int]] = [[] for _ in range(len(Q))]
    for fs in ef.values():
        if len(fs) == 2:
            adj[fs[0]].append(fs[1])
            adj[fs[1]].append(fs[0])

    vis = np.zeros(len(Q), dtype=bool)
    patches: List[Dict[str, object]] = []
    order = np.argsort(-area)

    for seed in order:
        seed = int(seed)
        if vis[seed] or not is_flat[seed]:
            continue
        vis[seed] = True
        p_faces = [seed]
        n0 = fn[seed].copy()
        p0 = cents[seed].copy()
        q_bfs = deque([seed])
        while q_bfs:
            u = q_bfs.popleft()
            for nb in adj[u]:
                if vis[nb] or not is_flat[nb]:
                    continue
                if float(np.dot(fn[nb], n0)) < cos_thr or float(np.dot(fn[nb], fn[u])) < cos_thr:
                    continue
                if float(np.abs((V[Q[nb]] - p0) @ n0).max()) > plane_tol:
                    continue
                vis[nb] = True
                p_faces.append(nb)
                q_bfs.append(nb)

        if len(p_faces) < min_patch_quads:
            continue

        w = area[p_faces]
        w_sum = float(w.sum())
        if w_sum <= 1e-15:
            continue
        origin = (cents[p_faces] * w[:, None]).sum(axis=0) / w_sum
        n_avg = (fn[p_faces] * w[:, None]).sum(axis=0)
        n_len = float(np.linalg.norm(n_avg))
        if n_len <= 1e-15:
            continue
        normal = n_avg / n_len

        valid_set = {
            fi for fi in p_faces
            if float(np.dot(fn[fi], normal)) >= cos_thr
            and float(np.abs((V[Q[fi]] - origin) @ normal).max()) <= plane_tol
        }
        if len(valid_set) < min_patch_quads:
            continue

        rem = set(valid_set)
        while rem:
            s = next(iter(rem))
            comp = [s]
            rem.remove(s)
            dq = deque([s])
            while dq:
                u = dq.popleft()
                for nb in adj[u]:
                    if nb in rem:
                        rem.remove(nb)
                        comp.append(nb)
                        dq.append(nb)
            if len(comp) < min_patch_quads:
                continue

            pe: Counter[Tuple[int, int]] = Counter()
            for fi in comp:
                q = Q[fi]
                for k in range(4):
                    a, b = int(q[k]), int(q[(k + 1) % 4])
                    pe[(a, b) if a < b else (b, a)] += 1
            bnd_verts: Set[int] = set()
            for (a, b), c in pe.items():
                if c == 1:
                    bnd_verts.add(a)
                    bnd_verts.add(b)
            all_verts = {int(v) for v in Q[comp].ravel()}
            int_verts = all_verts - bnd_verts
            if len(int_verts) < min_interior_verts:
                continue
            if locked and (int_verts & locked):
                continue

            patches.append({
                "faces": comp,
                "origin": origin,
                "normal": normal,
                "bnd_verts": bnd_verts,
                "int_verts": int_verts,
                "area": float(area[comp].sum()),
            })

    patches.sort(key=lambda d: len(d["faces"]), reverse=True)
    return patches


# ---------------------------------------------------------------------------
# Boundary Loop Extraction (Directed Half-Edges)
# ---------------------------------------------------------------------------

def extract_boundary_loops(
    Q_patch: np.ndarray,
    V: np.ndarray,
    origin: np.ndarray,
    u: np.ndarray,
    v: np.ndarray,
) -> Optional[List[List[int]]]:
    """Extract directed CCW outer and CW hole boundary loops from patch quads."""
    he_counts: Counter[Tuple[int, int]] = Counter()
    for q in Q_patch:
        for k in range(4):
            a, b = int(q[k]), int(q[(k + 1) % 4])
            he_counts[(a, b)] += 1

    outgoing: Dict[int, List[int]] = defaultdict(list)
    bnd_edges: Set[Tuple[int, int]] = set()
    for (a, b), c in he_counts.items():
        if c != 1:
            return None
        if (b, a) not in he_counts:
            outgoing[a].append(b)
            bnd_edges.add((a, b))

    if not bnd_edges:
        return None

    bverts = sorted({a for a, _ in bnd_edges} | {b for _, b in bnd_edges})
    p2d = {vid: project_2d(V[vid:vid + 1], origin, u, v)[0] for vid in bverts}

    used: Set[Tuple[int, int]] = set()
    loops: List[List[int]] = []

    for start_e in sorted(bnd_edges):
        if start_e in used:
            continue
        a, b = start_e
        loop = [a]
        used.add((a, b))
        prev, curr = a, b
        steps = 0
        max_steps = len(bnd_edges) + 2
        while curr != start_e[0]:
            loop.append(curr)
            cands = [nxt for nxt in outgoing[curr] if (curr, nxt) not in used]
            if not cands:
                return None
            if len(cands) == 1:
                nxt = cands[0]
            else:
                d_in = p2d[curr] - p2d[prev]
                ang_in = math.atan2(-d_in[1], -d_in[0])
                best_nxt = cands[0]
                best_turn = 1e9
                for cand in cands:
                    d_out = p2d[cand] - p2d[curr]
                    ang_out = math.atan2(d_out[1], d_out[0])
                    turn = (ang_out - ang_in) % (2.0 * math.pi)
                    if turn < best_turn:
                        best_turn = turn
                        best_nxt = cand
                nxt = best_nxt
            used.add((curr, nxt))
            prev, curr = curr, nxt
            steps += 1
            if steps > max_steps:
                return None
        loops.append(loop)

    return loops


# ---------------------------------------------------------------------------
# Mode 1: Pure-Quad Flat-Area Reduction (3-to-1 Step-Down Rings)
# ---------------------------------------------------------------------------

def _is_convex_or_star_shaped(pts: np.ndarray) -> Tuple[bool, np.ndarray]:
    n = len(pts)
    if n < 4 or signed_area_2d(pts) <= 1e-12:
        return False, pts.mean(axis=0)
    center = pts.mean(axis=0)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        if _orient2d(center, a, b) <= 1e-11:
            return False, center
    return True, center


def _detect_corners(pts: np.ndarray, turn_deg: float = 35.0) -> List[int]:
    n = len(pts)
    corners: List[int] = []
    cos_thr = math.cos(math.radians(turn_deg))
    for i in range(n):
        e_prev = pts[i] - pts[(i - 1) % n]
        e_next = pts[(i + 1) % n] - pts[i]
        l1 = float(np.linalg.norm(e_prev))
        l2 = float(np.linalg.norm(e_next))
        if l1 < 1e-12 or l2 < 1e-12:
            continue
        c = float(np.dot(e_prev, e_next) / (l1 * l2))
        if c < cos_thr:
            corners.append(i)
    return corners


def _compute_inward_ring_positions(
    pts: np.ndarray,
    kept_indices: List[int],
    center: np.ndarray,
    is_rect_like: bool,
) -> np.ndarray:
    elens = np.linalg.norm(np.roll(pts, -1, axis=0) - pts, axis=1)
    med_e = float(np.median(elens))
    radii = np.linalg.norm(pts - center[None, :], axis=1)
    mean_r = float(np.mean(radii))

    target_d = 1.8 * med_e
    alpha = min(0.32, max(0.14, target_d / max(mean_r, 1e-12)))

    if is_rect_like and len(kept_indices) >= 4:
        kept_pts = pts[kept_indices]
        m = len(kept_pts)
        rel = pts - center[None, :]
        cov = (rel.T @ rel) / max(len(pts), 1)
        _, eigvecs = np.linalg.eigh(cov)
        proj0 = rel @ eigvecs[:, 0]
        half_minor = 0.5 * float(proj0.max() - proj0.min())
        d_inset = min(1.8 * med_e, 0.30 * half_minor)
        if d_inset > 1e-9:
            out = np.zeros_like(kept_pts)
            for k in range(m):
                p_prev = kept_pts[(k - 1) % m]
                p_curr = kept_pts[k]
                p_next = kept_pts[(k + 1) % m]
                e1 = p_curr - p_prev
                e2 = p_next - p_curr
                l1 = max(float(np.linalg.norm(e1)), 1e-12)
                l2 = max(float(np.linalg.norm(e2)), 1e-12)
                n1 = np.array([-e1[1] / l1, e1[0] / l1])
                n2 = np.array([-e2[1] / l2, e2[0] / l2])
                bis = n1 + n2
                bn = float(np.linalg.norm(bis))
                if bn < 1e-6:
                    out[k] = (1.0 - alpha) * p_curr + alpha * center
                else:
                    bis /= bn
                    miter = min(1.45, 1.0 / max(float(np.dot(bis, n1)), 0.5))
                    cand = p_curr + (d_inset * miter) * bis
                    rad = (1.0 - alpha) * p_curr + alpha * center
                    out[k] = 0.85 * cand + 0.15 * rad
            if signed_area_2d(out) > 1e-10 and all(_orient2d(center, out[k], out[(k + 1) % m]) > 1e-11 for k in range(m)):
                return out

    kept_pts = pts[kept_indices]
    return (1.0 - alpha) * kept_pts + alpha * center[None, :]


def _cap_small_loop(
    pts_all: List[np.ndarray],
    loop_ids: List[int],
) -> Optional[Tuple[List[Tuple[int, int, int, int]], List[int]]]:
    m = len(loop_ids)
    P = np.asarray(pts_all, dtype=np.float64)
    if m == 4:
        q = (loop_ids[0], loop_ids[1], loop_ids[2], loop_ids[3])
        if float(quad_scaled_jacobian_2d(P, [q])[0]) > 0.05:
            return [q], []
        return None
    if m == 6:
        best_sj = 0.05
        best_qs = None
        for i in range(3):
            q1 = (loop_ids[i], loop_ids[(i + 1) % 6], loop_ids[(i + 2) % 6], loop_ids[(i + 3) % 6])
            q2 = (loop_ids[(i + 3) % 6], loop_ids[(i + 4) % 6], loop_ids[(i + 5) % 6], loop_ids[i])
            sj = float(quad_scaled_jacobian_2d(P, [q1, q2]).min())
            if sj > best_sj:
                best_sj = sj
                best_qs = [q1, q2]
        if best_qs is not None:
            return best_qs, []
        return None
    if m == 8:
        best_sj = 0.05
        best_res = None
        for i in range(4):
            q1 = (loop_ids[i], loop_ids[(i + 1) % 8], loop_ids[(i + 6) % 8], loop_ids[(i + 7) % 8])
            q2 = (loop_ids[(i + 1) % 8], loop_ids[(i + 2) % 8], loop_ids[(i + 5) % 8], loop_ids[(i + 6) % 8])
            q3 = (loop_ids[(i + 2) % 8], loop_ids[(i + 3) % 8], loop_ids[(i + 4) % 8], loop_ids[(i + 5) % 8])
            sj = float(quad_scaled_jacobian_2d(P, [q1, q2, q3]).min())
            if sj > best_sj:
                best_sj = sj
                best_res = ([q1, q2, q3], [])
        c_pos = P[loop_ids].mean(axis=0)
        c_id = len(pts_all)
        P_ext = np.vstack([P, c_pos[None, :]])
        for off in (0, 1):
            qs = [
                (c_id, loop_ids[(off + 2 * k) % 8], loop_ids[(off + 2 * k + 1) % 8], loop_ids[(off + 2 * k + 2) % 8])
                for k in range(4)
            ]
            sj = float(quad_scaled_jacobian_2d(P_ext, qs).min())
            if sj > best_sj:
                best_sj = sj
                best_res = (qs, [c_pos])
        if best_res is not None:
            qs, new_p = best_res
            new_ids = []
            for pos in new_p:
                new_ids.append(len(pts_all))
                pts_all.append(pos)
            return qs, new_ids
        return None
    # Elongated strip cap for m in {10, 12, 14, 16}: connect opposite sides into (m//2 - 1) giant quads
    if 10 <= m <= 28 and (m % 2) == 0:
        k_quads = m // 2 - 1
        best_sj = 0.06
        best_qs = None
        for i in range(m // 2):
            qs = []
            for j in range(k_quads):
                a = loop_ids[(i + j) % m]
                b = loop_ids[(i + j + 1) % m]
                c = loop_ids[(i + m - 2 - j) % m]
                d = loop_ids[(i + m - 1 - j) % m]
                qs.append((a, b, c, d))
            sj = float(quad_scaled_jacobian_2d(P, qs).min())
            if sj > best_sj:
                best_sj = sj
                best_qs = qs
        if best_qs is not None:
            return best_qs, []
    return None


def _re_quad_simple_loop(
    loop_pts_2d: np.ndarray,
    orig_quad_count: int,
    max_rings: int = 8,
) -> Optional[Tuple[np.ndarray, List[Tuple[int, int, int, int]]]]:
    n_bnd = len(loop_pts_2d)
    if n_bnd < 4 or (n_bnd % 2) != 0:
        return None
    ok_star, _ = _is_convex_or_star_shaped(loop_pts_2d)
    if not ok_star:
        return None

    pts_all: List[np.ndarray] = [loop_pts_2d[i].copy() for i in range(n_bnd)]
    curr_ids: List[int] = list(range(n_bnd))
    quads: List[Tuple[int, int, int, int]] = []

    for _ring_idx in range(max_rings):
        m = len(curr_ids)
        if m <= 28:
            capped = _cap_small_loop(pts_all, curr_ids)
            if capped is not None:
                cap_qs, _ = capped
                quads.extend(cap_qs)
                break
            if m <= 8:
                return None

        curr_pts = np.asarray([pts_all[i] for i in curr_ids], dtype=np.float64)
        ok_s, c_curr = _is_convex_or_star_shaped(curr_pts)
        if not ok_s:
            return None

        corners = _detect_corners(curr_pts, turn_deg=30.0)
        # Use corner-aligned blocks if there are >= 3 corners and at least one straight segment >= 3 edges
        blocks: List[Tuple[int, int]] = []
        is_rect_like = False
        if len(corners) >= 3:
            c_sorted = sorted(corners)
            segs = [(c_sorted[(ci + 1) % len(c_sorted)] - c_sorted[ci]) % m for ci in range(len(c_sorted))]
            if any(sl >= 3 for sl in segs):
                is_rect_like = True
                for ci in range(len(c_sorted)):
                    s = c_sorted[ci]
                    seg_len = segs[ci]
                    if seg_len == 0:
                        continue
                    pos = 0
                    n3 = seg_len // 3
                    rem = seg_len - 3 * n3
                    left_1 = rem // 2
                    right_1 = rem - left_1
                    for _ in range(left_1):
                        blocks.append(((s + pos) % m, 1))
                        pos += 1
                    for _ in range(n3):
                        blocks.append(((s + pos) % m, 3))
                        pos += 3
                    for _ in range(right_1):
                        blocks.append(((s + pos) % m, 1))
                        pos += 1

        block_cands: List[Tuple[bool, List[Tuple[int, int]]]] = []
        if blocks and len(blocks) < m and len(blocks) >= 4 and (len(blocks) % 2) == 0:
            block_cands.append((is_rect_like, blocks))
        if not block_cands:
            n3 = m // 3
            rem = m - 3 * n3
            while m - 2 * n3 < 4 and n3 > 0:
                n3 -= 1
                rem += 3
            if n3 > 0 and (n3 + rem) >= 4 and ((n3 + rem) % 2) == 0:
                for phase in range(min(m, 4)):
                    bl: List[Tuple[int, int]] = []
                    pos = phase
                    for _ in range(n3):
                        bl.append((pos % m, 3))
                        pos += 3
                    for _ in range(rem):
                        bl.append((pos % m, 1))
                        pos += 1
                    block_cands.append((False, bl))

        if not block_cands:
            return None

        best_ring = None
        best_sj = 0.02
        base_n = len(pts_all)

        for cand_rect, cand_blocks in block_cands:
            n_next = len(cand_blocks)
            kept_local = [b[0] for b in cand_blocks]
            kept_pts = curr_pts[kept_local]
            cand_positions: List[np.ndarray] = []
            if cand_rect:
                cand_positions.append(_compute_inward_ring_positions(curr_pts, kept_local, c_curr, True))
            for alpha in (0.24, 0.18, 0.30, 0.13):
                cand_positions.append((1.0 - alpha) * kept_pts + alpha * c_curr[None, :])

            for cand_pos in cand_positions:
                tmp_pts = list(pts_all)
                cand_next_ids = list(range(base_n, base_n + n_next))
                for k in range(n_next):
                    tmp_pts.append(cand_pos[k].copy())
                cand_rq: List[Tuple[int, int, int, int]] = []
                for bi, (s_loc, span) in enumerate(cand_blocks):
                    i0 = cand_next_ids[bi]
                    i1 = cand_next_ids[(bi + 1) % n_next]
                    if span == 1:
                        b0 = curr_ids[s_loc]
                        b1 = curr_ids[(s_loc + 1) % m]
                        cand_rq.append((b0, b1, i1, i0))
                    else:
                        b0 = curr_ids[s_loc]
                        b1 = curr_ids[(s_loc + 1) % m]
                        b2 = curr_ids[(s_loc + 2) % m]
                        b3 = curr_ids[(s_loc + 3) % m]
                        p_b1 = tmp_pts[b1]
                        p_b2 = tmp_pts[b2]
                        p_i0 = tmp_pts[i0]
                        p_i1 = tmp_pts[i1]
                        q1 = (2.0 / 3.0) * p_i0 + (1.0 / 3.0) * p_i1
                        q2 = (1.0 / 3.0) * p_i0 + (2.0 / 3.0) * p_i1
                        m1 = len(tmp_pts)
                        tmp_pts.append(0.52 * p_b1 + 0.48 * q1)
                        m2 = len(tmp_pts)
                        tmp_pts.append(0.52 * p_b2 + 0.48 * q2)
                        cand_rq.append((b0, b1, m1, i0))
                        cand_rq.append((b1, b2, m2, m1))
                        cand_rq.append((b2, b3, i1, m2))
                        cand_rq.append((i0, m1, m2, i1))
                sj_min = float(quad_scaled_jacobian_2d(np.asarray(tmp_pts, dtype=np.float64), cand_rq).min())
                # If inner loop is size 4, also require inner quad to be non-degenerate
                if n_next == 4 and sj_min > best_sj:
                    q_inner = (cand_next_ids[0], cand_next_ids[1], cand_next_ids[2], cand_next_ids[3])
                    sj_in = float(quad_scaled_jacobian_2d(np.asarray(tmp_pts, dtype=np.float64), [q_inner])[0])
                    sj_min = min(sj_min, sj_in)
                if sj_min > best_sj:
                    best_sj = sj_min
                    best_ring = (tmp_pts, cand_next_ids, cand_rq)

        if best_ring is None:
            return None
        pts_all, next_ids, ring_quads = best_ring

        quads.extend(ring_quads)
        curr_ids = next_ids
    else:
        return None

    if len(quads) >= orig_quad_count:
        return None

    P = np.asarray(pts_all, dtype=np.float64)
    v_quads: Dict[int, List[int]] = defaultdict(list)
    v_nbrs: Dict[int, Set[int]] = defaultdict(set)
    for qi, q in enumerate(quads):
        for k in range(4):
            a = q[k]
            v_quads[a].append(qi)
            v_nbrs[a].add(q[(k + 1) % 4])
            v_nbrs[a].add(q[(k - 1) % 4])

    for _ in range(10):
        moved = False
        for vid in range(n_bnd, len(P)):
            nbs = list(v_nbrs[vid])
            if not nbs:
                continue
            target = P[nbs].mean(axis=0)
            old_pos = P[vid].copy()
            inc = [quads[qi] for qi in v_quads[vid]]
            old_sj = float(quad_scaled_jacobian_2d(P, inc).min())
            P[vid] = 0.5 * old_pos + 0.5 * target
            new_sj = float(quad_scaled_jacobian_2d(P, inc).min())
            if new_sj >= max(old_sj, 0.15) or (old_sj < 0.15 and new_sj > old_sj):
                if float(np.linalg.norm(P[vid] - old_pos)) > 1e-10:
                    moved = True
            else:
                P[vid] = old_pos
        if not moved:
            break

    sjs = quad_scaled_jacobian_2d(P, quads)
    if float(sjs.min()) <= 0.05:
        return None

    return P, quads


def _simplify_general_patch_subregions(
    V: np.ndarray,
    Q: np.ndarray,
    patch_faces: List[int],
    origin: np.ndarray,
    u: np.ndarray,
    v: np.ndarray,
) -> List[Tuple[List[int], np.ndarray, Tuple[List[int], List[Tuple[int, int, int, int]]]]]:
    ef: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for fi in patch_faces:
        q = Q[fi]
        for k in range(4):
            a, b = int(q[k]), int(q[(k + 1) % 4])
            ef[(a, b) if a < b else (b, a)].append(fi)
    adj: Dict[int, List[int]] = defaultdict(list)
    for fs in ef.values():
        if len(fs) == 2:
            adj[fs[0]].append(fs[1])
            adj[fs[1]].append(fs[0])

    available = set(patch_faces)
    results = []

    while len(available) >= 16:
        seed = max(available, key=lambda f: sum(1 for nb in adj[f] if nb in available))
        if sum(1 for nb in adj[seed] if nb in available) < 3:
            break
        reg_set = {seed}
        frontier = {nb for nb in adj[seed] if nb in available and nb not in reg_set}
        best_valid = None

        for _layer in range(12):
            if not frontier:
                break
            cand_reg = list(reg_set | frontier)
            loops = extract_boundary_loops(Q[cand_reg], V, origin, u, v)
            if loops is None or len(loops) != 1 or len(set(loops[0])) != len(loops[0]):
                break
            pts2d = project_2d(V[loops[0]], origin, u, v)
            ok_star, _ = _is_convex_or_star_shaped(pts2d)
            if not ok_star:
                break
            reg_set = set(cand_reg)
            best_valid = (cand_reg, loops[0], pts2d)
            next_f = set()
            for f in frontier:
                for nb in adj[f]:
                    if nb in available and nb not in reg_set:
                        next_f.add(nb)
            frontier = next_f

        if best_valid is None or len(best_valid[0]) < 16:
            available.remove(seed)
            continue

        sub_faces, loop_ids, pts2d = best_valid
        sol = _re_quad_simple_loop(pts2d, len(sub_faces))
        if sol is not None:
            P2d, new_qs = sol
            new_v3d = unproject_3d(P2d[len(loop_ids):], origin, u, v)
            results.append((sub_faces, new_v3d, (loop_ids, new_qs)))
        available -= set(sub_faces)

    return results


def _check_valence_ok(
    new_qs: List[Tuple[int, int, int, int]],
    loop_ids: List[int],
    ext_valence: Counter[int],
    max_allowed_valence: int,
) -> bool:
    n_bnd = len(loop_ids)
    edges: Set[Tuple[int, int]] = set()
    for q in new_qs:
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            edges.add((a, b) if a < b else (b, a))
    bnd_edge_set = {(min(i, (i + 1) % n_bnd), max(i, (i + 1) % n_bnd)) for i in range(n_bnd)}
    int_deg: Counter[int] = Counter()
    for a, b in edges:
        if (a, b) in bnd_edge_set:
            continue
        int_deg[a] += 1
        int_deg[b] += 1
    for loc_v, deg in int_deg.items():
        if loc_v < n_bnd:
            g_v = loop_ids[loc_v]
            if ext_valence[g_v] + deg > max_allowed_valence:
                return False
        else:
            if deg > max_allowed_valence or deg < 3:
                return False
    return True


def simplify_planar_quads(
    V: np.ndarray,
    Q: np.ndarray,
    planar_angle_deg: float = 1.5,
    plane_tol_frac: float = 1e-4,
    min_patch_quads: int = 25,
    locked_vertices: Optional[Set[int]] = None,
) -> Tuple[np.ndarray, np.ndarray, Dict[str, object]]:
    """Pure-quad flat-area reduction."""
    t0 = time.time()
    V = np.asarray(V, dtype=np.float64)
    Q = np.asarray(Q, dtype=np.int64)
    before = mesh_topology_stats(Q.tolist())
    sj_before = quad_scaled_jacobian_3d(V, Q)
    inv_before = int((sj_before <= 0.0).sum())

    patches = detect_planar_patches(
        V, Q,
        planar_angle_deg=planar_angle_deg,
        plane_tol_frac=plane_tol_frac,
        min_patch_quads=min_patch_quads,
        min_interior_verts=1,
        locked_vertices=locked_vertices,
    )

    max_allowed_val = max(6, int(before["max_valence"]))

    all_edge_faces: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for fi, q in enumerate(Q):
        for k in range(4):
            a, b = int(q[k]), int(q[(k + 1) % 4])
            all_edge_faces[(a, b) if a < b else (b, a)].append(fi)

    vert_edges: Dict[int, List[Tuple[int, int]]] = defaultdict(list)
    for e in all_edge_faces:
        vert_edges[e[0]].append(e)
        vert_edges[e[1]].append(e)

    def _ext_valence_for(face_set: Set[int], bnd_verts: Iterable[int]) -> Counter[int]:
        ev: Counter[int] = Counter()
        for bv in bnd_verts:
            c = 0
            for e in vert_edges[bv]:
                fs = all_edge_faces[e]
                if not all(f in face_set for f in fs):
                    c += 1
            ev[bv] = c
        return ev

    V_list = [V]
    next_vid = len(V)
    replaced_faces: Set[int] = set()
    added_quads: List[List[int]] = []
    patches_simplified = 0

    for patch in patches:
        p_faces: List[int] = patch["faces"]
        if any(fi in replaced_faces for fi in p_faces):
            continue
        origin, u, v = build_plane_frame(patch["origin"], patch["normal"])
        loops = extract_boundary_loops(Q[p_faces], V, origin, u, v)
        if not loops:
            continue

        p_set = set(p_faces)
        handled = False

        if len(loops) == 1 and len(set(loops[0])) == len(loops[0]):
            loop_ids = loops[0]
            pts2d = project_2d(V[loop_ids], origin, u, v)
            sol = _re_quad_simple_loop(pts2d, len(p_faces))
            if sol is not None:
                P2d, new_qs = sol
                ev = _ext_valence_for(p_set, loop_ids)
                if _check_valence_ok(new_qs, loop_ids, ev, max_allowed_val):
                    n_bnd = len(loop_ids)
                    new_v3d = unproject_3d(P2d[n_bnd:], origin, u, v)
                    g_map = list(loop_ids) + list(range(next_vid, next_vid + len(new_v3d)))
                    mapped_qs = [[g_map[a], g_map[b], g_map[c], g_map[d]] for (a, b, c, d) in new_qs]
                    V_tmp = np.vstack([V[loop_ids], new_v3d]) if len(new_v3d) else V[loop_ids]
                    sj3 = quad_scaled_jacobian_3d(V_tmp, np.asarray(new_qs, dtype=np.int64))
                    if len(sj3) > 0 and float(sj3.min()) > 0.05:
                        if len(new_v3d):
                            V_list.append(new_v3d)
                            next_vid += len(new_v3d)
                        replaced_faces.update(p_faces)
                        added_quads.extend(mapped_qs)
                        patches_simplified += 1
                        handled = True

        if not handled and len(p_faces) >= 16:
            sub_res = _simplify_general_patch_subregions(V, Q, p_faces, origin, u, v)
            for sub_faces, new_v3d, (loop_ids, new_qs) in sub_res:
                sub_set = set(sub_faces)
                if any(fi in replaced_faces for fi in sub_faces):
                    continue
                ev_sub = _ext_valence_for(sub_set, loop_ids)
                if not _check_valence_ok(new_qs, loop_ids, ev_sub, max_allowed_val):
                    continue
                g_map = list(loop_ids) + list(range(next_vid, next_vid + len(new_v3d)))
                mapped_qs = [[g_map[a], g_map[b], g_map[c], g_map[d]] for (a, b, c, d) in new_qs]
                V_tmp = np.vstack([V[loop_ids], new_v3d]) if len(new_v3d) else V[loop_ids]
                sj3 = quad_scaled_jacobian_3d(V_tmp, np.asarray(new_qs, dtype=np.int64))
                if len(sj3) > 0 and float(sj3.min()) > 0.05:
                    if len(new_v3d):
                        V_list.append(new_v3d)
                        next_vid += len(new_v3d)
                    replaced_faces.update(sub_faces)
                    added_quads.extend(mapped_qs)
                    patches_simplified += 1

    V_out = np.vstack(V_list) if len(V_list) > 1 else V.copy()
    kept_quads = [Q[i].tolist() for i in range(len(Q)) if i not in replaced_faces]
    Q_out_list = kept_quads + added_quads
    V_out, Q_out_comp = compact_mesh(V_out, Q_out_list)
    Q_out = np.asarray(Q_out_comp, dtype=np.int64)

    after = mesh_topology_stats(Q_out_comp)
    sj_after = quad_scaled_jacobian_3d(V_out, Q_out)
    inv_after = int((sj_after <= 0.0).sum())

    ok = (
        after["boundary_edges"] == before["boundary_edges"]
        and after["nonmanifold_edges"] == before["nonmanifold_edges"]
        and after["components"] == before["components"]
        and inv_after <= inv_before
    )
    if not ok:
        return V, Q, {
            "mode": "quads",
            "rolled_back": True,
            "reason": "global_invariant_failed",
            "before": before,
            "after_attempted": after,
            "inverted_before": inv_before,
            "inverted_after_attempted": inv_after,
            "elapsed_s": round(time.time() - t0, 3),
        }

    return V_out, Q_out, {
        "mode": "quads",
        "rolled_back": False,
        "planar_angle_deg": float(planar_angle_deg),
        "plane_tol_frac": float(plane_tol_frac),
        "min_patch_quads": int(min_patch_quads),
        "patches_detected": len(patches),
        "patches_simplified": patches_simplified,
        "faces_before": before["faces"],
        "faces_after": after["faces"],
        "quads_before": before["quads"],
        "quads_after": after["quads"],
        "ngons_after": after["ngons"],
        "triangulated_tris_before": before["triangulated_tris"],
        "triangulated_tris_after": after["triangulated_tris"],
        "face_reduction_pct": round(100.0 * (before["faces"] - after["faces"]) / max(before["faces"], 1), 2),
        "inverted_before": inv_before,
        "inverted_after": inv_after,
        "max_valence_before": before["max_valence"],
        "max_valence_after": after["max_valence"],
        "watertight": after["watertight"],
        "boundary_edges": after["boundary_edges"],
        "nonmanifold_edges": after["nonmanifold_edges"],
        "components": after["components"],
        "elapsed_s": round(time.time() - t0, 3),
    }


# ---------------------------------------------------------------------------
# Mode 2: Minimal Planar N-gon Dissolve (for Game Meshes)
# ---------------------------------------------------------------------------

def _segment_valid_inside(
    p_a: np.ndarray,
    p_b: np.ndarray,
    outer_pts: np.ndarray,
    holes_pts: List[np.ndarray],
) -> bool:
    mid = 0.5 * (p_a + p_b)
    if not _point_in_poly_2d(mid, outer_pts):
        return False
    for hp in holes_pts:
        if _point_in_poly_2d(mid, hp):
            return False
    for lp in [outer_pts] + holes_pts:
        n = len(lp)
        for i in range(n):
            if _segments_intersect_proper(p_a, p_b, lp[i], lp[(i + 1) % n]):
                return False
    return True


def _split_polygon_with_holes(
    outer_ids: List[int],
    hole_loops: List[List[int]],
    p2d: Dict[int, np.ndarray],
) -> Optional[List[List[int]]]:
    if not hole_loops:
        return [outer_ids]

    work: List[Tuple[List[int], List[List[int]]]] = [(outer_ids, hole_loops)]
    finished: List[List[int]] = []

    while work:
        cur_outer, cur_holes = work.pop()
        if not cur_holes:
            finished.append(cur_outer)
            continue

        outer_pts = np.asarray([p2d[v] for v in cur_outer], dtype=np.float64)
        holes_pts = [np.asarray([p2d[v] for v in hl], dtype=np.float64) for hl in cur_holes]

        hl = cur_holes[0]
        hp = holes_pts[0]
        nh = len(hl)
        no = len(cur_outer)

        h_order = sorted(range(nh), key=lambda i: float(hp[i, 0]))
        h_cands = list(dict.fromkeys([h_order[0], h_order[-1], h_order[nh // 2]] + h_order))

        valid_bridges: List[Tuple[float, int, int]] = []
        for hi in h_cands:
            pa = hp[hi]
            dists = np.linalg.norm(outer_pts - pa[None, :], axis=1)
            for oi in np.argsort(dists)[:min(no, 24)]:
                oi = int(oi)
                pb = outer_pts[oi]
                if _segment_valid_inside(pa, pb, outer_pts, holes_pts):
                    valid_bridges.append((float(dists[oi]), hi, oi))
            if len(valid_bridges) >= 40:
                break

        chosen = None
        valid_bridges.sort(key=lambda x: x[0])
        for idx1 in range(len(valid_bridges)):
            _, hi1, oi1 = valid_bridges[idx1]
            for idx2 in range(idx1 + 1, len(valid_bridges)):
                _, hi2, oi2 = valid_bridges[idx2]
                if hi1 == hi2 or oi1 == oi2:
                    continue
                if _segments_intersect_proper(hp[hi1], outer_pts[oi1], hp[hi2], outer_pts[oi2]):
                    continue

                def _arc(lst, i_start, i_end):
                    n = len(lst)
                    out = [lst[i_start]]
                    k = i_start
                    while k != i_end:
                        k = (k + 1) % n
                        out.append(lst[k])
                    return out

                poly1 = _arc(cur_outer, oi1, oi2) + _arc(hl, hi2, hi1)
                poly2 = _arc(cur_outer, oi2, oi1) + _arc(hl, hi1, hi2)
                if len(set(poly1)) != len(poly1) or len(set(poly2)) != len(poly2):
                    continue
                p1_pts = np.asarray([p2d[v] for v in poly1], dtype=np.float64)
                p2_pts = np.asarray([p2d[v] for v in poly2], dtype=np.float64)
                if signed_area_2d(p1_pts) > 1e-11 and signed_area_2d(p2_pts) > 1e-11:
                    chosen = (poly1, poly2, p1_pts, p2_pts)
                    break
            if chosen is not None:
                break

        if chosen is None:
            return None

        poly1, poly2, p1_pts, p2_pts = chosen
        h1, h2 = [], []
        for rh in cur_holes[1:]:
            if _point_in_poly_2d(p2d[rh[0]], p1_pts):
                h1.append(rh)
            else:
                h2.append(rh)
        work.append((poly1, h1))
        work.append((poly2, h2))

    return finished


def _remove_collinear_deg2_vertices(
    V: np.ndarray,
    faces: List[List[int]],
    diag: float,
    locked_vertices: Set[int],
) -> Tuple[List[List[int]], int]:
    tol = 1e-4 * diag
    removed = 0
    faces = [list(f) for f in faces]

    for _pass in range(3):
        v_faces: Dict[int, List[int]] = defaultdict(list)
        v_nbrs: Dict[int, Set[int]] = defaultdict(set)
        for fi, f in enumerate(faces):
            k = len(f)
            for i in range(k):
                a = f[i]
                v_faces[a].append(fi)
                v_nbrs[a].add(f[(i - 1) % k])
                v_nbrs[a].add(f[(i + 1) % k])

        to_remove: Set[int] = set()
        for v, nbs in v_nbrs.items():
            if v in locked_vertices or len(nbs) != 2:
                continue
            fs = v_faces[v]
            if len(fs) != 2 or fs[0] == fs[1]:
                continue
            if len(faces[fs[0]]) <= 3 or len(faces[fs[1]]) <= 3:
                continue
            a, b = list(nbs)
            pa, pv, pb = V[a], V[v], V[b]
            ab = pb - pa
            ab_len = float(np.linalg.norm(ab))
            if ab_len < 1e-12:
                continue
            t = float(np.dot(pv - pa, ab) / (ab_len * ab_len))
            if t <= 0.0 or t >= 1.0:
                continue
            dist = float(np.linalg.norm((pv - pa) - t * ab))
            if dist <= tol:
                to_remove.add(v)

        if not to_remove:
            break

        safe_remove: Set[int] = set()
        for v in to_remove:
            f0, f1 = v_faces[v]
            if (len(faces[f0]) - sum(1 for x in faces[f0] if x in to_remove)) >= 3 and (
                len(faces[f1]) - sum(1 for x in faces[f1] if x in to_remove)
            ) >= 3:
                safe_remove.add(v)
        if not safe_remove:
            break
        faces = [[x for x in f if x not in safe_remove] for f in faces]
        removed += len(safe_remove)

    return faces, removed


def simplify_planar_ngons(
    V: np.ndarray,
    Q: np.ndarray,
    planar_angle_deg: float = 1.5,
    plane_tol_frac: float = 1e-4,
    min_patch_quads: int = 25,
    locked_vertices: Optional[Set[int]] = None,
) -> Tuple[np.ndarray, List[List[int]], Dict[str, object]]:
    """Minimal planar n-gon dissolve for game meshes."""
    t0 = time.time()
    V = np.asarray(V, dtype=np.float64)
    Q = np.asarray(Q, dtype=np.int64)
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    locked = locked_vertices or set()
    before = mesh_topology_stats(Q.tolist())

    patches = detect_planar_patches(
        V, Q,
        planar_angle_deg=planar_angle_deg,
        plane_tol_frac=plane_tol_frac,
        min_patch_quads=min_patch_quads,
        min_interior_verts=1,
        locked_vertices=locked,
    )

    replaced_faces: Set[int] = set()
    added_faces: List[List[int]] = []
    patches_simplified = 0
    hole_patches_split = 0

    for patch in patches:
        p_faces: List[int] = patch["faces"]
        if any(fi in replaced_faces for fi in p_faces):
            continue
        origin, u, v = build_plane_frame(patch["origin"], patch["normal"])
        loops = extract_boundary_loops(Q[p_faces], V, origin, u, v)
        if not loops:
            continue

        p2d: Dict[int, np.ndarray] = {}
        for lp in loops:
            for vid in lp:
                if vid not in p2d:
                    p2d[vid] = project_2d(V[vid:vid + 1], origin, u, v)[0]

        outers: List[List[int]] = []
        holes: List[List[int]] = []
        bad_loop = False
        for lp in loops:
            if len(lp) < 3 or len(set(lp)) != len(lp):
                bad_loop = True
                break
            ar = signed_area_2d(np.asarray([p2d[x] for x in lp], dtype=np.float64))
            if ar > 1e-12:
                outers.append(lp)
            elif ar < -1e-12:
                holes.append(lp)
            else:
                bad_loop = True
                break
        if bad_loop or not outers:
            continue

        emitted: List[List[int]] = []
        ok_patch = True
        if len(outers) == 1:
            if not holes:
                emitted.append(outers[0])
            else:
                split_polys = _split_polygon_with_holes(outers[0], holes, p2d)
                if split_polys is None:
                    ok_patch = False
                else:
                    emitted.extend(split_polys)
                    hole_patches_split += 1
        else:
            for ol in outers:
                o_pts = np.asarray([p2d[x] for x in ol], dtype=np.float64)
                my_holes = [hl for hl in holes if _point_in_poly_2d(p2d[hl[0]], o_pts)]
                if not my_holes:
                    emitted.append(ol)
                else:
                    split_polys = _split_polygon_with_holes(ol, my_holes, p2d)
                    if split_polys is None:
                        ok_patch = False
                        break
                    emitted.extend(split_polys)
                    hole_patches_split += 1

        if ok_patch and emitted and len(emitted) < len(p_faces):
            replaced_faces.update(p_faces)
            added_faces.extend(emitted)
            patches_simplified += 1

    kept_faces = [Q[i].tolist() for i in range(len(Q)) if i not in replaced_faces]
    all_faces = kept_faces + added_faces
    if patches_simplified > 0:
        all_faces, col_removed = _remove_collinear_deg2_vertices(V, all_faces, diag, locked)
    else:
        col_removed = 0
    V_out, faces_out = compact_mesh(V, all_faces)
    after = mesh_topology_stats(faces_out)

    ok = (
        after["boundary_edges"] == before["boundary_edges"]
        and after["nonmanifold_edges"] == before["nonmanifold_edges"]
        and after["components"] == before["components"]
    )
    if not ok:
        return V, Q.tolist(), {
            "mode": "ngons",
            "rolled_back": True,
            "reason": "global_invariant_failed",
            "before": before,
            "after_attempted": after,
            "elapsed_s": round(time.time() - t0, 3),
        }

    return V_out, faces_out, {
        "mode": "ngons",
        "rolled_back": False,
        "planar_angle_deg": float(planar_angle_deg),
        "plane_tol_frac": float(plane_tol_frac),
        "min_patch_quads": int(min_patch_quads),
        "patches_detected": len(patches),
        "patches_simplified": patches_simplified,
        "hole_patches_split": hole_patches_split,
        "collinear_deg2_verts_removed": col_removed,
        "faces_before": before["faces"],
        "faces_after": after["faces"],
        "quads_before": before["quads"],
        "quads_after": after["quads"],
        "ngons_after": after["ngons"],
        "triangulated_tris_before": before["triangulated_tris"],
        "triangulated_tris_after": after["triangulated_tris"],
        "face_reduction_pct": round(100.0 * (before["faces"] - after["faces"]) / max(before["faces"], 1), 2),
        "tri_reduction_pct": round(
            100.0 * (before["triangulated_tris"] - after["triangulated_tris"]) / max(before["triangulated_tris"], 1), 2
        ),
        "max_valence_before": before["max_valence"],
        "max_valence_after": after["max_valence"],
        "watertight": after["watertight"],
        "boundary_edges": after["boundary_edges"],
        "nonmanifold_edges": after["nonmanifold_edges"],
        "components": after["components"],
        "elapsed_s": round(time.time() - t0, 3),
    }


def simplify_planar(
    V: np.ndarray,
    Q: np.ndarray,
    mode: str = "quads",
    planar_angle_deg: float = 1.5,
    plane_tol_frac: float = 1e-4,
    min_patch_quads: int = 25,
    locked_vertices: Optional[Set[int]] = None,
) -> Tuple[np.ndarray, List[List[int]], Dict[str, object]]:
    """Unified entry point returning (V_out, faces_out, stats)."""
    if mode == "off":
        st = mesh_topology_stats(Q.tolist())
        return V, Q.tolist(), {"mode": "off", "enabled": False, "faces_before": st["faces"], "faces_after": st["faces"]}
    if mode == "quads":
        Vo, Qo, st = simplify_planar_quads(
            V, Q,
            planar_angle_deg=planar_angle_deg,
            plane_tol_frac=plane_tol_frac,
            min_patch_quads=min_patch_quads,
            locked_vertices=locked_vertices,
        )
        return Vo, Qo.tolist(), st
    if mode == "ngons":
        return simplify_planar_ngons(
            V, Q,
            planar_angle_deg=planar_angle_deg,
            plane_tol_frac=plane_tol_frac,
            min_patch_quads=min_patch_quads,
            locked_vertices=locked_vertices,
        )
    raise ValueError(f"Unknown planar_simplify mode: {mode!r} (expected 'off', 'quads', or 'ngons')")


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(description="Post-extraction planar flat-area simplification for Weft quad meshes")
    ap.add_argument("input_obj")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--mode", choices=["off", "quads", "ngons"], default="quads")
    ap.add_argument("--planar-angle", type=float, default=1.5)
    ap.add_argument("--plane-tol", type=float, default=1e-4)
    ap.add_argument("--min-quads", "--min-patch-quads", dest="min_patch_quads", type=int, default=25)
    ap.add_argument("--stats", default=None)
    a = ap.parse_args()

    V, faces = read_obj_polygons(a.input_obj)
    Q = np.asarray([f for f in faces if len(f) == 4], dtype=np.int64)
    if len(Q) != len(faces):
        raise SystemExit(f"Input OBJ must be all-quads (got {len(Q)}/{len(faces)} quads)")
    Vo, Fo, st = simplify_planar(
        V, Q, mode=a.mode, planar_angle_deg=a.planar_angle,
        plane_tol_frac=a.plane_tol, min_patch_quads=a.min_patch_quads,
    )
    write_obj_polygons(a.output, Vo, Fo)
    if a.stats:
        Path(a.stats).write_text(json.dumps(st, indent=2))
    print(json.dumps(st, indent=2))


if __name__ == "__main__":
    main()

