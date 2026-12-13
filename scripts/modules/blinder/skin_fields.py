# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Interpolate painted skin constraints over connected mesh edges."""

import numpy as np

from .worker import check_request_timeout


def _solve(source, target, conductance, degree, fixed, values):
    """Jacobi-preconditioned conjugate gradients on the free vertices."""
    count = len(values)

    def laplacian(x):
        result = degree * x - np.bincount(target, conductance * x[source], minlength=count)
        result[fixed] = 0
        return result

    # Start at the painted values with zero everywhere else. Search
    # directions are zero on the boundary, so it never needs re-clamping.
    residual = -laplacian(values)
    scaled = residual / degree
    direction = scaled.copy()
    energy = np.sum(residual * scaled)
    threshold = energy * 1e-20
    for step in range(2048):
        if energy <= threshold:
            return
        if step % 16 == 0:
            check_request_timeout()
        product = laplacian(direction)
        denominator = np.sum(direction * product)
        if not denominator > 0:
            break
        alpha = energy / denominator
        values += alpha * direction
        residual -= alpha * product
        scaled = residual / degree
        previous, energy = energy, np.sum(residual * scaled)
        direction = scaled + (energy / previous) * direction
    raise ValueError("Harmonic weights did not converge; add locks or split the mesh")


def harmonic(points, edges, order, locks, limit):
    """Return bounded joint indices and weights. Callers validate lock rows."""
    count = len(points)
    columns = sorted({order[name] for lock in locks for name in lock["weights"]})
    if count * len(columns) > 32_000_000:
        raise ValueError("Harmonic fit exceeds 32M point-influence pairs; split the mesh")
    local = {column: i for i, column in enumerate(columns)}
    fixed = np.zeros(count, dtype=bool)
    weights = np.zeros((len(columns), count), dtype=np.float64)
    for lock in locks:
        fixed[lock["vertices"]] = True
        for name, value in lock["weights"].items():
            weights[local[order[name]], lock["vertices"]] = value
    if not fixed.all():
        source, target = np.concatenate((edges, edges[:, ::-1])).T
        lengths = np.linalg.norm(points[source] - points[target], axis=1)
        if not np.isfinite(lengths).all() or np.any(lengths <= 0):
            raise ValueError("Expected finite nonzero edges for harmonic weights")
        conductance = 1.0 / lengths
        degree = np.bincount(target, conductance, minlength=count)
        degree[degree == 0] = 1  # isolated, painted vertices are valid
        for values in weights:
            check_request_timeout()
            _solve(source, target, conductance, degree, fixed, values)
    # An unseeded component stays exactly zero in every solution. Do
    # not silently attach it to a spatially close but unrelated joint.
    if not np.allclose(weights.sum(axis=0), 1, atol=1e-5, rtol=0):
        raise ValueError("Add weight_locks on every connected component of the mesh")
    width = min(limit, len(columns))
    indices = np.empty((count, width), dtype=np.int32)
    result = np.empty((count, width), dtype=np.float32)
    stride = max(1, 131072 // len(columns))
    column_ids = np.asarray(columns)
    for start in range(0, count, stride):
        check_request_timeout()
        block = slice(start, start + stride)
        rows = weights[:, block].T
        # Resolve numerical ties by skeleton order.
        rank = np.where(fixed[block, None], rows, np.round(rows, 10))
        top = np.argsort(-rank, axis=1, kind="stable")[:, :width]
        kept = np.maximum(0, np.take_along_axis(rows, top, axis=1))
        indices[block] = column_ids[top]
        result[block] = kept / np.where(fixed[block, None], 1, kept.sum(axis=1, keepdims=True))
    return indices, result
