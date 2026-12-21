"""Partial-symmetry plane detection, semantic-verified L/R correspondence, and soft 4-RoSy + sizing coupling."""
from __future__ import annotations
import numpy as np
from scipy.spatial import cKDTree


def detect_partial_symmetry_plane(
    V: np.ndarray,
    T: np.ndarray,
    normals: np.ndarray,
    inlier_tol_frac: float = 0.025,
    normal_thresh: float = 0.65,
    sample_n: int = 10000,
):
    """Detect dominant mirror symmetry plane while ignoring asymmetric outliers (e.g. curled tail).
    Returns (plane_normal (3,), plane_offset float, inlier_frac float).
    """
    c = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    tol = inlier_tol_frac * diag

    rng = np.random.default_rng(0)
    if len(c) > sample_n:
        sub_idx = rng.choice(len(c), sample_n, replace=False)
        cs, ns = c[sub_idx], normals[sub_idx]
    else:
        cs, ns = c, normals

    tree = cKDTree(c)

    # Candidate normals: 3 world axes + 3 PCA principal axes
    vc = V - V.mean(axis=0, keepdims=True)
    _, _, vt = np.linalg.svd(vc, full_matrices=False)
    cand_normals = [
        np.array([1.0, 0.0, 0.0]),
        np.array([0.0, 1.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        vt[0], vt[1], vt[2],
    ]

    def score_plane(n_p, d_p):
        n_p = n_p / (np.linalg.norm(n_p) + 1e-12)
        signed = cs @ n_p - d_p
        cr = cs - 2.0 * signed[:, None] * n_p[None, :]
        nr = ns - 2.0 * (ns @ n_p)[:, None] * n_p[None, :]
        dists, idx = tree.query(cr, k=1)
        ndot = np.sum(nr * normals[idx], axis=1)
        inliers = (dists < tol) & (ndot > normal_thresh)
        # Smooth score favors both high inlier count and tight distance
        w = np.clip(1.0 - dists / tol, 0.0, 1.0) * np.clip((ndot - normal_thresh) / (1.0 - normal_thresh), 0.0, 1.0)
        return float(w.mean()), float(inliers.mean()), dists, idx, inliers

    best_score = -1.0
    best_n = np.array([1.0, 0.0, 0.0])
    best_d = 0.0
    best_inlier = 0.0

    for n0 in cand_normals:
        n0 = n0 / (np.linalg.norm(n0) + 1e-12)
        proj = cs @ n0
        lo, hi = np.percentile(proj, 25), np.percentile(proj, 75)
        for d0 in np.linspace(lo, hi, 25):
            sc, inf, _, _, _ = score_plane(n0, float(d0))
            if sc > best_score:
                best_score = sc
                best_n = n0.copy()
                best_d = float(d0)
                best_inlier = inf

    # Local trimmed refinement (accept step ONLY if smooth score improves)
    for _ in range(8):
        sc, inf, dists, idx, inliers = score_plane(best_n, best_d)
        diff = cs[inliers] - c[idx[inliers]]
        dn = np.linalg.norm(diff, axis=1)
        off = dn > 0.03 * diag
        if off.sum() < 100:
            break
        diff_o = diff[off]
        s = np.sign(diff_o @ best_n)
        s[s == 0] = 1.0
        dirs = diff_o * s[:, None]
        w = 1.0 / (dists[inliers][off] + 0.005 * diag)
        n_cand = (dirs * w[:, None]).sum(axis=0)
        n_cand /= (np.linalg.norm(n_cand) + 1e-12)
        mid = 0.5 * (cs[inliers][off] + c[idx[inliers]][off])
        d_cand = float(np.sum(w * (mid @ n_cand)) / np.sum(w))
        sc2, inf2, _, _, _ = score_plane(n_cand, d_cand)
        if sc2 > best_score + 1e-5:
            best_score = sc2
            best_n = n_cand
            best_d = d_cand
            best_inlier = inf2
        else:
            break

    return best_n.astype(np.float64), float(best_d), float(best_inlier)


def compute_partial_symmetry_correspondence(
    V: np.ndarray,
    T: np.ndarray,
    normals: np.ndarray,
    sem_feats: np.ndarray | None = None,
    min_inlier_frac: float = 0.25,
):
    """Detect partial symmetry plane and return (plane_n, plane_d, twin_idx, w_sym, stats)."""
    c = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    # Mean triangle edge length
    e0 = np.linalg.norm(V[T[:, 1]] - V[T[:, 0]], axis=1)
    e1 = np.linalg.norm(V[T[:, 2]] - V[T[:, 1]], axis=1)
    e2 = np.linalg.norm(V[T[:, 0]] - V[T[:, 2]], axis=1)
    mean_edge = float(np.mean((e0 + e1 + e2) / 3.0))

    n_p, d_p, inlier_frac = detect_partial_symmetry_plane(V, T, normals)
    if inlier_frac < min_inlier_frac:
        return n_p, d_p, np.arange(len(T)), np.zeros(len(T), dtype=np.float32), {
            "enabled": False,
            "inlier_frac": round(inlier_frac, 4),
            "matched_frac": 0.0,
            "plane_normal": [round(float(x), 4) for x in n_p],
            "plane_offset": round(d_p, 5),
        }

    tol_dist = max(3.5 * mean_edge, 0.025 * diag)
    tree = cKDTree(c)

    signed = c @ n_p - d_p
    cr = c - 2.0 * signed[:, None] * n_p[None, :]
    nr = normals - 2.0 * (normals @ n_p)[:, None] * n_p[None, :]

    dists, twin = tree.query(cr, k=1)
    ndot = np.sum(nr * normals[twin], axis=1)

    # Reciprocal consistency: twin[twin[i]] should land near c[i]
    back_dist = np.linalg.norm(c[twin[twin]] - c, axis=1)
    w_d = np.clip(1.0 - dists / tol_dist, 0.0, 1.0)
    w_back = np.clip(1.0 - back_dist / (1.5 * tol_dist), 0.0, 1.0)
    w_n = np.clip((ndot - 0.65) / 0.25, 0.0, 1.0)

    if sem_feats is not None:
        sf = sem_feats.astype(np.float32)
        sf = sf / np.maximum(np.linalg.norm(sf, axis=1, keepdims=True), 1e-8)
        sem_cos = np.sum(sf * sf[twin], axis=1)
        w_s = np.clip((sem_cos - 0.55) / 0.25, 0.0, 1.0)
        sem_cos_matched = float(sem_cos[(w_d * w_n * w_back) > 0.25].mean()) if ((w_d * w_n * w_back) > 0.25).any() else 0.0
    else:
        w_s = np.ones(len(T), dtype=np.float32)
        sem_cos_matched = None

    w_sym = (w_d * w_back * w_n * w_s).astype(np.float32)
    # Exclude self-mapped faces directly on symmetry seam from double-blending (w_sym=0 when twin==i)
    w_sym[twin == np.arange(len(T))] = 0.0

    stats = {
        "enabled": True,
        "inlier_frac": round(inlier_frac, 4),
        "matched_frac_gt01": round(float((w_sym > 0.1).mean()), 4),
        "matched_frac_gt05": round(float((w_sym > 0.5).mean()), 4),
        "mean_w_sym": round(float(w_sym.mean()), 4),
        "tol_dist_diag_pct": round(tol_dist / diag * 100.0, 2),
        "plane_normal": [round(float(x), 4) for x in n_p],
        "plane_offset": round(d_p, 5),
        "matched_sem_cos_mean": round(sem_cos_matched, 4) if sem_cos_matched is not None else None,
    }
    return n_p, d_p, twin.astype(np.int64), w_sym, stats


def couple_rosy_and_sizing(
    u_3d: np.ndarray,
    e1: np.ndarray,
    e2: np.ndarray,
    log_size: np.ndarray | None,
    edge_index: np.ndarray,
    plane_n: np.ndarray,
    twin: np.ndarray,
    w_sym: np.ndarray,
    alpha: float = 0.90,
    smooth_passes: int = 3,
):
    """Softly mirror/average 4-RoSy field and learned log sizing across matched L/R pairs."""
    # Current 4-RoSy complex representation in face tangent frame (e1, e2)
    th_i = np.arctan2(np.sum(u_3d * e2, axis=1), np.sum(u_3d * e1, axis=1))
    z_i = np.stack([np.cos(4.0 * th_i), np.sin(4.0 * th_i)], axis=1)

    # Reflect twin's 3D cross direction u[twin] across symmetry plane into face i's tangent frame
    u_j = u_3d[twin]
    u_j_ref = u_j - 2.0 * (u_j @ plane_n)[:, None] * plane_n[None, :]
    th_ref = np.arctan2(np.sum(u_j_ref * e2, axis=1), np.sum(u_j_ref * e1, axis=1))
    z_j_ref = np.stack([np.cos(4.0 * th_ref), np.sin(4.0 * th_ref)], axis=1)

    beta = (0.5 * alpha * w_sym)[:, None]
    z_c = (1.0 - beta) * z_i + beta * z_j_ref
    z_norm = np.linalg.norm(z_c, axis=1, keepdims=True)
    # Guard against near-45-deg cancellation (z_i + z_j_ref ~ 0)
    z_c = np.where(z_norm > 1e-4, z_c / np.maximum(z_norm, 1e-8), z_i)

    th_c = np.arctan2(z_c[:, 1], z_c[:, 0]) / 4.0
    u_out = np.cos(th_c)[:, None] * e1 + np.sin(th_c)[:, None] * e2
    u_out /= np.maximum(np.linalg.norm(u_out, axis=1, keepdims=True), 1e-12)

    s_out = None
    if log_size is not None:
        b1 = 0.5 * alpha * w_sym
        s_out = ((1.0 - b1) * log_size + b1 * log_size[twin]).astype(np.float32)
        # Light Laplacian smoothing for seamless body <-> tail transitions
        if smooth_passes > 0 and edge_index.shape[1] > 0:
            src, dst = edge_index[0], edge_index[1]
            deg = np.bincount(dst, minlength=len(s_out)).astype(np.float32)
            deg_inv = 1.0 / np.maximum(deg, 1.0)
            for _ in range(smooth_passes):
                nb_sum = np.zeros_like(s_out)
                np.add.at(nb_sum, dst, s_out[src])
                s_out = 0.70 * s_out + 0.30 * (nb_sum * deg_inv)
        s_out = np.clip(s_out, -1.2, 1.2)

    return u_out.astype(np.float64), s_out


# ---------------------------------------------------------------------------
# v6.1: wider, semantic-gated L/R correspondence (opt-in; v6 defaults above unchanged)
# ---------------------------------------------------------------------------
def compute_partial_symmetry_correspondence_v61(
    V: np.ndarray,
    T: np.ndarray,
    normals: np.ndarray,
    sem_feats: np.ndarray | None = None,
    tol_frac: float = 0.055,
    normal_lo: float = 0.45,
    sem_gate: float = 0.70,
    min_inlier_frac: float = 0.25,
):
    """Wider L/R pairing for posed organic anatomy.

    Distance tolerance tol_frac of the bbox diagonal with a flat core (full weight up to 60% of the
    tolerance, fading to 0 at the tolerance), reflected-normal agreement from normal_lo, and a
    DINOv2 semantic gate that is 0 at sem_gate and 1 at sem_gate + 0.12. Faces whose reflected
    point has no counterpart (curled tail) keep w_sym = 0 through the distance term.
    """
    c = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    n_p, d_p, inlier_frac = detect_partial_symmetry_plane(V, T, normals)
    if inlier_frac < min_inlier_frac:
        return n_p, d_p, np.arange(len(T)), np.zeros(len(T), dtype=np.float32), {"enabled": False, "inlier_frac": round(inlier_frac, 4)}
    tol = tol_frac * diag
    tree = cKDTree(c)
    signed = c @ n_p - d_p
    cr = c - 2.0 * signed[:, None] * n_p[None, :]
    nr = normals - 2.0 * (normals @ n_p)[:, None] * n_p[None, :]
    dists, twin = tree.query(cr, k=1)
    ndot = np.sum(nr * normals[twin], axis=1)
    back = np.linalg.norm(c[twin[twin]] - c, axis=1)

    def ramp_down(x, core, end):
        return np.clip((end - x) / max(end - core, 1e-12), 0.0, 1.0)

    w_d = ramp_down(dists, 0.6 * tol, tol)
    w_back = ramp_down(back, 0.9 * tol, 1.6 * tol)
    w_n = np.clip((ndot - normal_lo) / 0.30, 0.0, 1.0)
    if sem_feats is not None:
        sf = sem_feats.astype(np.float32)
        sf = sf / np.maximum(np.linalg.norm(sf, axis=1, keepdims=True), 1e-8)
        sem_cos = np.sum(sf * sf[twin], axis=1)
        w_s = np.clip((sem_cos - sem_gate) / 0.12, 0.0, 1.0)
    else:
        sem_cos = None
        w_s = np.ones(len(T))
    w_sym = (w_d * w_back * w_n * w_s).astype(np.float32)
    w_sym[twin == np.arange(len(T))] = 0.0
    m = w_sym > 0.1
    stats = {
        "enabled": True,
        "inlier_frac": round(inlier_frac, 4),
        "matched_frac_gt01": round(float(m.mean()), 4),
        "matched_frac_gt05": round(float((w_sym > 0.5).mean()), 4),
        "mean_w_sym": round(float(w_sym.mean()), 4),
        "tol_dist_diag_pct": round(tol_frac * 100.0, 2),
        "plane_normal": [round(float(x), 5) for x in n_p],
        "plane_offset": round(float(d_p), 5),
        "matched_sem_cos_mean": round(float(sem_cos[m].mean()), 4) if sem_cos is not None and m.any() else None,
    }
    return n_p, d_p, twin.astype(np.int64), w_sym, stats


def symmetry_weights_v61_boost(V, T, normals, sem_feats, twin, w_sym, tol_frac=0.055,
                               normal_lo=0.45, sem_gate=0.70, gamma=0.35, smooth_passes=6):
    """v6.1 density-pair weights: lift partial matches toward 1 (w**gamma), then diffuse the matched
    weights over the face graph so posed regions that narrowly missed the gates inherit their
    neighbours' pairing, while the gate itself (normal + semantic + distance) still zeroes faces
    with no valid counterpart."""
    from scipy.sparse import coo_matrix
    nF = len(T)
    c = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    n_p, d_p, _ = detect_partial_symmetry_plane(V, T, normals)
    s = c @ n_p - d_p
    cr = c - 2.0 * s[:, None] * n_p[None, :]
    nr = normals - 2.0 * (normals @ n_p)[:, None] * n_p[None, :]
    dist, tw = cKDTree(c).query(cr, k=1)
    ndot = np.sum(nr * normals[tw], axis=1)
    ok = (dist < tol_frac * diag) & (ndot > normal_lo)
    if sem_feats is not None:
        sf = sem_feats.astype(np.float32)
        sf = sf / np.maximum(np.linalg.norm(sf, axis=1, keepdims=True), 1e-8)
        ok &= np.sum(sf * sf[tw], axis=1) >= sem_gate
    ok &= tw != np.arange(nF)
    w = np.where(w_sym > 0, np.clip(w_sym, 0, 1) ** gamma, 0.0)
    # face adjacency
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    key = np.sort(e, axis=1)
    order = np.lexsort((key[:, 1], key[:, 0]))
    fid = np.tile(np.arange(nF), 3)[order]
    ks = key[order]
    same = np.all(ks[1:] == ks[:-1], axis=1)
    a = fid[:-1][same]; b = fid[1:][same]
    rows = np.concatenate([a, b]); cols = np.concatenate([b, a])
    A = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(nF, nF)).tocsr()
    deg = np.asarray(A.sum(1)).ravel()
    matched = w > 0
    for _ in range(smooth_passes):
        nb_sum = A @ w
        nb_cnt = A @ matched.astype(np.float64)
        fill = (~matched) & ok & (nb_cnt > 0)
        w_new = w.copy()
        w_new[fill] = 0.85 * nb_sum[fill] / nb_cnt[fill]
        # smooth matched weights lightly
        sm = matched & (deg > 0)
        w_new[sm] = 0.75 * w[sm] + 0.25 * (nb_sum[sm] / np.maximum(deg[sm], 1))
        w = w_new
        matched = w > 0
    w[~ok] = 0.0
    return w.astype(np.float32), tw.astype(np.int64)


def compute_partial_symmetry_v62(
    V: np.ndarray,
    T: np.ndarray,
    normals: np.ndarray,
    sem_feats: np.ndarray | None = None,
    tol_frac: float = 0.055,
    normal_lo: float = 0.40,
    sem_lo: float = 0.55,
    sem_hi: float = 0.80,
    min_inlier_frac: float = 0.25,
    gamma: float = 0.35,
    smooth_passes: int = 6,
):
    """v6.2 softened L/R correspondence.

    With ``sem_feats`` omitted (--no-dino) the semantic weight is 1, so pairing is
    distance and normal only. Neighbor spreading keeps head and torso coupled while
    unmatched limbs stay at weight 0.
    """
    from scipy.sparse import coo_matrix

    nF = len(T)
    c = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
    n_p, d_p, inlier_frac = detect_partial_symmetry_plane(V, T, normals)
    if inlier_frac < min_inlier_frac:
        return (
            n_p, d_p,
            np.arange(nF, dtype=np.int64),
            np.zeros(nF, dtype=np.float32),
            np.zeros(nF, dtype=np.float32),
            {"enabled": False, "inlier_frac": round(float(inlier_frac), 4)},
        )
    tol = tol_frac * diag
    tree = cKDTree(c)
    signed = c @ n_p - d_p
    cr = c - 2.0 * signed[:, None] * n_p[None, :]
    nr = normals - 2.0 * (normals @ n_p)[:, None] * n_p[None, :]
    dists, twin = tree.query(cr, k=1)
    ndot = np.sum(nr * normals[twin], axis=1)
    back = np.linalg.norm(c[twin[twin]] - c, axis=1)

    def ramp_down(x, core, end):
        return np.clip((end - x) / max(end - core, 1e-12), 0.0, 1.0)

    w_d = ramp_down(dists, 0.60 * tol, tol)
    w_back = ramp_down(back, 0.90 * tol, 1.60 * tol)
    w_n = np.clip((ndot - normal_lo) / 0.30, 0.0, 1.0)
    if sem_feats is not None:
        sf = sem_feats.astype(np.float32)
        sf = sf / np.maximum(np.linalg.norm(sf, axis=1, keepdims=True), 1e-8)
        sem_cos = np.sum(sf * sf[twin], axis=1)
        w_s = np.clip((sem_cos - sem_lo) / max(sem_hi - sem_lo, 1e-6), 0.0, 1.0)
    else:
        sem_cos = None
        w_s = np.ones(nF, dtype=np.float32)

    w_sym = (w_d * w_back * w_n * w_s).astype(np.float32)
    w_sym[twin == np.arange(nF)] = 0.0

    ok = (dists < tol) & (ndot > normal_lo) & (twin != np.arange(nF))
    if sem_cos is not None:
        ok &= (sem_cos >= sem_lo)
    w_dens = np.where(w_sym > 0, np.clip(w_sym, 0.0, 1.0) ** gamma, 0.0)
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    key = np.sort(e, axis=1)
    order = np.lexsort((key[:, 1], key[:, 0]))
    fid = np.tile(np.arange(nF), 3)[order]
    ks = key[order]
    same = np.all(ks[1:] == ks[:-1], axis=1)
    a_f = fid[:-1][same]
    b_f = fid[1:][same]
    rows = np.concatenate([a_f, b_f])
    cols = np.concatenate([b_f, a_f])
    A = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(nF, nF)).tocsr()
    deg = np.asarray(A.sum(1)).ravel()
    matched = w_dens > 0
    for _ in range(smooth_passes):
        nb_sum = A @ w_dens
        nb_cnt = A @ matched.astype(np.float64)
        fill = (~matched) & ok & (nb_cnt > 0)
        w_new = w_dens.copy()
        w_new[fill] = 0.85 * nb_sum[fill] / nb_cnt[fill]
        sm = matched & (deg > 0)
        w_new[sm] = 0.75 * w_dens[sm] + 0.25 * (nb_sum[sm] / np.maximum(deg[sm], 1.0))
        w_dens = w_new
        matched = w_dens > 0
    w_dens[~ok] = 0.0

    w_field = np.maximum(w_sym, 0.65 * w_dens).astype(np.float32)
    w_field[~ok] = 0.0
    m = w_field > 0.1
    stats = {
        "enabled": True,
        "inlier_frac": round(float(inlier_frac), 4),
        "matched_frac_gt01": round(float(m.mean()), 4),
        "matched_frac_gt05": round(float((w_field > 0.5).mean()), 4),
        "mean_w_sym": round(float(w_field.mean()), 4),
        "plane_normal": [round(float(x), 5) for x in n_p],
        "plane_offset": round(float(d_p), 5),
    }
    return n_p, d_p, twin.astype(np.int64), w_field, w_dens.astype(np.float32), stats
