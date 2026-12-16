# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Clamp a sculpt step: keep-out, a max distance from the call's start, and foldovers.

A foldover is a fan-triangle whose unit normal has flipped relative to the
positions at the start of the call (dot product < -1e-6), or a triangle that
collapsed to zero area. Triangles that were already slivers (area at or
below 1e-4 of the median face area, and anything at or below 1e-12) do not
veto the step. The clamp binary-searches a scale of the step until no
remaining triangle that was clean at the start of the call is flipped.
"""

from __future__ import annotations

import numpy as np

from .regions import InputError, length_m

_GUARD_KEYS = ("keep_out", "max_displacement_m")
# Faces this small next to the median do not veto an otherwise clean step.
_SLIVER_OF_MEDIAN = 1e-4


def parse_guards(guards, diagonal: float):
    """Return ``(keep_out region or None, max displacement metres or None)``."""
    if guards is None:
        return None, None
    if not isinstance(guards, dict):
        raise InputError("INVALID_PARAM", "guards must be an object.", "guards", {"valid_keys": list(_GUARD_KEYS)})
    unknown = sorted(set(guards) - set(_GUARD_KEYS))
    if unknown:
        raise InputError(
            "INVALID_PARAM",
            f"Unknown guards key {unknown[0]!r}. Valid keys: {list(_GUARD_KEYS)}.",
            f"guards.{unknown[0]}",
            {"valid_keys": list(_GUARD_KEYS), "unknown": unknown},
        )
    keep_out = guards.get("keep_out")
    max_m = None
    if "max_displacement_m" in guards:
        max_m = length_m(guards["max_displacement_m"], diagonal, "guards.max_displacement_m")
    return keep_out, max_m


def _normals(positions: np.ndarray, triangles: np.ndarray):
    if len(triangles) == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0,), dtype=np.float64)
    a = positions[triangles[:, 0]]
    b = positions[triangles[:, 1]]
    c = positions[triangles[:, 2]]
    face = np.cross(b - a, c - a)
    lengths = np.linalg.norm(face, axis=1)
    unit = np.zeros_like(face)
    mask = lengths > 0.0
    unit[mask] = face[mask] / lengths[mask, None]
    return unit, lengths


def new_foldovers(start: np.ndarray, proposed: np.ndarray, triangles: np.ndarray) -> int:
    """Triangles that were valid at ``start`` and are flipped or collapsed now."""
    if len(triangles) == 0:
        return 0
    base, base_len = _normals(start, triangles)
    now, now_len = _normals(proposed, triangles)
    was_face = base_len > 1e-12
    if np.any(was_face):
        median = float(np.median(base_len[was_face]))
        was_face = base_len > max(1e-12, median * _SLIVER_OF_MEDIAN)
    dots = np.einsum("ij,ij->i", base, now)
    flipped = was_face & ((dots < -1e-6) | (now_len <= 1e-12))
    return int(np.count_nonzero(flipped))


def limit_displacement(original: np.ndarray, proposed: np.ndarray, max_m: float | None):
    """Pull vertices back onto the sphere of radius ``max_m`` around ``original``."""
    if max_m is None:
        return proposed, 0
    delta = proposed - original
    distance = np.linalg.norm(delta, axis=1)
    over = distance > max_m + 1e-15
    result = np.array(proposed, dtype=np.float64, copy=True)
    if np.any(over):
        scale = (max_m / distance[over])[:, None]
        result[over] = original[over] + delta[over] * scale
    return result, int(np.count_nonzero(over))


def clamp_foldovers(start: np.ndarray, current: np.ndarray, proposed: np.ndarray, triangles: np.ndarray):
    """Scale the step from ``current`` toward ``proposed`` until no new foldover remains.

    ``start`` is the call's original positions, which define "new". Returns
    ``(positions, scale)``. Scale 1 means nothing was clamped.
    """
    if new_foldovers(start, proposed, triangles) == 0:
        return proposed, 1.0
    lo = 0.0
    hi = 1.0
    best = 0.0
    delta = proposed - current
    for _ in range(16):
        mid = (lo + hi) * 0.5
        candidate = current + delta * mid
        if new_foldovers(start, candidate, triangles) == 0:
            best = mid
            lo = mid
        else:
            hi = mid
    return current + delta * best, best


def hold_vertices(original: np.ndarray, proposed: np.ndarray, hold: np.ndarray) -> np.ndarray:
    """Copy ``original`` onto ``hold`` so those vertices stay bit-equal."""
    if hold is None or not np.any(hold):
        return proposed
    result = np.array(proposed, dtype=np.float64, copy=True)
    result[hold] = original[hold]
    return result
