# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mirror symmetry for ``blinder_sculpt``.

Symmetry applies to the region field, then the op runs, then the same directions
are applied to the displacement so a mirrored mask does not leave a one-sided
move. Weight 0 vertices are left untouched. A vertex's partner is
the nearest vertex to its reflection across the plane (``measure.mirror_nearest``).
The partner is unmatched when that distance is greater than the tolerance
(default 0.001 m). Unmatched vertices keep their own weight and are not moved
by ``symmetrize``.

Left is the negative side of the unit normal (``dot(position - point, normal) < 0``).
Right is the positive side. ``both`` (the default) takes the max of a vertex
weight and its partner's weight. ``copy_left_to_right`` writes the partner
weight onto matched right vertices and leaves the left side unchanged.
``copy_right_to_left`` does the opposite.

``symmetrize`` uses the same directions on positions. ``both`` moves each
matched vertex to the midpoint of itself and the reflection of its partner.
``copy_left_to_right`` leaves the left side and moves matched right vertices
onto the reflection of their partners. ``copy_right_to_left`` leaves the right
side and moves the left.

Axis planes (``x``, ``y``, ``z``) pass through the bounding-box centre of the
positions being mirrored, the same centre ``measure`` uses. ``auto_x``,
``auto_y``, and ``auto_z`` search normals within ``AUTO_CONE_DEG`` of that
axis, through the same centre, and keep the normal with the lowest mean
mirror error. The cone stops a second principal plane of a rotated body
(near 90 degrees minus the rotation) from winning the search. The chosen
plane is returned with its normal in the positive half of the hint axis.

``radial``, ``tiled``, and ``combo`` are later. ``mirror_copy`` and
``break_symmetry`` are later ops and are rejected in ``ops.py``.
"""

from __future__ import annotations

import math

import numpy as np

from .measure import mirror_nearest, position_kdtree
from .regions import InputError

DEFAULT_TOLERANCE_M = 0.001
AUTO_CONE_DEG = 45.0
MODES = ("copy_left_to_right", "copy_right_to_left", "both")
AXIS_NAMES = ("x", "y", "z")
CALL_STRINGS = ("none", "x", "y", "z", "auto_x", "auto_y", "auto_z")
LATER = ("radial", "tiled", "combo")
_AXIS = {
    "x": np.array([1.0, 0.0, 0.0], dtype=np.float64),
    "y": np.array([0.0, 1.0, 0.0], dtype=np.float64),
    "z": np.array([0.0, 0.0, 1.0], dtype=np.float64),
}
_MIRROR_KEYS = ("plane", "tolerance_m", "mode")


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _vec3(value, path: str) -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3 or not all(_is_number(item) for item in value):
        _fail(f"Expected [x, y, z] at {path}.", path, {})
    vector = np.array([float(item) for item in value], dtype=np.float64)
    if not np.all(np.isfinite(vector)):
        _fail(f"Expected a finite [x, y, z] at {path}.", path, {})
    return vector


def _unit(normal: np.ndarray, path: str) -> np.ndarray:
    length = float(np.linalg.norm(normal))
    if length == 0.0 or not np.isfinite(length):
        _fail("plane.normal must be non-zero.", path, {})
    return normal / length


def bbox_center(positions: np.ndarray) -> np.ndarray:
    """Centre of the axis-aligned bounding box, matching ``measure``."""
    if len(positions) == 0:
        return np.zeros((3,), dtype=np.float64)
    return (positions.min(axis=0) + positions.max(axis=0)) * 0.5


def _plane_dict(point: np.ndarray, normal: np.ndarray) -> dict:
    return {
        "point": [float(item) for item in point],
        "normal": [float(item) for item in normal],
    }


def _tolerance(value, path: str) -> float:
    if value is None:
        return DEFAULT_TOLERANCE_M
    if not _is_number(value) or not np.isfinite(value) or float(value) < 0.0:
        _fail("tolerance_m must be a finite number >= 0.", path, {})
    return float(value)


def _direction(value, path: str) -> str:
    if value is None:
        return "both"
    if value not in MODES:
        _fail(
            f"direction must be one of {list(MODES)}.",
            path,
            {"valid": list(MODES)},
        )
    return value


def _mode(value, path: str) -> str:
    if value is None:
        return "both"
    if value not in MODES:
        _fail(
            f"mode must be one of {list(MODES)}.",
            path,
            {"valid": list(MODES)},
        )
    return value


def _frame(axis: np.ndarray):
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / np.linalg.norm(axis)
    helper = np.array([0.0, 0.0, 1.0]) if abs(float(axis[2])) < 0.9 else np.array([0.0, 1.0, 0.0])
    tangent = np.cross(axis, helper)
    tangent = tangent / np.linalg.norm(tangent)
    bitangent = np.cross(axis, tangent)
    return axis, tangent, bitangent


def _tilted(frame, theta_deg: float, phi_deg: float) -> np.ndarray:
    axis, tangent, bitangent = frame
    if theta_deg <= 1e-12:
        return np.array(axis, dtype=np.float64, copy=True)
    theta = math.radians(theta_deg)
    phi = math.radians(phi_deg)
    normal = axis * math.cos(theta) + (tangent * math.cos(phi) + bitangent * math.sin(phi)) * math.sin(theta)
    length = float(np.linalg.norm(normal))
    if length == 0.0:
        return np.array(axis, dtype=np.float64, copy=True)
    return normal / length


def detect_normal(positions: np.ndarray, axis_name: str) -> np.ndarray:
    """Unit normal within ``AUTO_CONE_DEG`` of ``axis_name`` with the lowest mean error.

    The normal stays in the positive half of the hint axis. A tie keeps the
    smaller angle from the axis, then the smaller azimuth.
    """
    axis = _AXIS[axis_name].copy()
    if len(positions) == 0:
        return axis
    frame = _frame(axis)
    point = bbox_center(positions)
    tree = position_kdtree(positions)
    best_key = None
    best_normal = axis

    def consider(theta_deg: float, phi_deg: float) -> None:
        nonlocal best_key, best_normal
        theta = min(AUTO_CONE_DEG, max(0.0, float(theta_deg)))
        phi = float(phi_deg) % 360.0
        normal = _tilted(frame, theta, phi)
        distances, _indices = mirror_nearest(positions, point, normal, tree=tree)
        score = float(distances.mean()) if len(distances) else 0.0
        key = (score, theta, phi)
        if best_key is None or key < best_key:
            best_key = key
            best_normal = normal

    consider(0.0, 0.0)
    theta = 5.0
    while theta <= AUTO_CONE_DEG + 1e-9:
        phi = 0.0
        while phi < 360.0 - 1e-9:
            consider(theta, phi)
            phi += 10.0
        theta += 5.0
    theta_step = 5.0
    phi_step = 10.0
    center_theta = best_key[1]
    center_phi = best_key[2]
    for _ in range(8):
        theta_step *= 0.5
        phi_step *= 0.5
        for step_i in (-1, 0, 1):
            for step_j in (-1, 0, 1):
                consider(center_theta + step_i * theta_step, center_phi + step_j * phi_step)
        center_theta = best_key[1]
        center_phi = best_key[2]
        if theta_step < 0.2 and phi_step < 0.2:
            break
    return best_normal


def _axis_plane(positions: np.ndarray, axis_name: str, auto: bool):
    point = bbox_center(positions)
    if auto:
        normal = detect_normal(positions, axis_name)
    else:
        normal = _AXIS[axis_name].copy()
    return point, normal


def _explicit_plane(plane, positions: np.ndarray, path: str, allow_auto: bool):
    if isinstance(plane, str):
        if plane in AXIS_NAMES:
            return _axis_plane(positions, plane, False)
        if allow_auto and plane.startswith("auto_") and plane[5:] in AXIS_NAMES:
            return _axis_plane(positions, plane[5:], True)
        valid = ["x", "y", "z"]
        if allow_auto:
            valid.extend(["auto_x", "auto_y", "auto_z"])
        _fail(
            "plane must be " + ", ".join(valid) + ", or {point, normal}.",
            path,
            {"valid_values": valid},
        )
    if not isinstance(plane, dict):
        _fail("plane must be x, y, z, or {point, normal}.", path, {})
    unknown = sorted(set(plane) - {"point", "normal"})
    if unknown:
        _fail(
            f"Unknown plane key {unknown[0]!r}.",
            path,
            {"valid_keys": ["point", "normal"]},
        )
    if "point" not in plane or "normal" not in plane:
        _fail("plane requires point and normal.", path, {"required": ["point", "normal"]})
    point = _vec3(plane["point"], path + ".point")
    normal = _unit(_vec3(plane["normal"], path + ".normal"), path + ".normal")
    return point, normal


def _error_dict(distances: np.ndarray, tolerance: float) -> dict:
    count = int(distances.shape[0])
    if count == 0:
        return {"max_error_m": 0.0, "mean_error_m": 0.0, "unmatched": 0}
    return {
        "max_error_m": float(distances.max()),
        "mean_error_m": float(distances.mean()),
        "unmatched": int(np.count_nonzero(distances > tolerance)),
    }


def asymmetry(positions: np.ndarray, point: np.ndarray, normal: np.ndarray, tolerance: float) -> dict:
    """Max, mean, and unmatched mirror error via :func:`measure.mirror_nearest`."""
    distances, _indices = mirror_nearest(positions, point, normal)
    return _error_dict(distances, tolerance)


class ResolvedSymmetry:
    """Field mirror for one call, from the positions at the start of the call."""

    def __init__(self, point, normal, tolerance: float, mode: str, positions: np.ndarray):
        self.point = np.asarray(point, dtype=np.float64)
        self.normal = np.asarray(normal, dtype=np.float64)
        self.tolerance = float(tolerance)
        self.mode = mode
        coordinates = np.asarray(positions, dtype=np.float64)
        self.signed = (coordinates - self.point) @ self.normal
        self.distances, self.indices = mirror_nearest(coordinates, self.point, self.normal)

    def stats(self) -> dict:
        count = int(self.distances.shape[0])
        if count == 0:
            max_error = 0.0
            mean_error = 0.0
            unmatched = 0
        else:
            max_error = float(self.distances.max())
            mean_error = float(self.distances.mean())
            unmatched = int(np.count_nonzero(self.distances > self.tolerance))
        return {
            "plane": _plane_dict(self.point, self.normal),
            "mode": self.mode,
            "tolerance_m": float(self.tolerance),
            "max_error_m": max_error,
            "mean_error_m": mean_error,
            "unmatched": unmatched,
        }

    def mirror_weights(self, weights: np.ndarray) -> np.ndarray:
        """Mirror a region field. Weight 0 stays 0 where neither side selected it."""
        out = np.array(weights, dtype=np.float64, copy=True)
        if len(out) == 0:
            return out
        matched = self.distances <= self.tolerance
        if self.mode == "both":
            merged = np.maximum(out, weights[self.indices])
            out[matched] = merged[matched]
            return out
        signed = self.signed
        if self.mode == "copy_left_to_right":
            side = matched & (signed > 0.0)
        else:
            side = matched & (signed < 0.0)
        out[side] = weights[self.indices[side]]
        return out


def mirror_motion(current: np.ndarray, proposed: np.ndarray, weights: np.ndarray, resolved: ResolvedSymmetry) -> np.ndarray:
    """Mirror an op's displacement with the same directions as the region field.

    ``both`` replaces the move on matched, weighted vertices with the average of
    their move and the reflection of the partner's move. ``copy_left_to_right``
    and ``copy_right_to_left`` replace only the destination side. Weight 0
    vertices stay at ``proposed``, which is the op result.
    """
    if len(current) == 0:
        return proposed
    delta = proposed - current
    partner = delta[resolved.indices]
    normal = resolved.normal
    reflected = partner - (2.0 * (partner @ normal))[:, None] * normal
    matched = resolved.distances <= resolved.tolerance
    active = matched & (np.asarray(weights, dtype=np.float64) > 0.0)
    out = np.array(proposed, dtype=np.float64, copy=True)
    if resolved.mode == "both":
        averaged = 0.5 * (delta + reflected)
        out[active] = current[active] + averaged[active]
        return out
    if resolved.mode == "copy_left_to_right":
        side = active & (resolved.signed > 0.0)
    else:
        side = active & (resolved.signed < 0.0)
    out[side] = current[side] + reflected[side]
    return out


def _later(spec: dict, path: str) -> None:
    present = [name for name in LATER if name in spec]
    if not present:
        return
    name = present[0]
    _fail(
        f"{name} symmetry is later and is not implemented. radial, tiled, and combo are later.",
        f"{path}.{name}",
        {"later": list(LATER)},
    )


def _mirror_spec(spec: dict, positions: np.ndarray, path: str, allow_auto: bool):
    unknown = sorted(set(spec) - set(_MIRROR_KEYS))
    if unknown:
        _fail(
            f"Unknown symmetry key {unknown[0]!r}. Valid keys: {list(_MIRROR_KEYS)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(_MIRROR_KEYS), "unknown": unknown},
        )
    if "plane" not in spec:
        _fail("mirror requires plane.", f"{path}.plane", {"required": ["plane"]})
    point, normal = _explicit_plane(spec["plane"], positions, f"{path}.plane", allow_auto)
    tolerance = _tolerance(spec.get("tolerance_m"), f"{path}.tolerance_m")
    mode = _mode(spec.get("mode"), f"{path}.mode")
    return point, normal, tolerance, mode


def resolve_symmetry(spec, mesh, path: str):
    """Return a :class:`ResolvedSymmetry`, or None when symmetry is omitted or none.

    ``mesh`` supplies the call-start positions. Axis and auto planes use their
    bounding-box centre.
    """
    if spec is None or spec == "none":
        return None
    positions = mesh.positions
    if isinstance(spec, str):
        if spec in AXIS_NAMES:
            point, normal = _axis_plane(positions, spec, False)
            return ResolvedSymmetry(point, normal, DEFAULT_TOLERANCE_M, "both", positions)
        if spec.startswith("auto_") and spec[5:] in AXIS_NAMES:
            point, normal = _axis_plane(positions, spec[5:], True)
            return ResolvedSymmetry(point, normal, DEFAULT_TOLERANCE_M, "both", positions)
        _fail(
            f"Unknown symmetry {spec!r}. Valid values: {list(CALL_STRINGS)}.",
            path,
            {"valid_values": list(CALL_STRINGS)},
        )
    if not isinstance(spec, dict):
        _fail(
            "symmetry must be none, x, y, z, auto_x, auto_y, auto_z, or {mirror: {...}}.",
            path,
            {"valid_values": list(CALL_STRINGS)},
        )
    _later(spec, path)
    unknown = sorted(set(spec) - {"mirror"})
    if unknown:
        _fail(
            f"Unknown symmetry key {unknown[0]!r}. Valid key: mirror. "
            "radial, tiled, and combo are later.",
            f"{path}.{unknown[0]}",
            {"valid_keys": ["mirror"], "later": list(LATER), "unknown": unknown},
        )
    if "mirror" not in spec:
        _fail(
            "symmetry object requires mirror. radial, tiled, and combo are later.",
            path,
            {"valid_keys": ["mirror"], "later": list(LATER)},
        )
    mirror = spec["mirror"]
    if not isinstance(mirror, dict):
        _fail("mirror must be an object with plane.", f"{path}.mirror", {})
    point, normal, tolerance, mode = _mirror_spec(mirror, positions, f"{path}.mirror", False)
    return ResolvedSymmetry(point, normal, tolerance, mode, positions)


def _reflect_partners(positions: np.ndarray, point: np.ndarray, normal: np.ndarray, indices: np.ndarray):
    partner = positions[indices]
    partner_signed = (partner - point) @ normal
    return partner - (2.0 * partner_signed)[:, None] * normal


def symmetric_target(positions: np.ndarray, plane_spec, direction, tolerance_m, path: str):
    """Return ``(target, context)`` before the region blend.

    ``target`` is a copy of ``positions`` with matched vertices moved. The
    caller blends it with region weights so weight 0 stays bit-equal.
    """
    tolerance = _tolerance(tolerance_m, f"{path}.tolerance_m")
    chosen = _direction(direction, f"{path}.direction")
    point, normal = _explicit_plane(plane_spec, positions, f"{path}.plane", True)
    distances, indices = mirror_nearest(positions, point, normal)
    matched = distances <= tolerance
    target = np.array(positions, dtype=np.float64, copy=True)
    if len(positions):
        reflected = _reflect_partners(positions, point, normal, indices)
        if chosen == "both":
            mid = 0.5 * (positions + reflected)
            target[matched] = mid[matched]
        else:
            signed = (positions - point) @ normal
            if chosen == "copy_left_to_right":
                side = matched & (signed > 0.0)
            else:
                side = matched & (signed < 0.0)
            target[side] = reflected[side]
    before = _error_dict(distances, tolerance)
    context = {
        "point": point,
        "normal": normal,
        "tolerance": tolerance,
        "direction": chosen,
        "before": before,
    }
    return target, context


def refresh_after(report: dict, positions: np.ndarray) -> dict:
    """Replace ``after`` with the mirror error of the post-guard positions."""
    point = np.asarray(report["plane"]["point"], dtype=np.float64)
    normal = np.asarray(report["plane"]["normal"], dtype=np.float64)
    after = asymmetry(positions, point, normal, float(report["tolerance_m"]))
    report["after"] = {
        "max_error_m": after["max_error_m"],
        "mean_error_m": after["mean_error_m"],
        "unmatched": after["unmatched"],
    }
    return report


def asymmetry_report(after_positions: np.ndarray, context: dict) -> dict:
    """Max and mean asymmetry before and after ``symmetrize``."""
    after = asymmetry(after_positions, context["point"], context["normal"], context["tolerance"])
    before = context["before"]
    return {
        "plane": _plane_dict(context["point"], context["normal"]),
        "direction": context["direction"],
        "tolerance_m": float(context["tolerance"]),
        "before": {
            "max_error_m": before["max_error_m"],
            "mean_error_m": before["mean_error_m"],
            "unmatched": before["unmatched"],
        },
        "after": {
            "max_error_m": after["max_error_m"],
            "mean_error_m": after["mean_error_m"],
            "unmatched": after["unmatched"],
        },
    }
