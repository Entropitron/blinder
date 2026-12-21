"""Shared SO(3)-invariant per-face, per-edge, and parallel-transport 4-RoSy feature extraction."""
from __future__ import annotations
import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla


def parse_obj_polygons(path):
    """Parse an OBJ into vertices (V, 3) float64, quads (Q, 4) int32, and tris (T, 3) int32."""
    verts = []
    quads = []
    tris = []
    with open(path, "r", errors="replace") as f:
        for line in f:
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("f "):
                parts = line.split()[1:]
                idx = []
                for p in parts:
                    v_str = p.split("/")[0]
                    if v_str:
                        vi = int(v_str)
                        idx.append(vi - 1 if vi > 0 else len(verts) + vi)
                if len(idx) == 4:
                    quads.append(idx)
                elif len(idx) == 3:
                    tris.append(idx)
                elif len(idx) > 4:
                    for k in range(1, len(idx) - 1):
                        tris.append([idx[0], idx[k], idx[k + 1]])
    V = np.asarray(verts, dtype=np.float64)
    Q = np.asarray(quads, dtype=np.int32) if quads else np.zeros((0, 4), dtype=np.int32)
    T = np.asarray(tris, dtype=np.int32) if tris else np.zeros((0, 3), dtype=np.int32)
    return V, Q, T


def normalize_vertices(V):
    """Center and scale vertices to unit max bounding-box extent."""
    bmin = V.min(axis=0)
    bmax = V.max(axis=0)
    center = 0.5 * (bmin + bmax)
    scale = float(np.max(bmax - bmin))
    if scale < 1e-12:
        scale = 1.0
    return (V - center) / scale, center, scale


def extract_quad_gt_rosy(V, Q):
    """Extract per-quad centroid, unit normal, and unit 4-RoSy tangent direction u_gt."""
    p0, p1, p2, p3 = V[Q[:, 0]], V[Q[:, 1]], V[Q[:, 2]], V[Q[:, 3]]
    centroids = 0.25 * (p0 + p1 + p2 + p3)
    raw_n = np.cross(p2 - p0, p3 - p1)
    n_len = np.linalg.norm(raw_n, axis=1, keepdims=True)
    valid = (n_len[:, 0] > 1e-12)
    normals = raw_n / np.maximum(n_len, 1e-12)

    u_raw = (p1 - p0) + (p2 - p3)
    u_tan = u_raw - np.sum(u_raw * normals, axis=1, keepdims=True) * normals
    u_len = np.linalg.norm(u_tan, axis=1, keepdims=True)
    bad_u = u_len[:, 0] < 1e-10
    if np.any(bad_u):
        u_alt = (p3[bad_u] - p0[bad_u]) + (p2[bad_u] - p1[bad_u])
        u_alt = u_alt - np.sum(u_alt * normals[bad_u], axis=1, keepdims=True) * normals[bad_u]
        u_tan[bad_u] = u_alt
        u_len = np.linalg.norm(u_tan, axis=1, keepdims=True)

    valid &= (u_len[:, 0] > 1e-10)
    u_gt = u_tan / np.maximum(u_len, 1e-12)
    return centroids[valid], normals[valid], u_gt[valid]


def build_halfedge_opposite(T):
    """For triangles T (F, 3), return opposite half-edge index (3*F,) or -1 on boundary/non-manifold."""
    F = len(T)
    tail = T.reshape(-1)
    head = np.roll(T, -1, axis=1).reshape(-1)
    edge_map = {}
    counts = {}
    for he in range(3 * F):
        key = (int(tail[he]), int(head[he]))
        counts[key] = counts.get(key, 0) + 1
        if key not in edge_map:
            edge_map[key] = he
    opposite = np.full(3 * F, -1, dtype=np.int32)
    for he in range(3 * F):
        a, b = int(tail[he]), int(head[he])
        if counts.get((a, b), 0) != 1 or counts.get((b, a), 0) != 1:
            continue
        opp = edge_map.get((b, a), -1)
        if opp >= 0 and (opp // 3) != (he // 3):
            opposite[he] = opp
    return opposite, tail, head


def compute_triangle_features(V_in, T_in, smooth_iters=5):
    """Compute SO(3)-invariant per-face, per-edge, curvature, and parallel-transport 4-RoSy features."""
    V, _, _ = normalize_vertices(V_in.astype(np.float64))
    T = np.asarray(T_in, dtype=np.int32)
    F = len(T)

    v0, v1, v2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    e01 = v1 - v0
    e02 = v2 - v0
    e12 = v2 - v1
    cross_n = np.cross(e01, e02)
    double_area = np.linalg.norm(cross_n, axis=1)
    area = 0.5 * double_area
    normals = cross_n / np.maximum(double_area[:, None], 1e-12)

    e1_len = np.linalg.norm(e01, axis=1, keepdims=True)
    e1 = e01 / np.maximum(e1_len, 1e-12)
    e2 = np.cross(normals, e1)
    e2 = e2 / np.maximum(np.linalg.norm(e2, axis=1, keepdims=True), 1e-12)

    opposite, tail, head = build_halfedge_opposite(T)
    inner = opposite >= 0
    edge_vec = V[head] - V[tail]
    edge_len = np.linalg.norm(edge_vec, axis=1)
    along = edge_vec / np.maximum(edge_len[:, None], 1e-12)

    halves = np.arange(3 * F, dtype=np.int32)
    face_i = halves // 3
    face_j = np.where(inner, opposite // 3, 0)

    n_i = normals[face_i]
    n_j = normals[face_j]
    sin_b = np.einsum("ij,ij->i", np.cross(n_i, n_j), along)
    cos_b = np.clip(np.einsum("ij,ij->i", n_i, n_j), -1.0, 1.0)
    dihedral = np.where(inner, np.arctan2(sin_b, cos_b), 0.0)

    # Parallel transport angle kappa_ij for edge j -> i
    phi_i = np.arctan2(np.einsum("ij,ij->i", along, e2[face_i]),
                       np.einsum("ij,ij->i", along, e1[face_i]))
    phi_j = np.arctan2(np.einsum("ij,ij->i", along, e2[face_j]),
                       np.einsum("ij,ij->i", along, e1[face_j]))
    kappa_ij = np.where(inner, phi_i - phi_j, 0.0)

    # Curvature tensor (exact AutoRemesher / LCQRemesh curvature.py formulation)
    once = inner & (halves < opposite)
    outer = (edge_len * dihedral)[once][:, None, None] * along[once][:, :, None] * along[once][:, None, :]
    v_tensor = np.zeros((len(V), 3, 3), dtype=np.float64)
    np.add.at(v_tensor, tail[once], outer)
    np.add.at(v_tensor, head[once], outer)
    f_tensor = v_tensor[T].sum(axis=1)
    trace = np.trace(f_tensor, axis1=1, axis2=2)
    f_tensor += np.where(trace == 0, 1e-6, 1e-6 * trace)[:, None, None] * np.eye(3)

    eigvals, eigvecs = np.linalg.eigh(f_tensor)
    order = np.argsort(-np.abs(eigvals), axis=1)
    rows = np.arange(F)
    lam1 = eigvals[rows, order[:, 0]]
    lam2 = eigvals[rows, order[:, 1]]
    principal = eigvecs[rows, :, order[:, 0]]

    certainty_raw = np.abs(lam1 - lam2)
    certainty_norm = certainty_raw / max(float(certainty_raw.max()), 1e-12)
    anisotropy = certainty_raw / (np.maximum(np.abs(lam1), np.abs(lam2)) + 1e-8)

    phi_curv_raw = np.arctan2(np.einsum("ij,ij->i", principal, e2),
                              np.einsum("ij,ij->i", principal, e1))
    z_curv_raw = np.exp(4j * phi_curv_raw)

    rim_he = np.flatnonzero(~inner)
    on_rim = np.zeros(F, dtype=bool)
    z_rim = np.zeros(F, dtype=np.complex128)
    if len(rim_he) > 0:
        rf = rim_he // 3
        on_rim[rf] = True
        phi_rim = np.arctan2(np.einsum("ij,ij->i", edge_vec[rim_he], e2[rf]),
                             np.einsum("ij,ij->i", edge_vec[rim_he], e1[rf]))
        z_rim[rf] = np.exp(4j * phi_rim)

    pairs = np.flatnonzero(once)
    if len(pairs) > 0:
        r_idx = np.arange(len(pairs))
        fi_p = pairs // 3
        fj_p = opposite[pairs] // 3
        rot_p = np.exp(4j * kappa_ij[pairs])
        smooth = sp.csr_matrix(
            (np.concatenate([np.ones(len(pairs)), -rot_p]),
             (np.concatenate([r_idx, r_idx]), np.concatenate([fi_p, fj_p]))),
            shape=(len(pairs), F),
        )
        w_vec = np.where(on_rim, 1e4, np.maximum(certainty_norm ** 2, 1e-6))
        W = sp.diags(w_vec)
        A = (smooth.conj().T @ smooth + W).tocsc()
        try:
            lu = spla.splu(A)
            z = z_curv_raw.copy()
            for _ in range(smooth_iters):
                rhs = w_vec * np.where(on_rim, z_rim, z)
                z = lu.solve(rhs)
                z = z / np.maximum(np.abs(z), 1e-12)
            z_curv_smooth = z
        except Exception:
            z_curv_smooth = z_curv_raw.copy()
    else:
        z_curv_smooth = z_curv_raw.copy()

    mean_area = max(float(np.mean(area)), 1e-12)
    log_area = np.log(np.maximum(area, 1e-12) / mean_area)

    l0 = np.linalg.norm(e01, axis=1)
    l1 = np.linalg.norm(e12, axis=1)
    l2 = np.linalg.norm(e02, axis=1)
    lmin = np.minimum(np.minimum(l0, l1), l2)
    lmax = np.maximum(np.maximum(l0, l1), l2)
    aspect = lmin / np.maximum(lmax, 1e-12)

    dih_per_face = dihedral.reshape(F, 3)
    abs_dih = np.abs(dih_per_face)
    mean_abs_dih = abs_dih.mean(axis=1)
    max_abs_dih = abs_dih.max(axis=1)
    mean_signed_dih = dih_per_face.mean(axis=1)

    log_lam1 = np.sign(lam1) * np.log1p(np.abs(lam1) * 100.0)
    log_lam2 = np.sign(lam2) * np.log1p(np.abs(lam2) * 100.0)
    curv_agree = np.real(z_curv_raw * np.conj(z_curv_smooth))

    scalar_feats = np.stack([
        log_area, aspect, mean_abs_dih, max_abs_dih, mean_signed_dih,
        on_rim.astype(np.float64), certainty_norm, anisotropy,
        log_lam1, log_lam2, curv_agree,
    ], axis=1).astype(np.float32)

    rosy_feats = np.stack([
        np.stack([z_curv_raw.real, z_curv_raw.imag], axis=1),
        np.stack([z_curv_smooth.real, z_curv_smooth.imag], axis=1),
        np.stack([z_rim.real, z_rim.imag], axis=1),
    ], axis=1).astype(np.float32)

    inner_idx = np.flatnonzero(inner)
    src = face_j[inner_idx].astype(np.int32)
    dst = face_i[inner_idx].astype(np.int32)
    edge_index = np.stack([src, dst], axis=0)

    k_in = kappa_ij[inner_idx]
    edge_transport = np.stack([np.cos(4.0 * k_in), np.sin(4.0 * k_in)], axis=1).astype(np.float32)

    mean_elen = max(float(np.mean(edge_len[inner_idx])) if len(inner_idx) > 0 else 1.0, 1e-12)
    d_in = dihedral[inner_idx]
    edge_scalar = np.stack([
        d_in, np.abs(d_in),
        np.log(np.maximum(edge_len[inner_idx], 1e-12) / mean_elen),
        (np.abs(d_in) > np.deg2rad(30.0)).astype(np.float64),
    ], axis=1).astype(np.float32)

    p_i = phi_i[inner_idx]
    edge_dir_dst = np.stack([np.cos(4.0 * p_i), np.sin(4.0 * p_i)], axis=1).astype(np.float32)

    return {
        "V": V.astype(np.float32), "T": T,
        "e1": e1.astype(np.float32), "e2": e2.astype(np.float32), "normals": normals.astype(np.float32),
        "scalar_feats": scalar_feats, "rosy_feats": rosy_feats,
        "edge_index": edge_index, "edge_transport": edge_transport,
        "edge_scalar": edge_scalar, "edge_dir_dst": edge_dir_dst,
    }