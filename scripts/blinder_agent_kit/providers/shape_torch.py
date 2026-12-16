# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shape ops on a torch device.

The caller passes the torch module. This file does not import torch.
The formulas match ``sculpt/shape.py`` for offset, grab, scale_region,
rotate, twist, bend, flatten, draw, fill, scrape, relax, and blob.
"""

from __future__ import annotations

import math


class ShapeError(ValueError):
    """A shape parameter the device step cannot run."""


def _vec(torch, value, device, dtype):
    if not isinstance(value, list) or len(value) != 3:
        raise ShapeError("INVALID_PARAM: expected [x, y, z].")
    return torch.tensor([float(item) for item in value], device=device, dtype=dtype)


def _unit(torch, value, device, dtype):
    vector = _vec(torch, value, device, dtype)
    length = torch.linalg.norm(vector)
    if float(length) <= 1e-12:
        raise ShapeError("INVALID_PARAM: vector must be non-zero.")
    return vector / length


def _scaled(torch, positions, delta, weights, strength: float):
    """``p + delta * weight * strength``. Weight 0 stays the original row."""
    if strength == 0.0 or not bool((weights > 0).any()):
        return positions
    scale = weights * float(strength)
    step = delta
    if step.shape != positions.shape:
        step = step.expand(positions.shape)
    moved = positions + step * scale.unsqueeze(1)
    return torch.where(scale.unsqueeze(1) != 0, moved, positions)


def _centroid(torch, positions, weights):
    mask = weights > 0
    if not bool(mask.any()):
        if int(positions.shape[0]) == 0:
            return torch.zeros((3,), device=positions.device, dtype=positions.dtype)
        return positions.mean(dim=0)
    chosen = weights[mask]
    return (positions[mask] * chosen.unsqueeze(1)).sum(dim=0) / chosen.sum()


def _pivot(torch, value, positions, weights):
    if value == "centroid":
        return _centroid(torch, positions, weights)
    return _vec(torch, value, positions.device, positions.dtype)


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


def _linear_default(profile) -> bool:
    if profile is None:
        return True
    points = profile.get("points")
    return profile.get("kind") == "linear" and float(profile.get("hardness", 0.0)) == 0.0 and not points


def _profile_factor(torch, values, profile):
    if _linear_default(profile):
        return values
    if profile.get("kind") == "points":
        table = profile["points"]
        knots_t = torch.tensor([float(pair[0]) for pair in table], device=values.device, dtype=values.dtype)
        knots_w = torch.tensor([float(pair[1]) for pair in table], device=values.device, dtype=values.dtype)
        return _interp(torch, torch.clamp(values, 0.0, 1.0), knots_t, knots_w)
    hardness = float(profile.get("hardness", 0.0))
    clipped = torch.clamp(values, 0.0, 1.0)
    if profile.get("kind") == "constant":
        return torch.where(clipped > hardness, torch.ones_like(clipped), torch.zeros_like(clipped))
    if hardness >= 1.0:
        return torch.zeros_like(clipped)
    span = clipped if hardness <= 0.0 else torch.clamp((clipped - hardness) / (1.0 - hardness), 0.0, 1.0)
    if profile.get("kind") == "smooth":
        shaped = span * span * (3.0 - 2.0 * span)
    else:
        shaped = span
    if hardness > 0.0:
        shaped = torch.where(clipped < hardness, torch.zeros_like(shaped), shaped)
    return shaped


def _rotate_about(torch, positions, pivot, axis, angles):
    rel = positions - pivot
    cos = torch.cos(angles).unsqueeze(1)
    sin = torch.sin(angles).unsqueeze(1)
    crossed = torch.linalg.cross(axis.expand_as(rel), rel)
    along = rel @ axis
    rotated = rel * cos + crossed * sin + axis * along.unsqueeze(1) * (1.0 - cos)
    return pivot + rotated


def _principal_axes(torch, positions, weights):
    """Columns are principal axes, largest variance first, right-handed."""
    mask = weights > 0
    eye = torch.eye(3, device=positions.device, dtype=positions.dtype)
    if int(mask.sum()) < 2:
        return eye
    chosen = weights[mask]
    pts = positions[mask]
    center = (pts * chosen.unsqueeze(1)).sum(dim=0) / chosen.sum()
    rel = pts - center
    cov = (rel * chosen.unsqueeze(1)).T @ rel / chosen.sum()
    cov = (cov + cov.T) * 0.5
    _values, vecs = torch.linalg.eigh(cov)
    order = torch.argsort(_values, descending=True)
    axes = vecs[:, order].clone()
    for column in range(3):
        pivot = int(torch.argmax(torch.abs(axes[:, column])))
        if float(axes[pivot, column]) < 0.0:
            axes[:, column] *= -1.0
    handed = torch.dot(torch.linalg.cross(axes[:, 0], axes[:, 1]), axes[:, 2])
    if float(handed) < 0.0:
        axes[:, 2] *= -1.0
    return axes


def _offset(torch, positions, weights, params: dict):
    direction = _unit(torch, params["vector"], positions.device, positions.dtype)
    amount = float(params["amount_m"])
    strength = float(params.get("strength", 1.0))
    delta = (direction * amount).expand(positions.shape)
    return _scaled(torch, positions, delta, weights, strength)


def _grab(torch, positions, weights, params: dict):
    delta = _vec(torch, params["delta"], positions.device, positions.dtype)
    strength = float(params.get("strength", 1.0))
    mode = params.get("mode", "rigid")
    if mode == "elastic":
        return _scaled(torch, positions, delta.expand(positions.shape), weights, strength)
    if mode != "rigid":
        raise ShapeError(f"INVALID_PARAM: grab mode {mode!r} is not rigid or elastic.")
    if strength == 0.0:
        return positions
    active = weights > 0
    moved = positions + delta * strength
    return torch.where(active.unsqueeze(1), moved, positions)


def _scale_region(torch, positions, weights, params: dict):
    frame = params.get("frame", "object")
    if frame not in ("object", "region_pca"):
        raise ShapeError(f"INVALID_PARAM: frame {frame!r} is not object or region_pca.")
    pivot = _pivot(torch, params["pivot"], positions, weights)
    scale = _vec(torch, params["scale"], positions.device, positions.dtype)
    strength = float(params.get("strength", 1.0))
    axes = _principal_axes(torch, positions, weights) if frame == "region_pca" else torch.eye(
        3, device=positions.device, dtype=positions.dtype
    )
    local = (positions - pivot) @ axes
    target = pivot + (local * scale) @ axes.T
    return _scaled(torch, positions, target - positions, weights, strength)


def _rotate(torch, positions, weights, params: dict):
    axis = _unit(torch, params["axis"], positions.device, positions.dtype)
    pivot = _pivot(torch, params["pivot"], positions, weights)
    degrees = float(params["angle_deg"])
    strength = float(params.get("strength", 1.0))
    angles = torch.full((positions.shape[0],), math.radians(degrees), device=positions.device, dtype=positions.dtype)
    target = _rotate_about(torch, positions, pivot, axis, angles)
    return _scaled(torch, positions, target - positions, weights, strength)


def _twist_angles(torch, positions, pivot, axis, degrees: float, weights, profile):
    signed = (positions - pivot) @ axis
    active = weights > 0
    zeros = torch.zeros((positions.shape[0],), device=positions.device, dtype=positions.dtype)
    if not bool(active.any()):
        return zeros
    extent = torch.max(torch.abs(signed[active]))
    if float(extent) <= 1e-15:
        return zeros
    fraction = signed / extent
    shaped = torch.sign(fraction) * _profile_factor(torch, torch.abs(fraction), profile)
    return torch.deg2rad(shaped * degrees)


def _twist(torch, positions, weights, params: dict):
    axis = _unit(torch, params["axis"], positions.device, positions.dtype)
    pivot = _pivot(torch, params["pivot"], positions, weights)
    degrees = float(params["angle_deg"])
    strength = float(params.get("strength", 1.0))
    angles = _twist_angles(torch, positions, pivot, axis, degrees, weights, params.get("profile"))
    target = _rotate_about(torch, positions, pivot, axis, angles)
    return _scaled(torch, positions, target - positions, weights, strength)


def _fallback_spine(torch, axis):
    helper = torch.tensor(
        [1.0, 0.0, 0.0] if abs(float(axis[0])) < 0.9 else [0.0, 0.0, 1.0],
        device=axis.device,
        dtype=axis.dtype,
    )
    direction = torch.linalg.cross(helper, axis)
    direction = direction / torch.linalg.norm(direction)
    pivot = int(torch.argmax(torch.abs(direction)))
    if float(direction[pivot]) < 0.0:
        direction = -direction
    return direction


def _spine(torch, positions, weights, axis):
    mask = weights > 0
    if int(mask.sum()) < 2:
        return _fallback_spine(torch, axis)
    chosen = weights[mask]
    pts = positions[mask]
    center = (pts * chosen.unsqueeze(1)).sum(dim=0) / chosen.sum()
    rel = pts - center
    rel = rel - (rel @ axis).unsqueeze(1) * axis
    cov = (rel * chosen.unsqueeze(1)).T @ rel
    cov = (cov + cov.T) * 0.5
    values, vecs = torch.linalg.eigh(cov)
    direction = vecs[:, int(torch.argmax(values))].clone()
    direction = direction - axis * torch.dot(direction, axis)
    length = torch.linalg.norm(direction)
    if float(length) <= 1e-12 or float(torch.max(values)) <= 1e-18:
        return _fallback_spine(torch, axis)
    direction = direction / length
    pivot = int(torch.argmax(torch.abs(direction)))
    if float(direction[pivot]) < 0.0:
        direction = -direction
    return direction


def _bend(torch, positions, weights, params: dict):
    axis = _unit(torch, params["axis"], positions.device, positions.dtype)
    pivot = _pivot(torch, params["pivot"], positions, weights)
    degrees = float(params["angle_deg"])
    profile = params.get("profile")
    strength = float(params.get("strength", 1.0))
    if int(positions.shape[0]) == 0 or abs(degrees) <= 1e-15:
        return positions
    spine = _spine(torch, positions, weights, axis)
    normal = torch.linalg.cross(axis, spine)
    normal_length = torch.linalg.norm(normal)
    if float(normal_length) <= 1e-12:
        return positions
    normal = normal / normal_length
    rel = positions - pivot
    along = rel @ spine
    across = rel @ normal
    height = rel @ axis
    active = weights > 0
    if not bool(active.any()):
        return positions
    u_min = torch.min(along[active])
    u_max = torch.max(along[active])
    span = u_max - u_min
    alpha = math.radians(degrees)
    if float(span) <= 1e-15:
        return positions
    radius = span / alpha
    if _linear_default(profile):
        phi = along * (alpha / span)
    else:
        tau = (along - u_min) / span
        tau_pivot = (0.0 - u_min) / span
        pivot_factor = _profile_factor(torch, tau_pivot.reshape(1), profile)[0]
        phi = (_profile_factor(torch, tau, profile) - pivot_factor) * alpha
    radial = radius - across
    u_new = radial * torch.sin(phi)
    v_new = radius - radial * torch.cos(phi)
    target = pivot + u_new.unsqueeze(1) * spine + v_new.unsqueeze(1) * normal + height.unsqueeze(1) * axis
    return _scaled(torch, positions, target - positions, weights, strength)


def _fit_plane(torch, positions, weights):
    mask = weights > 0
    up = torch.tensor((0.0, 0.0, 1.0), device=positions.device, dtype=positions.dtype)
    if not bool(mask.any()):
        return torch.zeros((3,), device=positions.device, dtype=positions.dtype), up
    chosen = weights[mask]
    pts = positions[mask]
    center = (pts * chosen.unsqueeze(1)).sum(dim=0) / chosen.sum()
    rel = pts - center
    cov = (rel * chosen.unsqueeze(1)).T @ rel / chosen.sum()
    cov = (cov + cov.T) * 0.5
    _values, vecs = torch.linalg.eigh(cov)
    normal = vecs[:, 0].clone()
    length = torch.linalg.norm(normal)
    if float(length) <= 1e-12:
        return center, up
    normal = normal / length
    pivot = int(torch.argmax(torch.abs(normal)))
    if float(normal[pivot]) < 0.0:
        normal = -normal
    return center, normal


def _flatten(torch, positions, weights, params: dict):
    amount = float(params.get("amount", 1.0))
    strength = float(params.get("strength", 1.0))
    plane = params.get("plane", "fit")
    if plane == "fit":
        point, normal = _fit_plane(torch, positions, weights)
    elif isinstance(plane, dict):
        point = _vec(torch, plane["point"], positions.device, positions.dtype)
        normal = _unit(torch, plane["normal"], positions.device, positions.dtype)
    else:
        raise ShapeError("INVALID_PARAM: plane must be fit or {point, normal}.")
    signed = (positions - point) @ normal
    delta = (-signed * amount).unsqueeze(1) * normal
    return _scaled(torch, positions, delta, weights, strength)


def _umbrella(torch, positions, offsets, neighbors):
    """Uniform umbrella. Segment sums follow neighbor order, with no atomics."""
    counts = offsets[1:] - offsets[:-1]
    out = positions.clone()
    if int(neighbors.numel()) == 0:
        return out
    gathered = positions.index_select(0, neighbors)
    csum = torch.cumsum(gathered, dim=0)
    ends = offsets[1:] - 1
    starts = offsets[:-1]
    mask = counts > 0
    if not bool(torch.any(mask)):
        return out
    total = csum.index_select(0, ends[mask])
    start_index = starts[mask]
    has_prev = start_index > 0
    prev = torch.zeros_like(total)
    if bool(torch.any(has_prev)):
        prev[has_prev] = csum.index_select(0, start_index[has_prev] - 1)
    total = total - prev
    denom = counts[mask].to(dtype=positions.dtype).unsqueeze(1)
    out[mask] = total / denom
    return out


def _vertex_normals(torch, positions, triangles):
    """Area-weighted unit vertex normals. A zero sum stays zero."""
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
    return normals


def _signed_volume(torch, positions, triangles) -> float:
    if int(triangles.numel()) == 0 or int(positions.shape[0]) == 0:
        return 0.0
    a = positions.index_select(0, triangles[:, 0])
    b = positions.index_select(0, triangles[:, 1])
    c = positions.index_select(0, triangles[:, 2])
    return float(torch.sum(a * torch.linalg.cross(b, c)).item()) / 6.0


def _smoothed_normals(torch, positions, offsets, neighbors, triangles):
    averaged = _umbrella(torch, _vertex_normals(torch, positions, triangles), offsets, neighbors)
    lengths = torch.linalg.norm(averaged, dim=1)
    normals = torch.zeros_like(averaged)
    mask = lengths > 1e-12
    normals[mask] = averaged[mask] / lengths[mask].unsqueeze(1)
    if _signed_volume(torch, positions, triangles) < 0.0:
        normals = -normals
    return normals


def _directions(torch, positions, triangles, weights, params: dict):
    value = params.get("dir", "normal")
    normals = _vertex_normals(torch, positions, triangles)
    if value == "normal":
        return normals
    if value == "avg_normal":
        mask = weights > 0
        if not bool(mask.any()):
            return torch.zeros_like(positions)
        chosen = weights[mask]
        total = (normals[mask] * chosen.unsqueeze(1)).sum(dim=0)
        length = torch.linalg.norm(total)
        if float(length) <= 1e-12:
            direction = torch.zeros((3,), device=positions.device, dtype=positions.dtype)
        else:
            direction = total / length
        return direction.expand_as(positions)
    if isinstance(value, list):
        return _unit(torch, value, positions.device, positions.dtype).expand_as(positions)
    raise ShapeError("INVALID_PARAM: dir must be normal, avg_normal, or [x, y, z].")


def _draw(torch, positions, weights, params, offsets, neighbors, triangles):
    amount = float(params["amount_m"])
    strength = float(params.get("strength", 1.0))
    dirs = _directions(torch, positions, triangles, weights, params)
    return _scaled(torch, positions, dirs * amount, weights, strength)


def _cap(distance, max_depth):
    if max_depth is None:
        return distance
    return distance.clamp(max=float(max_depth))


def _surround(torch, positions, offsets, neighbors, triangles):
    normals = _vertex_normals(torch, positions, triangles)
    centre = _umbrella(torch, positions, offsets, neighbors)
    signed = torch.sum((positions - centre) * normals, dim=1)
    return signed, normals


def _fill(torch, positions, weights, params, offsets, neighbors, triangles):
    if params.get("level", "surround") != "surround":
        raise ShapeError("INVALID_PARAM: fill level must be surround.")
    strength = float(params.get("strength", 1.0))
    signed, normals = _surround(torch, positions, offsets, neighbors, triangles)
    below = signed < 0
    distance = _cap(-signed, params.get("max_depth_m"))
    delta = torch.where(below.unsqueeze(1), normals * distance.unsqueeze(1), torch.zeros_like(positions))
    return _scaled(torch, positions, delta, weights, strength)


def _scrape(torch, positions, weights, params, offsets, neighbors, triangles):
    strength = float(params.get("strength", 1.0))
    plane = params.get("plane", "surround")
    if plane == "surround":
        signed, normals = _surround(torch, positions, offsets, neighbors, triangles)
    elif isinstance(plane, dict):
        point = _vec(torch, plane["point"], positions.device, positions.dtype)
        normal = _unit(torch, plane["normal"], positions.device, positions.dtype)
        signed = (positions - point) @ normal
        normals = normal.expand_as(positions)
    else:
        raise ShapeError("INVALID_PARAM: plane must be surround or {point, normal}.")
    above = signed > 0
    distance = _cap(signed, params.get("max_depth_m"))
    delta = torch.where(above.unsqueeze(1), -normals * distance.unsqueeze(1), torch.zeros_like(positions))
    return _scaled(torch, positions, delta, weights, strength)


def _tangential_target(torch, positions, offsets, neighbors, triangles):
    normals = _vertex_normals(torch, positions, triangles)
    centre = _umbrella(torch, positions, offsets, neighbors)
    delta = centre - positions
    along = torch.sum(delta * normals, dim=1)
    return positions + (delta - normals * along.unsqueeze(1))


def _relax(torch, positions, weights, params, offsets, neighbors, triangles):
    if params.get("mode", "tangential") != "tangential":
        raise ShapeError("INVALID_PARAM: relax mode must be tangential.")
    steps = int(params.get("iterations", 1))
    strength = float(params.get("strength", 1.0))
    current = positions
    for _ in range(steps):
        target = _tangential_target(torch, current, offsets, neighbors, triangles)
        current = _scaled(torch, current, target - current, weights, strength)
    return current


def _blob(torch, positions, weights, params, offsets, neighbors, triangles):
    amount = float(params["amount_m"])
    roundness = float(params.get("roundness", 0.0))
    strength = float(params.get("strength", 1.0))
    normals = _smoothed_normals(torch, positions, offsets, neighbors, triangles)
    inflate = normals * amount
    mask = weights > 0
    if not bool(mask.any()):
        center = torch.zeros((3,), device=positions.device, dtype=positions.dtype)
        radius = 0.0
    else:
        center = _centroid(torch, positions, weights)
        distance = torch.linalg.norm(positions[mask] - center, dim=1)
        radius = float(distance.max()) if int(distance.numel()) else 0.0
    radial = positions - center
    distance = torch.linalg.norm(radial, dim=1)
    onto = torch.zeros_like(positions)
    hit = distance > 1e-12
    onto[hit] = radial[hit] * ((radius / distance[hit]) - 1.0).unsqueeze(1)
    delta = (1.0 - roundness) * inflate + roundness * onto
    return _scaled(torch, positions, delta, weights, strength)


_ANALYTIC = {
    "offset": _offset,
    "grab": _grab,
    "scale_region": _scale_region,
    "rotate": _rotate,
    "twist": _twist,
    "bend": _bend,
    "flatten": _flatten,
}

_NEIGHBOR = {
    "draw": _draw,
    "fill": _fill,
    "scrape": _scrape,
    "relax": _relax,
    "blob": _blob,
}


def run(torch, positions, weights, params: dict, offsets=None, neighbors=None, triangles=None):
    """Return updated positions on the same device as ``positions``."""
    if positions.device.type not in ("cuda", "mps", "cpu"):
        raise ShapeError(f"INVALID_PARAM: device {positions.device.type!r} is not cuda, mps, or cpu.")
    name = params.get("op")
    if name in _ANALYTIC:
        return _ANALYTIC[name](torch, positions, weights, params)
    if name in _NEIGHBOR:
        if offsets is None or neighbors is None or triangles is None:
            raise ShapeError("INVALID_PARAM: this op needs the mesh adjacency.")
        return _NEIGHBOR[name](torch, positions, weights, params, offsets, neighbors, triangles)
    raise ShapeError(f"INVALID_PARAM: {name!r} is not a shape op on the accelerator.")
