# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Canonical face landmarks and seam regions for GNM retargeting.

The vertex indices are the dominant vertices of the published GNM 68-point
barycentric table, checked on the 17,821-vertex v4 template. Character left is
+X in the GNM frame. The same names are the contract for a synthetic head:
callers pass those landmarks, and seam masks keep the mouth and eyelids from
matching across an opening.
"""

from __future__ import annotations

import numpy as np

GNM_VERTEX_COUNT = 17821

# name -> template vertex. Dominant vertex of the matching 68-point row.
GNM_LANDMARK_VERTICES = {
    "right_eye_outer": 7426,
    "right_eye_inner": 11027,
    "left_eye_inner": 4899,
    "left_eye_outer": 1298,
    "right_eyelid_upper": 7288,
    "right_eyelid_lower": 7307,
    "left_eyelid_upper": 1160,
    "left_eyelid_lower": 611,
    "right_brow_outer": 7635,
    "right_brow_mid": 7671,
    "right_brow_inner": 7108,
    "left_brow_inner": 980,
    "left_brow_mid": 1543,
    "left_brow_outer": 1507,
    "nose_tip": 12296,
    "right_nostril": 10105,
    "left_nostril": 3977,
    "mouth_corner_right": 10653,
    "mouth_corner_left": 4525,
    "upper_lip_mid": 12276,
    "lower_lip_mid": 12270,
    "upper_lip_right": 10731,
    "upper_lip_left": 4603,
    "lower_lip_right": 10721,
    "lower_lip_left": 4593,
    "chin": 12258,
    "jaw_hinge_right": 11165,
    "jaw_hinge_left": 5037,
}

LANDMARK_NAMES = tuple(GNM_LANDMARK_VERTICES)

# Seam classes. Opposite classes must not correspond across an opening.
SEAM_FREE = 0
SEAM_UPPER_LIP = 1
SEAM_LOWER_LIP = 2
SEAM_UPPER_LID = 3
SEAM_LOWER_LID = 4

SEAM_MASK_NAMES = (
    "upper_lip",
    "lower_lip",
    "upper_eyelid",
    "lower_eyelid",
)

_OPPOSITE = {
    SEAM_UPPER_LIP: SEAM_LOWER_LIP,
    SEAM_LOWER_LIP: SEAM_UPPER_LIP,
    SEAM_UPPER_LID: SEAM_LOWER_LID,
    SEAM_LOWER_LID: SEAM_UPPER_LID,
}

_MASK_CLASS = {
    "upper_lip": SEAM_UPPER_LIP,
    "lower_lip": SEAM_LOWER_LIP,
    "upper_eyelid": SEAM_UPPER_LID,
    "lower_eyelid": SEAM_LOWER_LID,
    "upper_lip_region": SEAM_UPPER_LIP,
    "lower_lip_region": SEAM_LOWER_LIP,
}


def gnm_landmark_indices(vertex_count: int) -> dict[str, int]:
    """Return canonical indices when ``vertex_count`` is the GNM head topology."""
    if int(vertex_count) != GNM_VERTEX_COUNT:
        raise ValueError(
            f"canonical GNM landmarks need {GNM_VERTEX_COUNT} vertices, found {vertex_count}"
        )
    return dict(GNM_LANDMARK_VERTICES)


def landmark_positions(vertices: np.ndarray, landmarks: dict) -> dict[str, np.ndarray]:
    """Resolve ``{name: [x, y, z] | vertex_index}`` against a vertex array."""
    points = np.asarray(vertices, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError("vertices must have shape (N, 3)")
    if not isinstance(landmarks, dict) or not landmarks:
        raise ValueError("landmarks must be a nonempty object")
    resolved: dict[str, np.ndarray] = {}
    for name, value in landmarks.items():
        if not isinstance(name, str) or not name:
            raise ValueError("landmark names must be nonempty strings")
        resolved[name] = _one_landmark(points, name, value)
    return resolved


def shared_landmark_names(source: dict, target: dict) -> tuple[str, ...]:
    """Names present on both sides, in the canonical order when possible."""
    shared = [name for name in LANDMARK_NAMES if name in source and name in target]
    extra = sorted(name for name in source if name in target and name not in LANDMARK_NAMES)
    names = tuple(shared + extra)
    if len(names) < 4:
        raise ValueError("retarget needs at least four shared landmarks")
    return names


def seam_labels(
    vertex_count: int,
    masks: dict | None,
    *,
    vertices: np.ndarray | None = None,
    groups: dict[str, np.ndarray] | None = None,
    landmarks: dict[str, np.ndarray] | None = None,
) -> np.ndarray:
    """Label vertices as free or as one side of a lip or eyelid seam.

    ``masks`` values are vertex-group names or index lists. Missing lip masks
    fall back to vertex groups named ``upper_lip`` / ``lower_lip``, then to a
    landmark split of the mouth. Eyelid masks fall back the same way.
    """
    labels = np.zeros(int(vertex_count), dtype=np.int8)
    provided = masks if isinstance(masks, dict) else {}
    group_map = groups or {}
    for key, seam_class in _MASK_CLASS.items():
        if key in provided:
            _paint(labels, _indices(provided[key], group_map, vertex_count), seam_class)
    if not np.any(labels == SEAM_UPPER_LIP) and "upper_lip" in group_map:
        _paint(labels, group_map["upper_lip"], SEAM_UPPER_LIP)
    if not np.any(labels == SEAM_LOWER_LIP) and "lower_lip" in group_map:
        _paint(labels, group_map["lower_lip"], SEAM_LOWER_LIP)
    if vertices is not None and landmarks:
        _derive_missing(labels, np.asarray(vertices, dtype=np.float64), landmarks, group_map)
    return labels


def compatible(source_class: int, target_class: int) -> bool:
    """True when two seam classes may correspond."""
    opposite = _OPPOSITE.get(int(source_class))
    return opposite is None or int(target_class) != opposite


def triangle_classes(triangles: np.ndarray, labels: np.ndarray) -> np.ndarray:
    """Majority seam class of each triangle. A mixed lip or lid pair stays free."""
    tris = np.asarray(triangles, dtype=np.int32)
    lab = np.asarray(labels, dtype=np.int8)
    classes = np.zeros(tris.shape[0], dtype=np.int8)
    for index, tri in enumerate(tris):
        values = lab[tri]
        chosen = SEAM_FREE
        for seam_class in (SEAM_UPPER_LIP, SEAM_LOWER_LIP, SEAM_UPPER_LID, SEAM_LOWER_LID):
            if np.count_nonzero(values == seam_class) >= 2:
                chosen = seam_class
                break
        classes[index] = chosen
    return classes


def _one_landmark(points: np.ndarray, name: str, value) -> np.ndarray:
    if isinstance(value, (int, np.integer)):
        index = int(value)
        if index < 0 or index >= points.shape[0]:
            raise ValueError(f"landmark {name!r} vertex {index} is out of range")
        return points[index].copy()
    if isinstance(value, (list, tuple, np.ndarray)):
        array = np.asarray(value, dtype=np.float64).reshape(-1)
        if array.shape == (1,) and float(array[0]).is_integer():
            return _one_landmark(points, name, int(array[0]))
        if array.shape != (3,) or not np.all(np.isfinite(array)):
            raise ValueError(f"landmark {name!r} must be a vertex index or three finite coordinates")
        return array
    raise ValueError(f"landmark {name!r} must be a vertex index or [x, y, z]")


def _indices(value, groups: dict[str, np.ndarray], vertex_count: int) -> np.ndarray:
    if isinstance(value, str):
        if value not in groups:
            raise ValueError(f"seam mask vertex group {value!r} was not found")
        value = groups[value]
    array = np.asarray(value, dtype=np.int64).reshape(-1)
    if array.size and (array.min() < 0 or array.max() >= vertex_count):
        raise ValueError("seam mask index is out of range")
    return array


def _paint(labels: np.ndarray, indices: np.ndarray, seam_class: int) -> None:
    if indices.size:
        labels[np.asarray(indices, dtype=np.int64)] = seam_class


def _derive_missing(labels, vertices, landmarks, groups) -> None:
    if not np.any(labels == SEAM_UPPER_LIP) or not np.any(labels == SEAM_LOWER_LIP):
        _split_by_landmarks(
            labels,
            vertices,
            landmarks,
            upper_names=("upper_lip_mid", "upper_lip_left", "upper_lip_right"),
            lower_names=("lower_lip_mid", "lower_lip_left", "lower_lip_right"),
            upper_class=SEAM_UPPER_LIP,
            lower_class=SEAM_LOWER_LIP,
            radius_scale=1.6,
        )
    if not np.any(labels == SEAM_UPPER_LID) or not np.any(labels == SEAM_LOWER_LID):
        eye_ids = []
        for name in ("left_eye", "right_eye", "eye_exteriors"):
            if name in groups:
                eye_ids.append(np.asarray(groups[name], dtype=np.int64))
        region = np.unique(np.concatenate(eye_ids)) if eye_ids else None
        _split_by_landmarks(
            labels,
            vertices,
            landmarks,
            upper_names=("left_eyelid_upper", "right_eyelid_upper"),
            lower_names=("left_eyelid_lower", "right_eyelid_lower"),
            upper_class=SEAM_UPPER_LID,
            lower_class=SEAM_LOWER_LID,
            radius_scale=1.3,
            region=region,
        )


def _split_by_landmarks(
    labels,
    vertices,
    landmarks,
    *,
    upper_names,
    lower_names,
    upper_class,
    lower_class,
    radius_scale,
    region=None,
) -> None:
    upper = [landmarks[name] for name in upper_names if name in landmarks]
    lower = [landmarks[name] for name in lower_names if name in landmarks]
    if not upper or not lower:
        return
    upper_pts = np.stack(upper)
    lower_pts = np.stack(lower)
    center = 0.5 * (upper_pts.mean(axis=0) + lower_pts.mean(axis=0))
    radius = radius_scale * float(np.linalg.norm(upper_pts.mean(axis=0) - lower_pts.mean(axis=0)) + 1e-8)
    candidates = np.arange(vertices.shape[0]) if region is None else np.asarray(region, dtype=np.int64)
    if candidates.size == 0:
        return
    delta = vertices[candidates] - center
    near = np.linalg.norm(delta, axis=1) <= radius
    chosen = candidates[near]
    if chosen.size == 0:
        return
    dist_upper = np.min(np.linalg.norm(vertices[chosen][:, None, :] - upper_pts[None, :, :], axis=2), axis=1)
    dist_lower = np.min(np.linalg.norm(vertices[chosen][:, None, :] - lower_pts[None, :, :], axis=2), axis=1)
    free = labels[chosen] == SEAM_FREE
    labels[chosen[free & (dist_upper <= dist_lower)]] = upper_class
    labels[chosen[free & (dist_lower < dist_upper)]] = lower_class
