# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Robust triangulation of named observations from calibrated cameras."""

from itertools import combinations

import numpy as np


def _residuals(point, cameras, pixels):
    uvw = cameras[:, :, :3] @ point + cameras[:, :, 3]
    depth = uvw[:, 2]
    visible = depth > 0
    divisor = np.where(visible, depth, 1)
    uv = uvw[:, :2] / divisor[:, None]
    jac = (cameras[:, :2, :3] - uv[:, :, None] * cameras[:, 2:, :3]) / divisor[:, None, None]
    return uv - pixels, jac, visible


def _seed(cameras, pixels):
    # Cross-multiply each pixel equation with its depth, then normalize
    # independently so arbitrary homogeneous camera scales cancel out.
    rows = (cameras[:, :2] - pixels[:, :, None] * cameras[:, 2:]).reshape(-1, 4)
    lengths = np.linalg.norm(rows[:, :3], axis=1)
    if not np.all(lengths > 0):
        return None
    rows /= lengths[:, None]
    point, _, rank, _ = np.linalg.lstsq(rows[:, :3], -rows[:, 3], rcond=1e-9)
    return point if rank == 3 else None


def _fit(cameras, pixels, noise, threshold):
    """Test all pairs for small view sets, then minimize inlier pixel error."""
    if len(cameras) < 2:
        return {"reason": "need_two_views"}
    candidates = {}
    for pair in combinations(range(len(cameras)), 2):
        point = _seed(cameras[list(pair)], pixels[list(pair)])
        if point is None:
            continue
        delta, _, front = _residuals(point, cameras, pixels)
        errors = np.linalg.norm(delta, axis=1)
        group = tuple(np.flatnonzero(front & (errors <= threshold)))
        if len(group) > len(cameras) // 2:
            candidates[group] = len(group)
    if not candidates:
        return {"reason": "no_consensus_or_degenerate_rays"}
    best = max(candidates.values())
    groups = [list(group) for group in candidates if len(group) == best]
    if len(groups) != 1:
        return {"reason": "ambiguous_consensus"}

    indices = groups[0]
    used = cameras[indices]
    observed = pixels[indices]
    point = _seed(used, observed)
    if point is None:
        return {"reason": "degenerate_rays"}
    for _ in range(12):
        delta, jac, front = _residuals(point, used, observed)
        if not front.all():
            return {"reason": "behind_camera"}
        step, _, rank, _ = np.linalg.lstsq(jac.reshape(-1, 3), -delta.ravel(), rcond=1e-9)
        if rank < 3:
            return {"reason": "degenerate_rays"}
        point += step
        if np.linalg.norm(step) < 1e-12 * max(1, np.linalg.norm(point)):
            break
    delta, jac, front = _residuals(point, cameras, pixels)
    errors = np.linalg.norm(delta, axis=1)
    inliers = front & (errors <= threshold)
    if not np.array_equal(np.flatnonzero(inliers), indices):
        return {"reason": "unstable_consensus"}
    # Propagate independent, isotropic pixel noise through the fitted
    # pinhole projection. Unknown camera calibration errors are not included.
    _, singular, vt = np.linalg.svd(jac[indices].reshape(-1, 3), full_matrices=False)
    if singular[-1] <= singular[0] * 1e-9:
        return {"reason": "degenerate_rays"}
    covariance = (vt.T * (noise / singular)**2) @ vt
    return {
        "xyz": point.tolist(),
        "covariance": covariance.tolist(),
        "sigma_xyz": np.sqrt(np.diag(covariance)).tolist(),
        "rms_px": float(np.sqrt(np.mean(errors[inliers]**2))),
        "observations": [
            {"error_px": float(error) if visible else None, "inlier": bool(accepted)}
            for error, visible, accepted in zip(errors, front, inliers)
        ],
    }


def triangulate(views, *, sigma_px=1.0, threshold_px=3.0, measurement=None):
    """Solve a sparse set of landmark tracks without mutating the live scene."""
    if not 2 <= len(views) <= 16 or not 0 < sigma_px or not 0 < threshold_px:
        raise ValueError("Supply 2–16 views, positive sigma_px and positive threshold_px")
    cameras = np.asarray([v["projection"] for v in views], dtype=float)
    if (cameras.shape != (len(views), 3, 4) or not np.isfinite(cameras).all()
            or np.any(np.linalg.matrix_rank(cameras) < 3)):
        raise ValueError("Expected full-rank 3x4 camera projections")
    labels = [v["name"] for v in views]
    if len(set(labels)) != len(labels):
        raise ValueError("Camera names must be unique")
    names = sorted({name for v in views for name in v["pixels"]})
    if not 1 <= len(names) <= 128 or not all(names):
        raise ValueError("Expected 1–128 nonempty landmark names")
    points, unresolved = {}, {}
    for name in names:
        indices = [i for i, v in enumerate(views) if name in v["pixels"]]
        pixels = np.asarray([views[i]["pixels"][name] for i in indices], dtype=float)
        result = _fit(cameras[indices], pixels, sigma_px, threshold_px)
        if "reason" in result:
            unresolved[name] = result["reason"]
            continue
        result["observations"] = {labels[i]: obs for i, obs in zip(indices, result["observations"])}
        points[name] = result
    scale = None
    if measurement is not None:
        a, b = measurement["between"]
        if a == b or a not in points or b not in points:
            raise ValueError("Scale requires two distinct resolved landmarks")
        diff = np.subtract(points[a]["xyz"], points[b]["xyz"])
        length = np.linalg.norm(diff)
        if not length > 0 or measurement["meters"] <= 0:
            raise ValueError("Scale requires a nonzero baseline and positive meters")
        direction = diff / length
        covariance = np.add(points[a]["covariance"], points[b]["covariance"])
        variance = direction @ covariance @ direction
        factor = measurement["meters"] / length
        relative = np.hypot(np.sqrt(max(0, variance)) / length,
                            measurement.get("sigma_meters", 0) / measurement["meters"])
        scale = {"meters_per_unit": float(factor), "sigma_meters_per_unit": float(factor * relative)}
    return {
        "points": points, "unresolved": unresolved, "scale": scale, "sigma_px": sigma_px,
        "limitations": "XYZ and covariance use the original camera coordinates. Scale is unknown without a "
                       "measurement. Linearized uncertainty assumes fixed cameras and independent pixel errors.",
    }
