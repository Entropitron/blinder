# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fit a compact mesh animation using representative source poses."""

import numpy as np


def _poses(positions, normals, max_targets, metres, degrees):
    """Pivoted Cholesky on the temporal Gram matrix of joint position/normal changes.

    Using actual frames instead of principal directions keeps base + delta a
    unit normal at every target. Importers may normalize each target separately.
    """
    frames = len(positions)
    chord = 2 * np.sin(np.deg2rad(degrees) / 2)
    scale = max(metres, chord)
    gram = np.zeros((frames, frames))
    for values, factor in ((positions, chord / scale), (normals, metres / scale)):
        delta = (values - values[0]).reshape(frames, -1)
        gram += (delta @ delta.T) * factor**2
    if not np.isfinite(gram).all():
        raise ValueError("Nonfinite deformation in mesh cache")
    residual = gram.diagonal().copy()
    threshold = residual.max() * np.finfo(float).eps * frames
    columns = np.empty((frames, min(frames - 1, max_targets)))
    selected = []
    for i in range(columns.shape[1]):
        pivot = residual.argmax()
        if residual[pivot] <= threshold:
            break
        previous = columns[:, :i]
        columns[:, i] = (gram[:, pivot] - previous @ previous[pivot]) / np.sqrt(residual[pivot])
        residual -= columns[:, i] ** 2
        selected.append(pivot)
        residual[selected] = 0
        basis = columns[:, :i + 1]
        weights = np.linalg.solve(basis[selected].T, basis.T).T
        yield selected.copy(), weights.astype("<f4")


def fit(positions, normals, max_targets, max_error_m, max_normal_degrees):
    """Return the first pose set within both budgets after float32 encoding."""
    first = positions[0].astype("<f4")
    base = normals[0].astype("<f4")
    error = "No varying point samples"
    for poses, weights in _poses(positions, normals, max_targets, max_error_m, max_normal_degrees):
        dp = (positions[poses] - first).astype("<f4")
        dn = (normals[poses] - base).astype("<f4")
        p = first + (weights @ dp.reshape(len(poses), -1)).reshape(positions.shape)
        distance = np.linalg.norm(p - positions, axis=2).max()
        if distance > max_error_m:
            error = f"position error {distance:g} m"
            continue
        n = base + (weights @ dn.reshape(len(poses), -1)).reshape(normals.shape)
        length = np.linalg.norm(n.astype(float), axis=2, keepdims=True)
        if np.any(length == 0):
            error = "undefined normal"
            continue
        cosine = np.sum(n / length * normals, axis=2).min()
        angle = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
        if angle <= max_normal_degrees and np.isfinite(distance):
            return {"positions": first, "normals": base, "weights": weights, "poses": poses,
                    "position_deltas": dp, "normal_deltas": dn}
        error = f"normal error {angle:g} degrees"
    raise ValueError(f"Cannot meet morph budget with at most {max_targets} targets: {error}")
