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


def _consensus(xy, pixels, threshold):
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
    if best is None or best[0][0] < max(6, n // 2 + 1):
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


def fit_board(views, resolution, *, threshold_px=2.0, sigma_px=.5):
    """Use measured board coordinates directly; distances are in caller units."""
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
            h, mask = _consensus(xy, pixels / length, threshold_px / length)
        except ValueError as exc:
            rejected[name] = str(exc)
            continue
        prepared.append({"name": name, "all": np.column_stack((xy, np.zeros(len(xy)))),
                         "observed": pixels, "mask": mask, "h": h, "estimate": _estimate_focal(h)})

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
