# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Clay strips, crease, pinch, and the brush stroke.

Lengths are metres. A stroke loads a brush JSON file from a directory the
caller passes and stamps it along ``path``.

Stamp mapping places disks of radius ``R``. A path shorter than
``spacing * 2R`` is one stamp at the midpoint. ``spacing`` is a fraction of
that diameter and defaults to 0.25. Overlapping stamps keep the maximum.

The stamp frame uses the path tangent and the nearest vertex normal:

    bitangent = normalize(cross(normal, tangent))
    u = 0.5 + dot(p - center, tangent) / (2R)
    v = 0.5 + dot(p - center, bitangent) / (2R)

``u`` and ``v`` sample the alpha with ``x = u * (width - 1)`` and
``y = v * (height - 1)``. Row 0 is ``v = 0``. Bilinear. ``t`` is
``hypot(along, across) / R``. ``t > 1`` is outside the disk. Falloff then
matches ``falloff.weights_from_t``. ``constant`` is 1 for ``t <= 1``.

On a flat mesh, clay with ``plane`` ``local_avg`` moves along the normal by
``amount_m * dab``. The dab is alpha times falloff. That is the depth profile.

Tube mapping uses one image for the whole path. ``u`` is arc length over the
path length. ``v`` is the signed cross-track distance. ``t`` is the distance
to the polyline over ``R``.

Crease and pinch share a kernel. ``profile`` is ``v``, ``round``, ``u``, or
``{points: [[t, weight], ...]}`` with ``t`` 0 on the path and 1 at ``radius_m``.
``pinch`` is the fraction of the lateral offset removed. ``depth_m`` moves
along the vertex normal. ``sharp_edge`` true squeezes that profile into the
inner quarter of the radius. A stroke multiplies the profile by the dab.

Clay with a ``path`` is a strip: the mask is the falloff of distance to the
path, and ``local_avg`` builds ``amount_m`` along the vertex normal from the
closest path point. ``accumulate`` false does not cross that plane.
``accumulate`` true adds ``amount_m`` along the normal on every call.
"""

from __future__ import annotations

import numpy as np

from .brushes import Brush, load_brush, sample_image
from .falloff import CURVES, weights_from_t
from .ops import vertex_normals
from .regions import InputError

_COMMON = ("op", "region", "strength", "label")
_CLAY_KEYS = _COMMON + ("amount_m", "plane", "accumulate", "path", "radius_m", "falloff")
_CREASE_KEYS = _COMMON + ("path", "radius_m", "depth_m", "pinch", "profile", "sharp_edge", "falloff")
_STROKE_KEYS = _COMMON + ("brush", "directory", "path", "radius_m", "spacing")
_FALLOFF_KEYS = ("curve", "hardness")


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


def _metres(value, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("Expected a finite number of metres.", path, {})
    return float(value)


def _positive(value, path: str) -> float:
    number = _metres(value, path)
    if number <= 0.0:
        _fail("Expected a number of metres greater than 0.", path, {})
    return number


def _vec3(value, path: str) -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3:
        _fail("Expected [x, y, z].", path, {})
    return np.array([_metres(item, f"{path}[{index}]") for index, item in enumerate(value)], dtype=np.float64)


def _points(value, path: str) -> np.ndarray:
    if not isinstance(value, list) or not 1 <= len(value) <= 256:
        _fail("path must be a list of 1 to 256 points, each [x, y, z].", path, {})
    return np.stack([_vec3(point, f"{path}[{index}]") for index, point in enumerate(value)])


def _bool(value, path: str) -> bool:
    if not isinstance(value, bool):
        _fail("Expected a boolean.", path, {})
    return value


def _falloff(value, path: str) -> dict:
    if not isinstance(value, dict):
        _fail("falloff must be an object.", path, {})
    _keys(value, _FALLOFF_KEYS, path)
    curve = value.get("curve", "smooth")
    if not isinstance(curve, str) or curve not in CURVES:
        _fail(
            f"falloff.curve must be one of {list(CURVES)}.",
            f"{path}.curve",
            {"valid": list(CURVES)},
        )
    hardness = value.get("hardness", 0.0)
    if isinstance(hardness, bool) or not isinstance(hardness, (int, float)) or not np.isfinite(hardness):
        _fail("hardness must be a finite number from 0 to 1.", f"{path}.hardness", {})
    if not 0.0 <= float(hardness) <= 1.0:
        _fail("hardness must be from 0 to 1.", f"{path}.hardness", {})
    return {"curve": curve, "hardness": float(hardness)}


def _profile_of(value, path: str):
    from .brushes import _profile

    return _profile(value, path)


def _plane_of(value, path: str):
    from .brushes import _plane

    return _plane(value, path)


def polyline_length(points: np.ndarray) -> float:
    if len(points) < 2:
        return 0.0
    return float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())


def closest_polyline(positions: np.ndarray, points: np.ndarray):
    """Closest point, unit tangent, distance, and arc length for every vertex."""
    count = len(positions)
    closest = np.zeros((count, 3), dtype=np.float64)
    tangent = np.zeros((count, 3), dtype=np.float64)
    arc = np.zeros((count,), dtype=np.float64)
    best = np.full((count,), np.inf, dtype=np.float64)
    if len(points) == 1:
        closest[:] = points[0]
        tangent[:, 0] = 1.0
        return closest, tangent, np.linalg.norm(positions - points[0], axis=1), arc
    traveled = 0.0
    for index in range(len(points) - 1):
        edge = points[index + 1] - points[index]
        length = float(np.linalg.norm(edge))
        if length < 1e-15:
            continue
        direction = edge / length
        rel = positions - points[index]
        t = np.clip((rel @ direction) / length, 0.0, 1.0)
        cand = points[index] + t[:, None] * edge
        dist2 = np.sum((positions - cand) ** 2, axis=1)
        better = dist2 < best
        best[better] = dist2[better]
        closest[better] = cand[better]
        tangent[better] = direction
        arc[better] = traveled + t[better] * length
        traveled += length
    missing = ~np.isfinite(best)
    if np.any(missing):
        closest[missing] = points[0]
        tangent[missing, 0] = 1.0
        best[missing] = np.sum((positions[missing] - points[0]) ** 2, axis=1)
    return closest, tangent, np.sqrt(np.maximum(best, 0.0)), arc


def point_along(points: np.ndarray, distance: float):
    """Point and unit tangent at an arc length. A single point uses +X."""
    if len(points) == 1:
        return points[0].copy(), np.array([1.0, 0.0, 0.0], dtype=np.float64)
    remaining = float(distance)
    for index in range(len(points) - 1):
        edge = points[index + 1] - points[index]
        length = float(np.linalg.norm(edge))
        if length < 1e-15:
            continue
        if remaining <= length + 1e-9:
            t = 0.0 if length == 0.0 else min(1.0, max(0.0, remaining / length))
            return points[index] + t * edge, edge / length
        remaining -= length
    for index in range(len(points) - 2, -1, -1):
        edge = points[index + 1] - points[index]
        length = float(np.linalg.norm(edge))
        if length >= 1e-15:
            return points[-1].copy(), edge / length
    return points[-1].copy(), np.array([1.0, 0.0, 0.0], dtype=np.float64)


def frame(tangent: np.ndarray, normal: np.ndarray):
    """Unit tangent and bitangent. ``bitangent = normalize(cross(normal, tangent))``."""
    normal = np.asarray(normal, dtype=np.float64)
    length = float(np.linalg.norm(normal))
    if length < 1e-12:
        normal = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        normal = normal / length
    tangent = np.asarray(tangent, dtype=np.float64)
    tangent = tangent - normal * float(np.dot(tangent, normal))
    tlen = float(np.linalg.norm(tangent))
    if tlen < 1e-8:
        axis = np.array([1.0, 0.0, 0.0]) if abs(float(normal[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
        tangent = axis - normal * float(np.dot(axis, normal))
        tlen = float(np.linalg.norm(tangent))
    tangent = tangent / tlen
    bitangent = np.cross(normal, tangent)
    blen = float(np.linalg.norm(bitangent))
    if blen < 1e-8:
        bitangent = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    else:
        bitangent = bitangent / blen
    return tangent, bitangent


def _stamp_distances(length: float, step: float, path: str) -> list[float]:
    if length <= step:
        return [0.5 * length]
    distances = []
    cursor = 0.0
    while cursor < length - 1e-9 and len(distances) <= 256:
        distances.append(cursor)
        cursor += step
    if not distances or distances[-1] < length - 1e-6:
        distances.append(length)
    if len(distances) > 256:
        _fail(
            "spacing places more than 256 stamps. Use a larger spacing.",
            f"{path}.spacing",
            {"stamps": len(distances), "max": 256},
        )
    return distances


def _hash3(ix, iy, iz, seed: int) -> np.ndarray:
    n = (
        ix.astype(np.int64) * np.int64(374761393)
        + iy.astype(np.int64) * np.int64(668265263)
        + iz.astype(np.int64) * np.int64(2147483647)
        + np.int64(seed) * np.int64(1274126177)
    )
    n = n & np.int64(0xFFFFFFFF)
    n = n ^ (n >> 13)
    n = (n * np.int64(1274126177)) & np.int64(0xFFFFFFFF)
    n = n ^ (n >> 16)
    return (n.astype(np.float64) / float(0xFFFFFFFF)) * 2.0 - 1.0


def value_noise(points: np.ndarray, scale: float, seed: int) -> np.ndarray:
    """Trilinear value noise in about -1..1. ``scale`` is metres per cell."""
    lattice = np.asarray(points, dtype=np.float64) / float(scale)
    i0 = np.floor(lattice).astype(np.int64)
    fade = lattice - i0
    fade = fade * fade * (3.0 - 2.0 * fade)
    x0 = i0[:, 0]
    y0 = i0[:, 1]
    z0 = i0[:, 2]
    c000 = _hash3(x0, y0, z0, seed)
    c100 = _hash3(x0 + 1, y0, z0, seed)
    c010 = _hash3(x0, y0 + 1, z0, seed)
    c110 = _hash3(x0 + 1, y0 + 1, z0, seed)
    c001 = _hash3(x0, y0, z0 + 1, seed)
    c101 = _hash3(x0 + 1, y0, z0 + 1, seed)
    c011 = _hash3(x0, y0 + 1, z0 + 1, seed)
    c111 = _hash3(x0 + 1, y0 + 1, z0 + 1, seed)
    sx = fade[:, 0]
    sy = fade[:, 1]
    sz = fade[:, 2]
    x00 = c000 * (1.0 - sx) + c100 * sx
    x10 = c010 * (1.0 - sx) + c110 * sx
    y0 = x00 * (1.0 - sy) + x10 * sy
    x01 = c001 * (1.0 - sx) + c101 * sx
    x11 = c011 * (1.0 - sx) + c111 * sx
    y1 = x01 * (1.0 - sy) + x11 * sy
    return y0 * (1.0 - sz) + y1 * sz


def _sample_alpha(brush: Brush, u, v, count: int) -> np.ndarray:
    if brush.alpha is None:
        return np.ones((count,), dtype=np.float64)
    return sample_image(brush.alpha, u, v)


def dab_weights(
    positions: np.ndarray,
    normals: np.ndarray,
    points: np.ndarray,
    radius: float,
    spacing: float,
    brush: Brush,
    path: str,
) -> np.ndarray:
    """Per-vertex stamp or tube weight in 0..1. Outside the radius is 0."""
    count = len(positions)
    if brush.mode == "tube":
        closest, tangent, dist, arc = closest_polyline(positions, points)
        length = polyline_length(points)
        signed = np.zeros((count,), dtype=np.float64)
        for index in range(count):
            _tangent, bitangent = frame(tangent[index], normals[index])
            signed[index] = float(np.dot(positions[index] - closest[index], bitangent))
        u = np.full((count,), 0.5) if length <= 1e-12 else np.clip(arc / length, 0.0, 1.0)
        v = 0.5 + signed / (2.0 * radius)
        t = dist / radius
        inside = t <= 1.0
        alpha = _sample_alpha(brush, u, v, count)
        falloff = weights_from_t(t, brush.curve, brush.hardness)
        return np.where(inside, alpha * falloff, 0.0)

    step = spacing * 2.0 * radius
    dab = np.zeros((count,), dtype=np.float64)
    for distance in _stamp_distances(polyline_length(points), step, path):
        center, tangent = point_along(points, distance)
        nearest = int(np.argmin(np.linalg.norm(positions - center, axis=1)))
        tangent, bitangent = frame(tangent, normals[nearest])
        delta = positions - center
        along = delta @ tangent
        across = delta @ bitangent
        t = np.hypot(along, across) / radius
        inside = t <= 1.0
        if not np.any(inside):
            continue
        u = 0.5 + along / (2.0 * radius)
        v = 0.5 + across / (2.0 * radius)
        alpha = _sample_alpha(brush, u, v, count)
        falloff = weights_from_t(t, brush.curve, brush.hardness)
        np.maximum(dab, np.where(inside, alpha * falloff, 0.0), out=dab)
    return dab


def _average_plane(positions: np.ndarray, normals: np.ndarray, mask: np.ndarray):
    total = float(mask.sum())
    if total <= 1e-18:
        return np.zeros(3, dtype=np.float64), np.array([0.0, 0.0, 1.0])
    point = (positions * mask[:, None]).sum(axis=0) / total
    normal = (normals * mask[:, None]).sum(axis=0)
    length = float(np.linalg.norm(normal))
    if length <= 1e-12:
        normal = np.array([0.0, 0.0, 1.0])
    else:
        normal = normal / length
    return point, normal


def _unit_normals(positions: np.ndarray, mesh) -> np.ndarray:
    normals = vertex_normals(positions, mesh.triangles)
    lengths = np.linalg.norm(normals, axis=1)
    missing = lengths <= 1e-12
    if np.any(missing):
        normals = np.array(normals, copy=True)
        normals[missing] = (0.0, 0.0, 1.0)
    return normals


def _clay_move(positions, direction, mask, amount, point, accumulate) -> np.ndarray:
    """Move ``mask`` of the way toward a plane offset by ``amount`` metres.

    ``accumulate`` true adds ``amount`` along ``direction`` and does not stop
    at the plane. Weight 0 vertices stay bit-equal to ``positions``.
    """
    result = np.array(positions, dtype=np.float64, copy=True)
    active = mask > 0.0
    if not np.any(active) or amount == 0.0:
        return result
    direction = np.asarray(direction, dtype=np.float64)
    point = np.asarray(point, dtype=np.float64)
    delta = positions - point
    if direction.ndim == 1:
        gap = amount - delta @ direction
    else:
        gap = amount - np.einsum("ij,ij->i", delta, direction)
    if accumulate:
        step = np.full(len(positions), float(amount), dtype=np.float64)
    elif amount >= 0.0:
        step = np.maximum(gap, 0.0)
    else:
        step = np.minimum(gap, 0.0)
    move = step * mask
    if direction.ndim == 1:
        result[active] = positions[active] + direction * move[active, None]
    else:
        result[active] = positions[active] + direction[active] * move[active, None]
    return result


def _explicit_plane(plane):
    if plane == "local_avg" or plane is None:
        return None
    return (
        np.array(plane["point"], dtype=np.float64),
        np.array(plane["normal"], dtype=np.float64),
    )


def profile_weights(t: np.ndarray, profile, sharp: bool) -> np.ndarray:
    """``t`` is 0 on the path and 1 at the radius. Outside stays 0."""
    inside = t <= 1.0
    shaped = np.minimum(t / 0.25, 1.0) if sharp else t
    if profile == "v":
        weight = 1.0 - shaped
    elif profile == "round":
        weight = np.cos(shaped * (np.pi * 0.5))
    elif profile == "u":
        weight = np.where(shaped <= 0.5, 1.0, 2.0 * (1.0 - shaped))
    else:
        knots = profile["points"]
        weight = np.interp(shaped, [pair[0] for pair in knots], [pair[1] for pair in knots])
    return np.where(inside, weight, 0.0)


def _pinch_move(positions, mesh, points, mask, depth: float, pinch: float) -> np.ndarray:
    result = np.array(positions, dtype=np.float64, copy=True)
    active = mask > 0.0
    if not np.any(active) or (depth == 0.0 and pinch == 0.0):
        return result
    closest, tangent, _dist, _arc = closest_polyline(positions, points)
    normals = _unit_normals(positions, mesh)
    offset = positions - closest
    along = np.einsum("ij,ij->i", offset, tangent)
    lateral = offset - along[:, None] * tangent
    delta = normals * (depth * mask)[:, None] - lateral * (pinch * mask)[:, None]
    result[active] = positions[active] + delta[active]
    return result


def _path_mask(positions, points, radius: float, falloff: dict | None) -> tuple[np.ndarray, np.ndarray]:
    _closest, _tangent, dist, _arc = closest_polyline(positions, points)
    t = dist / radius
    if falloff is None:
        weights = np.where(t <= 1.0, 1.0, 0.0)
    else:
        weights = weights_from_t(t, falloff["curve"], falloff["hardness"])
    return weights, t


def apply_clay(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    """Build toward a plane. A ``path`` makes a strip of radius ``radius_m``."""
    _keys(spec, _CLAY_KEYS, path)
    if "amount_m" not in spec:
        _fail("clay requires amount_m (metres).", f"{path}.amount_m", {})
    amount = _metres(spec["amount_m"], f"{path}.amount_m")
    plane = _plane_of(spec.get("plane", "local_avg"), f"{path}.plane")
    accumulate = _bool(spec.get("accumulate", False), f"{path}.accumulate")
    strength = _strength(spec, path)
    has_path = "path" in spec
    if has_path and "radius_m" not in spec:
        _fail("clay path requires radius_m (metres).", f"{path}.radius_m", {})
    if "radius_m" in spec and not has_path:
        _fail("radius_m is only used when path is set.", f"{path}.radius_m", {})
    if "falloff" in spec and not has_path:
        _fail("falloff is only used when path is set.", f"{path}.falloff", {})
    normals = _unit_normals(positions, mesh)
    mask = np.array(weights, dtype=np.float64, copy=True) * strength
    explicit = _explicit_plane(plane)
    if has_path:
        points = _points(spec["path"], f"{path}.path")
        radius = _positive(spec["radius_m"], f"{path}.radius_m")
        falloff = _falloff(spec["falloff"], f"{path}.falloff") if "falloff" in spec else {"curve": "smooth", "hardness": 0.0}
        tube, _t = _path_mask(positions, points, radius, falloff)
        mask = mask * tube
        if explicit is None:
            closest, _tangent, _dist, _arc = closest_polyline(positions, points)
            return _clay_move(positions, normals, mask, amount, closest, accumulate)
        point, normal = explicit
        return _clay_move(positions, normal, mask, amount, point, accumulate)
    if explicit is None:
        point, normal = _average_plane(positions, normals, mask)
    else:
        point, normal = explicit
    return _clay_move(positions, normal, mask, amount, point, accumulate)


def apply_crease(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str, *, kind: str) -> np.ndarray:
    """Crease or pinch along ``path``. ``kind`` is ``crease`` or ``pinch``."""
    _keys(spec, _CREASE_KEYS, path)
    if "path" not in spec:
        _fail(f"{kind} requires path.", f"{path}.path", {"required": ["path"]})
    if "radius_m" not in spec:
        _fail(f"{kind} requires radius_m (metres).", f"{path}.radius_m", {})
    if kind == "crease" and "depth_m" not in spec:
        _fail("crease requires depth_m (metres).", f"{path}.depth_m", {})
    if kind == "pinch" and "pinch" not in spec:
        _fail("pinch requires pinch.", f"{path}.pinch", {})
    depth = _metres(spec.get("depth_m", 0.0), f"{path}.depth_m")
    pinch = _metres(spec.get("pinch", 0.0), f"{path}.pinch")
    radius = _positive(spec["radius_m"], f"{path}.radius_m")
    profile = _profile_of(spec.get("profile", "v"), f"{path}.profile")
    sharp = _bool(spec.get("sharp_edge", False), f"{path}.sharp_edge")
    falloff = _falloff(spec["falloff"], f"{path}.falloff") if "falloff" in spec else None
    strength = _strength(spec, path)
    points = _points(spec["path"], f"{path}.path")
    _tube, t = _path_mask(positions, points, radius, falloff)
    # _path_mask with falloff None is 1 inside the radius. Profile then shapes it.
    # When falloff is set, _tube is that falloff and replaces the hard radius gate
    # inside profile_weights, so multiply the profile by the falloff.
    shaped = profile_weights(t, profile, sharp)
    if falloff is not None:
        shaped = shaped * _tube
    mask = np.array(weights, dtype=np.float64) * strength * shaped
    return _pinch_move(positions, mesh, points, mask, depth, pinch)


def _add_noise(positions, mesh, result, mask, brush: Brush) -> np.ndarray:
    if brush.noise_kind != "value" or brush.amplitude_m == 0.0:
        return result
    active = mask > 0.0
    if not np.any(active):
        return result
    field = value_noise(positions, brush.scale_m, brush.seed)
    normals = _unit_normals(positions, mesh)
    moved = np.array(result, dtype=np.float64, copy=True)
    moved[active] = result[active] + normals[active] * (field[active] * brush.amplitude_m * mask[active])[:, None]
    return moved


def _stroke_radius(spec: dict, brush: Brush, path: str) -> float:
    if "radius_m" in spec:
        return _positive(spec["radius_m"], f"{path}.radius_m")
    if brush.radius_m is None:
        _fail(
            "stroke requires radius_m (metres) on the op or on the brush falloff.",
            f"{path}.radius_m",
            {},
        )
    return float(brush.radius_m)


def _apply_base(brush: Brush, positions, mesh, mask, points) -> np.ndarray:
    if brush.base_op == "clay":
        normals = _unit_normals(positions, mesh)
        explicit = _explicit_plane(brush.plane)
        if explicit is None:
            point, normal = _average_plane(positions, normals, mask)
        else:
            point, normal = explicit
        return _clay_move(positions, normal, mask, float(brush.amount_m), point, brush.accumulate)
    _closest, _tangent, dist, _arc = closest_polyline(positions, points)
    radius = brush.radius_m if brush.radius_m is not None else 1.0
    # The stroke passes its own radius through the dab. Profile uses that same
    # radius, stored on the call by overwriting nothing here: the caller sets it.
    t = dist / radius
    shaped = profile_weights(t, brush.profile, brush.sharp_edge)
    return _pinch_move(positions, mesh, points, mask * shaped, brush.depth_m, brush.pinch)


def pack_stroke(spec: dict, path: str, directory) -> dict:
    """Validate a stroke, load its brush, and return JSON the helper can run.

    The helper cannot read the brush directory. ``alpha.npy`` is the decoded
    image when the brush has one. cpu still calls ``apply_stroke``.
    """
    from pathlib import Path

    _keys(spec, _STROKE_KEYS, path)
    if "brush" not in spec:
        _fail("stroke requires brush.", f"{path}.brush", {})
    if "directory" not in spec:
        _fail("stroke requires directory.", f"{path}.directory", {})
    if "path" not in spec:
        _fail("stroke requires path.", f"{path}.path", {})
    if not isinstance(spec["brush"], str) or not spec["brush"]:
        _fail("brush must be a brush name.", f"{path}.brush", {})
    if not isinstance(spec["directory"], str) or not spec["directory"]:
        _fail("directory must be the brush directory.", f"{path}.directory", {})
    spacing = spec.get("spacing", 0.25)
    if isinstance(spacing, bool) or not isinstance(spacing, (int, float)) or not np.isfinite(spacing):
        _fail("spacing must be a finite number greater than 0 and at most 8.", f"{path}.spacing", {})
    if not 0.0 < float(spacing) <= 8.0:
        _fail("spacing must be greater than 0 and at most 8.", f"{path}.spacing", {})
    strength = _strength(spec, path)
    brush = load_brush(spec["directory"], spec["brush"], path)
    radius = _stroke_radius(spec, brush, path)
    points = _points(spec["path"], f"{path}.path")
    packed = {
        "op": "stroke",
        "path": points.tolist(),
        "radius_m": float(radius),
        "spacing": float(spacing),
        "strength": float(strength),
        "mode": brush.mode,
        "falloff": {"curve": brush.curve, "hardness": float(brush.hardness)},
        "base": brush.base_op,
        "accumulate": bool(brush.accumulate),
        "depth_m": float(brush.depth_m),
        "pinch": float(brush.pinch),
        "sharp_edge": bool(brush.sharp_edge),
        "noise": brush.noise_kind,
        "amplitude_m": float(brush.amplitude_m),
        "scale_m": float(brush.scale_m),
        "seed": int(brush.seed),
    }
    if brush.amount_m is not None:
        packed["amount_m"] = float(brush.amount_m)
    if brush.plane is not None:
        packed["plane"] = brush.plane
    if brush.profile is not None:
        packed["profile"] = brush.profile
    if brush.alpha is not None:
        name = "alpha.npy"
        np.save(Path(directory) / name, np.ascontiguousarray(brush.alpha, dtype=np.float64))
        packed["alpha"] = name
    return packed


def helper_parameters(spec: dict, path: str) -> dict:
    """Validate a clay, crease, or pinch op and return JSON the helper can run.

    The numeric fields are the ones ``apply_clay`` and ``apply_crease`` use.
    ``stroke`` is packed by ``pack_stroke``, which also writes the brush image.
    """
    if not isinstance(spec, dict):
        _fail("Each op must be an object.", path, {})
    name = spec.get("op")
    if name == "clay":
        _keys(spec, _CLAY_KEYS, path)
        if "amount_m" not in spec:
            _fail("clay requires amount_m (metres).", f"{path}.amount_m", {})
        amount = _metres(spec["amount_m"], f"{path}.amount_m")
        plane = _plane_of(spec.get("plane", "local_avg"), f"{path}.plane")
        accumulate = _bool(spec.get("accumulate", False), f"{path}.accumulate")
        strength = _strength(spec, path)
        has_path = "path" in spec
        if has_path and "radius_m" not in spec:
            _fail("clay path requires radius_m (metres).", f"{path}.radius_m", {})
        if "radius_m" in spec and not has_path:
            _fail("radius_m is only used when path is set.", f"{path}.radius_m", {})
        if "falloff" in spec and not has_path:
            _fail("falloff is only used when path is set.", f"{path}.falloff", {})
        packed = {
            "op": "clay",
            "amount_m": amount,
            "plane": plane,
            "accumulate": accumulate,
            "strength": strength,
        }
        if has_path:
            points = _points(spec["path"], f"{path}.path")
            packed["path"] = points.tolist()
            packed["radius_m"] = _positive(spec["radius_m"], f"{path}.radius_m")
            falloff = _falloff(spec["falloff"], f"{path}.falloff") if "falloff" in spec else {"curve": "smooth", "hardness": 0.0}
            packed["falloff"] = falloff
        return packed
    if name in ("crease", "pinch"):
        _keys(spec, _CREASE_KEYS, path)
        if "path" not in spec:
            _fail(f"{name} requires path.", f"{path}.path", {"required": ["path"]})
        if "radius_m" not in spec:
            _fail(f"{name} requires radius_m (metres).", f"{path}.radius_m", {})
        if name == "crease" and "depth_m" not in spec:
            _fail("crease requires depth_m (metres).", f"{path}.depth_m", {})
        if name == "pinch" and "pinch" not in spec:
            _fail("pinch requires pinch.", f"{path}.pinch", {})
        points = _points(spec["path"], f"{path}.path")
        packed = {
            "op": name,
            "path": points.tolist(),
            "radius_m": _positive(spec["radius_m"], f"{path}.radius_m"),
            "depth_m": _metres(spec.get("depth_m", 0.0), f"{path}.depth_m"),
            "pinch": _metres(spec.get("pinch", 0.0), f"{path}.pinch"),
            "profile": _profile_of(spec.get("profile", "v"), f"{path}.profile"),
            "sharp_edge": _bool(spec.get("sharp_edge", False), f"{path}.sharp_edge"),
            "strength": _strength(spec, path),
        }
        if "falloff" in spec:
            packed["falloff"] = _falloff(spec["falloff"], f"{path}.falloff")
        return packed
    _fail(f"Op {name!r} is not a helper brush.", f"{path}.op", {"valid": ["clay", "crease", "pinch"]})


def apply_stroke(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> np.ndarray:
    """Apply the named brush along ``path``. Unknown names list the directory."""
    _keys(spec, _STROKE_KEYS, path)
    if "brush" not in spec:
        _fail("stroke requires brush.", f"{path}.brush", {})
    if "directory" not in spec:
        _fail("stroke requires directory.", f"{path}.directory", {})
    if "path" not in spec:
        _fail("stroke requires path.", f"{path}.path", {})
    if not isinstance(spec["brush"], str) or not spec["brush"]:
        _fail("brush must be a brush name.", f"{path}.brush", {})
    if not isinstance(spec["directory"], str) or not spec["directory"]:
        _fail("directory must be the brush directory.", f"{path}.directory", {})
    spacing = spec.get("spacing", 0.25)
    if isinstance(spacing, bool) or not isinstance(spacing, (int, float)) or not np.isfinite(spacing):
        _fail("spacing must be a finite number greater than 0 and at most 8.", f"{path}.spacing", {})
    if not 0.0 < float(spacing) <= 8.0:
        _fail("spacing must be greater than 0 and at most 8.", f"{path}.spacing", {})
    strength = _strength(spec, path)
    brush = load_brush(spec["directory"], spec["brush"], path)
    radius = _stroke_radius(spec, brush, path)
    # Profile and tube distance use the stroke radius, not a stale file value.
    brush.radius_m = radius
    points = _points(spec["path"], f"{path}.path")
    normals = _unit_normals(positions, mesh)
    dab = dab_weights(positions, normals, points, radius, float(spacing), brush, path)
    mask = np.array(weights, dtype=np.float64) * dab * strength
    result = _apply_base(brush, positions, mesh, mask, points)
    return _add_noise(positions, mesh, result, mask, brush)
