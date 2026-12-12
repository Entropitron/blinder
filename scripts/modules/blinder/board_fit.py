# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Joint pinhole calibration from a flat, measured XY target."""

from itertools import combinations
import math

import numpy as np

from .reconstruct import _normalize
from .reference_fit import _rodrigues


def _homography(xy, uv):
    plane, world = _normalize(xy)
    pixels, image = _normalize(uv)
    points = np.column_stack((plane, np.ones(len(plane))))
    zeros = np.zeros_like(points)
    equations = np.vstack((np.hstack((points, zeros, -pixels[:, :1] * points)),
                           np.hstack((zeros, points, -pixels[:, 1:] * points))))
    # For the minimal four-point sample we need the ninth *right* vector.
    _, s, vt = np.linalg.svd(equations, full_matrices=len(xy) == 4)
    if s[7] < 1e-8 * s[0]:
        raise ValueError("Degenerate board samples")
    return np.linalg.solve(image, vt[-1].reshape(3, 3)) @ world


def _consensus(xy, pixels, threshold, *, require_majority=True):
    """Deterministic robust initialization, followed by an all-inlier refit."""
    n = len(xy)
    rng = np.random.default_rng(0)
    samples = (combinations(range(n), 4) if math.comb(n, 4) <= 256 else
               (rng.choice(n, size=4, replace=False) for _ in range(256)))
    best = None
    points = np.column_stack((xy, np.ones(n)))
    for sample in samples:
        take = list(sample)
        try:
            h = _homography(xy[take], pixels[take])
        except (ValueError, np.linalg.LinAlgError):
            continue
        uvw = points @ h.T
        if np.any(np.abs(uvw[:, 2]) < 1e-12):
            continue
        error = np.linalg.norm(uvw[:, :2] / uvw[:, 2:] - pixels, axis=1)
        mask = error <= threshold
        score = (int(mask.sum()), -float(np.minimum(error, threshold).sum()))
        if best is None or score > best[0]:
            best = score, mask
            if score[0] == n:
                break
    # A distorted view may only agree with one homography near the principal point.
    # The pinhole path still requires a majority; the lens path can seed from six.
    minimum = max(6, n // 2 + 1) if require_majority else 6
    if best is None or best[0][0] < minimum:
        raise ValueError("No majority of at least six consistent board marks")
    mask = best[1]
    h = _homography(xy[mask], pixels[mask])
    if np.median(points[mask] @ h[2]) < 0:
        h = -h
    return h, mask


def _estimate_focal(h):
    # Pixels have already been centered and divided by the longer image side.
    # Equal lengths and orthogonality of the first two rotation columns
    # give two linear equations in f^2. A front-on view gives neither.
    a, b = h[:, 0], h[:, 1]
    lhs = np.array([2 * a[2] * b[2], a[2]**2 - b[2]**2])
    rhs = np.array([-2 * a[:2] @ b[:2], b[:2] @ b[:2] - a[:2] @ a[:2]])
    if np.linalg.norm(lhs) < .001 * (a @ a + b @ b):
        return None
    f2 = (lhs @ rhs) / (lhs @ lhs)
    return math.sqrt(f2) if f2 > 0 else None


def _pose(h, focal):
    h = h / np.array([[focal], [focal], [1]])
    u, s, vt = np.linalg.svd(h[:, :2], full_matrices=False)
    axes = u @ vt
    return np.column_stack((axes, np.cross(*axes.T))), h[:, 2] / s.mean()


def _evaluate(views, poses, focal):
    # Local SE(3) increments avoid Euler singularities. Use a shared log
    # focal parameter so steps and standard errors are independent of units.
    rows = sum(len(v["xyz"]) for v in views)
    jac = np.zeros((rows, 2, 1 + 6 * len(poses)))
    residual = np.empty((rows, 2))
    offset = 0
    for i, (view, (rotation, translation)) in enumerate(zip(views, poses)):
        rotated = view["xyz"] @ rotation.T
        camera = rotated + translation
        if (camera[:, 2] <= 0).any():
            return None
        scale = focal / camera[:, 2]
        uv = camera[:, :2] * scale[:, None]
        group = slice(offset, offset + len(uv))
        offset += len(uv)
        residual[group] = uv - view["pixels"]
        dx = np.zeros((len(uv), 2, 3))
        dx[:, 0, 0] = dx[:, 1, 1] = scale
        dx[:, :, 2] = -uv / camera[:, 2:]
        k = 1 + 6*i
        jac[group, :, 0] = uv
        jac[group, :, k:k+3] = np.cross(rotated[:, None, :], dx)
        jac[group, :, k+3:k+6] = dx
    return residual, jac.reshape(2 * rows, -1)


def _refine(views, poses, focal):
    damping = .001
    current = _evaluate(views, poses, focal)
    if current is None:
        raise ValueError("Board crosses the fitted camera plane")
    for _ in range(30):
        residual, jac = current
        normal = jac.T @ jac
        delta = np.linalg.solve(normal + damping * np.diag(np.maximum(normal.diagonal(), 1e-10)),
                                -jac.T @ residual.ravel())
        if np.linalg.norm(delta) < 1e-11:
            break
        candidate = [(_rodrigues(step[:3]) @ rot, trans + step[3:])
                     for (rot, trans), step in zip(poses, delta[1:].reshape(-1, 6))]
        trial_focal = focal * math.exp(float(np.clip(delta[0], -1, 1)))
        trial = _evaluate(views, candidate, trial_focal)
        if trial is not None and np.sum(trial[0]**2) < np.sum(residual**2):
            poses, focal, current = candidate, trial_focal, trial
            damping = max(1e-10, damping / 3)
        else:
            damping *= 8
    return poses, focal, current


def _huber(error_px, delta):
    """Sum of Huber losses on Euclidean pixel error. The scale is the inlier threshold."""
    return float(np.where(error_px <= delta, 0.5 * error_px * error_px,
                          delta * (error_px - 0.5 * delta)).sum())


def _orthogonal_fraction(column, others):
    """Fraction of ``column`` that is not in the span of ``others``."""
    scale = np.linalg.norm(column)
    if scale < 1e-15:
        return 0.0
    coef, _, _, _ = np.linalg.lstsq(others, column, rcond=None)
    return float(np.linalg.norm(column - others @ coef) / scale)


def _distortion_blocks(prepared, poses, focal, k1, k2, length):
    """Normalized geometric residuals and derivatives for one shared radial lens.

    Residuals are distorted-pixel error divided by the longer image side. The
    Huber weight is still decided in pixels, so ``threshold_px`` keeps its meaning.
    """
    blocks = []
    for view, (rotation, translation) in zip(prepared, poses):
        rotated = view["all"] @ rotation.T
        camera = rotated + translation
        depth = camera[:, 2]
        if np.any(depth <= 1e-8):
            return None
        x, y = camera[:, 0] / depth, camera[:, 1] / depth
        r2 = x * x + y * y
        r4 = r2 * r2
        radial = 1.0 + k1 * r2 + k2 * r4
        ideal = focal * np.column_stack((x, y))
        predicted = ideal * radial[:, None]
        count = len(predicted)
        jac_point = np.zeros((count, 2, 3))
        jac_point[:, 0, 0] = jac_point[:, 1, 1] = focal / depth
        jac_point[:, 0, 2] = -ideal[:, 0] / depth
        jac_point[:, 1, 2] = -ideal[:, 1] / depth
        radial_slope = k1 + 2.0 * k2 * r2
        radial_point = radial_slope[:, None] * np.column_stack((2 * x / depth, 2 * y / depth, -2 * r2 / depth))
        jac_camera = radial[:, None, None] * jac_point + ideal[:, :, None] * radial_point[:, None, :]
        blocks.append({
            "residual": (predicted - view["observed"]) / length,
            "error_px": np.linalg.norm(predicted - view["observed"], axis=1),
            "radius": np.sqrt(r2),
            "j_f": predicted / length,
            "j_k1": ideal * r2[:, None] / length,
            "j_k2": ideal * r4[:, None] / length,
            "j_pose": np.concatenate((np.cross(rotated[:, None, :], jac_camera), jac_camera), axis=2) / length,
        })
    return blocks


def _stack_lens(blocks, *, use_k2):
    residual = np.concatenate([block["residual"] for block in blocks])
    error_px = np.concatenate([block["error_px"] for block in blocks])
    radius = np.concatenate([block["radius"] for block in blocks])
    counts = [len(block["error_px"]) for block in blocks]

    def column(key):
        return np.concatenate([block[key] for block in blocks]).reshape(-1, 1)

    columns = [column("j_f"), column("j_k1")]
    if use_k2:
        columns.append(column("j_k2"))
    pose = np.zeros((sum(counts) * 2, 6 * len(blocks)))
    row = 0
    for index, block in enumerate(blocks):
        span = counts[index] * 2
        pose[row:row + span, index * 6:(index + 1) * 6] = block["j_pose"].reshape(span, 6)
        row += span
    return residual, error_px, radius, np.hstack(columns + [pose]), counts


def _refine_lens(prepared, poses, focal, length, threshold_px, *, use_k2, k1=0.0, k2=0.0):
    damping = 0.001
    blocks = _distortion_blocks(prepared, poses, focal, k1, k2, length)
    if blocks is None:
        raise ValueError("Board crosses the fitted camera plane")
    cost = _huber(np.concatenate([block["error_px"] for block in blocks]), threshold_px)
    for _ in range(40):
        residual, error_px, _, jac, _ = _stack_lens(blocks, use_k2=use_k2)
        weight = np.ones(error_px.shape)
        heavy = error_px > threshold_px
        weight[heavy] = threshold_px / np.maximum(error_px[heavy], 1e-12)
        scale = np.repeat(np.sqrt(weight), 2)
        weighted = jac * scale[:, None]
        normal = weighted.T @ weighted
        step = np.linalg.solve(
            normal + damping * np.diag(np.maximum(normal.diagonal(), 1e-12)),
            -weighted.T @ (residual.reshape(-1) * scale))
        if np.linalg.norm(step) < 1e-12:
            break
        pose_step = step[3:] if use_k2 else step[2:]
        candidate = [(_rodrigues(delta[:3]) @ rotation, translation + delta[3:])
                     for (rotation, translation), delta in zip(poses, pose_step.reshape(-1, 6))]
        trial_focal = focal * math.exp(float(np.clip(step[0], -0.5, 0.5)))
        trial_k1 = k1 + float(np.clip(step[1], -0.5, 0.5))
        trial_k2 = k2 + float(np.clip(step[2], -0.5, 0.5)) if use_k2 else 0.0
        trial = _distortion_blocks(prepared, candidate, trial_focal, trial_k1, trial_k2, length)
        if trial is None:
            damping *= 8
            continue
        trial_cost = _huber(np.concatenate([block["error_px"] for block in trial]), threshold_px)
        if trial_cost < cost:
            poses, focal, k1, k2 = candidate, trial_focal, trial_k1, trial_k2
            blocks, cost = trial, trial_cost
            damping = max(1e-12, damping / 3)
        else:
            damping *= 8
            if damping > 1e8:
                break
    residual, error_px, radius, jac, counts = _stack_lens(blocks, use_k2=True)
    return poses, focal, k1, k2, error_px, radius, jac, counts


def _covariance(jac_px, sigma_px):
    _, singular, vt = np.linalg.svd(jac_px, full_matrices=False)
    if singular.size == 0 or singular[-1] < 1e-10 * singular[0]:
        raise ValueError("Degenerate camera fit; use more oblique views")
    covariance = (vt.T * (sigma_px / singular) ** 2) @ vt
    return covariance, singular


def _reject_folded_lens(focal, center, resolution, k1, k2):
    from .lens import _map_pixels, _reject_warp

    width, height = int(resolution[0]), int(resolution[1])
    cols = np.linspace(0.5, width - 0.5, 32)
    rows = np.linspace(0.5, height - 0.5, 24)
    uu, vv = np.meshgrid(cols, rows)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        mapped = _map_pixels(uu, vv, (float(focal), float(focal), float(center[0]), float(center[1]), 0.0),
                             (float(k1), float(k2), 0.0, 0.0, 0.0))
        _reject_warp(*mapped)


def _inlier_counts(error_px, counts, threshold_px):
    """Hits per view. A retained view needs at least six inliers and a strict majority."""
    stats = []
    start = 0
    for count in counts:
        hits = int(np.count_nonzero(error_px[start:start + count] <= threshold_px))
        stats.append((hits, count))
        start += count
    return stats


def _weak_views(stats):
    return [index for index, (hits, count) in enumerate(stats) if hits < 6 or hits * 2 <= count]


def _k1_jacobian(rows):
    """[log-focal, k1, poses]. Slice off k2; do not mix a row mask with a column list."""
    return np.concatenate((rows[:, :2], rows[:, 3:]), axis=1)


def _warp_rejected(focal, center, resolution, k1, k2):
    try:
        _reject_folded_lens(focal, center, resolution, k1, k2)
    except ValueError as exc:
        text = str(exc)
        if "Folded" in text or "Grossly" in text or "Nonfinite" in text:
            return True
        raise
    return False


def _promote_k2(prepared, poses, focal, k1, length, threshold_px, sigma_px, center, resolution):
    """Fit k2 beside the saved k1 solution. Return None unless every check passes."""
    trial_poses, trial_focal, trial_k1, trial_k2, trial_error, trial_radius, trial_jac, trial_counts = _refine_lens(
        prepared, poses, focal, length, threshold_px, use_k2=True, k1=k1)
    if not math.isfinite(trial_k2) or not math.isfinite(trial_k1) or not math.isfinite(trial_focal):
        return None
    if _weak_views(_inlier_counts(trial_error, trial_counts, threshold_px)):
        return None
    trial_inliers = trial_error <= threshold_px
    if int(trial_inliers.sum()) < 12:
        return None
    rows = trial_jac[np.repeat(trial_inliers, 2)]
    if _orthogonal_fraction(rows[:, 2], np.delete(rows, 2, axis=1)) < 0.10:
        return None
    try:
        covariance, _ = _covariance(rows * length, sigma_px)
    except ValueError:
        return None
    sigma_k1 = float(math.sqrt(covariance[1, 1]))
    sigma_k2 = float(math.sqrt(covariance[2, 2]))
    if sigma_k2 > 0.20 or sigma_k1 > 0.15:
        return None
    if _warp_rejected(trial_focal, center, resolution, trial_k1, trial_k2):
        return None
    return (trial_poses, trial_focal, trial_k1, trial_k2, trial_error, trial_radius, trial_jac,
            trial_counts, trial_inliers, covariance, sigma_k1, sigma_k2)


def _fit_shared_lens(prepared, rejected, resolution, center, threshold_px, sigma_px):
    """Robust shared k1, promoting k2 only when it is not a rewrite of k1 and pose."""
    length = float(max(resolution))
    while len(prepared) >= 2:
        estimates = [view["estimate"] for view in prepared if view["estimate"] is not None]
        if not estimates:
            raise ValueError("Unknown focal length: tilt the board relative to the camera")
        seed = float(np.median(estimates))
        poses = [_pose(view["h"], seed) for view in prepared]
        poses, focal, k1, _, error_px, radius, jac, counts = _refine_lens(
            prepared, poses, seed * length, length, threshold_px, use_k2=False)
        stats = _inlier_counts(error_px, counts, threshold_px)
        weak = _weak_views(stats)
        if weak:
            if len(prepared) == 2:
                raise ValueError("Views disagree: no unambiguous shared lens")
            worst = min(weak, key=lambda index: (stats[index][0], stats[index][0] / stats[index][1]))
            dropped = prepared.pop(worst)
            rejected[dropped["name"]] = "Inconsistent with the shared lens"
            continue
        inliers = error_px <= threshold_px
        if int(inliers.sum()) < 12:
            raise ValueError("Shared k1 is not identifiable from these views")
        rows = jac[np.repeat(inliers, 2)]
        k1_fraction = _orthogonal_fraction(rows[:, 1], np.hstack((rows[:, :1], rows[:, 3:])))
        if k1_fraction < 0.10:
            raise ValueError("Shared k1 is not identifiable from these views")
        if np.percentile(radius[inliers], 90) < 0.18:
            raise ValueError("Lens coverage is too central; spread marks across the field")
        covariance, _ = _covariance(_k1_jacobian(rows) * length, sigma_px)
        sigma_k1 = float(math.sqrt(covariance[1, 1]))
        if sigma_k1 > 0.15:
            raise ValueError("Shared k1 is weakly constrained; use a wider field and more oblique views")
        # This k1 solution stays in place. A failed k2 attempt must not replace it.
        k2 = 0.0
        k2_estimated = False
        sigma_k2 = None
        if _orthogonal_fraction(rows[:, 2], np.delete(rows, 2, axis=1)) >= 0.12:
            promoted = _promote_k2(
                prepared, poses, focal, k1, length, threshold_px, sigma_px, center, resolution)
            if promoted is not None:
                (poses, focal, k1, k2, error_px, radius, jac, counts, inliers, covariance,
                 sigma_k1, sigma_k2) = promoted
                k2_estimated = True
        _reject_folded_lens(focal, center, resolution, k1, k2)
        if not (math.isfinite(focal) and math.isfinite(k1) and math.isfinite(k2)):
            raise ValueError("Nonfinite lens warp")
        break
    else:
        raise ValueError("Need at least two consistent board views")

    relative_sigma = math.sqrt(covariance[0, 0])
    if relative_sigma > 0.25:
        raise ValueError("Focal length is weakly constrained; use more oblique or wider board views")
    intrinsic = np.array([[focal, 0.0, center[0]], [0.0, focal, center[1]], [0.0, 0.0, 1.0]])
    pose_base = 3 if k2_estimated else 2
    records = []
    start = 0
    for index, view in enumerate(prepared):
        count = counts[index]
        rotation, translation = poses[index]
        chosen = inliers[start:start + count]
        slot = pose_base + index * 6
        records.append({
            "name": view["name"],
            "projection": (intrinsic @ np.column_stack((rotation, translation))).tolist(),
            "rotation": rotation.tolist(),
            "translation": translation.tolist(),
            "center": (-rotation.T @ translation).tolist(),
            "rms_px": float(np.sqrt(np.mean(error_px[start:start + count][chosen] ** 2))),
            "errors_px": error_px[start:start + count].tolist(),
            "rejected_indices": np.flatnonzero(~chosen).tolist(),
            "sigma_translation": np.sqrt(covariance.diagonal()[slot + 3:slot + 6]).tolist(),
            "sigma_rotation_rad": np.sqrt(covariance.diagonal()[slot:slot + 3]).tolist(),
        })
        start += count
    lens = {
        "k2_estimated": k2_estimated,
        "sigma_k1": sigma_k1,
        "max_normalized_radius": float(radius[inliers].max()),
        "k1_identifiability": k1_fraction,
    }
    if sigma_k2 is not None and k2_estimated:
        lens["sigma_k2"] = sigma_k2
    return {
        "views": records,
        "rejected_views": rejected,
        "focal_px": float(focal),
        "sigma_focal_px": float(focal * relative_sigma),
        "principal_px": center.tolist(),
        "rms_px": float(np.sqrt(np.mean(error_px[inliers] ** 2))),
        "intrinsics": {"fx": float(focal), "fy": float(focal), "cx": float(center[0]),
                       "cy": float(center[1]), "skew": 0.0},
        "distortion": {"k1": float(k1), "k2": float(k2), "p1": 0.0, "p2": 0.0, "k3": 0.0},
        "lens": lens,
        "limitations": "Square pixels and a centered principal point. Shared Brown-Conrady k1"
                       + (" and k2" if k2_estimated else " (k2 was not identifiable)")
                       + ", with tangential terms and k3 fixed at zero. "
                       "Intrinsics and distortion match blinder_undistort_reference. "
                       "Projections are the ideal pinhole before distortion. "
                       "XY target defines z=0 and scene units. "
                       "Uncertainty uses inliers and assumes exact marks and independent pixel noise.",
    }


def fit_board(views, resolution, *, threshold_px=2.0, sigma_px=.5, estimate_distortion=False):
    """Use measured board coordinates directly; distances are in caller units."""
    if not isinstance(estimate_distortion, bool):
        raise ValueError("estimate_distortion must be a boolean")
    if not 2 <= len(views) <= 16 or not (threshold_px > 0 and sigma_px > 0):
        raise ValueError("Expected 2–16 views and positive noise and threshold")
    if len({v["name"] for v in views}) != len(views):
        raise ValueError("Camera names must be unique")
    center = np.asarray(resolution, dtype=float) / 2
    length = max(resolution)
    if not min(resolution) > 0:
        raise ValueError("Expected positive image dimensions")
    prepared, rejected = [], {}
    for view in views:
        name = view["name"]
        xy = np.asarray(view["board_xy"], dtype=float)
        pixels = np.asarray(view["pixels"], dtype=float) - center
        if (xy.shape != pixels.shape or not 6 <= len(xy) <= 512 or not np.isfinite(xy).all()
                or not np.isfinite(pixels).all() or len(np.unique(xy, axis=0)) != len(xy)):
            raise ValueError(f"{name}: need 6–512 distinct XY marks and matching pixels")
        try:
            h, mask = _consensus(xy, pixels / length, threshold_px / length,
                                 require_majority=not estimate_distortion)
        except ValueError as exc:
            rejected[name] = str(exc)
            continue
        prepared.append({"name": name, "all": np.column_stack((xy, np.zeros(len(xy)))),
                         "observed": pixels, "mask": mask, "h": h, "estimate": _estimate_focal(h)})

    if estimate_distortion:
        return _fit_shared_lens(prepared, rejected, resolution, center, threshold_px, sigma_px)

    # Discard incompatible cameras before they can bias the shared lens.
    while len(prepared) >= 2:
        estimates = [v["estimate"] for v in prepared if v["estimate"] is not None]
        if not estimates:
            raise ValueError("Unknown focal length: tilt the board relative to the camera")
        seed = float(np.median(estimates))
        poses = [_pose(v["h"], seed) for v in prepared]
        focal = seed * length
        for v in prepared:
            v["xyz"] = v["all"][v["mask"]]
            v["pixels"] = v["observed"][v["mask"]]
        poses, focal, (residual, jac) = _refine(prepared, poses, focal)
        errors = []
        for v, (rotation, translation) in zip(prepared, poses):
            xyz = v["all"] @ rotation.T + translation
            err = np.linalg.norm(focal * xyz[:, :2] / xyz[:, 2:] - v["observed"], axis=1)
            v["errors"] = err
            errors.append(np.sqrt(np.mean(err[v["mask"]]**2)))
        if max(errors) <= threshold_px:
            break
        if len(prepared) == 2 or np.isclose(*sorted(errors)[-2:]):
            raise ValueError("Views disagree: no unambiguous shared lens")
        worst = prepared.pop(int(np.argmax(errors)))
        rejected[worst["name"]] = "Inconsistent with shared focal length or board correspondences"
    else:
        raise ValueError("Need at least two consistent board views")

    # Reject convergence at the affine limit rather than report a precise
    # but arbitrary camera distance for a stack of fronto-parallel images.
    _, singular, vt = np.linalg.svd(jac, full_matrices=False)
    if singular[-1] < 1e-10 * singular[0]:
        raise ValueError("Degenerate camera fit; use more oblique views")
    covariance = (vt.T * (sigma_px / singular)**2) @ vt
    relative_sigma = math.sqrt(covariance[0, 0])
    if relative_sigma > .25:
        raise ValueError("Focal length is weakly constrained; use more oblique or wider board views")
    intrinsic = np.array([[focal, 0, center[0]], [0, focal, center[1]], [0, 0, 1]])
    records = []
    for i, (v, (rot, trans)) in enumerate(zip(prepared, poses)):
        k = 1 + i*6
        records.append({
            "name": v["name"], "projection": (intrinsic @ np.column_stack((rot, trans))).tolist(),
            "rotation": rot.tolist(), "translation": trans.tolist(), "center": (-rot.T @ trans).tolist(),
            "rms_px": float(errors[i]), "errors_px": v["errors"].tolist(),
            "rejected_indices": np.flatnonzero(~v["mask"]).tolist(),
            "sigma_translation": np.sqrt(covariance.diagonal()[k+3:k+6]).tolist(),
            "sigma_rotation_rad": np.sqrt(covariance.diagonal()[k:k+3]).tolist(),
        })
    return {
        "views": records, "rejected_views": rejected, "focal_px": focal,
        "sigma_focal_px": float(focal * relative_sigma), "principal_px": center.tolist(),
        "rms_px": float(np.sqrt(np.mean(np.sum(residual**2, axis=1)))),
        "limitations": "Square pixels, centered lens, no distortion, one focal length. XY target defines "
                       "z=0 and scene units. Linearized uncertainty assumes exact marks and independent pixel noise.",
    }
