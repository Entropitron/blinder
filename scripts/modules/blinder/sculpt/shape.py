# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shape ops for ``blinder_sculpt``: draw, offset, grab, scale_region, rotate,
twist, bend, flatten, fill, scrape, relax, and blob.

Lengths are metres (``amount_m``, ``max_depth_m``), the same convention as
clay and inflate. ``amount`` on flatten is a fraction in 0..1, not a length.

``draw`` moves along ``dir``. The default is the area-weighted vertex normal.
Negative ``amount_m`` carves. On a flat grid that normal is +Z, so
``amount_m`` 0.01 adds 0.01 to z.

``offset`` pushes by ``amount_m`` along the unit ``vector``.

``grab`` ``rigid`` translates every vertex with weight > 0 by the full delta,
so distances inside the region stay the same. ``elastic`` multiplies the
delta by the region weight: weight 1 (the centre of a falloff) moves by the
full delta and weight 0 stays. ``from`` and ``to`` mean the delta ``to - from``.

``twist`` rotates about ``axis`` through ``pivot``. The signed distance is
``s = dot(p - pivot, axis)``. ``extent`` is the max of ``|s|`` over vertices
with weight > 0. The fraction is ``s / extent``, so the pivot plane is
unrotated and the farthest vertex rotates by the full ``angle_deg``. Positive
angles are right-handed: 90 degrees about +Z takes +X to +Y. ``profile``
replaces that linear fraction.

``bend`` turns the region into a circular arc of ``angle_deg`` about ``axis``
through ``pivot``. The spine ``U`` is the principal direction of the weighted
vertices after the axis component is removed. Its sign is chosen so the
largest component is positive. ``V = normalize(cross(axis, U))``, so
``(U, V, axis)`` is right-handed. For axis +Y a +X segment has ``U = +X`` and
``V = -Z``. A centered segment of length ``L`` bent 180 degrees has radius
``R = L / pi``. A centerline point at signed distance ``u`` along ``U`` goes to

    u' = R sin(u / R)
    v' = R (1 - cos(u / R))

The ends land at ``(R, 0, -R)`` and ``(-R, 0, -R)`` and the pivot stays put.
The arc is a semicircle in the XZ plane, bulging toward -Z.

``blob`` is inflate with a spherical bias. The blob sphere is centered at the
weighted centroid of vertices with weight > 0. Its radius is the maximum
distance from that centroid to those vertices: the smallest sphere centered
there that contains the region. ``roundness`` 0 uses the inflate displacement
(smoothed vertex normal times ``amount_m``). ``roundness`` 1 moves each
weighted vertex onto that sphere along the ray from the centroid. A vertex on
the centroid has no ray and stays. Values in between blend the two
displacements. ``amount_m`` scales only the inflate part.
"""

from __future__ import annotations

import numpy as np

from .mesh import umbrella_once
from .ops import smoothed_normals, vertex_normals
from .regions import InputError

_COMMON = ("op", "region", "strength", "label")
_DRAW_KEYS = _COMMON + ("amount_m", "dir")
_OFFSET_KEYS = _COMMON + ("vector", "amount_m")
_GRAB_KEYS = _COMMON + ("delta", "from", "to", "mode")
_SCALE_KEYS = _COMMON + ("pivot", "scale", "frame")
_ROTATE_KEYS = _COMMON + ("axis", "pivot", "angle_deg")
_TWIST_KEYS = _COMMON + ("axis", "pivot", "angle_deg", "profile")
_BEND_KEYS = _COMMON + ("axis", "pivot", "angle_deg", "profile")
_FLATTEN_KEYS = _COMMON + ("plane", "amount")
_FILL_KEYS = _COMMON + ("level", "max_depth_m")
_SCRAPE_KEYS = _COMMON + ("plane", "max_depth_m")
_RELAX_KEYS = _COMMON + ("mode", "iterations")
_BLOB_KEYS = _COMMON + ("amount_m", "roundness")
_PROFILE_CURVES = ("linear", "smooth", "constant")
_GRAB_MODES = ("rigid", "elastic")
_FRAMES = ("object", "region_pca")


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _keys(spec: dict, allowed: tuple, path: str) -> None:
    unknown = sorted(set(spec) - set(allowed))
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: {list(allowed)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(allowed), "unknown": unknown},
        )


def _number(value, path: str, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail(f"{label} must be a finite number.", path, {})
    return float(value)


def _metres(value, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("Expected a finite number of metres.", path, {})
    return float(value)


def _strength(spec: dict, path: str) -> float:
    value = spec.get("strength", 1)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("strength must be a finite number from 0 to 1.", f"{path}.strength", {})
    if not 0.0 <= float(value) <= 1.0:
        _fail("strength must be from 0 to 1.", f"{path}.strength", {})
    return float(value)


def _unit_interval(value, path: str, label: str) -> float:
    number = _number(value, path, label)
    if not 0.0 <= number <= 1.0:
        _fail(f"{label} must be from 0 to 1.", path, {})
    return number


def _vec3(value, path: str) -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3:
        _fail("Expected [x, y, z].", path, {})
    return np.array(
        [_number(item, f"{path}[{index}]", "component") for index, item in enumerate(value)],
        dtype=np.float64,
    )


def _unit(value, path: str, label: str) -> np.ndarray:
    vector = _vec3(value, path)
    length = float(np.linalg.norm(vector))
    if length <= 1e-12:
        _fail(f"{label} must be a non-zero vector.", path, {})
    return vector / length


def _iterations(spec: dict, path: str) -> int:
    if "iterations" not in spec:
        return 1
    value = spec["iterations"]
    if isinstance(value, bool) or not isinstance(value, int):
        _fail("iterations must be an integer from 1 to 64.", f"{path}.iterations", {})
    if not 1 <= value <= 64:
        _fail("iterations must be an integer from 1 to 64.", f"{path}.iterations", {})
    return value


def _copy(positions: np.ndarray) -> np.ndarray:
    return np.array(positions, dtype=np.float64, copy=True)


def _scaled(positions: np.ndarray, delta: np.ndarray, weights: np.ndarray, strength: float) -> np.ndarray:
    """``p + delta * weight * strength``. Weight 0 stays bit-equal to ``p``."""
    result = _copy(positions)
    if strength == 0.0 or not np.any(weights > 0.0):
        return result
    scale = np.asarray(weights, dtype=np.float64) * float(strength)
    mask = scale != 0.0
    step = np.asarray(delta, dtype=np.float64)
    if step.shape != positions.shape:
        step = np.broadcast_to(step, positions.shape)
    result[mask] = positions[mask] + step[mask] * scale[mask, None]
    return result


def _centroid(positions: np.ndarray, weights: np.ndarray) -> np.ndarray:
    mask = weights > 0.0
    if not np.any(mask):
        if len(positions) == 0:
            return np.zeros((3,), dtype=np.float64)
        return positions.mean(axis=0)
    chosen = weights[mask]
    return (positions[mask] * chosen[:, None]).sum(axis=0) / float(chosen.sum())


def _pivot_of(spec: dict, positions: np.ndarray, weights: np.ndarray, path: str) -> np.ndarray:
    if "pivot" not in spec:
        _fail("pivot is required: centroid or [x, y, z].", f"{path}.pivot", {"valid": ["centroid", "[x, y, z]"]})
    value = spec["pivot"]
    if value == "centroid":
        return _centroid(positions, weights)
    if isinstance(value, list):
        return _vec3(value, f"{path}.pivot")
    _fail(
        "pivot must be centroid or [x, y, z].",
        f"{path}.pivot",
        {"valid": ["centroid", "[x, y, z]"]},
    )


def _axis_of(spec: dict, path: str) -> np.ndarray:
    if "axis" not in spec:
        _fail("axis is required ([x, y, z]).", f"{path}.axis", {})
    return _unit(spec["axis"], f"{path}.axis", "axis")


def _angle(spec: dict, path: str) -> float:
    if "angle_deg" not in spec:
        _fail("angle_deg is required.", f"{path}.angle_deg", {})
    return _number(spec["angle_deg"], f"{path}.angle_deg", "angle_deg")


def _parse_profile(spec: dict, path: str):
    """Return a profile dict, or None for the default linear ramp."""
    if "profile" not in spec:
        return None
    value = spec["profile"]
    child = f"{path}.profile"
    if isinstance(value, str):
        if value not in _PROFILE_CURVES:
            _fail(
                f"profile {value!r} is not one of {list(_PROFILE_CURVES)}.",
                child,
                {"valid": list(_PROFILE_CURVES)},
            )
        return {"kind": value, "hardness": 0.0, "points": None}
    if not isinstance(value, dict):
        _fail(
            "profile must be linear, smooth, constant, or {curve, hardness} or {points}.",
            child,
            {"valid": list(_PROFILE_CURVES)},
        )
    unknown = sorted(set(value) - {"curve", "hardness", "points"})
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: ['curve', 'hardness', 'points'].",
            f"{child}.{unknown[0]}",
            {"valid_keys": ["curve", "hardness", "points"], "unknown": unknown},
        )
    if "points" in value and ("curve" in value or "hardness" in value):
        _fail("profile points cannot be combined with curve or hardness.", child, {})
    if "points" in value:
        points = value["points"]
        if not isinstance(points, list) or len(points) < 2:
            _fail("profile.points must be a list of at least two [t, factor] pairs.", f"{child}.points", {})
        parsed = []
        previous = -1.0
        for index, pair in enumerate(points):
            if not isinstance(pair, list) or len(pair) != 2:
                _fail("Each profile point is [t, factor].", f"{child}.points[{index}]", {})
            t_value = _number(pair[0], f"{child}.points[{index}][0]", "profile t")
            factor = _number(pair[1], f"{child}.points[{index}][1]", "profile factor")
            if not 0.0 <= t_value <= 1.0:
                _fail("profile t must be from 0 to 1.", f"{child}.points[{index}][0]", {})
            if t_value <= previous:
                _fail("profile t values must increase.", f"{child}.points[{index}][0]", {})
            previous = t_value
            parsed.append((t_value, factor))
        table = np.array(parsed, dtype=np.float64)
        return {"kind": "points", "hardness": 0.0, "points": table}
    curve = value.get("curve", "linear")
    if not isinstance(curve, str) or curve not in _PROFILE_CURVES:
        _fail(
            f"profile.curve must be one of {list(_PROFILE_CURVES)}.",
            f"{child}.curve",
            {"valid": list(_PROFILE_CURVES)},
        )
    hardness = 0.0
    if "hardness" in value:
        hardness = _unit_interval(value["hardness"], f"{child}.hardness", "hardness")
    return {"kind": curve, "hardness": hardness, "points": None}


def _profile_factor(t, profile) -> np.ndarray:
    """Map a normalized distance to a fraction. Linear with no hardness is ``t`` itself.

    ``t`` may lie outside 0..1 for the linear default (bend measures signed
    distance from the pivot). smooth, constant, and points clamp to 0..1.
    constant is 0 on the plateau and 1 after ``hardness``. smooth is smoothstep
    across the rest of the range.
    """
    values = np.asarray(t, dtype=np.float64)
    if profile is None or (profile["kind"] == "linear" and profile["hardness"] == 0.0 and profile["points"] is None):
        return values
    if profile["kind"] == "points":
        table = profile["points"]
        return np.interp(np.clip(values, 0.0, 1.0), table[:, 0], table[:, 1])
    hardness = float(profile["hardness"])
    clipped = np.clip(values, 0.0, 1.0)
    if profile["kind"] == "constant":
        return np.where(clipped > hardness, 1.0, 0.0)
    if hardness >= 1.0:
        return np.zeros_like(clipped)
    span = clipped if hardness <= 0.0 else np.clip((clipped - hardness) / (1.0 - hardness), 0.0, 1.0)
    below = clipped < hardness
    if profile["kind"] == "smooth":
        shaped = span * span * (3.0 - 2.0 * span)
    else:
        shaped = span
    if hardness > 0.0:
        shaped = np.where(below, 0.0, shaped)
    return shaped


def _rotate_about(positions: np.ndarray, pivot: np.ndarray, axis: np.ndarray, angles: np.ndarray) -> np.ndarray:
    """Right-handed Rodrigues rotation. ``angles`` is radians, one per vertex."""
    theta = np.asarray(angles, dtype=np.float64)
    rel = positions - pivot
    cos = np.cos(theta)[:, None]
    sin = np.sin(theta)[:, None]
    crossed = np.cross(axis, rel)
    along = rel @ axis
    rotated = rel * cos + crossed * sin + np.asarray(axis, dtype=np.float64) * along[:, None] * (1.0 - cos)
    return pivot + rotated


def _directions(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    if "dir" not in spec or spec["dir"] == "normal":
        return vertex_normals(positions, mesh.triangles)
    value = spec["dir"]
    if value == "avg_normal":
        normals = vertex_normals(positions, mesh.triangles)
        mask = weights > 0.0
        if not np.any(mask):
            return np.zeros_like(positions)
        chosen = weights[mask]
        total = (normals[mask] * chosen[:, None]).sum(axis=0)
        length = float(np.linalg.norm(total))
        direction = np.zeros((3,), dtype=np.float64) if length <= 1e-12 else total / length
        return np.repeat(direction[None, :], len(positions), axis=0)
    if isinstance(value, list):
        direction = _unit(value, f"{path}.dir", "dir")
        return np.repeat(direction[None, :], len(positions), axis=0)
    _fail(
        "dir must be normal, avg_normal, or [x, y, z].",
        f"{path}.dir",
        {"valid": ["normal", "avg_normal", "[x, y, z]"]},
    )


def _draw(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _DRAW_KEYS, path)
    if "amount_m" not in spec:
        _fail("draw requires amount_m (metres).", f"{path}.amount_m", {})
    amount = _metres(spec["amount_m"], f"{path}.amount_m")
    strength = _strength(spec, path)
    dirs = _directions(spec, positions, mesh, weights, path)
    return _scaled(positions, dirs * amount, weights, strength)


def _offset(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _OFFSET_KEYS, path)
    if "vector" not in spec:
        _fail("offset requires vector ([x, y, z]).", f"{path}.vector", {})
    if "amount_m" not in spec:
        _fail("offset requires amount_m (metres).", f"{path}.amount_m", {})
    direction = _unit(spec["vector"], f"{path}.vector", "vector")
    amount = _metres(spec["amount_m"], f"{path}.amount_m")
    strength = _strength(spec, path)
    return _scaled(positions, np.broadcast_to(direction * amount, positions.shape), weights, strength)


def _grab_delta(spec: dict, path: str) -> np.ndarray:
    has_delta = "delta" in spec
    has_from = "from" in spec
    has_to = "to" in spec
    if has_delta and (has_from or has_to):
        _fail(
            "grab takes delta, or from and to, not both.",
            path,
            {"valid": ["delta", "from", "to"]},
        )
    if has_delta:
        return _vec3(spec["delta"], f"{path}.delta")
    if has_from or has_to:
        if not (has_from and has_to):
            _fail("grab from and to are both required.", path, {"required": ["from", "to"]})
        return _vec3(spec["to"], f"{path}.to") - _vec3(spec["from"], f"{path}.from")
    _fail("grab requires delta, or from and to.", path, {"required": ["delta"]})


def _grab(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _GRAB_KEYS, path)
    mode = spec.get("mode", "rigid")
    if mode not in _GRAB_MODES:
        _fail(
            f"grab mode {mode!r} is not one of {list(_GRAB_MODES)}.",
            f"{path}.mode",
            {"valid": list(_GRAB_MODES)},
        )
    delta = _grab_delta(spec, path)
    strength = _strength(spec, path)
    if mode == "elastic":
        return _scaled(positions, np.broadcast_to(delta, positions.shape), weights, strength)
    # rigid: one translation for the whole region. Partial weights are in or out,
    # so vertices inside the region keep their spacing.
    result = _copy(positions)
    if strength == 0.0:
        return result
    active = weights > 0.0
    result[active] = positions[active] + delta * strength
    return result


def _principal_axes(positions: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Columns are principal axes, largest variance first, right-handed."""
    mask = weights > 0.0
    if int(np.count_nonzero(mask)) < 2:
        return np.eye(3, dtype=np.float64)
    chosen = weights[mask]
    pts = positions[mask]
    center = (pts * chosen[:, None]).sum(axis=0) / float(chosen.sum())
    rel = pts - center
    cov = (rel * chosen[:, None]).T @ rel / float(chosen.sum())
    cov = (cov + cov.T) * 0.5
    _values, vecs = np.linalg.eigh(cov)
    order = np.argsort(_values)[::-1]
    axes = np.array(vecs[:, order], dtype=np.float64, copy=True)
    for column in range(3):
        pivot = int(np.argmax(np.abs(axes[:, column])))
        if axes[pivot, column] < 0.0:
            axes[:, column] *= -1.0
    if float(np.dot(np.cross(axes[:, 0], axes[:, 1]), axes[:, 2])) < 0.0:
        axes[:, 2] *= -1.0
    return axes


def _scale_vec(value, path: str) -> np.ndarray:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        if not isinstance(value, list) or len(value) != 3:
            _fail("scale must be a number or [x, y, z].", path, {})
        return np.array(
            [_number(item, f"{path}[{index}]", "scale") for index, item in enumerate(value)],
            dtype=np.float64,
        )
    if not np.isfinite(value):
        _fail("scale must be a finite number or [x, y, z].", path, {})
    number = float(value)
    return np.array([number, number, number], dtype=np.float64)


def _scale_region(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _SCALE_KEYS, path)
    if "scale" not in spec:
        _fail("scale_region requires scale (a number or [x, y, z]).", f"{path}.scale", {})
    frame = spec.get("frame", "object")
    if frame not in _FRAMES:
        _fail(
            f"frame {frame!r} is not one of {list(_FRAMES)}.",
            f"{path}.frame",
            {"valid": list(_FRAMES)},
        )
    pivot = _pivot_of(spec, positions, weights, path)
    scale = _scale_vec(spec["scale"], f"{path}.scale")
    strength = _strength(spec, path)
    axes = _principal_axes(positions, weights) if frame == "region_pca" else np.eye(3, dtype=np.float64)
    local = (positions - pivot) @ axes
    target = pivot + (local * scale) @ axes.T
    return _scaled(positions, target - positions, weights, strength)


def _rotate(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _ROTATE_KEYS, path)
    axis = _axis_of(spec, path)
    pivot = _pivot_of(spec, positions, weights, path)
    degrees = _angle(spec, path)
    strength = _strength(spec, path)
    angles = np.full((len(positions),), np.deg2rad(degrees), dtype=np.float64)
    target = _rotate_about(positions, pivot, axis, angles)
    return _scaled(positions, target - positions, weights, strength)


def _twist_angles(positions, pivot, axis, degrees, weights, profile) -> np.ndarray:
    signed = (positions - pivot) @ axis
    active = weights > 0.0
    if not np.any(active):
        return np.zeros((len(positions),), dtype=np.float64)
    extent = float(np.max(np.abs(signed[active])))
    if extent <= 1e-15:
        return np.zeros((len(positions),), dtype=np.float64)
    # s / extent is 0 on the pivot plane and ±1 at the farthest weighted vertex.
    fraction = signed / extent
    shaped = np.sign(fraction) * _profile_factor(np.abs(fraction), profile)
    return np.deg2rad(degrees * shaped)


def _twist(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _TWIST_KEYS, path)
    axis = _axis_of(spec, path)
    pivot = _pivot_of(spec, positions, weights, path)
    degrees = _angle(spec, path)
    profile = _parse_profile(spec, path)
    strength = _strength(spec, path)
    angles = _twist_angles(positions, pivot, axis, degrees, weights, profile)
    target = _rotate_about(positions, pivot, axis, angles)
    return _scaled(positions, target - positions, weights, strength)


def _fallback_spine(axis: np.ndarray) -> np.ndarray:
    helper = np.array([1.0, 0.0, 0.0]) if abs(float(axis[0])) < 0.9 else np.array([0.0, 0.0, 1.0])
    direction = np.cross(helper, axis)
    direction = direction / np.linalg.norm(direction)
    pivot = int(np.argmax(np.abs(direction)))
    if direction[pivot] < 0.0:
        direction = -direction
    return direction


def _spine(positions: np.ndarray, weights: np.ndarray, axis: np.ndarray) -> np.ndarray:
    mask = weights > 0.0
    if int(np.count_nonzero(mask)) < 2:
        return _fallback_spine(axis)
    chosen = weights[mask]
    pts = positions[mask]
    center = (pts * chosen[:, None]).sum(axis=0) / float(chosen.sum())
    rel = pts - center
    rel = rel - (rel @ axis)[:, None] * axis
    cov = (rel * chosen[:, None]).T @ rel
    cov = (cov + cov.T) * 0.5
    values, vecs = np.linalg.eigh(cov)
    direction = np.array(vecs[:, int(np.argmax(values))], dtype=np.float64, copy=True)
    direction = direction - axis * float(np.dot(direction, axis))
    length = float(np.linalg.norm(direction))
    if length <= 1e-12 or float(np.max(values)) <= 1e-18:
        return _fallback_spine(axis)
    direction /= length
    pivot = int(np.argmax(np.abs(direction)))
    if direction[pivot] < 0.0:
        direction = -direction
    return direction


def _bend(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _BEND_KEYS, path)
    axis = _axis_of(spec, path)
    pivot = _pivot_of(spec, positions, weights, path)
    degrees = _angle(spec, path)
    profile = _parse_profile(spec, path)
    strength = _strength(spec, path)
    if len(positions) == 0 or abs(degrees) <= 1e-15:
        return _copy(positions)
    spine = _spine(positions, weights, axis)
    normal = np.cross(axis, spine)
    normal_length = float(np.linalg.norm(normal))
    if normal_length <= 1e-12:
        return _copy(positions)
    normal = normal / normal_length
    rel = positions - pivot
    along = rel @ spine
    across = rel @ normal
    height = rel @ axis
    active = weights > 0.0
    if not np.any(active):
        return _copy(positions)
    u_min = float(along[active].min())
    u_max = float(along[active].max())
    span = u_max - u_min
    alpha = float(np.deg2rad(degrees))
    if span <= 1e-15:
        return _copy(positions)
    # Radius of the centerline arc. phi is 0 at the pivot and ±alpha/2 at the
    # ends of a segment centered on the pivot, so the whole span sweeps alpha.
    radius = span / alpha
    if profile is None or (profile["kind"] == "linear" and profile["hardness"] == 0.0 and profile["points"] is None):
        phi = along * (alpha / span)
    else:
        tau = (along - u_min) / span
        tau_pivot = (0.0 - u_min) / span
        phi = (_profile_factor(tau, profile) - float(_profile_factor(np.array([tau_pivot]), profile)[0])) * alpha
    radial = radius - across
    u_new = radial * np.sin(phi)
    v_new = radius - radial * np.cos(phi)
    target = pivot + u_new[:, None] * spine + v_new[:, None] * normal + height[:, None] * axis
    return _scaled(positions, target - positions, weights, strength)


def _fit_plane(positions: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Least-squares plane of the weighted vertices: centroid and unit normal."""
    mask = weights > 0.0
    if not np.any(mask):
        return np.zeros((3,), dtype=np.float64), np.array([0.0, 0.0, 1.0])
    chosen = weights[mask]
    pts = positions[mask]
    center = (pts * chosen[:, None]).sum(axis=0) / float(chosen.sum())
    rel = pts - center
    cov = (rel * chosen[:, None]).T @ rel / float(chosen.sum())
    cov = (cov + cov.T) * 0.5
    _values, vecs = np.linalg.eigh(cov)
    normal = np.array(vecs[:, 0], dtype=np.float64, copy=True)
    length = float(np.linalg.norm(normal))
    if length <= 1e-12:
        return center, np.array([0.0, 0.0, 1.0])
    normal /= length
    pivot = int(np.argmax(np.abs(normal)))
    if normal[pivot] < 0.0:
        normal = -normal
    return center, normal


def _explicit_plane(value, path: str) -> tuple[np.ndarray, np.ndarray]:
    if not isinstance(value, dict):
        _fail("plane must be an object with point and normal.", path, {"required": ["point", "normal"]})
    unknown = sorted(set(value) - {"point", "normal"})
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: ['point', 'normal'].",
            f"{path}.{unknown[0]}",
            {"valid_keys": ["point", "normal"], "unknown": unknown},
        )
    if "point" not in value or "normal" not in value:
        _fail("plane object requires point and normal.", path, {"required": ["point", "normal"]})
    point = _vec3(value["point"], f"{path}.point")
    normal = _unit(value["normal"], f"{path}.normal", "normal")
    return point, normal


def _flatten(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _FLATTEN_KEYS, path)
    amount = 1.0
    if "amount" in spec:
        amount = _unit_interval(spec["amount"], f"{path}.amount", "amount")
    strength = _strength(spec, path)
    plane = spec.get("plane", "fit")
    if plane == "fit":
        point, normal = _fit_plane(positions, weights)
    elif isinstance(plane, dict):
        point, normal = _explicit_plane(plane, f"{path}.plane")
    else:
        _fail(
            "plane must be fit or {point, normal}.",
            f"{path}.plane",
            {"valid": ["fit", "{point, normal}"]},
        )
    signed = (positions - point) @ normal
    delta = (-signed * amount)[:, None] * normal
    return _scaled(positions, delta, weights, strength)


def _max_depth(spec: dict, path: str):
    if "max_depth_m" not in spec:
        return None
    depth = _metres(spec["max_depth_m"], f"{path}.max_depth_m")
    if depth < 0.0:
        _fail("max_depth_m must be >= 0.", f"{path}.max_depth_m", {})
    return depth


def _cap_distance(distance: np.ndarray, max_depth) -> np.ndarray:
    if max_depth is None:
        return distance
    return np.minimum(distance, float(max_depth))


def _surround(positions: np.ndarray, mesh) -> tuple[np.ndarray, np.ndarray]:
    """Signed height above the neighbour plane, and the vertex normal.

    The plane passes through the umbrella centre with the area-weighted
    vertex normal. Positive means the vertex is on the normal side of its
    neighbours (a convexity when the normal points out).
    """
    normals = vertex_normals(positions, mesh.triangles)
    centre = umbrella_once(positions, mesh.offsets, mesh.neighbors)
    signed = np.einsum("ij,ij->i", positions - centre, normals)
    return signed, normals


def _fill(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _FILL_KEYS, path)
    level = spec.get("level", "surround")
    if level != "surround":
        _fail(
            "fill level must be surround.",
            f"{path}.level",
            {"valid": ["surround"]},
        )
    depth = _max_depth(spec, path)
    strength = _strength(spec, path)
    signed, normals = _surround(positions, mesh)
    # Only raise concavities. A vertex already above its neighbours stays.
    delta = np.zeros_like(positions)
    below = signed < 0.0
    if np.any(below):
        distance = _cap_distance(-signed[below], depth)
        delta[below] = normals[below] * distance[:, None]
    return _scaled(positions, delta, weights, strength)


def _scrape(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _SCRAPE_KEYS, path)
    plane = spec.get("plane", "surround")
    depth = _max_depth(spec, path)
    strength = _strength(spec, path)
    if plane == "surround":
        signed, normals = _surround(positions, mesh)
    elif isinstance(plane, dict):
        point, normal = _explicit_plane(plane, f"{path}.plane")
        signed = (positions - point) @ normal
        normals = np.repeat(normal[None, :], len(positions), axis=0)
    else:
        _fail(
            "plane must be surround or {point, normal}.",
            f"{path}.plane",
            {"valid": ["surround", "{point, normal}"]},
        )
    # Only lower convexities. A vertex already below its neighbours stays.
    delta = np.zeros_like(positions)
    above = signed > 0.0
    if np.any(above):
        distance = _cap_distance(signed[above], depth)
        delta[above] = -normals[above] * distance[:, None]
    return _scaled(positions, delta, weights, strength)


def _tangential_target(positions: np.ndarray, mesh) -> np.ndarray:
    """Slide each vertex to the umbrella centre, removing the normal component."""
    normals = vertex_normals(positions, mesh.triangles)
    centre = umbrella_once(positions, mesh.offsets, mesh.neighbors)
    delta = centre - positions
    along = np.einsum("ij,ij->i", delta, normals)
    return positions + (delta - normals * along[:, None])


def _relax(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _RELAX_KEYS, path)
    mode = spec.get("mode", "tangential")
    if mode != "tangential":
        _fail(
            "relax mode must be tangential.",
            f"{path}.mode",
            {"valid": ["tangential"]},
        )
    steps = _iterations(spec, path)
    strength = _strength(spec, path)
    current = _copy(positions)
    for _ in range(steps):
        target = _tangential_target(current, mesh)
        current = _scaled(current, target - current, weights, strength)
    return current


def _blob_sphere(positions: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, float]:
    """Centre and radius of the region's extent sphere.

    Centre: weighted centroid of vertices with weight > 0.
    Radius: max distance from that centre to those vertices.
    """
    mask = weights > 0.0
    if not np.any(mask):
        return np.zeros((3,), dtype=np.float64), 0.0
    center = _centroid(positions, weights)
    distance = np.linalg.norm(positions[mask] - center, axis=1)
    return center, float(distance.max()) if len(distance) else 0.0


def _blob(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _BLOB_KEYS, path)
    if "amount_m" not in spec:
        _fail("blob requires amount_m (metres).", f"{path}.amount_m", {})
    amount = _metres(spec["amount_m"], f"{path}.amount_m")
    roundness = 0.0
    if "roundness" in spec:
        roundness = _unit_interval(spec["roundness"], f"{path}.roundness", "roundness")
    strength = _strength(spec, path)
    # Same smoothed normals inflate uses, including the signed-volume flip.
    normals = smoothed_normals(positions, mesh)
    inflate = normals * amount
    center, radius = _blob_sphere(positions, weights)
    radial = positions - center
    distance = np.linalg.norm(radial, axis=1)
    onto = np.zeros_like(positions)
    mask = distance > 1e-12
    onto[mask] = radial[mask] * ((radius / distance[mask]) - 1.0)[:, None]
    delta = (1.0 - roundness) * inflate + roundness * onto
    return _scaled(positions, delta, weights, strength)


_OPS = {
    "draw": _draw,
    "offset": _offset,
    "grab": _grab,
    "scale_region": _scale_region,
    "rotate": _rotate,
    "twist": _twist,
    "bend": _bend,
    "flatten": _flatten,
    "fill": _fill,
    "scrape": _scrape,
    "relax": _relax,
    "blob": _blob,
}


def apply_shape(name: str, spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    """Run one shape op. The input array is not modified."""
    return _OPS[name](spec, positions, mesh, weights, path)


_ANALYTIC = ("offset", "grab", "scale_region", "rotate", "twist", "bend", "flatten")


def _pivot_json(spec: dict, path: str):
    if "pivot" not in spec:
        _fail("pivot is required: centroid or [x, y, z].", f"{path}.pivot", {"valid": ["centroid", "[x, y, z]"]})
    value = spec["pivot"]
    if value == "centroid":
        return "centroid"
    if isinstance(value, list):
        return _vec3(value, f"{path}.pivot").tolist()
    _fail(
        "pivot must be centroid or [x, y, z].",
        f"{path}.pivot",
        {"valid": ["centroid", "[x, y, z]"]},
    )


def _profile_json(spec: dict, path: str):
    profile = _parse_profile(spec, path)
    if profile is None:
        return None
    packed = {"kind": profile["kind"], "hardness": float(profile["hardness"])}
    if profile["points"] is not None:
        packed["points"] = profile["points"].tolist()
    return packed


def helper_parameters(spec: dict, path: str) -> dict:
    """Validate one shape op and return JSON the helper can run.

    The numeric fields are the ones the CPU op uses. Centroid, PCA, the fit
    plane, vertex normals, the umbrella, and the blob sphere are computed on
    the device from the positions, not here.
    """
    if not isinstance(spec, dict):
        _fail("Each op must be an object.", path, {})
    name = spec.get("op")
    if name == "offset":
        _keys(spec, _OFFSET_KEYS, path)
        if "vector" not in spec:
            _fail("offset requires vector ([x, y, z]).", f"{path}.vector", {})
        if "amount_m" not in spec:
            _fail("offset requires amount_m (metres).", f"{path}.amount_m", {})
        return {
            "op": "offset",
            "vector": _unit(spec["vector"], f"{path}.vector", "vector").tolist(),
            "amount_m": _metres(spec["amount_m"], f"{path}.amount_m"),
            "strength": _strength(spec, path),
        }
    if name == "grab":
        _keys(spec, _GRAB_KEYS, path)
        mode = spec.get("mode", "rigid")
        if mode not in _GRAB_MODES:
            _fail(
                f"grab mode {mode!r} is not one of {list(_GRAB_MODES)}.",
                f"{path}.mode",
                {"valid": list(_GRAB_MODES)},
            )
        return {
            "op": "grab",
            "mode": mode,
            "delta": _grab_delta(spec, path).tolist(),
            "strength": _strength(spec, path),
        }
    if name == "scale_region":
        _keys(spec, _SCALE_KEYS, path)
        if "scale" not in spec:
            _fail("scale_region requires scale (a number or [x, y, z]).", f"{path}.scale", {})
        frame = spec.get("frame", "object")
        if frame not in _FRAMES:
            _fail(
                f"frame {frame!r} is not one of {list(_FRAMES)}.",
                f"{path}.frame",
                {"valid": list(_FRAMES)},
            )
        return {
            "op": "scale_region",
            "pivot": _pivot_json(spec, path),
            "scale": _scale_vec(spec["scale"], f"{path}.scale").tolist(),
            "frame": frame,
            "strength": _strength(spec, path),
        }
    if name == "rotate":
        _keys(spec, _ROTATE_KEYS, path)
        return {
            "op": "rotate",
            "axis": _axis_of(spec, path).tolist(),
            "pivot": _pivot_json(spec, path),
            "angle_deg": _angle(spec, path),
            "strength": _strength(spec, path),
        }
    if name in ("twist", "bend"):
        _keys(spec, _TWIST_KEYS if name == "twist" else _BEND_KEYS, path)
        packed = {
            "op": name,
            "axis": _axis_of(spec, path).tolist(),
            "pivot": _pivot_json(spec, path),
            "angle_deg": _angle(spec, path),
            "strength": _strength(spec, path),
        }
        profile = _profile_json(spec, path)
        if profile is not None:
            packed["profile"] = profile
        return packed
    if name == "flatten":
        _keys(spec, _FLATTEN_KEYS, path)
        amount = 1.0
        if "amount" in spec:
            amount = _unit_interval(spec["amount"], f"{path}.amount", "amount")
        plane = spec.get("plane", "fit")
        if plane == "fit":
            packed_plane = "fit"
        elif isinstance(plane, dict):
            point, normal = _explicit_plane(plane, f"{path}.plane")
            packed_plane = {"point": point.tolist(), "normal": normal.tolist()}
        else:
            _fail(
                "plane must be fit or {point, normal}.",
                f"{path}.plane",
                {"valid": ["fit", "{point, normal}"]},
            )
        return {
            "op": "flatten",
            "plane": packed_plane,
            "amount": amount,
            "strength": _strength(spec, path),
        }
    if name == "draw":
        _keys(spec, _DRAW_KEYS, path)
        if "amount_m" not in spec:
            _fail("draw requires amount_m (metres).", f"{path}.amount_m", {})
        direction = spec.get("dir", "normal")
        if direction in ("normal", "avg_normal"):
            packed_dir = direction
        elif isinstance(direction, list):
            packed_dir = _unit(direction, f"{path}.dir", "dir").tolist()
        else:
            _fail(
                "dir must be normal, avg_normal, or [x, y, z].",
                f"{path}.dir",
                {"valid": ["normal", "avg_normal", "[x, y, z]"]},
            )
        return {
            "op": "draw",
            "amount_m": _metres(spec["amount_m"], f"{path}.amount_m"),
            "dir": packed_dir,
            "strength": _strength(spec, path),
        }
    if name == "fill":
        _keys(spec, _FILL_KEYS, path)
        level = spec.get("level", "surround")
        if level != "surround":
            _fail("fill level must be surround.", f"{path}.level", {"valid": ["surround"]})
        packed = {"op": "fill", "level": level, "strength": _strength(spec, path)}
        depth = _max_depth(spec, path)
        if depth is not None:
            packed["max_depth_m"] = depth
        return packed
    if name == "scrape":
        _keys(spec, _SCRAPE_KEYS, path)
        plane = spec.get("plane", "surround")
        if plane == "surround":
            packed_plane = "surround"
        elif isinstance(plane, dict):
            point, normal = _explicit_plane(plane, f"{path}.plane")
            packed_plane = {"point": point.tolist(), "normal": normal.tolist()}
        else:
            _fail(
                "plane must be surround or {point, normal}.",
                f"{path}.plane",
                {"valid": ["surround", "{point, normal}"]},
            )
        packed = {"op": "scrape", "plane": packed_plane, "strength": _strength(spec, path)}
        depth = _max_depth(spec, path)
        if depth is not None:
            packed["max_depth_m"] = depth
        return packed
    if name == "relax":
        _keys(spec, _RELAX_KEYS, path)
        mode = spec.get("mode", "tangential")
        if mode != "tangential":
            _fail("relax mode must be tangential.", f"{path}.mode", {"valid": ["tangential"]})
        return {
            "op": "relax",
            "mode": mode,
            "iterations": _iterations(spec, path),
            "strength": _strength(spec, path),
        }
    if name == "blob":
        _keys(spec, _BLOB_KEYS, path)
        if "amount_m" not in spec:
            _fail("blob requires amount_m (metres).", f"{path}.amount_m", {})
        roundness = 0.0
        if "roundness" in spec:
            roundness = _unit_interval(spec["roundness"], f"{path}.roundness", "roundness")
        return {
            "op": "blob",
            "amount_m": _metres(spec["amount_m"], f"{path}.amount_m"),
            "roundness": roundness,
            "strength": _strength(spec, path),
        }
    _fail(
        f"Op {name!r} does not run on the sculpt accelerator.",
        f"{path}.op",
        {"accel_ops": list(_ANALYTIC) + ["draw", "fill", "scrape", "relax", "blob"]},
    )
