# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Geometric landmark and seam detection for an arbitrary head mesh.

The detector finds the symmetry plane, the forward axis, and the mouth opening
from vertex positions. It does not need a render or a weight archive. Forward
slices through the muzzle measure the mouth gap when the opening is thin.
"""

from __future__ import annotations

import numpy as np

from .landmarks import LANDMARK_NAMES


def detect(vertices: np.ndarray, polygons=None) -> dict:
    """Return landmark positions and upper/lower lip and eyelid index masks."""
    points = np.asarray(vertices, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or points.shape[0] < 8:
        raise ValueError("auto landmarks need a mesh with at least eight vertices")
    frame = _frame(points)
    mouth = _mouth(points, frame)
    marks = _landmarks(points, frame, mouth)
    seams = _seams(points, frame, mouth, marks)
    return {"landmarks": marks, "seam_masks": seams, "frame": frame}


def _frame(points: np.ndarray) -> dict:
    center = points.mean(axis=0)
    extent = points.max(axis=0) - points.min(axis=0)
    symmetry = int(np.argmin([_symmetry_error(points, axis) for axis in range(3)]))
    remaining = [axis for axis in range(3) if axis != symmetry]
    # Prefer the world up axis when it is not the symmetry axis.
    up_axis = 2 if 2 in remaining else remaining[int(np.argmax(extent[remaining]))]
    forward_axis = [axis for axis in remaining if axis != up_axis][0]
    up = np.zeros(3)
    up[up_axis] = 1.0
    forward = np.zeros(3)
    # The snout is the narrower end of the forward axis. The back of the head is wider.
    low_width = _end_width(points, forward_axis, -1.0)
    high_width = _end_width(points, forward_axis, 1.0)
    forward[forward_axis] = -1.0 if low_width <= high_width else 1.0
    side = np.cross(up, forward)
    side /= max(float(np.linalg.norm(side)), 1e-12)
    # Character left is +X when the mesh is symmetric across X.
    if symmetry == 0 and side[0] < 0.0:
        side = -side
    return {
        "center": center,
        "side": side,
        "forward": forward,
        "up": up,
        "symmetry": symmetry,
    }


def _end_width(points: np.ndarray, axis: int, sign: float) -> float:
    coord = points[:, axis]
    span = float(coord.max() - coord.min())
    if sign < 0.0:
        selected = coord <= coord.min() + 0.18 * span
    else:
        selected = coord >= coord.max() - 0.18 * span
    if not np.any(selected):
        return span
    others = [index for index in range(3) if index != axis]
    slab = points[selected][:, others]
    return float(np.linalg.norm(slab.max(axis=0) - slab.min(axis=0)))


def _symmetry_error(points: np.ndarray, axis: int) -> float:
    mirrored = points.copy()
    mid = 0.5 * (points[:, axis].min() + points[:, axis].max())
    mirrored[:, axis] = 2.0 * mid - mirrored[:, axis]
    # Mean nearest-neighbor distance after the mirror, sampled for speed.
    sample = mirrored[:: max(1, len(mirrored) // 200)]
    delta = sample[:, None, :] - points[None, :, :]
    nearest = np.min(np.einsum("ijk,ijk->ij", delta, delta), axis=1)
    return float(np.mean(nearest))


def _coords(points, frame):
    rel = points - frame["center"]
    return rel @ frame["side"], rel @ frame["forward"], rel @ frame["up"]


def _mouth(points, frame) -> dict:
    side, forward, up = _coords(points, frame)
    front = forward > np.quantile(forward, 0.25)
    muzzle = front & (up < np.quantile(up, 0.8))
    if np.count_nonzero(muzzle) < 6:
        muzzle = front
    # A sloping snout has no single height gap, so measure the opening in forward slices.
    ids = np.flatnonzero(muzzle)
    order = ids[np.argsort(forward[ids])]
    splits = []
    gaps = []
    upper_ids = []
    lower_ids = []
    bins = np.array_split(order, max(2, min(8, order.size // 3)))
    for chunk in bins:
        if chunk.size < 2:
            continue
        local = chunk[np.argsort(up[chunk])]
        delta = np.diff(up[local])
        if delta.size == 0:
            continue
        at = int(np.argmax(delta))
        gap = float(delta[at])
        gaps.append(gap)
        split = 0.5 * (up[local[at]] + up[local[at + 1]])
        splits.append(split)
        upper_ids.extend(local[at + 1 :].tolist())
        lower_ids.extend(local[: at + 1].tolist())
    span = float(up[muzzle].max() - up[muzzle].min()) if np.any(muzzle) else 1.0
    gap = float(np.median(gaps)) if gaps else 0.0
    open_mouth = gap > max(0.04 * span, 1e-4)
    split = float(np.median(splits)) if splits else float(np.median(up[muzzle]))
    band = np.zeros(points.shape[0], dtype=bool)
    if open_mouth and upper_ids and lower_ids:
        band[np.asarray(upper_ids + lower_ids, dtype=np.int64)] = True
    else:
        band = muzzle
        upper_ids = np.flatnonzero(muzzle & (up >= split)).tolist()
        lower_ids = np.flatnonzero(muzzle & (up < split)).tolist()
    return {
        "split": split,
        "open": open_mouth,
        "band": band,
        "gap": gap,
        "upper": np.asarray(sorted(set(upper_ids)), dtype=np.int64),
        "lower": np.asarray(sorted(set(lower_ids)), dtype=np.int64),
    }


def _landmarks(points, frame, mouth) -> dict:
    side, forward, up = _coords(points, frame)
    marks = {}
    nose = int(np.argmax(forward))
    marks["nose_tip"] = points[nose]
    front = forward > np.quantile(forward, 0.55)
    lower_front = front & (up <= mouth["split"])
    if not np.any(lower_front):
        lower_front = up <= mouth["split"]
    chin = int(np.flatnonzero(lower_front)[np.argmin(up[lower_front] - 0.15 * forward[lower_front])])
    marks["chin"] = points[chin]
    marks["jaw_tip"] = points[chin]
    band = mouth["band"]
    # Corners sit at the back of the mouth opening, not on the snout tip.
    back_band = band & (forward <= np.quantile(forward[band], 0.35) if np.any(band) else band)
    if np.count_nonzero(back_band) < 2:
        back_band = band
    left = back_band & (side >= 0.0)
    right = back_band & (side < 0.0)
    marks["mouth_corner_left"] = points[_extreme(side, left, True)]
    marks["mouth_corner_right"] = points[_extreme(side, right, False)]
    marks["upper_lip_mid"] = points[_lip_point(points, side, forward, up, mouth, 0.0, True)]
    marks["lower_lip_mid"] = points[_lip_point(points, side, forward, up, mouth, 0.0, False)]
    width = max(abs(side[band]).max() if np.any(band) else 1.0, 1e-4)
    marks["upper_lip_left"] = points[_lip_point(points, side, forward, up, mouth, 0.45 * width, True)]
    marks["upper_lip_right"] = points[_lip_point(points, side, forward, up, mouth, -0.45 * width, True)]
    marks["lower_lip_left"] = points[_lip_point(points, side, forward, up, mouth, 0.45 * width, False)]
    marks["lower_lip_right"] = points[_lip_point(points, side, forward, up, mouth, -0.45 * width, False)]
    hinge_band = (forward < np.quantile(forward, 0.4)) & (up < np.quantile(up, 0.7)) & (np.abs(side) > 0.02)
    if np.count_nonzero(hinge_band) < 2:
        hinge_band = (forward < np.median(forward)) & (up < np.quantile(up, 0.75))
    marks["jaw_hinge_left"] = points[_extreme(side, hinge_band, True)]
    marks["jaw_hinge_right"] = points[_extreme(side, hinge_band, False)]
    marks["jaw_hinge"] = 0.5 * (marks["jaw_hinge_left"] + marks["jaw_hinge_right"])
    ear_zone = up > np.quantile(up, 0.7)
    if np.count_nonzero(ear_zone) < 2:
        ear_zone = np.ones(points.shape[0], dtype=bool)
    marks["ear_l"] = points[_extreme(side, ear_zone, True)]
    marks["ear_r"] = points[_extreme(side, ear_zone, False)]
    ear_cut = min(marks["ear_l"][2], marks["ear_r"][2]) - 1e-4
    # Eyes sit below the ears and above the mouth, off the snout tip.
    eye_zone = (points[:, 2] < ear_cut) & (up > mouth["split"]) & (forward < forward[nose] - 0.02)
    if np.count_nonzero(eye_zone) < 2:
        eye_zone = (up > mouth["split"]) & (points[:, 2] < ear_cut)
    left_eye = eye_zone & (side > 0.15 * width)
    right_eye = eye_zone & (side < -0.15 * width)
    marks.update(_eye_marks(points, side, up, left_eye, "left"))
    marks.update(_eye_marks(points, side, up, right_eye, "right"))
    marks["left_nostril"] = points[_nearest(points, marks["nose_tip"] + 0.35 * width * frame["side"] - 0.15 * (up.max() - up.min()) * frame["up"])]
    marks["right_nostril"] = points[_nearest(points, marks["nose_tip"] - 0.35 * width * frame["side"] - 0.15 * (up.max() - up.min()) * frame["up"])]
    brow_up = mouth["split"] + 0.55 * (up.max() - mouth["split"])
    marks["left_brow_inner"] = points[_nearest_coords(side, forward, up, 0.2 * width, forward[nose] * 0.4, brow_up)]
    marks["left_brow_mid"] = points[_nearest_coords(side, forward, up, 0.45 * width, forward[nose] * 0.35, brow_up)]
    marks["left_brow_outer"] = points[_nearest_coords(side, forward, up, 0.7 * width, forward[nose] * 0.25, brow_up)]
    marks["right_brow_inner"] = points[_nearest_coords(side, forward, up, -0.2 * width, forward[nose] * 0.4, brow_up)]
    marks["right_brow_mid"] = points[_nearest_coords(side, forward, up, -0.45 * width, forward[nose] * 0.35, brow_up)]
    marks["right_brow_outer"] = points[_nearest_coords(side, forward, up, -0.7 * width, forward[nose] * 0.25, brow_up)]
    # Keep the canonical contract even when a feature was estimated.
    for name in LANDMARK_NAMES:
        marks.setdefault(name, points[nose])
    return {name: np.asarray(value, dtype=np.float64) for name, value in marks.items()}


def _eye_marks(points, side, up, mask, prefix):
    if not np.any(mask):
        mask = np.ones(points.shape[0], dtype=bool)
    ids = np.flatnonzero(mask)
    # The eye is the highest feature on that side; lateral hinges sit lower.
    peak = ids[np.argmax(up[ids])]
    local = ids[(np.abs(up[ids] - up[peak]) < 0.025) & (np.abs(side[ids] - side[peak]) < 0.05)]
    if local.size == 0:
        local = np.asarray([peak])
    outer = local[np.argmax(np.abs(side[local]))]
    inner = local[np.argmin(np.abs(side[local]))]
    upper = local[np.argmax(up[local])]
    lower = local[np.argmin(up[local])]
    return {
        f"{prefix}_eye_outer": points[outer],
        f"{prefix}_eye_inner": points[inner],
        f"{prefix}_eyelid_upper": points[upper],
        f"{prefix}_eyelid_lower": points[lower],
    }


def _lip_point(points, side, forward, up, mouth, target_side, upper):
    chosen = mouth["upper"] if upper else mouth["lower"]
    band = np.zeros(points.shape[0], dtype=bool)
    if chosen.size:
        band[chosen] = True
    else:
        band = mouth["band"]
    ids = np.flatnonzero(band)
    score = np.abs(side[ids] - target_side) - 0.15 * forward[ids]
    return int(ids[np.argmin(score)])


def _seams(points, frame, mouth, marks) -> dict:
    side, forward, up = _coords(points, frame)
    upper = np.asarray(mouth.get("upper", []), dtype=np.int64)
    lower = np.asarray(mouth.get("lower", []), dtype=np.int64)
    if upper.size == 0 or lower.size == 0:
        band = mouth["band"]
        upper = np.flatnonzero(band & (up >= mouth["split"]))
        lower = np.flatnonzero(band & (up < mouth["split"]))
    seams = {
        "upper_lip": upper.astype(int).tolist(),
        "lower_lip": lower.astype(int).tolist(),
    }
    for prefix, outer_name, inner_name in (
        ("left", "left_eye_outer", "left_eye_inner"),
        ("right", "right_eye_outer", "right_eye_inner"),
    ):
        center = 0.5 * (marks[f"{prefix}_eye_outer"] + marks[f"{prefix}_eye_inner"])
        radius = float(np.linalg.norm(marks[f"{prefix}_eye_outer"] - marks[f"{prefix}_eye_inner"])) + 1e-6
        near = np.linalg.norm(points - center, axis=1) <= 1.4 * radius
        eye_up = (points - frame["center"]) @ frame["up"]
        mid = float((center - frame["center"]) @ frame["up"])
        seams.setdefault("upper_eyelid", [])
        seams.setdefault("lower_eyelid", [])
        seams["upper_eyelid"].extend(np.flatnonzero(near & (eye_up >= mid)).astype(int).tolist())
        seams["lower_eyelid"].extend(np.flatnonzero(near & (eye_up < mid)).astype(int).tolist())
    return seams


def _extreme(values, mask, maximum: bool) -> int:
    ids = np.flatnonzero(mask)
    if ids.size == 0:
        ids = np.arange(values.shape[0])
    return int(ids[np.argmax(values[ids]) if maximum else np.argmin(values[ids])])


def _nearest(points, target) -> int:
    delta = points - target
    return int(np.argmin(np.einsum("ij,ij->i", delta, delta)))


def _nearest_coords(side, forward, up, s, f, u) -> int:
    score = (side - s) ** 2 + (forward - f) ** 2 + (up - u) ** 2
    return int(np.argmin(score))
