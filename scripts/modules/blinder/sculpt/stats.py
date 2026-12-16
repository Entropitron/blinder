# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Displacement, volume, foldovers, and one whole-mesh band for a sculpt call.

The band cutoff is one mean edge length, so the umbrella count is 1
(``round((mean_edge / mean_edge)^2)``). ``n`` is 0 when the mesh has no edges.
"""

from __future__ import annotations

import numpy as np

from .guards import new_foldovers
from .mesh import lowpass, masked_rms, signed_volume, smooth_iterations

MOVE_EPSILON_M = 1e-9


def displacement(original: np.ndarray, final: np.ndarray) -> dict:
    if len(original) == 0:
        return {"max_m": 0.0, "mean_m": 0.0, "verts_moved": 0}
    distance = np.linalg.norm(final - original, axis=1)
    return {
        "max_m": float(distance.max()),
        "mean_m": float(distance.mean()),
        "verts_moved": int(np.count_nonzero(distance > MOVE_EPSILON_M)),
    }


def step_max(before: np.ndarray, after: np.ndarray) -> float:
    if len(before) == 0:
        return 0.0
    return float(np.linalg.norm(after - before, axis=1).max())


def volume_change(original: np.ndarray, final: np.ndarray, triangles: np.ndarray, closed: bool) -> dict:
    before = signed_volume(original, triangles)
    after = signed_volume(final, triangles)
    return {
        "before_m3": before,
        "after_m3": after,
        "delta_m3": after - before,
        "volume_valid": bool(closed),
    }


def foldovers(original: np.ndarray, final: np.ndarray, triangles: np.ndarray) -> dict:
    return {"new": new_foldovers(original, final, triangles)}


def band_energy(original: np.ndarray, final: np.ndarray, mesh) -> dict:
    cutoff = float(mesh.mean_edge_m)
    steps = smooth_iterations(cutoff, mesh.mean_edge_m)
    before = lowpass(original, mesh.offsets, mesh.neighbors, steps)
    after = lowpass(final, mesh.offsets, mesh.neighbors, steps)
    mask = np.ones((len(original),), dtype=bool)
    return {
        "cutoff_m": cutoff,
        "steps": steps,
        "before_rms_m": masked_rms(original - before, mask),
        "after_rms_m": masked_rms(final - after, mask),
    }
