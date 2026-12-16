"""Procedural detail ops on a torch device.

The caller passes the torch module. This file does not import torch.
The formulas match ``sculpt/detail.py`` for noise_displace, scatter_stamp,
wear, and pattern. SplitMix64 runs on int64 bit patterns, the same wrap and
logical shifts as the numpy uint64 hash, so a float64 device reproduces the
CPU noise bits.
"""

from __future__ import annotations

import math

_MASK64 = (1 << 64) - 1
_SIGN64 = 1 << 63


class DetailError(ValueError):
    """A detail op cannot run with these parameters."""


def _i64(value: int) -> int:
    """Low 64 bits of ``value``, as a signed Python int."""
    bits = int(value) & _MASK64
    if bits >= _SIGN64:
        bits -= 1 << 64
    return bits


def _c(torch, value: int, device):
    return torch.tensor(_i64(value), dtype=torch.int64, device=device)


def _rshift(torch, values, bits: int):
    """Logical right shift. Signed ``>>`` would keep the sign bit."""
    mask = (_c(torch, 1, values.device) << (64 - bits)) - 1
    return torch.bitwise_and(torch.bitwise_right_shift(values, bits), mask)


def _mix64(torch, values):
    """SplitMix64 finalizer. Same bits in, same bits out."""
    mixed = torch.bitwise_xor(values, _rshift(torch, values, 30))
    mixed = mixed * _c(torch, 0xBF58476D1CE4E5B9, mixed.device)
    mixed = torch.bitwise_xor(mixed, _rshift(torch, mixed, 27))
    mixed = mixed * _c(torch, 0x94D049BB133111EB, mixed.device)
    mixed = torch.bitwise_xor(mixed, _rshift(torch, mixed, 31))
    return mixed


def _unit_from_hash(torch, mixed, dtype):
    """Map a uint64 hash to [-1, 1). The 53-bit extract is exact in float64."""
    shifted = _rshift(torch, mixed, 11)
    unit = shifted.to(torch.float64) * (1.0 / float(1 << 53))
    return (unit * 2.0 - 1.0).to(dtype=dtype)


def _seed_bits(seed: int) -> int:
    return _i64(int(seed))


def _uadd(left: int, right: int) -> int:
    """Wrapping uint64 add, returned as a signed Python int."""
    return _i64((int(left) & _MASK64) + (int(right) & _MASK64))


def _value_noise(torch, positions, wavelength: float, seed: int):
    cell = torch.floor(positions / float(wavelength)).to(torch.int64)
    mixed = torch.bitwise_xor(cell[:, 0] * _c(torch, 0x9E3779B185EBCA87, cell.device), cell[:, 1] * _c(torch, 0xC2B2AE3D27D4EB4F, cell.device))
    mixed = torch.bitwise_xor(mixed, cell[:, 2] * _c(torch, 0x165667B19E3779F9, cell.device))
    mixed = torch.bitwise_xor(mixed, _c(torch, _seed_bits(seed), cell.device))
    return _unit_from_hash(torch, _mix64(torch, mixed), positions.dtype)


def _rank(torch, count: int, seed: int, device) -> list[int]:
    index = torch.arange(count, dtype=torch.int64, device=device)
    factor = _c(torch, 0x9E3779B97F4A7C15, device)
    salt = _c(torch, _uadd(_seed_bits(seed), 0xD1B54A32D192ED03), device)
    mixed = _mix64(torch, torch.bitwise_xor(index * factor, salt))
    # XOR the sign bit so signed argsort follows uint64 order.
    order = torch.argsort(torch.bitwise_xor(mixed, _c(torch, _SIGN64, device)), stable=True)
    return [int(item) for item in order.detach().to("cpu").tolist()]


def _min_distance(torch, positions, vertex: int, chosen: list[int]) -> float:
    anchored = positions[chosen]
    delta = positions[vertex] - anchored
    return float(torch.linalg.norm(delta, dim=1).min())


def _place_stamps(torch, positions, count: int, radius: float, seed: int) -> list[int]:
    total = int(positions.shape[0])
    if count > total:
        raise DetailError(f"INVALID_PARAM: count {count} is greater than the vertex count {total}.")
    order = _rank(torch, total, seed, positions.device)
    chosen: list[int] = []
    limit = float(radius) * 2.0
    for vertex in order:
        if chosen and _min_distance(torch, positions, vertex, chosen) <= limit:
            continue
        chosen.append(vertex)
        if len(chosen) == count:
            return chosen
    chosen_set = set(chosen)
    remaining = [vertex for vertex in order if vertex not in chosen_set]
    while len(chosen) < count and remaining:
        if not chosen:
            chosen.append(remaining.pop(0))
            continue
        best_at = 0
        best_distance = -1.0
        for slot, vertex in enumerate(remaining):
            distance = _min_distance(torch, positions, vertex, chosen)
            if distance > best_distance:
                best_distance = distance
                best_at = slot
        chosen.append(remaining.pop(best_at))
    return chosen


def _smooth_falloff(torch, radius_t):
    """``weights_from_t(..., "smooth", 0)``."""
    clipped = radius_t.clamp(0.0, 1.0)
    shaped = 1.0 - (clipped * clipped * (3.0 - 2.0 * clipped))
    weights = torch.where(radius_t <= 0.0, torch.ones_like(radius_t), shaped)
    weights = torch.where(radius_t <= 1.0, weights, torch.zeros_like(radius_t))
    return weights.clamp(0.0, 1.0)


def _stamp_field(torch, positions, centers: list[int], radius: float, amount: float):
    if not centers:
        return torch.zeros((positions.shape[0],), device=positions.device, dtype=positions.dtype)
    index = torch.tensor(centers, dtype=torch.long, device=positions.device)
    centre = positions.index_select(0, index)
    delta = positions.unsqueeze(0) - centre.unsqueeze(1)
    distance = torch.linalg.norm(delta, dim=2)
    falloff = _smooth_falloff(torch, distance / float(radius))
    return falloff.sum(dim=0) * float(amount)


def _umbrella(torch, positions, offsets, neighbors):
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


def _along(torch, positions, triangles, amount):
    return _vertex_normals(torch, positions, triangles) * amount.unsqueeze(1)


def _scaled(torch, positions, delta, weights, strength: float):
    if strength == 0.0 or not bool((weights > 0).any()):
        return positions
    scale = weights * float(strength)
    step = delta
    if step.shape != positions.shape:
        step = step.expand(positions.shape)
    moved = positions + step * scale.unsqueeze(1)
    return torch.where(scale.unsqueeze(1) != 0, moved, positions)


def _noise(torch, positions, weights, params, _offsets, _neighbors, triangles):
    amplitude = float(params["amplitude_m"])
    wavelength = float(params["wavelength_m"])
    if wavelength <= 0.0:
        raise DetailError("INVALID_PARAM: wavelength_m must be greater than 0.")
    strength = float(params.get("strength", 1.0))
    noise = _value_noise(torch, positions, wavelength, int(params.get("seed", 0)))
    return _scaled(torch, positions, _along(torch, positions, triangles, noise * amplitude), weights, strength)


def _stamp(torch, positions, weights, params, _offsets, _neighbors, triangles):
    count = int(params["count"])
    if count < 1:
        raise DetailError("INVALID_PARAM: count must be an integer >= 1.")
    radius = float(params["radius_m"])
    if radius <= 0.0:
        raise DetailError("INVALID_PARAM: radius_m must be greater than 0.")
    amount = float(params["amount_m"])
    strength = float(params.get("strength", 1.0))
    centers = _place_stamps(torch, positions, count, radius, int(params.get("seed", 0)))
    field = _stamp_field(torch, positions, centers, radius, amount)
    return _scaled(torch, positions, _along(torch, positions, triangles, field), weights, strength)


def _wear(torch, positions, weights, params, offsets, neighbors, triangles):
    depth = float(params["depth_m"])
    strength = float(params.get("strength", 1.0))
    normals = _vertex_normals(torch, positions, triangles)
    mean = _umbrella(torch, positions, offsets, neighbors)
    dots = torch.sum((positions - mean) * normals, dim=1)
    convex = dots > 1e-8
    delta = torch.where(convex.unsqueeze(1), -normals * depth, torch.zeros_like(positions))
    return _scaled(torch, positions, delta, weights, strength)


def _pattern_signal(torch, positions, kind: str, wavelength: float, axis: str):
    index = {"x": 0, "y": 1, "z": 2}[axis]
    nxt = {"x": 1, "y": 2, "z": 0}[axis]
    coord = positions[:, index]
    wave = torch.sin((2.0 * math.pi) * coord / float(wavelength))
    if kind == "stripes":
        return wave
    across = torch.sin((2.0 * math.pi) * positions[:, nxt] / float(wavelength))
    return torch.sign(wave) * torch.sign(across)


def _pattern(torch, positions, weights, params, _offsets, _neighbors, triangles):
    kind = params.get("kind")
    if kind not in ("stripes", "checker"):
        raise DetailError("INVALID_PARAM: pattern kind must be stripes or checker.")
    axis = params.get("axis", "x")
    if axis not in ("x", "y", "z"):
        raise DetailError("INVALID_PARAM: pattern axis must be x, y, or z.")
    amplitude = float(params["amplitude_m"])
    wavelength = float(params["wavelength_m"])
    if wavelength <= 0.0:
        raise DetailError("INVALID_PARAM: wavelength_m must be greater than 0.")
    strength = float(params.get("strength", 1.0))
    signal = _pattern_signal(torch, positions, kind, wavelength, axis) * amplitude
    return _scaled(torch, positions, _along(torch, positions, triangles, signal), weights, strength)


_OPS = {
    "noise_displace": _noise,
    "scatter_stamp": _stamp,
    "wear": _wear,
    "pattern": _pattern,
}


def run(torch, positions, weights, params: dict, offsets=None, neighbors=None, triangles=None):
    """Return updated positions on the same device as ``positions``."""
    if positions.device.type not in ("cuda", "mps", "cpu"):
        raise DetailError(f"INVALID_PARAM: device {positions.device.type!r} is not cuda, mps, or cpu.")
    name = params.get("op")
    if name not in _OPS:
        raise DetailError(f"INVALID_PARAM: {name!r} is not a detail op on the accelerator.")
    if offsets is None or neighbors is None or triangles is None:
        raise DetailError("INVALID_PARAM: this op needs the mesh adjacency.")
    return _OPS[name](torch, positions, weights, params, offsets, neighbors, triangles)
