# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recover editable upright cylinders and frustums from calibrated masks."""

import numpy as np

from .reference_fit import _load_rgba, _silhouette


def _planes(view):
    mask = _silhouette(_load_rgba(view["mask"]))
    if mask[[0, -1]].any() or mask[:, [0, -1]].any():
        raise ValueError("Cropped silhouette; use an image showing the full part")
    rows = np.flatnonzero(mask.any(axis=1))
    if len(rows) < 4:
        raise ValueError("Insufficient foreground")
    # Only the left and right extremes of each row can be on the convex hull.
    x = np.concatenate((mask.argmax(1)[rows], mask.shape[1] - 1 - mask[:, ::-1].argmax(1)[rows]))
    points = np.column_stack((x, np.tile(rows, 2))) + .5
    theta = np.arange(128) * (2 * np.pi / 128)
    directions = np.column_stack((np.cos(theta), np.sin(theta)))
    distance = (directions @ points.T).max(axis=1)
    p = np.asarray(view["projection"], dtype=float)
    if not np.isfinite(p).all() or np.linalg.matrix_rank(p) != 3:
        raise ValueError("Expected full-rank camera projection")
    # A line touching the image contour backprojects to a tangent plane.
    planes = np.column_stack((directions, -distance)) @ p
    return planes, np.broadcast_to(p[2], planes.shape)


def fit_profile(views, *, kind="cone", max_error_px=2.0):
    """Fit the two supporting circles without matching features across views."""
    if kind not in ("cylinder", "cone") or not 2 <= len(views) <= 16 or not max_error_px > 0:
        raise ValueError("Expected cylinder or cone, 2–16 masks and positive tolerance")
    if np.linalg.matrix_rank(np.vstack([v["projection"] for v in views])) < 4:
        raise ValueError("Use distinct camera centers or orthographic directions")
    plane, depth = (np.concatenate(items) for items in zip(*map(_planes, views)))
    radial = np.linalg.norm(plane[:, :2], axis=1)
    unit = plane[:, :2] / np.where(radial > 0, radial, 1)[:, None]
    # Each tangent touches whichever end maximizes the plane equation.
    # First solve a cylinder, then release the equal-radii constraint.
    top = plane[:, 2] > 0
    weight = 1 / np.linalg.norm(plane[:, :3], axis=1)
    for step in range(24):
        system = np.column_stack((plane[:, :2], plane[:, 2] * ~top, plane[:, 2] * top))
        if step == 0 or kind == "cylinder":
            system = np.column_stack((system, radial))
        else:
            system = np.column_stack((system, radial * ~top, radial * top))
        fit, _, rank, singular = np.linalg.lstsq(system * weight[:, None], -plane[:, 3] * weight, rcond=None)
        if rank < system.shape[1] or singular[-1] < 1e-5 * singular[0]:
            raise ValueError("Missing silhouette constraints; show both ends from different angles")
        x, y, bottom, upper, r1 = fit[:5]
        r2 = fit[-1]
        top = plane[:, 2] * (upper - bottom) + radial * (r2 - r1) > 0
        tangent = np.column_stack(([x, y] + unit * np.where(top, r2, r1)[:, None],
                                   np.where(top, upper, bottom), np.ones(len(top))))
        scale = (depth * tangent).sum(axis=1)
        if np.any(scale <= 0):
            raise ValueError("Profile behind camera; check positive-depth projections")
        residual = (plane * tangent).sum(axis=1) / scale
        # Start wide to avoid discarding a tapered end during initialization.
        # With the taper established, downweight directions cut by occlusion.
        width = max(.5, 2 * np.median(np.abs(residual)))
        weight = 1 / (scale * np.sqrt(1 + (residual / width)**2))
    if upper <= bottom or min(r1, r2) <= 0:
        raise ValueError("Not an upright round part with two positive radii")
    errors = np.abs(residual.reshape(len(views), -1))
    medians = np.median(errors, axis=1)
    if np.max(medians) > max_error_px:
        raise ValueError(f"Inconsistent masks or non-round profile; median errors (px): {medians.tolist()}")
    params = {"depth": float(upper - bottom)}
    if kind == "cylinder":
        params["radius"] = float(r1)
    else:
        params.update(radius1=float(r1), radius2=float(r2))
    return {
        "kind": kind, "location": [float(x), float(y), float((bottom + upper) / 2)], "params": params,
        "median_support_error_px": medians.tolist(), "max_support_error_px": errors.max(axis=1).tolist(),
        "limitations": "Z-aligned convex envelope only. Hidden surfaces, wall thickness and holes are not inferred.",
    }
