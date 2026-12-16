# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Clay, crease, and pinch on a torch device.

The caller passes the torch module. This file does not import torch.
The formulas match ``sculpt/strokes.py``: closest point on the path,
area-weighted vertex normals, falloff, and the clay plane step.
"""

from __future__ import annotations

import numpy as np


class BrushError(ValueError):
    """A brush parameter the device step cannot run."""


def _as_points(torch, value, device, dtype):
    if not isinstance(value, list) or not 1 <= len(value) <= 256:
        raise BrushError("INVALID_PARAM: path must be a list of 1 to 256 points.")
    rows = []
    for point in value:
        if not isinstance(point, list) or len(point) != 3:
            raise BrushError("INVALID_PARAM: each path point must be [x, y, z].")
        rows.append([float(item) for item in point])
    return torch.tensor(rows, device=device, dtype=dtype)


def _closest_polyline(torch, positions, points):
    """Closest point, unit tangent, distance, and arc length. Same tie break as numpy."""
    count = int(positions.shape[0])
    closest = torch.zeros((count, 3), device=positions.device, dtype=positions.dtype)
    tangent = torch.zeros((count, 3), device=positions.device, dtype=positions.dtype)
    arc = torch.zeros((count,), device=positions.device, dtype=positions.dtype)
    best = torch.full((count,), float("inf"), device=positions.device, dtype=positions.dtype)
    if int(points.shape[0]) == 1:
        closest = closest + points[0]
        tangent = tangent.clone()
        tangent[:, 0] = 1.0
        return closest, tangent, torch.linalg.norm(positions - points[0], dim=1), arc
    traveled = 0.0
    for index in range(int(points.shape[0]) - 1):
        edge = points[index + 1] - points[index]
        length = torch.linalg.norm(edge)
        if float(length.item()) < 1e-15:
            continue
        direction = edge / length
        rel = positions - points[index]
        along = torch.clamp(torch.mv(rel, direction) / length, 0.0, 1.0)
        cand = points[index] + along.unsqueeze(1) * edge
        dist2 = torch.sum((positions - cand) ** 2, dim=1)
        better = dist2 < best
        best = torch.where(better, dist2, best)
        closest = torch.where(better.unsqueeze(1), cand, closest)
        tangent = torch.where(better.unsqueeze(1), direction.unsqueeze(0), tangent)
        arc = torch.where(better, traveled + along * length, arc)
        traveled += float(length.item())
    missing = ~torch.isfinite(best)
    if bool(torch.any(missing).item()):
        fallback = points[0]
        closest = torch.where(missing.unsqueeze(1), fallback, closest)
        axis = torch.zeros_like(tangent)
        axis[:, 0] = 1.0
        tangent = torch.where(missing.unsqueeze(1), axis, tangent)
        gap = torch.sum((positions - fallback) ** 2, dim=1)
        best = torch.where(missing, gap, best)
    return closest, tangent, torch.sqrt(torch.clamp(best, min=0.0)), arc


def _vertex_normals(torch, positions, triangles):
    normals = torch.zeros_like(positions)
    if int(triangles.numel()) == 0 or int(positions.shape[0]) == 0:
        return normals
    a = positions.index_select(0, triangles[:, 0])
    b = positions.index_select(0, triangles[:, 1])
    c = positions.index_select(0, triangles[:, 2])
    face = torch.linalg.cross(b - a, c - a)
    for column in range(3):
        normals.index_add_(0, triangles[:, column], face)
    lengths = torch.linalg.norm(normals, dim=1)
    mask = lengths > 0
    normals = normals.clone()
    normals[mask] = normals[mask] / lengths[mask].unsqueeze(1)
    missing = torch.linalg.norm(normals, dim=1) <= 1e-12
    if bool(torch.any(missing).item()):
        normals = normals.clone()
        normals[missing] = torch.tensor((0.0, 0.0, 1.0), device=positions.device, dtype=positions.dtype)
    return normals


def _falloff(torch, values, curve: str, hardness: float):
    hardness = float(hardness)
    plateau = values <= hardness
    inside = values <= 1.0
    if hardness >= 1.0:
        shaped = torch.ones_like(values)
    else:
        span = (values - hardness) / (1.0 - hardness)
        unit = torch.clamp(span, 0.0, 1.0)
        if curve == "constant":
            shaped = torch.ones_like(values)
        elif curve == "linear":
            shaped = 1.0 - unit
        elif curve == "smooth":
            shaped = 1.0 - (unit * unit * (3.0 - 2.0 * unit))
        else:
            raise BrushError(f"INVALID_PARAM: falloff.curve {curve!r} is not smooth, linear, or constant.")
    weights = torch.where(plateau, torch.ones_like(values), shaped)
    weights = torch.where(inside, weights, torch.zeros_like(values))
    return torch.clamp(weights, 0.0, 1.0)


def _interp(torch, values, knots_t, knots_w):
    flat = values.reshape(-1)
    index = torch.searchsorted(knots_t, flat, right=True)
    index = torch.clamp(index, 1, int(knots_t.shape[0]) - 1)
    left = knots_t[index - 1]
    right = knots_t[index]
    span = (right - left).clamp(min=1e-30)
    mix = (flat - left) / span
    weight = knots_w[index - 1] + mix * (knots_w[index] - knots_w[index - 1])
    weight = torch.where(flat <= knots_t[0], knots_w[0], weight)
    weight = torch.where(flat >= knots_t[-1], knots_w[-1], weight)
    return weight.reshape(values.shape)


def _profile(torch, values, profile, sharp: bool):
    inside = values <= 1.0
    shaped = torch.clamp(values / 0.25, max=1.0) if sharp else values
    if profile == "v":
        weight = 1.0 - shaped
    elif profile == "round":
        weight = torch.cos(shaped * (float(np.pi) * 0.5))
    elif profile == "u":
        weight = torch.where(shaped <= 0.5, torch.ones_like(shaped), 2.0 * (1.0 - shaped))
    elif isinstance(profile, dict) and isinstance(profile.get("points"), list):
        knots = profile["points"]
        knots_t = torch.tensor([float(pair[0]) for pair in knots], device=values.device, dtype=values.dtype)
        knots_w = torch.tensor([float(pair[1]) for pair in knots], device=values.device, dtype=values.dtype)
        weight = _interp(torch, shaped, knots_t, knots_w)
    else:
        raise BrushError("INVALID_PARAM: profile must be v, round, u, or {points}.")
    return torch.where(inside, weight, torch.zeros_like(values))


def _path_mask(torch, positions, points, radius: float, falloff: dict | None):
    _closest, _tangent, dist, _arc = _closest_polyline(torch, positions, points)
    normalized = dist / float(radius)
    if falloff is None:
        weights = torch.where(normalized <= 1.0, torch.ones_like(normalized), torch.zeros_like(normalized))
    else:
        weights = _falloff(torch, normalized, str(falloff.get("curve", "smooth")), float(falloff.get("hardness", 0.0)))
    return weights, normalized


def _average_plane(torch, positions, normals, mask):
    total = torch.sum(mask)
    if float(total.item()) <= 1e-18:
        zero = torch.zeros((3,), device=positions.device, dtype=positions.dtype)
        up = torch.tensor((0.0, 0.0, 1.0), device=positions.device, dtype=positions.dtype)
        return zero, up
    point = torch.sum(positions * mask.unsqueeze(1), dim=0) / total
    normal = torch.sum(normals * mask.unsqueeze(1), dim=0)
    length = torch.linalg.norm(normal)
    if float(length.item()) <= 1e-12:
        normal = torch.tensor((0.0, 0.0, 1.0), device=positions.device, dtype=positions.dtype)
    else:
        normal = normal / length
    return point, normal


def _explicit_plane(torch, plane, device, dtype):
    if plane == "local_avg" or plane is None:
        return None
    if not isinstance(plane, dict) or "point" not in plane or "normal" not in plane:
        raise BrushError("INVALID_PARAM: plane must be local_avg or {point, normal}.")
    point = torch.tensor([float(item) for item in plane["point"]], device=device, dtype=dtype)
    normal = torch.tensor([float(item) for item in plane["normal"]], device=device, dtype=dtype)
    length = torch.linalg.norm(normal)
    if float(length.item()) <= 1e-12:
        raise BrushError("INVALID_PARAM: plane normal must be non-zero.")
    return point, normal / length


def _clay_move(torch, positions, direction, mask, amount: float, point, accumulate: bool):
    result = positions.clone()
    active = mask > 0
    if not bool(torch.any(active).item()) or amount == 0.0:
        return result
    if point.ndim == 1:
        delta = positions - point
    else:
        delta = positions - point
    if direction.ndim == 1:
        gap = float(amount) - torch.mv(delta, direction)
    else:
        gap = float(amount) - torch.sum(delta * direction, dim=1)
    if accumulate:
        step = torch.full_like(mask, float(amount))
    elif amount >= 0.0:
        step = torch.clamp(gap, min=0.0)
    else:
        step = torch.clamp(gap, max=0.0)
    move = step * mask
    if direction.ndim == 1:
        moved = positions + direction * move.unsqueeze(1)
    else:
        moved = positions + direction * move.unsqueeze(1)
    return torch.where(active.unsqueeze(1), moved, result)


def _pinch_move(torch, positions, triangles, points, mask, depth: float, pinch: float):
    result = positions.clone()
    active = mask > 0
    if not bool(torch.any(active).item()) or (depth == 0.0 and pinch == 0.0):
        return result
    closest, tangent, _dist, _arc = _closest_polyline(torch, positions, points)
    normals = _vertex_normals(torch, positions, triangles)
    offset = positions - closest
    along = torch.sum(offset * tangent, dim=1)
    lateral = offset - along.unsqueeze(1) * tangent
    delta = normals * (float(depth) * mask).unsqueeze(1) - lateral * (float(pinch) * mask).unsqueeze(1)
    moved = positions + delta
    return torch.where(active.unsqueeze(1), moved, result)


def _strength(params: dict) -> float:
    value = params.get("strength", 1.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BrushError("INVALID_PARAM: strength must be a finite number from 0 to 1.")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise BrushError("INVALID_PARAM: strength must be a finite number from 0 to 1.")
    return number


def _clay(torch, positions, triangles, weights, params: dict):
    amount = float(params["amount_m"])
    strength = _strength(params)
    normals = _vertex_normals(torch, positions, triangles)
    mask = weights * strength
    explicit = _explicit_plane(torch, params.get("plane", "local_avg"), positions.device, positions.dtype)
    path = params.get("path")
    if isinstance(path, list):
        if "radius_m" not in params:
            raise BrushError("INVALID_PARAM: clay path requires radius_m.")
        points = _as_points(torch, path, positions.device, positions.dtype)
        radius = float(params["radius_m"])
        falloff = params.get("falloff") or {"curve": "smooth", "hardness": 0.0}
        tube, _t = _path_mask(torch, positions, points, radius, falloff)
        mask = mask * tube
        if explicit is None:
            closest, _tangent, _dist, _arc = _closest_polyline(torch, positions, points)
            return _clay_move(torch, positions, normals, mask, amount, closest, bool(params.get("accumulate", False)))
        point, normal = explicit
        return _clay_move(torch, positions, normal, mask, amount, point, bool(params.get("accumulate", False)))
    accumulate = bool(params.get("accumulate", False))
    if explicit is None:
        point, normal = _average_plane(torch, positions, normals, mask)
    else:
        point, normal = explicit
    return _clay_move(torch, positions, normal, mask, amount, point, accumulate)


def _crease(torch, positions, triangles, weights, params: dict, *, kind: str):
    if not isinstance(params.get("path"), list):
        raise BrushError(f"INVALID_PARAM: {kind} requires path.")
    if "radius_m" not in params:
        raise BrushError(f"INVALID_PARAM: {kind} requires radius_m.")
    depth = float(params.get("depth_m", 0.0))
    pinch = float(params.get("pinch", 0.0))
    radius = float(params["radius_m"])
    profile = params.get("profile", "v")
    sharp = bool(params.get("sharp_edge", False))
    falloff = params.get("falloff")
    points = _as_points(torch, params["path"], positions.device, positions.dtype)
    tube, normalized = _path_mask(torch, positions, points, radius, falloff)
    shaped = _profile(torch, normalized, profile, sharp)
    if isinstance(falloff, dict):
        shaped = shaped * tube
    mask = weights * _strength(params) * shaped
    return _pinch_move(torch, positions, triangles, points, mask, depth, pinch)


def run(torch, positions, triangles, weights, params: dict):
    """Return updated positions on the same device as ``positions``."""
    if positions.device.type not in ("cuda", "mps", "cpu"):
        raise BrushError(f"INVALID_PARAM: brush step has no device {positions.device.type}.")
    op = params.get("op")
    if op == "clay":
        updated = _clay(torch, positions, triangles, weights, params)
    elif op == "crease":
        updated = _crease(torch, positions, triangles, weights, params, kind="crease")
    elif op == "pinch":
        updated = _crease(torch, positions, triangles, weights, params, kind="pinch")
    else:
        raise BrushError(f"INVALID_PARAM: {op!r} is not a brush op.")
    if updated.device.type != positions.device.type:
        raise BrushError(f"{op} left the torch device.")
    return updated
