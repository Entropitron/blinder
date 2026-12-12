# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Find checkerboard intersections near an agent-supplied grid orientation."""

import math

import numpy as np

from .board_fit import _homography
from .lens import _load_top_left


def _sample(gray, xy):
    """Bilinear samples, using zero-based array coordinates internally."""
    x, y = xy.T
    i, j = np.floor(x).astype(int), np.floor(y).astype(int)
    if i.min() < 0 or j.min() < 0 or i.max() + 1 >= gray.shape[1] or j.max() + 1 >= gray.shape[0]:
        return None
    u, v = x - i, y - j
    return ((1 - v) * ((1 - u) * gray[j, i] + u * gray[j, i + 1])
            + v * ((1 - u) * gray[j + 1, i] + u * gray[j + 1, i + 1]))


def _refine(gray, point, radius):
    """Fit the intersection of edge tangents, re-centering the window at each step."""
    offsets = np.mgrid[-radius:radius + 1, -radius:radius + 1].reshape(2, -1).T
    weights = np.exp(-np.sum((offsets / radius)**2, axis=1))
    for _ in range(20):
        patch = _sample(gray, point + offsets)
        if patch is None or not np.isfinite(patch).all():
            return None
        gradient = np.array(np.gradient(patch.reshape(2 * radius + 1, -1))).reshape(2, -1)
        weighted = gradient * weights
        normal = weighted @ gradient.T
        # A single stripe has only one constrained direction.
        if np.linalg.det(normal) <= .015 * np.trace(normal)**2:
            return None
        step = np.linalg.solve(normal, weighted @ np.sum(gradient.T * offsets, axis=1))
        point = point + step
        if np.linalg.norm(step) < .005:
            return point
    return None


def _intersection(gray, seed, axes):
    # Work in local square units so the search follows rotation and foreshortening.
    pitch = abs(np.linalg.det(axes)) / np.linalg.norm(axes, axis=1).max()
    if pitch < 10:
        return None
    search = np.mgrid[-4:5, -4:5].reshape(2, -1).T * .09
    candidates = seed + search @ axes
    diagonals = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) @ axes
    # Score both polarities. Multiple radii reward two edges crossing at
    # the center rather than an unrelated nearby bright/dark boundary.
    probes = np.vstack([diagonals * r for r in (.09, .17, .26)])
    values = _sample(gray, (candidates[:, None] + probes).reshape(-1, 2))
    if values is None:
        return None
    response = values.reshape(len(candidates), -1, 4) @ [1, -1, 1, -1]
    score = abs(response.mean(axis=1)) / 2 - .15 * np.linalg.norm(search, axis=1)
    score[~np.isfinite(score)] = -1
    best = np.argmax(score)
    if score[best] < .12:
        return None
    point = _refine(gray, candidates[best], min(12, int(.33 * pitch)))
    if point is None or abs(np.linalg.solve(axes.T, point - seed)).max() > .45:
        return None
    # Reject a texture corner, T-junction or occlusion: across *both*
    # diagonals every light sample should be brighter than every dark one.
    values = _sample(gray, point + probes[4:])
    if values is None or not np.isfinite(values).all():
        return None
    a, b = values[::2], values[1::2]
    contrast = max(a.min() - b.max(), b.min() - a.max())
    if contrast < .10:
        return None
    return point, 1 if a.mean() > b.mean() else -1


def detect_board(image, name, grid, square_size, corners):
    """Use four rough inner intersections to index a regular flat checkerboard."""
    cols, rows = grid
    if min(grid) < 3 or cols * rows > 512 or not math.isfinite(square_size) or square_size <= 0:
        raise ValueError("Use at least 3×3 and at most 512 inner intersections, with a positive square size")
    hints = np.asarray(corners, dtype=float) - .5
    edges = np.roll(hints, -1, axis=0) - hints
    turns = np.linalg.det(np.stack([edges, np.roll(edges, -1, axis=0)], axis=1))
    if not (np.all(turns > 0) or np.all(turns < 0)):
        raise ValueError("Expected four distinct inner grid corners in convex perimeter order")
    source, _ = _load_top_left(image, categorical=False)
    height, width = source.shape[:2]
    if not np.all((hints >= 0) & (hints <= [width - 1, height - 1])):
        raise ValueError("Corner hints must lie inside the image")
    gray = source[..., :3] @ np.array([.2126, .7152, .0722], dtype=np.float32)
    gray[source[..., 3] < .99] = np.nan
    xy = np.indices((rows, cols))[::-1].reshape(2, -1).T
    h = _homography(xy[[0, cols - 1, -1, -cols]], hints)
    uvw = np.column_stack((xy, np.ones(len(xy)))) @ h.T
    expected = uvw[:, :2] / uvw[:, 2:]
    # Jacobian of the homography, expressed as row vectors for grid X and Y.
    axes = (h[:2, :2].T - h[2, :2, None] * expected[:, None, :]) / uvw[:, 2:, None]
    found = {}
    for index, (seed, basis) in enumerate(zip(expected, axes)):
        hit = _intersection(gray, seed, basis)
        if hit is not None:
            point, polarity = hit
            found[index] = (point, polarity * (-1)**int(xy[index].sum()))
    # A plain checkerboard has no unique orientation. Preserve the input order
    # and require checker parity to agree across the majority of the grid.
    vote = sum(sign for _, sign in found.values())
    indices = [i for i, (_, sign) in found.items() if sign * vote > 0]
    if len(indices) <= len(xy) // 2 or len(indices) < 6:
        raise ValueError("No consistent checkerboard majority; check inner corners, spacing and contrast")
    return {
        "view": {"name": name, "board_xy": (xy[indices] * square_size).tolist(),
                 "pixels": [(found[i][0] + .5).tolist() for i in indices]},
        "resolution": [width, height], "indices": indices,
        "rejected_indices": np.setdiff1d(np.arange(len(xy)), indices).tolist(),
        "limitations": "Row-major inner corners, top-left origin, pixel centers at half-integers. "
                       "Hints define orientation and must predict intersections within about a third of a square. "
                       "Requires an opaque, high-contrast board with at least 10 pixels between grid lines. "
                       "Coordinates are measured in the original image, including any lens distortion.",
    }
