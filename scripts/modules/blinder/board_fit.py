# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared lens calibration and fixed-lens poses from a flat, measured XY target."""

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


def _evaluate(views, poses, focal, radial, offset):
    """Pixel residuals and derivatives for [log f, radial, principal offset, local SE(3) poses]."""
    rows = sum(len(v["xyz"]) for v in views)
    params = 1 + len(radial) + len(offset)
    jac = np.zeros((rows, 2, params + 6 * len(poses)))
    residual = np.empty((rows, 2))
    radius = np.zeros(rows)
    start = 0
    for i, (view, (rotation, translation)) in enumerate(zip(views, poses)):
        rotated = view["xyz"] @ rotation.T
        camera = rotated + translation
        depth = camera[:, 2]
        if (depth <= 0).any():
            return None
        scale = focal / depth
        uv = camera[:, :2] * scale[:, None]
        group = slice(start, start + len(uv))
        start += len(uv)
        dx = np.zeros((len(uv), 2, 3))
        dx[:, 0, 0] = dx[:, 1, 1] = scale
        dx[:, :, 2] = -uv / depth[:, None]
        if len(radial):
            ray = uv / focal
            r2 = (ray * ray).sum(axis=1)
            radius[group] = np.sqrt(r2)
            k1, k2 = radial[0], radial[1] if len(radial) == 2 else 0.
            gain = 1 + r2 * (k1 + k2 * r2)
            slope = 2 * (k1 + 2 * k2 * r2) / depth
            dg = np.column_stack((ray, -r2)) * slope[:, None]
            dx = dx * gain[:, None, None] + uv[:, :, None] * dg[:, None, :]
            jac[group, :, 1] = uv * r2[:, None]
            if len(radial) == 2:
                jac[group, :, 2] = uv * (r2*r2)[:, None]
            uv *= gain[:, None]
        jac[group, :, 0] = uv
        if len(offset):
            jac[group, :, params - 2:params] = np.eye(2)
            uv += offset
        residual[group] = uv - view["pixels"]
        k = params + 6*i
        jac[group, :, k:k+3] = np.cross(rotated[:, None, :], dx)
        jac[group, :, k+3:k+6] = dx
    return residual, jac.reshape(2 * rows, -1), radius


def _refine(views, poses, focal, *, radial=(), offset=(), threshold=None):
    """Damped least squares. Only the lens path fits all marks with a robust loss."""
    radial, offset = np.asarray(radial, float), np.asarray(offset, float)
    params = 1 + len(radial) + len(offset)

    def cost(residual):
        if threshold is None:
            return np.sum(residual**2)
        err = np.linalg.norm(residual, axis=1)
        return np.where(err <= threshold, err**2, threshold * (2 * err - threshold)).sum()

    damping = .001
    current = _evaluate(views, poses, focal, radial, offset)
    if current is None:
        raise ValueError("Board crosses the fitted camera plane")
    for _ in range(40):
        residual, jac, _ = current
        if threshold is not None:
            err = np.linalg.norm(residual, axis=1)
            weight = np.sqrt(threshold / np.maximum(threshold, err))
            residual = residual * weight[:, None]
            jac = jac * np.repeat(weight, 2)[:, None]
        normal = jac.T @ jac
        step = np.linalg.solve(normal + damping * np.diag(np.maximum(normal.diagonal(), 1e-10)),
                               -jac.T @ residual.ravel())
        if np.linalg.norm(step) < 1e-11:
            break
        candidate = [(_rodrigues(d[:3]) @ rot, trans + d[3:])
                     for (rot, trans), d in zip(poses, step[params:].reshape(-1, 6))]
        trial_focal = focal * math.exp(float(np.clip(step[0], -1, 1)))
        trial_radial = radial + np.clip(step[1:1+len(radial)], -.5, .5)
        trial_offset = offset + step[1+len(radial):params]
        trial = _evaluate(views, candidate, trial_focal, trial_radial, trial_offset)
        if trial is not None and cost(trial[0]) < cost(current[0]):
            poses, focal, radial, offset = candidate, trial_focal, trial_radial, trial_offset
            current = trial
            damping = max(1e-10, damping / 3)
        else:
            damping *= 8
    return poses, focal, radial, offset, current


def _parameter_sigma(jac, sigma_px):
    # Reject convergence at the affine limit rather than report a precise
    # but arbitrary camera distance for a stack of fronto-parallel images.
    _, singular, vt = np.linalg.svd(jac, full_matrices=False)
    if len(singular) < jac.shape[1] or singular[-1] <= 1e-10 * singular[0]:
        raise ValueError("Degenerate camera fit; use more oblique views")
    return np.linalg.norm(vt.T * (sigma_px / singular), axis=1)


def _uncertainty(jac, sigma_px):
    sigma = _parameter_sigma(jac, sigma_px)
    if sigma[0] > .25:
        raise ValueError("Focal length is weakly constrained; use more oblique or wider board views")
    return sigma


def _check_radial(focal, center, resolution, radial):
    """Check the continuous image, including extrema between pixel centers."""
    from .lens import _MIN_SINGULAR, _MAX_SINGULAR

    if not np.all((center > 0) & (center < resolution)):
        raise ValueError("Principal point outside image")
    corner = np.maximum(center, resolution - center) - .5
    limit = (corner @ corner) / focal**2
    k1, k2 = radial[0], radial[1] if len(radial) == 2 else 0.
    # Tangential and radial scale are quadratics in squared radius.
    for linear, quadratic in ((k1, k2), (3*k1, 5*k2)):
        radii = [0., limit]
        if quadratic and 0 < -linear / (2 * quadratic) < limit:
            radii.append(-linear / (2 * quadratic))
        for r2 in radii:
            scale = 1 + r2 * (linear + r2 * quadratic)
            if scale <= 0:
                raise ValueError("Folded lens warp")
            if not _MIN_SINGULAR <= scale <= _MAX_SINGULAR:
                raise ValueError("Grossly invalid lens warp")


def _lens_quality(fit, views, threshold, sigma_px):
    poses, focal, radial, offset, (residual, jac, radius) = fit
    error = np.linalg.norm(residual, axis=1)
    inliers = error <= threshold
    errors = np.split(error, np.cumsum([len(v["xyz"]) for v in views])[:-1])
    fractions = [np.mean(e <= threshold) if (e <= threshold).sum() >= 6 else 0. for e in errors]
    if min(fractions) <= .5:
        return int(np.argmin(fractions)), None
    rows = jac[np.repeat(inliers, 2)]
    if np.percentile(radius[inliers], 90) < .18:
        raise ValueError("Lens coverage is too central; spread marks across the field")
    sigma = _uncertainty(rows, sigma_px)
    # A radial term can be almost indistinguishable from changing focal length
    # and poses. Measure how much of its derivative is independent of those.
    column = rows[:, len(radial)]
    others = np.delete(rows, len(radial), axis=1)
    coeff = np.linalg.lstsq(others, column, rcond=None)[0]
    independent = np.linalg.norm(column - others @ coeff) / np.linalg.norm(column)
    if independent < .10 or sigma[1] > .15 or (len(radial) == 2 and sigma[2] > .20):
        raise ValueError("Radial coefficients are weakly constrained; use more varied views")
    return None, (errors, sigma, float(independent), float(radius[inliers].max()))


def _fit_lens(views, poses, focal, center, resolution, threshold, sigma_px, free_center):
    if free_center and len(views) < 3:
        raise ValueError("Use at least three oblique views to estimate the principal point")
    for v in views:
        v["xyz"], v["pixels"] = v["all"], v["observed"]
    fit = _refine(views, poses, focal, radial=[0.], offset=[0., 0.] if free_center else (), threshold=threshold)
    weak, quality = _lens_quality(fit, views, threshold, sigma_px)
    if weak is not None:
        return weak, None
    # Keep the entire simpler solution unless k2 is independently constrained.
    poses, focal, (k1,), offset, _ = fit
    k1_fraction = quality[2]
    try:
        trial = _refine(views, poses, focal, radial=[k1, 0.], offset=offset, threshold=threshold)
        weak, promoted = _lens_quality(trial, views, threshold, sigma_px)
        if weak is None and (not free_center or max(promoted[1][3:5]) <= .05 * min(resolution)):
            _check_radial(trial[1], center + trial[3] if free_center else center, resolution, trial[2])
            fit, quality = trial, promoted
    except (ValueError, np.linalg.LinAlgError):
        pass
    poses, focal, radial, offset, _ = fit
    errors, sigma, _, radius = quality
    n = 1 + len(radial)
    lens = {"k2_estimated": len(radial) == 2, "sigma_k1": float(sigma[1]),
            "k1_identifiability": k1_fraction, "max_normalized_radius": radius}
    if len(radial) == 2:
        lens["sigma_k2"] = float(sigma[2])
    if free_center:
        center = center + offset
        if max(sigma[n:n+2]) > .05 * min(resolution):
            raise ValueError("Principal point is weakly constrained; use more varied board positions")
        lens["sigma_principal_px"] = sigma[n:n+2].tolist()
    _check_radial(focal, center, resolution, radial)
    for view, values in zip(views, errors):
        view["errors"], view["mask"] = values, values <= threshold
    result = _result(views, poses, focal, center, sigma)
    result.update({
        "intrinsics": {"fx": focal, "fy": focal, "cx": float(center[0]), "cy": float(center[1]), "skew": 0.},
        "distortion": {"k1": float(radial[0]), "k2": float(radial[1]) if len(radial) == 2 else 0.,
                       "p1": 0., "p2": 0., "k3": 0.},
        "lens": lens,
        "limitations": "Square pixels, one shared lens and " + ("estimated" if free_center else "centered")
                       + " principal point. "
                       + ("k2 was not identifiable or failed warp checks; fixed at zero. " if len(radial) == 1 else "")
                       + "Tangential terms and k3 fixed at zero. Projections are ideal "
                       "pinhole matrices; undistort images before using them. XY board defines units and z=0. "
                       "Linearized inlier uncertainties assume exact marks and independent pixel noise.",
    })
    return None, result


def _result(views, poses, focal, center, sigma):
    intrinsic = np.array([[focal, 0, center[0]], [0, focal, center[1]], [0, 0, 1]])
    records = []
    errors = []
    for v, (rot, trans), std in zip(views, poses, sigma[-6*len(views):].reshape(-1, 6)):
        valid = v["errors"][v["mask"]]
        errors.extend(valid)
        records.append({
            "name": v["name"], "projection": (intrinsic @ np.column_stack((rot, trans))).tolist(),
            "rotation": rot.tolist(), "translation": trans.tolist(), "center": (-rot.T @ trans).tolist(),
            "rms_px": float(np.sqrt(np.mean(valid**2))), "errors_px": v["errors"].tolist(),
            "rejected_indices": np.flatnonzero(~v["mask"]).tolist(),
            "sigma_translation": std[3:].tolist(), "sigma_rotation_rad": std[:3].tolist(),
        })
    return {"views": records, "focal_px": float(focal), "sigma_focal_px": float(focal * sigma[0]),
            "principal_px": center.tolist(), "rms_px": float(np.sqrt(np.mean(np.square(errors))))}


def _marks(view):
    xy = np.asarray(view["board_xy"], dtype=float)
    pixels = np.asarray(view["pixels"], dtype=float)
    if (xy.shape != pixels.shape or xy.ndim != 2 or xy.shape[1] != 2 or not 6 <= len(xy) <= 512
            or not np.isfinite(xy).all() or not np.isfinite(pixels).all() or len(np.unique(xy, axis=0)) != len(xy)):
        raise ValueError(f"{view['name']}: need 6–512 distinct XY marks and matching pixels")
    return xy, pixels


def _pose_quality(xyz, rotation, translation, camera, coeff, residual, sigma_px):
    """Separate residual radial structure from directions explainable by a pose change."""
    from .lens import _warp_jacobian

    fx, fy, cx, cy, skew = camera
    rotated = xyz @ rotation.T
    points = rotated + translation
    ray = points[:, :2] / points[:, 2:]
    linear = np.array([[fx, skew], [0., fy]])
    uv = ray @ linear.T
    dx = np.empty((len(points), 2, 3))
    dx[:, :, :2] = linear
    dx[:, :, 2] = -uv
    dx /= points[:, 2:, None]
    if coeff is not None:
        _, _, a, b, c, d = _warp_jacobian(*(uv + [cx, cy]).T, camera, coeff)
        dx = np.column_stack((a, b, c, d)).reshape(-1, 2, 2) @ dx
    jac = np.concatenate((np.cross(rotated[:, None, :], dx), dx), axis=2).reshape(-1, 6)
    sigma = _parameter_sigma(jac, sigma_px)
    # d(pixel)/d(k1) at the fitted pose. Do not silently refit a supplied lens.
    radial = (uv * np.sum(ray**2, axis=1, keepdims=True)).ravel()
    independent = radial - jac @ np.linalg.lstsq(jac, radial, rcond=None)[0]
    length = np.linalg.norm(independent)
    signal = abs(independent @ residual.ravel()) / length if length > 1e-8 else 0.
    warnings = []
    if signal > 4 * sigma_px and signal**2 > .5 * np.sum(residual**2):
        warnings.append("Systematic radial residuals; check distortion and lens calibration")
    if max(sigma[:3]) > math.radians(5):
        warnings.append("Weak orientation constraint; use a larger or more tilted board")
    return {"sigma_rotation_rad": sigma[:3].tolist(), "sigma_translation": sigma[3:].tolist(),
            "radial_residual_rms_px": float(signal / math.sqrt(len(points))), "warnings": warnings}


def _alternate_pose(xyz, pixels, matrix, warp, rotation, translation, errors, sigma_px):
    """Test the other weak-perspective tilt on exactly the same measurements."""
    from .reference_fit import _project, _refine_pose

    # Reflect the board's two axes through the image plane at its centroid.
    # Flipping the unused third axis restores a proper rotation. This agrees
    # in orthographic projection, but usually not with measurable perspective.
    center = xyz.mean(axis=0)
    point = rotation @ center + translation
    ray = point / np.linalg.norm(point)
    other = rotation - 2 * np.outer(ray, ray @ rotation)
    other[:, 2] *= -1
    offset = point - other @ center
    if ((xyz @ other[2] + offset[2]) <= 0).any():
        return None
    other, offset, rms, cost = _refine_pose(other, offset, xyz, pixels, matrix, warp=warp)
    angle = math.acos(np.clip((np.trace(other.T @ rotation) - 1) / 2, -1., 1.))
    # A second initialization often converges back to the first solution.
    # Report only materially different front-of-camera poses whose residual
    # cost is competitive at the stated (or observed, if larger) noise scale.
    variance = max(sigma_px**2, float(errors @ errors) / (pixels.size - 6))
    if angle < math.radians(5) or cost > errors @ errors + 9 * variance:
        return None
    if (_project(other, offset, xyz, matrix)[1] <= 0).any():
        return None
    return {"rotation_delta_rad": angle, "rms_px": rms, "rotation": other.tolist(),
            "translation": offset.tolist(), "projection": (matrix @ np.column_stack((other, offset))).tolist()}


def pose_board(view, intrinsics, *, distortion=None, threshold_px=2.0, sigma_px=.5):
    """Locate one board without changing the lens, even for a front-on view."""
    from . import lens
    from .reference_fit import _intrinsics_matrix, _project, _refine_pose

    xy, pixels = _marks(view)
    if not all(math.isfinite(x) and x > 0 for x in (threshold_px, sigma_px)):
        raise ValueError("Expected a positive pixel threshold and noise level")
    matrix, _ = _intrinsics_matrix(intrinsics, view["name"])
    camera, coeff = lens._camera(intrinsics), None
    ideal = pixels
    usable = np.ones(len(xy), dtype=bool)
    warp = None
    if distortion is not None:
        coeff = lens._coefficients(distortion)
        ideal, usable = lens._ideal_marks(pixels, camera, coeff)

        def warp(points):
            u, v, *_ = lens._warp_jacobian(*points.T, camera, coeff)
            return np.column_stack((u, v))

    minimum = max(6, len(xy) // 2 + 1)
    if usable.sum() < minimum:
        raise ValueError("Too few invertible marks for this lens")
    h, consensus = _consensus(xy[usable], ideal[usable], threshold_px)
    rotation, translation = _pose(np.linalg.solve(matrix, h), 1.)
    xyz = np.column_stack((xy, np.zeros(len(xy))))
    mask = usable.copy()
    mask[usable] = consensus
    # The seed homography lives in ideal pixels. Refine and score in the
    # measured image so the threshold doesn't depend on local magnification.
    for _ in range(5):
        rotation, translation, _, _ = _refine_pose(
            rotation, translation, xyz[mask], pixels[mask], matrix, warp=warp)
        predicted, depth = _project(rotation, translation, xyz, matrix)
        if (depth <= 0).any():
            raise ValueError("Board crosses the fitted camera plane")
        if warp is not None:
            predicted = warp(predicted)
        errors = np.linalg.norm(predicted - pixels, axis=1)
        inliers = usable & (errors <= threshold_px)
        if inliers.sum() < minimum:
            raise ValueError("No consistent majority for the supplied lens")
        if np.array_equal(inliers, mask):
            break
        mask = inliers
    else:
        raise ValueError("Ambiguous board inliers; check correspondences")
    quality = _pose_quality(xyz[mask], rotation, translation, camera, coeff, (predicted - pixels)[mask], sigma_px)
    alternate = _alternate_pose(xyz[mask], pixels[mask], matrix, warp, rotation, translation, errors[mask], sigma_px)
    if alternate:
        quality["warnings"].append("Ambiguous planar orientation; check an off-plane point or a closer view")
    if mask.mean() < .7:
        quality["warnings"].append("Over 30% of marks rejected; check lens and board correspondences")
    return {
        **quality, "alternate_pose": alternate,
        "name": view["name"], "projection": (matrix @ np.column_stack((rotation, translation))).tolist(),
        "rotation": rotation.tolist(), "translation": translation.tolist(),
        "center": (-rotation.T @ translation).tolist(), "errors_px": errors.tolist(),
        "rms_px": float(np.sqrt(np.mean(errors[mask]**2))), "rejected_indices": np.flatnonzero(~mask).tolist(),
        "limitations": "Fixed lens, ideal projection, residuals in input pixels. Board XY defines units and z=0. "
                       "Linearized inlier uncertainties assume exact intrinsics, exact board and independent noise. "
                       "One planar view can be ambiguous; low residuals alone do not validate the lens.",
    }


def fit_board(views, resolution, *, threshold_px=2.0, sigma_px=.5, estimate_distortion=False,
              estimate_principal_point=False):
    """Use measured board coordinates directly; distances are in caller units."""
    if estimate_principal_point and not estimate_distortion:
        raise ValueError("Estimating the principal point requires estimate_distortion")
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
        xy, pixels = _marks(view)
        pixels = pixels - center
        try:
            h, mask = _consensus(xy, pixels / length, threshold_px / length,
                                 require_majority=not estimate_distortion)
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
        if estimate_distortion:
            weak, result = _fit_lens(prepared, poses, focal, center, np.asarray(resolution), threshold_px,
                                     sigma_px, estimate_principal_point)
            if weak is None:
                return {**result, "rejected_views": rejected}
            if len(prepared) == 2:
                raise ValueError("Views disagree: no unambiguous shared lens")
            rejected[prepared.pop(weak)["name"]] = "Inconsistent with the shared lens"
            continue
        for v in prepared:
            v["xyz"] = v["all"][v["mask"]]
            v["pixels"] = v["observed"][v["mask"]]
        poses, focal, _, _, (_, jac, _) = _refine(prepared, poses, focal)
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

    return {
        **_result(prepared, poses, focal, center, _uncertainty(jac, sigma_px)), "rejected_views": rejected,
        "limitations": "Square pixels, centered lens, no distortion, one focal length. XY target defines "
                       "z=0 and scene units. Linearized uncertainty assumes exact marks and independent pixel noise.",
    }
