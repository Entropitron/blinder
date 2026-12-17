# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Clamp a sculpt step: keep-out, a max distance from the call's start, and foldovers.

A foldover is a fan-triangle whose unit normal has flipped relative to the
positions at the start of the call (dot product < -1e-6), or a triangle that
collapsed to zero area. Triangles that were already slivers (area at or
below 1e-4 of the median face area, and anything at or below 1e-12) do not
veto the step. Vertices of a remaining new foldover are scaled back until
that face is clean. Vertices that are not on a new foldover keep the step.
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


def _clean_faces(start: np.ndarray, triangles: np.ndarray):
    """Unit normals at ``start``, and the faces large enough to veto a step."""
    base, base_len = _normals(start, triangles)
    was_face = base_len > 1e-12
    if np.any(was_face):
        median = float(np.median(base_len[was_face]))
        was_face = base_len > max(1e-12, median * _SLIVER_OF_MEDIAN)
    return base, was_face


def _flipped(base: np.ndarray, was_face: np.ndarray, proposed: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    now, now_len = _normals(proposed, triangles)
    dots = np.einsum("ij,ij->i", base, now)
    return was_face & ((dots < -1e-6) | (now_len <= 1e-12))


def new_foldovers(start: np.ndarray, proposed: np.ndarray, triangles: np.ndarray) -> int:
    """Triangles that were valid at ``start`` and are flipped or collapsed now."""
    if len(triangles) == 0:
        return 0
    base, was_face = _clean_faces(start, triangles)
    return int(np.count_nonzero(_flipped(base, was_face, proposed, triangles)))


def foldover_detail(index: int, scale: float) -> str:
    """Guard text. ``scale`` is the smallest factor on a vertex of a new foldover."""
    return (
        f"ops[{index}] held back vertices of new foldovers "
        f"(minimum scale {scale:.6f}). Other vertices kept the step."
    )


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
    """Pull back only vertices of new foldovers.

    ``start`` is the call's original positions, which define "new". Each pass
    halves the step on vertices of faces that are still flipped. Faces that
    stay clean keep the full step, so one thin fin cannot shrink a 7 mm
    inflate of the rest of the mesh. Returns ``(positions, scale)``. ``scale``
    is 1 when nothing was clamped, otherwise the smallest per-vertex factor.
    """
    if len(triangles) == 0 or len(current) == 0:
        return proposed, 1.0
    base, was_face = _clean_faces(start, triangles)
    if not np.any(_flipped(base, was_face, proposed, triangles)):
        return proposed, 1.0
    delta = proposed - current
    scale = np.ones(len(current), dtype=np.float64)
    candidate = proposed
    for _ in range(16):
        flipped = _flipped(base, was_face, candidate, triangles)
        if not np.any(flipped):
            break
        scale[triangles[flipped].reshape(-1)] *= 0.5
        candidate = current + delta * scale[:, None]
    return candidate, float(scale.min())


def hold_vertices(original: np.ndarray, proposed: np.ndarray, hold: np.ndarray) -> np.ndarray:
    """Copy ``original`` onto ``hold`` so those vertices stay bit-equal."""
    if hold is None or not np.any(hold):
        return proposed
    result = np.array(proposed, dtype=np.float64, copy=True)
    result[hold] = original[hold]
    return result
