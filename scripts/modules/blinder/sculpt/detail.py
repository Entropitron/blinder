# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural detail ops for ``blinder_sculpt``.

``noise_displace``, ``scatter_stamp``, ``wear``, and ``pattern``. Lengths are
metres. Each op moves along the area-weighted vertex normal. ``wear`` moves
opposite that outward normal. The delta is multiplied by the region weight and
by ``strength`` (default 1), the same way the shape ops scale a step. Weight 0
stays bit-equal to the input. The same seed and the same positions write the
same result. These ops do not change connectivity.

``noise_displace`` is value noise in [-1, 1]. The feature is one hashed value
per lattice cell of size ``wavelength_m``. A vertex moves by
``amplitude_m * noise`` along its normal.

``scatter_stamp`` adds ``count`` smooth radial bumps. Each bump is
``amount_m`` at a seeded vertex and falls to 0 at ``radius_m``. Centers stay
at least ``2 * radius_m`` apart when the surface has room, so the bumps do not
stack.

``wear`` moves a convex vertex inward by ``depth_m``. The one-ring centroid of
a convex vertex lies inside the tangent plane: the vertex sits further along
the outward normal than the neighbor mean, so
``dot(vertex - neighbor_mean, outward_normal)`` is positive past
``CONVEX_DOT_EPS``. A concave or flat vertex is not moved.

``pattern`` ``stripes`` is ``sin(2 * pi * coord / wavelength_m)`` in [-1, 1],
times ``amplitude_m``, along the normal. ``checker`` is the sign of that sine
times the sign of the sine on the next axis (x then y, y then z, z then x),
times ``amplitude_m``.
"""

from __future__ import annotations

import numpy as np

from .falloff import weights_from_t
from .mesh import umbrella_once
from .ops import vertex_normals
from .regions import InputError

_COMMON = ("op", "region", "strength", "label")
_NOISE_KEYS = _COMMON + ("amplitude_m", "wavelength_m", "seed")
_STAMP_KEYS = _COMMON + ("count", "radius_m", "amount_m", "seed")
_WEAR_KEYS = _COMMON + ("depth_m",)
_PATTERN_KEYS = _COMMON + ("kind", "amplitude_m", "wavelength_m", "axis")
_KINDS = ("stripes", "checker")
_AXES = ("x", "y", "z")
_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}
_NEXT_AXIS = {"x": 1, "y": 2, "z": 0}

# Metres. A flat vertex's dot is numerical noise well below this. A raised
# cap of a few millimetres is well above it.
CONVEX_DOT_EPS = 1e-8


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


def _metres(value, path: str, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail(f"{label} must be a finite number of metres.", path, {})
    return float(value)


def _positive_metres(value, path: str, label: str) -> float:
    number = _metres(value, path, label)
    if number <= 0.0:
        _fail(f"{label} must be a finite number of metres greater than 0.", path, {})
    return number


def _strength(spec: dict, path: str) -> float:
    value = spec.get("strength", 1)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("strength must be a finite number from 0 to 1.", f"{path}.strength", {})
    if not 0.0 <= float(value) <= 1.0:
        _fail("strength must be from 0 to 1.", f"{path}.strength", {})
    return float(value)


def _seed(spec: dict, path: str) -> int:
    if "seed" not in spec:
        return 0
    value = spec["seed"]
    if isinstance(value, bool) or not isinstance(value, int):
        _fail("seed must be an integer.", f"{path}.seed", {})
    return int(value)


def _require(spec: dict, key: str, path: str, message: str) -> None:
    if key not in spec:
        _fail(message, f"{path}.{key}", {"required": [key]})


def _copy(positions: np.ndarray) -> np.ndarray:
    return np.array(positions, dtype=np.float64, copy=True)


def _scaled(positions: np.ndarray, delta: np.ndarray, weights: np.ndarray, strength: float) -> np.ndarray:
    """``p + delta * weight * strength``. Weight 0 stays bit-equal to ``p``."""
    result = _copy(positions)
    if strength == 0.0 or not np.any(np.asarray(weights) > 0.0):
        return result
    scale = np.asarray(weights, dtype=np.float64) * float(strength)
    mask = scale != 0.0
    step = np.asarray(delta, dtype=np.float64)
    if step.shape != positions.shape:
        step = np.broadcast_to(step, positions.shape)
    result[mask] = positions[mask] + step[mask] * scale[mask, None]
    return result


def _seed_bits(seed: int) -> np.uint64:
    return np.uint64(int(seed) & 0xFFFFFFFFFFFFFFFF)


def _mix64(values: np.ndarray) -> np.ndarray:
    """SplitMix64 finalizer. Same bits in, same bits out."""
    mixed = np.asarray(values, dtype=np.uint64)
    mixed ^= mixed >> np.uint64(30)
    mixed *= np.uint64(0xBF58476D1CE4E5B9)
    mixed ^= mixed >> np.uint64(27)
    mixed *= np.uint64(0x94D049BB133111EB)
    mixed ^= mixed >> np.uint64(31)
    return mixed


def _unit_from_hash(mixed: np.ndarray) -> np.ndarray:
    """Map a uint64 hash to [-1, 1)."""
    unit = (mixed >> np.uint64(11)).astype(np.float64) * (1.0 / float(1 << 53))
    return unit * 2.0 - 1.0


def value_noise(positions: np.ndarray, wavelength_m: float, seed: int) -> np.ndarray:
    """One value in [-1, 1) per lattice cell of ``wavelength_m``.

    Vertices closer than ``wavelength_m`` share a cell and the same value.
    The hash depends only on the cell and the seed.
    """
    cell = np.floor(np.asarray(positions, dtype=np.float64) / float(wavelength_m)).astype(np.int64)
    packed = cell.astype(np.uint64)
    mixed = (
        packed[:, 0] * np.uint64(0x9E3779B185EBCA87)
        ^ packed[:, 1] * np.uint64(0xC2B2AE3D27D4EB4F)
        ^ packed[:, 2] * np.uint64(0x165667B19E3779F9)
        ^ _seed_bits(seed)
    )
    return _unit_from_hash(_mix64(mixed))


def _rank(count: int, seed: int) -> np.ndarray:
    index = np.arange(count, dtype=np.uint64)
    mixed = _mix64(index * np.uint64(0x9E3779B97F4A7C15) ^ (_seed_bits(seed) + np.uint64(0xD1B54A32D192ED03)))
    return np.argsort(mixed, kind="mergesort")


def _place_stamps(positions: np.ndarray, count: int, radius_m: float, seed: int, path: str) -> list[int]:
    total = int(positions.shape[0])
    if count > total:
        _fail(
            f"count {count} is greater than the vertex count {total}.",
            f"{path}.count",
            {"count": count, "vertices": total},
        )
    order = _rank(total, seed)
    chosen: list[int] = []
    limit = float(radius_m) * 2.0
    for index in order.tolist():
        vertex = int(index)
        if chosen:
            distance = np.linalg.norm(positions[vertex] - positions[chosen], axis=1)
            if float(distance.min()) <= limit:
                continue
        chosen.append(vertex)
        if len(chosen) == count:
            return chosen
    # The surface cannot keep every bump a full diameter apart. Fill the
    # rest with the farthest remaining vertices so ``count`` bumps still land.
    chosen_set = set(chosen)
    remaining = [int(index) for index in order.tolist() if int(index) not in chosen_set]
    while len(chosen) < count and remaining:
        if not chosen:
            chosen.append(remaining.pop(0))
            continue
        best_at = 0
        best_distance = -1.0
        anchored = positions[chosen]
        for slot, vertex in enumerate(remaining):
            distance = float(np.linalg.norm(positions[vertex] - anchored, axis=1).min())
            if distance > best_distance:
                best_distance = distance
                best_at = slot
        chosen.append(remaining.pop(best_at))
    return chosen


def _stamp_field(positions: np.ndarray, centers: list[int], radius_m: float, amount_m: float) -> np.ndarray:
    if not centers:
        return np.zeros((positions.shape[0],), dtype=np.float64)
    delta = positions[None, :, :] - positions[centers][:, None, :]
    distance = np.linalg.norm(delta, axis=2)
    falloff = weights_from_t(distance / float(radius_m), "smooth", 0.0)
    return np.sum(falloff, axis=0) * float(amount_m)


def _along_normal(positions: np.ndarray, mesh, amount: np.ndarray) -> np.ndarray:
    normals = vertex_normals(positions, mesh.triangles)
    signal = np.asarray(amount, dtype=np.float64)
    return normals * signal[:, None]


def _noise(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _NOISE_KEYS, path)
    _require(spec, "amplitude_m", path, "noise_displace requires amplitude_m (metres).")
    _require(spec, "wavelength_m", path, "noise_displace requires wavelength_m (metres).")
    amplitude = _metres(spec["amplitude_m"], f"{path}.amplitude_m", "amplitude_m")
    wavelength = _positive_metres(spec["wavelength_m"], f"{path}.wavelength_m", "wavelength_m")
    noise = value_noise(positions, wavelength, _seed(spec, path))
    return _scaled(positions, _along_normal(positions, mesh, noise * amplitude), weights, _strength(spec, path))


def _stamp(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _STAMP_KEYS, path)
    _require(spec, "count", path, "scatter_stamp requires count (an integer >= 1).")
    _require(spec, "radius_m", path, "scatter_stamp requires radius_m (metres).")
    _require(spec, "amount_m", path, "scatter_stamp requires amount_m (metres).")
    count = spec["count"]
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        _fail("count must be an integer >= 1.", f"{path}.count", {})
    radius = _positive_metres(spec["radius_m"], f"{path}.radius_m", "radius_m")
    amount = _metres(spec["amount_m"], f"{path}.amount_m", "amount_m")
    centers = _place_stamps(positions, int(count), radius, _seed(spec, path), path)
    field = _stamp_field(positions, centers, radius, amount)
    return _scaled(positions, _along_normal(positions, mesh, field), weights, _strength(spec, path))


def convex_dots(positions: np.ndarray, mesh) -> tuple[np.ndarray, np.ndarray]:
    """Outward normals and ``dot(vertex - one-ring centroid, normal)``."""
    normals = vertex_normals(positions, mesh.triangles)
    mean = umbrella_once(positions, mesh.offsets, mesh.neighbors)
    dots = np.einsum("ij,ij->i", positions - mean, normals)
    return normals, dots


def _wear(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _WEAR_KEYS, path)
    _require(spec, "depth_m", path, "wear requires depth_m (metres).")
    depth = _metres(spec["depth_m"], f"{path}.depth_m", "depth_m")
    normals, dots = convex_dots(positions, mesh)
    convex = dots > CONVEX_DOT_EPS
    delta = np.zeros_like(positions, dtype=np.float64)
    delta[convex] = -normals[convex] * depth
    return _scaled(positions, delta, weights, _strength(spec, path))


def _pattern_signal(positions: np.ndarray, kind: str, wavelength_m: float, axis: str) -> np.ndarray:
    coord = positions[:, _AXIS_INDEX[axis]]
    wave = np.sin((2.0 * np.pi) * coord / float(wavelength_m))
    if kind == "stripes":
        return wave
    other = positions[:, _NEXT_AXIS[axis]]
    across = np.sin((2.0 * np.pi) * other / float(wavelength_m))
    return np.sign(wave) * np.sign(across)


def _pattern(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    _keys(spec, _PATTERN_KEYS, path)
    _require(spec, "kind", path, "pattern requires kind stripes or checker.")
    _require(spec, "amplitude_m", path, "pattern requires amplitude_m (metres).")
    _require(spec, "wavelength_m", path, "pattern requires wavelength_m (metres).")
    kind = spec["kind"]
    if kind not in _KINDS:
        _fail(
            f"kind {kind!r} is not one of {list(_KINDS)}.",
            f"{path}.kind",
            {"valid": list(_KINDS)},
        )
    axis = spec.get("axis", "x")
    if axis not in _AXES:
        _fail(
            f"axis {axis!r} is not one of {list(_AXES)}.",
            f"{path}.axis",
            {"valid": list(_AXES)},
        )
    amplitude = _metres(spec["amplitude_m"], f"{path}.amplitude_m", "amplitude_m")
    wavelength = _positive_metres(spec["wavelength_m"], f"{path}.wavelength_m", "wavelength_m")
    signal = _pattern_signal(positions, kind, wavelength, axis) * amplitude
    return _scaled(positions, _along_normal(positions, mesh, signal), weights, _strength(spec, path))


_OPS = {
    "noise_displace": _noise,
    "scatter_stamp": _stamp,
    "wear": _wear,
    "pattern": _pattern,
}


def apply_detail(name: str, spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    """Run one procedural detail op. The input array is not modified."""
    return _OPS[name](spec, positions, mesh, weights, path)


def helper_parameters(spec: dict, path: str) -> dict:
    """Validate one detail op and return JSON the helper can run.

    The hash, the stamp centres, the convex test, and the vertex normals are
    computed on the device. ``seed`` is sent as the same integer the CPU hash
    uses.
    """
    if not isinstance(spec, dict):
        _fail("Each op must be an object.", path, {})
    name = spec.get("op")
    if name == "noise_displace":
        _keys(spec, _NOISE_KEYS, path)
        _require(spec, "amplitude_m", path, "noise_displace requires amplitude_m (metres).")
        _require(spec, "wavelength_m", path, "noise_displace requires wavelength_m (metres).")
        return {
            "op": "noise_displace",
            "amplitude_m": _metres(spec["amplitude_m"], f"{path}.amplitude_m", "amplitude_m"),
            "wavelength_m": _positive_metres(spec["wavelength_m"], f"{path}.wavelength_m", "wavelength_m"),
            "seed": _seed(spec, path),
            "strength": _strength(spec, path),
        }
    if name == "scatter_stamp":
        _keys(spec, _STAMP_KEYS, path)
        _require(spec, "count", path, "scatter_stamp requires count (an integer >= 1).")
        _require(spec, "radius_m", path, "scatter_stamp requires radius_m (metres).")
        _require(spec, "amount_m", path, "scatter_stamp requires amount_m (metres).")
        count = spec["count"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            _fail("count must be an integer >= 1.", f"{path}.count", {})
        return {
            "op": "scatter_stamp",
            "count": int(count),
            "radius_m": _positive_metres(spec["radius_m"], f"{path}.radius_m", "radius_m"),
            "amount_m": _metres(spec["amount_m"], f"{path}.amount_m", "amount_m"),
            "seed": _seed(spec, path),
            "strength": _strength(spec, path),
        }
    if name == "wear":
        _keys(spec, _WEAR_KEYS, path)
        _require(spec, "depth_m", path, "wear requires depth_m (metres).")
        return {
            "op": "wear",
            "depth_m": _metres(spec["depth_m"], f"{path}.depth_m", "depth_m"),
            "strength": _strength(spec, path),
        }
    if name == "pattern":
        _keys(spec, _PATTERN_KEYS, path)
        _require(spec, "kind", path, "pattern requires kind stripes or checker.")
        _require(spec, "amplitude_m", path, "pattern requires amplitude_m (metres).")
        _require(spec, "wavelength_m", path, "pattern requires wavelength_m (metres).")
        kind = spec["kind"]
        if kind not in _KINDS:
            _fail(f"kind {kind!r} is not one of {list(_KINDS)}.", f"{path}.kind", {"valid": list(_KINDS)})
        axis = spec.get("axis", "x")
        if axis not in _AXES:
            _fail(f"axis {axis!r} is not one of {list(_AXES)}.", f"{path}.axis", {"valid": list(_AXES)})
        return {
            "op": "pattern",
            "kind": kind,
            "amplitude_m": _metres(spec["amplitude_m"], f"{path}.amplitude_m", "amplitude_m"),
            "wavelength_m": _positive_metres(spec["wavelength_m"], f"{path}.wavelength_m", "wavelength_m"),
            "axis": axis,
            "strength": _strength(spec, path),
        }
    _fail(
        f"Op {name!r} does not run on the sculpt accelerator.",
        f"{path}.op",
        {"accel_ops": ["noise_displace", "scatter_stamp", "wear", "pattern"]},
    )
