# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Position ops for ``blinder_sculpt``: smooth, detail_smooth, inflate, symmetrize,
clay, crease, pinch, and stroke.

``fit_silhouette`` is the CPU distance-field silhouette push in ``fit.py``.
``cuda`` and ``mps`` run the differentiable helper step instead.
``match_measurements``, ``match_volume``, and ``fit_mesh`` are the goal
solvers in ``fit.py``. A step is committed only when its loss improves.
Draw, offset, grab, scale_region, rotate, twist, bend, flatten, fill, scrape,
relax, and blob are the shape ops in ``shape.py``. ``noise_displace``,
``scatter_stamp``, ``wear``, and ``pattern`` are the procedural detail ops in
``detail.py``.

Smooth ``laplacian`` is ``p + lambda * (umbrella(p) - p)``, repeated
``iterations`` times. ``taubin`` pairs a lambda step with a mu step (default
lambda 0.5, mu -0.53). ``detail_smooth`` with ``frequency_split`` removes a
fraction of ``position - lowpass(cutoff)``. The low-pass step count is the
same formula as measure: ``n = min(64, round((cutoff / mean_edge_m)^2))``.

``inflate`` moves along one-ring smoothed vertex normals. ``amount_m`` is that
distance in metres. ``volume_pct`` bisects the distance until the signed
volume matches ``before * (1 + volume_pct / 100)``. Positive distances point
toward the side that increases signed volume.
"""

from __future__ import annotations

import numpy as np

from . import symmetry
from .mesh import lowpass, signed_volume, smooth_iterations, umbrella_once
from .regions import InputError, length_m

_SHAPE_OPS = (
    "draw",
    "offset",
    "grab",
    "scale_region",
    "rotate",
    "twist",
    "bend",
    "flatten",
    "fill",
    "scrape",
    "relax",
    "blob",
)
_DETAIL_OPS = (
    "noise_displace",
    "scatter_stamp",
    "wear",
    "pattern",
)
OP_NAMES = (
    "smooth",
    "detail_smooth",
    "inflate",
    "symmetrize",
    "mirror_copy",
    "break_symmetry",
    "fit_silhouette",
    "match_measurements",
    "match_volume",
    "fit_mesh",
    "clay",
    "crease",
    "pinch",
    "stroke",
) + _SHAPE_OPS + _DETAIL_OPS
SMOOTH_METHODS = ("laplacian", "taubin")
DETAIL_METHODS = ("frequency_split",)
_COMMON = ("op", "region", "strength", "label")
_SMOOTH_KEYS = _COMMON + ("method", "iterations", "lambda", "mu")
_DETAIL_KEYS = _COMMON + ("method", "cutoff")
_INFLATE_KEYS = _COMMON + ("amount_m", "volume_pct")
_SYMMETRIZE_KEYS = _COMMON + ("plane", "direction", "tolerance_m")
_MIRROR_COPY_KEYS = _COMMON + ("plane", "axis", "direction", "tolerance_m")
_BREAK_KEYS = _COMMON + ("axis", "side", "amount_m", "seed")
_GOAL_OPS = ("match_measurements", "match_volume", "fit_mesh")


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


def _strength(spec: dict, path: str) -> float:
    value = spec.get("strength", 1)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("strength must be a finite number from 0 to 1.", f"{path}.strength", {})
    if not 0.0 <= float(value) <= 1.0:
        _fail("strength must be from 0 to 1.", f"{path}.strength", {})
    return float(value)


def _label(spec: dict, path: str):
    label = spec.get("label")
    if label is None:
        return None
    if not isinstance(label, str) or not label:
        _fail("label must be a non-empty string.", f"{path}.label", {})
    return label


def _iterations(spec: dict, path: str) -> int:
    if "iterations" not in spec:
        return 1
    value = spec["iterations"]
    if isinstance(value, bool) or not isinstance(value, int):
        _fail("iterations must be an integer from 1 to 64.", f"{path}.iterations", {})
    if not 1 <= value <= 64:
        _fail("iterations must be an integer from 1 to 64.", f"{path}.iterations", {})
    return value


def _factor(value, path: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail(f"Expected a finite number from {low} to {high}.", path, {})
    number = float(value)
    if not low <= number <= high:
        _fail(f"Expected a finite number from {low} to {high}.", path, {})
    return number


def vertex_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Area-weighted unit vertex normals from fan triangles."""
    normals = np.zeros_like(positions)
    if len(triangles) == 0 or len(positions) == 0:
        return normals
    a = positions[triangles[:, 0]]
    b = positions[triangles[:, 1]]
    c = positions[triangles[:, 2]]
    face = np.cross(b - a, c - a)
    for column in range(3):
        np.add.at(normals, triangles[:, column], face)
    lengths = np.linalg.norm(normals, axis=1)
    mask = lengths > 0.0
    normals[mask] /= lengths[mask, None]
    return normals


def smoothed_normals(positions: np.ndarray, mesh) -> np.ndarray:
    """One umbrella of the vertex normals, then renormalize.

    The direction is flipped when the mesh volume is negative, so a positive
    distance increases signed volume.
    """
    raw = vertex_normals(positions, mesh.triangles)
    averaged = umbrella_once(raw, mesh.offsets, mesh.neighbors)
    lengths = np.linalg.norm(averaged, axis=1)
    normals = np.zeros_like(averaged)
    mask = lengths > 1e-12
    normals[mask] = averaged[mask] / lengths[mask, None]
    if signed_volume(positions, mesh.triangles) < 0.0:
        normals *= -1.0
    return normals


def _blend(positions: np.ndarray, target: np.ndarray, weights: np.ndarray, strength: float) -> np.ndarray:
    result = np.array(positions, dtype=np.float64, copy=True)
    mask = weights > 0.0
    if not np.any(mask) or strength == 0.0:
        return result
    scale = (weights * strength)[mask, None]
    result[mask] = positions[mask] + (target[mask] - positions[mask]) * scale
    return result


def _laplacian(positions: np.ndarray, mesh, lam: float, iterations: int) -> np.ndarray:
    current = np.array(positions, dtype=np.float64, copy=True)
    for _ in range(iterations):
        average = umbrella_once(current, mesh.offsets, mesh.neighbors)
        current = current + lam * (average - current)
    return current


def _smooth_parameters(spec: dict, path: str) -> dict:
    _keys(spec, _SMOOTH_KEYS, path)
    method = spec.get("method", "laplacian")
    if method not in SMOOTH_METHODS:
        _fail(
            f"smooth method {method!r} is not one of {list(SMOOTH_METHODS)}.",
            f"{path}.method",
            {"valid": list(SMOOTH_METHODS)},
        )
    parsed = {
        "op": "smooth",
        "method": method,
        "iterations": _iterations(spec, path),
        "lambda": _factor(spec.get("lambda", 0.5), f"{path}.lambda", -1.0, 1.0),
        "strength": _strength(spec, path),
    }
    if method == "taubin":
        parsed["mu"] = _factor(spec.get("mu", -0.53), f"{path}.mu", -1.0, 1.0)
    elif "mu" in spec:
        _fail("mu is only used by taubin.", f"{path}.mu", {"valid_methods": list(SMOOTH_METHODS)})
    return parsed


def _smooth(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str):
    parsed = _smooth_parameters(spec, path)
    method = parsed["method"]
    iterations = parsed["iterations"]
    lam = parsed["lambda"]
    if method == "taubin":
        mu = parsed["mu"]
        current = np.array(positions, dtype=np.float64, copy=True)
        for _ in range(iterations):
            current = _laplacian(current, mesh, lam, 1)
            current = _laplacian(current, mesh, mu, 1)
        target = current
    else:
        target = _laplacian(positions, mesh, lam, iterations)
    return _blend(positions, target, weights, parsed["strength"])


def _detail_parameters(spec: dict, mesh, path: str):
    _keys(spec, _DETAIL_KEYS, path)
    method = spec.get("method", "frequency_split")
    if method not in DETAIL_METHODS:
        _fail(
            f"detail_smooth method {method!r} is not one of {list(DETAIL_METHODS)}.",
            f"{path}.method",
            {"valid": list(DETAIL_METHODS)},
        )
    if "cutoff" not in spec:
        _fail("detail_smooth requires cutoff (metres or {rel}).", f"{path}.cutoff", {})
    cutoff = length_m(spec["cutoff"], mesh.diagonal_m, f"{path}.cutoff")
    strength = _strength(spec, path)
    steps = smooth_iterations(cutoff, mesh.mean_edge_m)
    raw_steps = 0
    if cutoff > 0.0 and mesh.mean_edge_m > 0.0:
        raw_steps = int(round((cutoff / mesh.mean_edge_m) ** 2))
    warning = None
    # strength 0 returns before the cap warning on the CPU path.
    if strength != 0.0 and raw_steps > 64:
        warning = {
            "code": "SMOOTH_CAPPED",
            "message": "detail_smooth cutoff asked for more than 64 umbrella steps; the low-pass stopped at 64.",
        }
    return {
        "op": "detail_smooth",
        "method": method,
        "steps": steps,
        "strength": strength,
    }, warning


def _detail(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str):
    parsed, warning = _detail_parameters(spec, mesh, path)
    strength = parsed["strength"]
    # strength 0 keeps the input bit-for-bit. low + (p - low) is not that.
    if strength == 0.0:
        return np.array(positions, dtype=np.float64, copy=True), None
    steps = parsed["steps"]
    low = lowpass(positions, mesh.offsets, mesh.neighbors, steps)
    # strength 1 keeps only the low-pass.
    target = low + (positions - low) * (1.0 - strength)
    result = _blend(positions, target, weights, 1.0)
    return result, warning


def _displace(positions, normals, amount, weights, strength) -> np.ndarray:
    result = np.array(positions, dtype=np.float64, copy=True)
    mask = weights > 0.0
    if not np.any(mask) or amount == 0.0 or strength == 0.0:
        return result
    result[mask] = positions[mask] + normals[mask] * (amount * weights[mask, None] * strength)
    return result


def _amount_for_volume(positions, mesh, normals, weights, strength, target, path: str) -> float:
    base = signed_volume(positions, mesh.triangles)
    if abs(target - base) <= max(1e-18, abs(base) * 1e-9):
        return 0.0
    sign = 1.0 if target >= base else -1.0
    reach = max(mesh.diagonal_m, 1e-4)

    def volume_at(amount: float) -> float:
        return signed_volume(_displace(positions, normals, amount, weights, strength), mesh.triangles)

    hi = sign * reach
    bracketed = False
    for _ in range(12):
        vol = volume_at(hi)
        if (sign > 0.0 and vol >= target) or (sign < 0.0 and vol <= target):
            bracketed = True
            break
        hi *= 2.0
    if not bracketed:
        _fail(
            "volume_pct target is outside the range this inflate can reach.",
            f"{path}.volume_pct",
            {"before_m3": base, "target_m3": target},
        )
    lo = 0.0
    best = hi
    best_gap = abs(volume_at(hi) - target)
    for _ in range(40):
        mid = (lo + hi) * 0.5
        vol = volume_at(mid)
        gap = abs(vol - target)
        if gap < best_gap:
            best = mid
            best_gap = gap
        if (sign > 0.0 and vol < target) or (sign < 0.0 and vol > target):
            lo = mid
        else:
            hi = mid
    return best


def _inflate_parameters(spec: dict, path: str) -> dict:
    _keys(spec, _INFLATE_KEYS, path)
    has_amount = "amount_m" in spec
    has_pct = "volume_pct" in spec
    if has_amount == has_pct:
        _fail(
            "inflate requires exactly one of amount_m (metres) or volume_pct.",
            path,
            {"valid": ["amount_m", "volume_pct"]},
        )
    parsed = {"op": "inflate", "strength": _strength(spec, path)}
    if has_amount:
        amount = spec["amount_m"]
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not np.isfinite(amount):
            _fail("amount_m must be a finite number of metres.", f"{path}.amount_m", {})
        parsed["amount_m"] = float(amount)
        return parsed
    pct = spec["volume_pct"]
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not np.isfinite(pct):
        _fail("volume_pct must be a finite number.", f"{path}.volume_pct", {})
    parsed["volume_pct"] = float(pct)
    return parsed


def _inflate(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str):
    parsed = _inflate_parameters(spec, path)
    strength = parsed["strength"]
    normals = smoothed_normals(positions, mesh)
    if "amount_m" in parsed:
        return _displace(positions, normals, parsed["amount_m"], weights, strength)
    base = signed_volume(positions, mesh.triangles)
    target = base * (1.0 + parsed["volume_pct"] / 100.0)
    amount = _amount_for_volume(positions, mesh, normals, weights, strength, target, path)
    return _displace(positions, normals, amount, weights, strength)


def accel_parameters(spec: dict, mesh, path: str):
    """Validate one helper op. Returns ``(parameters, warning)``.

    The numeric fields match the CPU op. ``fit_silhouette`` is packed by
    ``accel`` (masks and the world projection) and is a helper op.
    ``symmetrize`` is not.
    """
    if not isinstance(spec, dict):
        _fail("Each op must be an object.", path, {"valid_ops": list(OP_NAMES)})
    name = spec.get("op")
    if name == "smooth":
        return _smooth_parameters(spec, path), None
    if name == "detail_smooth":
        return _detail_parameters(spec, mesh, path)
    if name == "inflate":
        return _inflate_parameters(spec, path), None
    if name in ("clay", "crease", "pinch"):
        from .strokes import helper_parameters

        return helper_parameters(spec, path), None
    if name in (
        "offset",
        "grab",
        "scale_region",
        "rotate",
        "twist",
        "bend",
        "flatten",
        "draw",
        "fill",
        "scrape",
        "relax",
        "blob",
    ):
        from .shape import helper_parameters as shape_parameters

        return shape_parameters(spec, path), None
    if name in ("noise_displace", "scatter_stamp", "wear", "pattern"):
        from .detail import helper_parameters as detail_parameters

        return detail_parameters(spec, path), None
    _fail(
        f"Op {name!r} does not run on the sculpt accelerator.",
        f"{path}.op",
        {
            "accel_ops": [
                "smooth",
                "detail_smooth",
                "inflate",
                "fit_silhouette",
                "clay",
                "crease",
                "pinch",
                "offset",
                "grab",
                "scale_region",
                "rotate",
                "twist",
                "bend",
                "flatten",
                "draw",
                "fill",
                "scrape",
                "relax",
                "blob",
                "noise_displace",
                "scatter_stamp",
                "wear",
                "pattern",
            ]
        },
    )


def _symmetrize(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str):
    """Move matched vertices onto a symmetric result.

    The plane is resolved from ``positions`` (this op's mesh), so an axis
    plane passes through that bounding box. Region weight 0 stays bit-equal
    via the same blend as the other ops.
    """
    _keys(spec, _SYMMETRIZE_KEYS, path)
    if "plane" not in spec:
        _fail("symmetrize requires plane.", f"{path}.plane", {"required": ["plane"]})
    target, context = symmetry.symmetric_target(
        positions,
        spec["plane"],
        spec.get("direction", "both"),
        spec.get("tolerance_m"),
        path,
    )
    result = _blend(positions, target, weights, _strength(spec, path))
    return result, symmetry.asymmetry_report(result, context)


def _mirror_copy(spec: dict, positions: np.ndarray, _mesh, weights: np.ndarray, path: str):
    _keys(spec, _MIRROR_COPY_KEYS, path)
    target, context = symmetry.mirror_copy_target(positions, spec, path)
    result = _blend(positions, target, weights, _strength(spec, path))
    return result, symmetry.asymmetry_report(result, context)


def _break_symmetry(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str):
    _keys(spec, _BREAK_KEYS, path)
    normals = smoothed_normals(positions, mesh)
    target, context = symmetry.break_symmetry_target(positions, normals, spec, path)
    result = _blend(positions, target, weights, _strength(spec, path))
    return result, context


def apply_op(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str, obj=None):
    """Return ``(positions, warning, info)``.

    ``warning`` is a dict or None. ``info`` is the symmetrize report, the
    fit_silhouette loss report, a goal-solver loss report, or None.
    ``weights`` of 0 stay bit-equal to ``positions``. ``obj`` is used by
    ``fit_silhouette`` and ``fit_mesh``.
    """
    if not isinstance(spec, dict):
        _fail("Each op must be an object.", path, {"valid_ops": list(OP_NAMES)})
    name = spec.get("op")
    if name not in OP_NAMES:
        _fail(
            f"Unknown op {name!r}. Valid ops: {list(OP_NAMES)}.",
            f"{path}.op",
            {"valid_ops": list(OP_NAMES)},
        )
    _label(spec, path)
    info = None
    if name == "smooth":
        result = _smooth(spec, positions, mesh, weights, path)
        warning = None
    elif name == "detail_smooth":
        result, warning = _detail(spec, positions, mesh, weights, path)
    elif name == "inflate":
        result = _inflate(spec, positions, mesh, weights, path)
        warning = None
    elif name == "mirror_copy":
        result, info = _mirror_copy(spec, positions, mesh, weights, path)
        warning = None
    elif name == "break_symmetry":
        result, info = _break_symmetry(spec, positions, mesh, weights, path)
        warning = None
    elif name == "clay":
        from .strokes import apply_clay

        result = apply_clay(spec, positions, mesh, weights, path)
        warning = None
    elif name == "crease":
        from .strokes import apply_crease

        result = apply_crease(spec, positions, mesh, weights, path, kind="crease")
        warning = None
    elif name == "pinch":
        from .strokes import apply_crease

        result = apply_crease(spec, positions, mesh, weights, path, kind="pinch")
        warning = None
    elif name == "stroke":
        from .strokes import apply_stroke

        result = apply_stroke(spec, positions, mesh, weights, path)
        warning = None
    elif name in _SHAPE_OPS:
        from .shape import apply_shape

        result = apply_shape(name, spec, positions, mesh, weights, path)
        warning = None
    elif name in _DETAIL_OPS:
        from .detail import apply_detail

        result = apply_detail(name, spec, positions, mesh, weights, path)
        warning = None
    elif name == "fit_silhouette":
        from .fit import apply_fit

        result, warning, info = apply_fit(spec, positions, mesh, weights, obj, path)
    elif name in _GOAL_OPS:
        from .fit import apply_goal

        result, warning, info = apply_goal(name, spec, positions, mesh, weights, obj, path)
    else:
        result, info = _symmetrize(spec, positions, mesh, weights, path)
        warning = None
    return result, warning, info
