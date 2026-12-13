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
        del delta  # Don't keep the full point cache alive across yields.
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
        # The exact solution at a pivot is one-hot. Tiny rounding residues
        # can otherwise occupy a player's limited active target slots.
        weights[selected] = np.eye(i + 1)
        yield selected.copy(), weights.astype("<f4")


def _normal_options(normals, base, poses, weights):
    """Keep the position fit and first frame fixed, even when refining normals."""
    yield "source", (normals[poses] - base).astype("<f4")
    # Before spending another target, fit every vertex's normal over the
    # entire take. Project the absolute targets back onto the unit sphere:
    # importers such as Godot normalize them before applying the weights.
    if len(poses) == len(weights) - 1:
        return  # Every non-base frame already has its own target.
    inverse = np.linalg.pinv(weights.astype(float))
    offsets = inverse @ (normals - base).reshape(len(weights), -1)
    targets = base + offsets.reshape(len(poses), -1, 3)
    lengths = np.linalg.norm(targets, axis=2, keepdims=True)
    if np.all(lengths > 1e-12) and np.isfinite(lengths).all():
        yield "refitted", (targets / lengths - base).astype("<f4")


def candidates(positions, normals, max_targets, max_error_m, max_normal_degrees):
    """Yield key fits in increasing size; the caller also checks between keys."""
    first = positions[0].astype("<f4")
    base = normals[0].astype("<f4")
    error = "No varying point samples"
    found = False
    for poses, weights in _poses(positions, normals, max_targets, max_error_m, max_normal_degrees):
        dp = (positions[poses] - first).astype("<f4")
        p = first + (weights @ dp.reshape(len(poses), -1)).reshape(positions.shape)
        distance = np.linalg.norm(p - positions, axis=2).max()
        del p
        if not np.isfinite(distance) or distance > max_error_m:
            error = f"position error {distance:g} m"
            continue
        for mode, dn in _normal_options(normals, base, poses, weights):
            n = base + (weights @ dn.reshape(len(poses), -1)).reshape(normals.shape)
            length = np.linalg.norm(n.astype(float), axis=2, keepdims=True)
            if np.any(length == 0):
                error = "undefined normal"
                continue
            cosine = np.sum(n / length * normals, axis=2).min()
            del n, length
            angle = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
            if angle <= max_normal_degrees:
                found = True
                yield {"positions": first, "normals": base, "weights": weights, "normal_fit": mode,
                       "position_deltas": dp, "normal_deltas": dn}
            error = f"normal error {angle:g} degrees"
    if not found:
        raise ValueError(f"Cannot meet morph budget with at most {max_targets} targets: {error}")
