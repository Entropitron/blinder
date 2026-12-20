# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Align a source head to a target mesh and match triangles without crossing seams."""

from __future__ import annotations

import numpy as np

from . import landmarks as landmark_table


def align_source(
    source_vertices: np.ndarray,
    source_landmarks: dict,
    target_vertices: np.ndarray,
    target_landmarks: dict,
    *,
    source_labels: np.ndarray | None = None,
    target_labels: np.ndarray | None = None,
    source_triangles: np.ndarray | None = None,
    iterations: int = 6,
) -> tuple[np.ndarray, dict]:
    """Warp source vertices onto the target with a TPS fit and non-rigid ICP.

    Returns the warped source and a report. The same warp is reused for posed
    source meshes by calling :func:`apply_warp`.
    """
    source = np.asarray(source_vertices, dtype=np.float64)
    target = np.asarray(target_vertices, dtype=np.float64)
    names = landmark_table.shared_landmark_names(source_landmarks, target_landmarks)
    src_pts = np.stack([source_landmarks[name] for name in names])
    dst_pts = np.stack([target_landmarks[name] for name in names])
    warp = fit_tps(src_pts, dst_pts)
    warped = apply_tps(warp, source)
    warped = _nricp(
        warped,
        target,
        source_labels,
        target_labels,
        source_triangles,
        iterations=iterations,
    )
    report = {
        "landmarks": list(names),
        "landmark_rms": float(np.sqrt(np.mean(np.sum((apply_tps(warp, src_pts) - dst_pts) ** 2, axis=1)))),
    }
    return warped, {"warp": warp, "report": report, "neutral": warped}


def apply_warp(state: dict, vertices: np.ndarray) -> np.ndarray:
    """Apply the neutral TPS warp, then the ICP displacement stored on the neutral."""
    warped = apply_tps(state["warp"], np.asarray(vertices, dtype=np.float64))
    neutral = state.get("source_neutral")
    offset = state.get("icp_offset")
    if neutral is not None and offset is not None:
        # Posed vertices that started near a neutral vertex inherit its ICP shift.
        warped = warped + _nearest_offset(warped, neutral, offset)
    return warped


def fit_tps(source_points: np.ndarray, target_points: np.ndarray, regularization: float = 1e-6) -> dict:
    """Fit a 3D thin-plate spline. The kernel is the biharmonic radius ``r``."""
    src = np.asarray(source_points, dtype=np.float64)
    dst = np.asarray(target_points, dtype=np.float64)
    if src.shape != dst.shape or src.ndim != 2 or src.shape[1] != 3 or src.shape[0] < 4:
        raise ValueError("TPS needs at least four paired 3D landmarks")
    count = src.shape[0]
    delta = src[:, None, :] - src[None, :, :]
    radius = np.linalg.norm(delta, axis=2)
    kernel = radius.copy()
    kernel.flat[:: count + 1] += regularization
    affine = np.concatenate([np.ones((count, 1)), src], axis=1)
    system = np.zeros((count + 4, count + 4), dtype=np.float64)
    system[:count, :count] = kernel
    system[:count, count:] = affine
    system[count:, :count] = affine.T
    rhs = np.zeros((count + 4, 3), dtype=np.float64)
    rhs[:count] = dst
    try:
        coeff = np.linalg.solve(system, rhs)
    except np.linalg.LinAlgError:
        coeff = np.linalg.lstsq(system, rhs, rcond=None)[0]
    return {"control": src, "weights": coeff[:count], "affine": coeff[count:]}


def apply_tps(warp: dict, points: np.ndarray) -> np.ndarray:
    """Evaluate a fitted thin-plate spline."""
    pts = np.asarray(points, dtype=np.float64)
    control = warp["control"]
    delta = pts[:, None, :] - control[None, :, :]
    radius = np.linalg.norm(delta, axis=2)
    affine = np.concatenate([np.ones((pts.shape[0], 1)), pts], axis=1)
    return radius @ warp["weights"] + affine @ warp["affine"]


def match_triangles(
    target_vertices: np.ndarray,
    target_triangles: np.ndarray,
    source_vertices: np.ndarray,
    source_triangles: np.ndarray,
    target_classes: np.ndarray,
    source_classes: np.ndarray,
) -> np.ndarray:
    """Map each target triangle to a seam-compatible source triangle."""
    target_centroids = _centroids(target_vertices, target_triangles)
    source_centroids = _centroids(source_vertices, source_triangles)
    mapping = np.empty(target_triangles.shape[0], dtype=np.int32)
    source_classes = np.asarray(source_classes, dtype=np.int8)
    target_classes = np.asarray(target_classes, dtype=np.int8)
    for index, centroid in enumerate(target_centroids):
        allowed = _allowed(source_classes, int(target_classes[index]))
        if not np.any(allowed):
            allowed = np.ones(source_centroids.shape[0], dtype=bool)
        delta = source_centroids[allowed] - centroid
        local = int(np.argmin(np.einsum("ij,ij->i", delta, delta)))
        mapping[index] = int(np.flatnonzero(allowed)[local])
    return mapping


def triangulate(polygons) -> np.ndarray:
    """Fan-triangulate polygons. Quads split as (0, 1, 2) and (0, 2, 3)."""
    triangles: list[tuple[int, int, int]] = []
    for poly in polygons:
        ids = [int(item) for item in poly]
        if len(ids) < 3:
            continue
        if len(ids) == 4:
            triangles.append((ids[0], ids[1], ids[2]))
            triangles.append((ids[0], ids[2], ids[3]))
            continue
        for corner in range(1, len(ids) - 1):
            triangles.append((ids[0], ids[corner], ids[corner + 1]))
    if not triangles:
        raise ValueError("mesh has no triangles")
    return np.asarray(triangles, dtype=np.int32)


def adjacency(vertex_count: int, triangles: np.ndarray) -> list[np.ndarray]:
    """Undirected vertex neighbors from a triangle list."""
    neighbors: list[set[int]] = [set() for _ in range(vertex_count)]
    for a, b, c in np.asarray(triangles, dtype=np.int32):
        neighbors[a].update((int(b), int(c)))
        neighbors[b].update((int(a), int(c)))
        neighbors[c].update((int(a), int(b)))
    return [np.fromiter(item, dtype=np.int32) if item else np.zeros(0, dtype=np.int32) for item in neighbors]


def _nricp(source, target, source_labels, target_labels, source_triangles, iterations: int) -> np.ndarray:
    warped = np.array(source, dtype=np.float64, copy=True)
    labels_s = None if source_labels is None else np.asarray(source_labels, dtype=np.int8)
    labels_t = None if target_labels is None else np.asarray(target_labels, dtype=np.int8)
    neighbors = None
    if source_triangles is not None:
        neighbors = adjacency(warped.shape[0], source_triangles)
    for _ in range(max(0, int(iterations))):
        closest = _closest_compatible(warped, target, labels_s, labels_t)
        delta = closest - warped
        if neighbors is not None:
            delta = _smooth(delta, neighbors, passes=2)
        warped = warped + 0.65 * delta
    return warped


def _closest_compatible(source, target, source_labels, target_labels) -> np.ndarray:
    closest = np.empty_like(source)
    for index, point in enumerate(source):
        allowed = np.ones(target.shape[0], dtype=bool)
        if source_labels is not None and target_labels is not None:
            seam = int(source_labels[index])
            opposite = landmark_table._OPPOSITE.get(seam)
            if opposite is not None:
                allowed = target_labels != opposite
                if not np.any(allowed):
                    allowed = np.ones(target.shape[0], dtype=bool)
        delta = target[allowed] - point
        local = int(np.argmin(np.einsum("ij,ij->i", delta, delta)))
        closest[index] = target[np.flatnonzero(allowed)[local]]
    return closest


def _smooth(delta: np.ndarray, neighbors: list[np.ndarray], passes: int) -> np.ndarray:
    current = np.array(delta, dtype=np.float64, copy=True)
    for _ in range(passes):
        nxt = current.copy()
        for index, nbrs in enumerate(neighbors):
            if nbrs.size:
                nxt[index] = 0.5 * current[index] + 0.5 * current[nbrs].mean(axis=0)
        current = nxt
    return current


def _nearest_offset(points, neutral, offset) -> np.ndarray:
    shift = np.empty_like(points)
    for index, point in enumerate(points):
        delta = neutral - point
        nearest = int(np.argmin(np.einsum("ij,ij->i", delta, delta)))
        shift[index] = offset[nearest]
    return shift


def _centroids(vertices, triangles) -> np.ndarray:
    return np.asarray(vertices, dtype=np.float64)[np.asarray(triangles, dtype=np.int32)].mean(axis=1)


def _allowed(source_classes: np.ndarray, target_class: int) -> np.ndarray:
    allowed = np.ones(source_classes.shape[0], dtype=bool)
    opposite = landmark_table._OPPOSITE.get(int(target_class))
    if opposite is not None:
        allowed = source_classes != opposite
    return allowed
