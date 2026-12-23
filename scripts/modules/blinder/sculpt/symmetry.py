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

``radial`` replicates weights and displacement by N-fold rotation around X, Y,
or Z through the bounding-box centre. ``tiled`` does the same with periodic
translations. ``combo`` composes mirror, radial, and tiled transforms and
matches partners on the existing vertices. ``mirror_copy`` writes one side of
a mirror plane from the other. ``break_symmetry`` applies a seeded offset on
one side of an axis.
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
_SYM_KEYS = ("mirror", "radial", "tiled", "combo")
_RADIAL_KEYS = ("axis", "count", "radial_count", "tolerance_m")
_TILED_KEYS = ("axes", "axis", "step_m", "step", "count", "tolerance_m")
_COMBO_KEYS = ("mirror", "radial", "tiled")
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


def mirror_motion(current: np.ndarray, proposed: np.ndarray, weights: np.ndarray, resolved) -> np.ndarray:
    """Mirror an op's displacement with the same directions as the region field.

    ``both`` replaces the move on matched, weighted vertices with the average of
    their move and the reflection of the partner's move. ``copy_left_to_right``
    and ``copy_right_to_left`` replace only the destination side. Weight 0
    vertices stay at ``proposed``, which is the op result. Radial, tiled, and
    combo symmetry average the inverse-transformed partner moves.
    """
    apply = getattr(resolved, "apply_motion", None)
    if apply is not None:
        return apply(current, proposed, weights)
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
            "symmetry must be none, x, y, z, auto_x, auto_y, auto_z, or an object with mirror, radial, tiled, or combo.",
            path,
            {"valid_values": list(CALL_STRINGS), "valid_keys": list(_SYM_KEYS)},
        )
    unknown = sorted(set(spec) - set(_SYM_KEYS))
    if unknown:
        _fail(
            f"Unknown symmetry key {unknown[0]!r}. Valid keys: {list(_SYM_KEYS)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(_SYM_KEYS), "unknown": unknown},
        )
    present = [name for name in _SYM_KEYS if name in spec]
    if not present:
        _fail(
            "symmetry object requires mirror, radial, tiled, or combo.",
            path,
            {"valid_keys": list(_SYM_KEYS)},
        )
    if present == ["mirror"]:
        mirror = spec["mirror"]
        if not isinstance(mirror, dict):
            _fail("mirror must be an object with plane.", f"{path}.mirror", {})
        point, normal, tolerance, mode = _mirror_spec(mirror, positions, f"{path}.mirror", False)
        return ResolvedSymmetry(point, normal, tolerance, mode, positions)
    if present == ["radial"]:
        return _resolve_radial(spec["radial"], positions, f"{path}.radial")
    if present == ["tiled"]:
        return _resolve_tiled(spec["tiled"], positions, f"{path}.tiled")
    combo = spec["combo"] if "combo" in spec else spec
    return _resolve_combo(combo, positions, f"{path}.combo" if "combo" in spec else path)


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


def _axis_vector(value, path: str) -> np.ndarray:
    if isinstance(value, str):
        key = value.strip().lower()
        if key in _AXIS:
            return _AXIS[key].copy()
        _fail("axis must be x, y, z, or an axis-aligned [x, y, z].", path, {"valid": ["x", "y", "z"]})
    vector = _vec3(value, path)
    length = float(np.linalg.norm(vector))
    if length == 0.0:
        _fail("axis must be non-zero.", path, {})
    unit = vector / length
    axis_index = int(np.argmax(np.abs(unit)))
    aligned = np.zeros(3, dtype=np.float64)
    aligned[axis_index] = 1.0 if unit[axis_index] >= 0.0 else -1.0
    if float(np.linalg.norm(unit - aligned)) > 1e-6 and float(np.linalg.norm(unit + aligned)) > 1e-6:
        # Accept a nearly axis-aligned vector; reject a diagonal axis.
        if abs(float(unit[axis_index])) < 0.999:
            _fail("axis must be aligned with X, Y, or Z.", path, {})
    out = np.zeros(3, dtype=np.float64)
    out[axis_index] = 1.0
    return out


def _count(value, path: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        _fail(f"{path} must be an integer >= {minimum}.", path, {})
    return int(value)


def _rotation_matrix(axis: np.ndarray, angle: float) -> np.ndarray:
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / np.linalg.norm(axis)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    x, y, z = (float(axis[0]), float(axis[1]), float(axis[2]))
    cross = np.array(
        [[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]],
        dtype=np.float64,
    )
    outer = np.outer(axis, axis)
    return cosine * np.eye(3) + sine * cross + (1.0 - cosine) * outer


def _reflect_matrix(normal: np.ndarray) -> np.ndarray:
    normal = np.asarray(normal, dtype=np.float64)
    return np.eye(3) - 2.0 * np.outer(normal, normal)


class _Xform:
    __slots__ = ("rotation", "translation")

    def __init__(self, rotation: np.ndarray, translation: np.ndarray):
        self.rotation = np.asarray(rotation, dtype=np.float64)
        self.translation = np.asarray(translation, dtype=np.float64)

    def apply_point(self, positions: np.ndarray, center: np.ndarray) -> np.ndarray:
        return center + (positions - center) @ self.rotation.T + self.translation

    def apply_vector(self, vectors: np.ndarray) -> np.ndarray:
        return vectors @ self.rotation.T

    def inverse_vector(self, vectors: np.ndarray) -> np.ndarray:
        return vectors @ self.rotation

    def compose(self, other: "_Xform") -> "_Xform":
        """Return ``other`` after ``self``."""
        rotation = other.rotation @ self.rotation
        translation = other.rotation @ self.translation + other.translation
        return _Xform(rotation, translation)

    def is_identity(self) -> bool:
        return bool(np.allclose(self.rotation, np.eye(3), atol=1e-12) and np.allclose(self.translation, 0.0, atol=1e-12))


def _identity() -> _Xform:
    return _Xform(np.eye(3), np.zeros(3, dtype=np.float64))


def _unique_xforms(items: list[_Xform]) -> list[_Xform]:
    kept: list[_Xform] = []
    for item in items:
        if any(
            np.allclose(item.rotation, prev.rotation, atol=1e-10) and np.allclose(item.translation, prev.translation, atol=1e-10)
            for prev in kept
        ):
            continue
        kept.append(item)
    return kept


class ResolvedGroupSymmetry:
    """Radial, tiled, or combo symmetry on existing vertices."""

    def __init__(self, kind: str, center: np.ndarray, transforms: list[_Xform], tolerance: float, positions: np.ndarray, meta: dict):
        self.kind = kind
        self.center = np.asarray(center, dtype=np.float64)
        self.transforms = [item for item in transforms if not item.is_identity()]
        self.tolerance = float(tolerance)
        self.meta = dict(meta)
        coordinates = np.asarray(positions, dtype=np.float64)
        tree = position_kdtree(coordinates) if len(coordinates) else None
        self.partners: list[tuple[_Xform, np.ndarray, np.ndarray]] = []
        errors = []
        unmatched_mask = np.zeros((len(coordinates),), dtype=bool)
        for xform in self.transforms:
            distances = np.zeros((len(coordinates),), dtype=np.float64)
            indices = np.zeros((len(coordinates),), dtype=np.int64)
            if tree is not None:
                mapped = xform.apply_point(coordinates, self.center)
                for index in range(len(coordinates)):
                    sample = mapped[index]
                    _co, found, distance = tree.find((float(sample[0]), float(sample[1]), float(sample[2])))
                    distances[index] = float(distance)
                    indices[index] = int(found)
            self.partners.append((xform, distances, indices))
            if len(distances):
                errors.append(distances)
                unmatched_mask |= distances > self.tolerance
        if errors:
            stacked = np.max(np.stack(errors, axis=0), axis=0)
        else:
            stacked = np.zeros((len(coordinates),), dtype=np.float64)
        self.distances = stacked
        self.unmatched_mask = unmatched_mask

    def stats(self) -> dict:
        count = int(self.distances.shape[0])
        if count == 0:
            max_error = 0.0
            mean_error = 0.0
            unmatched = 0
        else:
            max_error = float(self.distances.max())
            mean_error = float(self.distances.mean())
            unmatched = int(np.count_nonzero(self.unmatched_mask))
        report = {
            "kind": self.kind,
            "tolerance_m": float(self.tolerance),
            "max_error_m": max_error,
            "mean_error_m": mean_error,
            "unmatched": unmatched,
            "center": [float(item) for item in self.center],
        }
        report.update(self.meta)
        return report

    def mirror_weights(self, weights: np.ndarray) -> np.ndarray:
        out = np.array(weights, dtype=np.float64, copy=True)
        if len(out) == 0:
            return out
        source = np.asarray(weights, dtype=np.float64)
        for _xform, distances, indices in self.partners:
            matched = distances <= self.tolerance
            merged = np.maximum(out, source[indices])
            out[matched] = merged[matched]
        return out

    def apply_motion(self, current: np.ndarray, proposed: np.ndarray, weights: np.ndarray) -> np.ndarray:
        if len(current) == 0:
            return proposed
        delta = proposed - current
        accum = np.array(delta, dtype=np.float64, copy=True)
        counts = np.ones((len(current),), dtype=np.float64)
        for xform, distances, indices in self.partners:
            matched = distances <= self.tolerance
            mapped = xform.inverse_vector(delta[indices])
            accum[matched] += mapped[matched]
            counts[matched] += 1.0
        averaged = accum / counts[:, None]
        active = np.asarray(weights, dtype=np.float64) > 0.0
        out = np.array(proposed, dtype=np.float64, copy=True)
        out[active] = current[active] + averaged[active]
        return out


def _parse_radial(spec, path: str):
    if not isinstance(spec, dict):
        _fail("radial must be an object with axis and count.", path, {"valid_keys": list(_RADIAL_KEYS)})
    unknown = sorted(set(spec) - set(_RADIAL_KEYS))
    if unknown:
        _fail(f"Unknown radial key {unknown[0]!r}.", f"{path}.{unknown[0]}", {"valid_keys": list(_RADIAL_KEYS)})
    if "axis" not in spec:
        _fail("radial requires axis.", f"{path}.axis", {"required": ["axis"]})
    axis = _axis_vector(spec["axis"], f"{path}.axis")
    if "radial_count" in spec and "count" in spec and spec["radial_count"] != spec["count"]:
        _fail("radial count and radial_count must match.", f"{path}.count", {})
    raw_count = spec["radial_count"] if "radial_count" in spec else spec.get("count")
    if raw_count is None:
        _fail("radial requires count >= 2.", f"{path}.count", {"required": ["count"]})
    count = _count(raw_count, f"{path}.count", 2)
    tolerance = _tolerance(spec.get("tolerance_m"), f"{path}.tolerance_m")
    return axis, count, tolerance


def _radial_xforms(axis: np.ndarray, count: int) -> list[_Xform]:
    items = [_identity()]
    for step in range(1, count):
        angle = (2.0 * math.pi * step) / float(count)
        items.append(_Xform(_rotation_matrix(axis, angle), np.zeros(3, dtype=np.float64)))
    return items


def _resolve_radial(spec, positions: np.ndarray, path: str) -> ResolvedGroupSymmetry:
    axis, count, tolerance = _parse_radial(spec, path)
    center = bbox_center(positions)
    return ResolvedGroupSymmetry(
        "radial",
        center,
        _radial_xforms(axis, count),
        tolerance,
        positions,
        {"axis": [float(item) for item in axis], "count": count, "radial_count": count},
    )


def _parse_tiled(spec, path: str):
    if not isinstance(spec, dict):
        _fail("tiled must be an object with axes and step_m.", path, {"valid_keys": list(_TILED_KEYS)})
    unknown = sorted(set(spec) - set(_TILED_KEYS))
    if unknown:
        _fail(f"Unknown tiled key {unknown[0]!r}.", f"{path}.{unknown[0]}", {"valid_keys": list(_TILED_KEYS)})
    axes_value = spec.get("axes", spec.get("axis"))
    if axes_value is None:
        _fail("tiled requires axes.", f"{path}.axes", {"required": ["axes"]})
    if isinstance(axes_value, str) or (isinstance(axes_value, list) and len(axes_value) == 3 and all(_is_number(v) for v in axes_value)):
        axes_list = [axes_value]
    elif isinstance(axes_value, list) and axes_value:
        axes_list = axes_value
    else:
        _fail("tiled.axes must be x|y|z or a list of those axes.", f"{path}.axes", {})
    axes = [_axis_vector(item, f"{path}.axes") for item in axes_list]
    step_value = spec.get("step_m", spec.get("step"))
    if step_value is None:
        _fail("tiled requires step_m.", f"{path}.step_m", {"required": ["step_m"]})
    steps = []
    if _is_number(step_value):
        if float(step_value) == 0.0 or not np.isfinite(float(step_value)):
            _fail("tiled.step_m must be a finite non-zero number.", f"{path}.step_m", {})
        steps = [abs(float(step_value))] * len(axes)
    elif isinstance(step_value, list) and len(step_value) == len(axes) and all(_is_number(v) for v in step_value):
        for item in step_value:
            if float(item) == 0.0 or not np.isfinite(float(item)):
                _fail("tiled.step_m entries must be finite and non-zero.", f"{path}.step_m", {})
            steps.append(abs(float(item)))
    elif isinstance(step_value, list) and len(step_value) == 3 and all(_is_number(v) for v in step_value) and len(axes) == 1:
        axis_index = int(np.argmax(np.abs(axes[0])))
        step = float(step_value[axis_index])
        if step == 0.0:
            _fail("tiled.step must be non-zero on the tiled axis.", f"{path}.step", {})
        steps = [abs(step)]
    else:
        _fail("tiled.step_m must be a number or a list matching axes.", f"{path}.step_m", {})
    neighbor = 1 if "count" not in spec else _count(spec["count"], f"{path}.count", 1)
    tolerance = _tolerance(spec.get("tolerance_m"), f"{path}.tolerance_m")
    return axes, steps, neighbor, tolerance


def _tiled_xforms(axes: list[np.ndarray], steps: list[float], neighbor: int) -> list[_Xform]:
    offsets = [np.zeros(3, dtype=np.float64)]
    for axis, step in zip(axes, steps):
        nxt = []
        for base in offsets:
            for multiple in range(-neighbor, neighbor + 1):
                nxt.append(base + axis * (step * multiple))
        offsets = nxt
    items = [_Xform(np.eye(3), offset) for offset in offsets]
    return _unique_xforms(items)


def _resolve_tiled(spec, positions: np.ndarray, path: str) -> ResolvedGroupSymmetry:
    axes, steps, neighbor, tolerance = _parse_tiled(spec, path)
    center = bbox_center(positions)
    return ResolvedGroupSymmetry(
        "tiled",
        center,
        _tiled_xforms(axes, steps, neighbor),
        tolerance,
        positions,
        {
            "axes": [[float(v) for v in axis] for axis in axes],
            "step_m": [float(item) for item in steps],
            "count": neighbor,
        },
    )


def _combo_parts(spec, path: str) -> dict:
    if isinstance(spec, list):
        merged: dict = {}
        for index, item in enumerate(spec):
            if not isinstance(item, dict) or len(item) != 1:
                _fail("combo list items must be {mirror}, {radial}, or {tiled}.", f"{path}[{index}]", {})
            key = next(iter(item))
            if key not in _COMBO_KEYS:
                _fail(f"Unknown combo key {key!r}.", f"{path}[{index}].{key}", {"valid_keys": list(_COMBO_KEYS)})
            if key in merged:
                _fail(f"combo repeats {key}.", f"{path}[{index}].{key}", {})
            merged[key] = item[key]
        spec = merged
    if not isinstance(spec, dict):
        _fail("combo must be an object or a list of symmetry objects.", path, {"valid_keys": list(_COMBO_KEYS)})
    unknown = sorted(set(spec) - set(_COMBO_KEYS))
    if unknown:
        _fail(f"Unknown combo key {unknown[0]!r}.", f"{path}.{unknown[0]}", {"valid_keys": list(_COMBO_KEYS)})
    present = [name for name in _COMBO_KEYS if name in spec]
    if len(present) < 2:
        _fail("combo needs at least two of mirror, radial, and tiled.", path, {"valid_keys": list(_COMBO_KEYS)})
    return spec


def _resolve_combo(spec, positions: np.ndarray, path: str) -> ResolvedGroupSymmetry:
    parts = _combo_parts(spec, path)
    transforms = [_identity()]
    meta: dict = {"parts": []}
    tolerance = DEFAULT_TOLERANCE_M
    if "mirror" in parts:
        mirror = parts["mirror"]
        if not isinstance(mirror, dict):
            _fail("mirror must be an object with plane.", f"{path}.mirror", {})
        point, normal, tolerance_m, mode = _mirror_spec(mirror, positions, f"{path}.mirror", False)
        if mode != "both":
            _fail("combo mirror mode must be both.", f"{path}.mirror.mode", {})
        tolerance = tolerance_m
        reflect = _Xform(_reflect_matrix(normal), np.zeros(3, dtype=np.float64))
        # Mirror plane may be offset from the bbox centre. Bake the plane point
        # into the translation so p' = reflect(p) about that plane.
        center = bbox_center(positions)
        # T(p) = point + R (p - point) = center + R (p - center) + (point - center) - R (point - center)
        translation = (point - center) - reflect.rotation @ (point - center)
        reflect = _Xform(reflect.rotation, translation)
        transforms = _unique_xforms(transforms + [item.compose(reflect) for item in transforms])
        meta["parts"].append("mirror")
        meta["plane"] = _plane_dict(point, normal)
        meta["mirror_mode"] = mode
    if "radial" in parts:
        axis, count, tolerance_m = _parse_radial(parts["radial"], f"{path}.radial")
        tolerance = min(tolerance, tolerance_m)
        radial = _radial_xforms(axis, count)
        transforms = _unique_xforms([base.compose(step) for base in transforms for step in radial])
        meta["parts"].append("radial")
        meta["axis"] = [float(item) for item in axis]
        meta["count"] = count
        meta["radial_count"] = count
    if "tiled" in parts:
        axes, steps, neighbor, tolerance_m = _parse_tiled(parts["tiled"], f"{path}.tiled")
        tolerance = min(tolerance, tolerance_m)
        tiled = _tiled_xforms(axes, steps, neighbor)
        transforms = _unique_xforms([base.compose(step) for base in transforms for step in tiled])
        meta["parts"].append("tiled")
        meta["axes"] = [[float(v) for v in axis] for axis in axes]
        meta["step_m"] = [float(item) for item in steps]
    center = bbox_center(positions)
    return ResolvedGroupSymmetry("combo", center, transforms, tolerance, positions, meta)


_COPY_DIRECTIONS = {
    "+to-": "+to-",
    "-to+": "-to+",
    "copy_right_to_left": "+to-",
    "copy_left_to_right": "-to+",
    "positive_to_negative": "+to-",
    "negative_to_positive": "-to+",
}


def mirror_copy_target(positions: np.ndarray, spec: dict, path: str):
    """Copy one side of a mirror plane onto the other. Returns ``(target, context)``."""
    plane = spec.get("plane", spec.get("axis", "x"))
    direction = spec.get("direction", "+to-")
    if direction not in _COPY_DIRECTIONS:
        _fail(
            "direction must be +to-, -to+, copy_right_to_left, or copy_left_to_right.",
            f"{path}.direction",
            {"valid": sorted(_COPY_DIRECTIONS)},
        )
    chosen = _COPY_DIRECTIONS[direction]
    if isinstance(plane, str) and plane in AXIS_NAMES:
        point = np.zeros(3, dtype=np.float64)
        normal = _AXIS[plane].copy()
    else:
        point, normal = _explicit_plane(plane, positions, f"{path}.plane", True)
    signed = (positions - point) @ normal
    target = np.array(positions, dtype=np.float64, copy=True)
    source = signed > 1e-9 if chosen == "+to-" else signed < -1e-9
    dest = signed < -1e-9 if chosen == "+to-" else signed > 1e-9
    source_index = np.flatnonzero(source)
    distances = np.zeros((len(positions),), dtype=np.float64)
    if len(positions) and len(source_index):
        tree = position_kdtree(positions[source_index])
        dest_index = np.flatnonzero(dest)
        reflected_dest = positions[dest_index] - (2.0 * signed[dest_index])[:, None] * normal
        limit = None
        if "tolerance_m" in spec:
            limit = _tolerance(spec.get("tolerance_m"), f"{path}.tolerance_m")
        for local, vertex in enumerate(dest_index):
            sample = reflected_dest[local]
            _co, found, distance = tree.find((float(sample[0]), float(sample[1]), float(sample[2])))
            distances[vertex] = float(distance)
            if limit is not None and float(distance) > limit:
                continue
            partner = int(source_index[int(found)])
            partner_signed = float((positions[partner] - point) @ normal)
            target[vertex] = positions[partner] - (2.0 * partner_signed) * normal
        on_plane = np.abs(signed) <= 1e-9
        target[on_plane] = positions[on_plane] - signed[on_plane, None] * normal
    tolerance = (
        _tolerance(spec.get("tolerance_m"), f"{path}.tolerance_m")
        if "tolerance_m" in spec
        else DEFAULT_TOLERANCE_M
    )
    before_distances, _indices = mirror_nearest(positions, point, normal)
    before = _error_dict(before_distances, DEFAULT_TOLERANCE_M)
    context = {
        "point": point,
        "normal": normal,
        "tolerance": tolerance,
        "direction": chosen,
        "before": before,
    }
    return target, context


def _hash01(positions: np.ndarray, seed: int) -> np.ndarray:
    scaled = (
        positions[:, 0] * 12.9898
        + positions[:, 1] * 78.233
        + positions[:, 2] * 37.719
        + float(seed) * 0.173
    )
    hashed = np.sin(scaled) * 43758.5453
    return hashed - np.floor(hashed)


def break_symmetry_target(positions: np.ndarray, normals: np.ndarray, spec: dict, path: str):
    """Seeded one-sided offset. Returns ``(target, context)``."""
    axis = _axis_vector(spec.get("axis", "x"), f"{path}.axis")
    side = spec.get("side", "positive")
    if side in ("+", "right", "positive"):
        sign = 1.0
        side_name = "positive"
    elif side in ("-", "left", "negative"):
        sign = -1.0
        side_name = "negative"
    else:
        _fail("side must be positive or negative.", f"{path}.side", {"valid": ["positive", "negative"]})
    amount = spec.get("amount_m", 0.002)
    if not _is_number(amount) or not np.isfinite(float(amount)):
        _fail("amount_m must be a finite number.", f"{path}.amount_m", {})
    amount = float(amount)
    seed = spec.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        _fail("seed must be an integer.", f"{path}.seed", {})
    center = bbox_center(positions)
    signed = (positions - center) @ axis
    mask = signed * sign > 1e-9
    hashed = _hash01(positions, int(seed))
    offset = ((hashed * 2.0) - 1.0) * amount
    target = np.array(positions, dtype=np.float64, copy=True)
    if np.any(mask):
        direction = np.asarray(normals, dtype=np.float64)
        lengths = np.linalg.norm(direction, axis=1)
        usable = mask & (lengths > 1e-12)
        unit = np.zeros_like(direction)
        unit[usable] = direction[usable] / lengths[usable, None]
        fallback = mask & ~usable
        unit[fallback] = axis
        target[mask] = positions[mask] + unit[mask] * offset[mask, None]
    context = {
        "axis": [float(item) for item in axis],
        "side": side_name,
        "amount_m": amount,
        "seed": int(seed),
        "moved": int(np.count_nonzero(mask)),
    }
    return target, context
