"""Brush strokes on a torch device.

The caller passes the torch module and the brush step module. This file does
not import torch. Stamp and tube dabs match ``sculpt/strokes.py``, including
bilinear alpha and the maximum of overlapping stamps. The clay, crease, and
pinch move is the brush step. Value noise uses the same 32-bit hash.
"""

from __future__ import annotations


class StrokeError(ValueError):
    """A stroke parameter the device step cannot run."""


def _polyline_length(torch, points) -> float:
    if int(points.shape[0]) < 2:
        return 0.0
    return float(torch.linalg.norm(points[1:] - points[:-1], dim=1).sum().item())


def _stamp_distances(length: float, step: float) -> list[float]:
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
        raise StrokeError("INVALID_PARAM: spacing places more than 256 stamps. Use a larger spacing.")
    return distances


def _point_along(torch, points, distance: float):
    """Point and unit tangent at an arc length. A single point uses +X."""
    if int(points.shape[0]) == 1:
        return points[0].clone(), torch.tensor([1.0, 0.0, 0.0], device=points.device, dtype=points.dtype)
    remaining = float(distance)
    count = int(points.shape[0])
    for index in range(count - 1):
        edge = points[index + 1] - points[index]
        length = float(torch.linalg.norm(edge).item())
        if length < 1e-15:
            continue
        if remaining <= length + 1e-9:
            fraction = 0.0 if length == 0.0 else min(1.0, max(0.0, remaining / length))
            return points[index] + edge * fraction, edge / length
        remaining -= length
    for index in range(count - 2, -1, -1):
        edge = points[index + 1] - points[index]
        length = float(torch.linalg.norm(edge).item())
        if length >= 1e-15:
            return points[-1].clone(), edge / length
    return points[-1].clone(), torch.tensor([1.0, 0.0, 0.0], device=points.device, dtype=points.dtype)


def _frames(torch, tangents, normals):
    """Unit tangent and bitangent for each row. Matches ``strokes.frame``."""
    nlen = torch.linalg.norm(normals, dim=1, keepdim=True)
    short_n = nlen.squeeze(1) < 1e-12
    z_axis = torch.zeros_like(normals)
    z_axis[:, 2] = 1.0
    safe_n = torch.where(short_n.unsqueeze(1), torch.ones_like(nlen), nlen)
    unit_n = torch.where(short_n.unsqueeze(1), z_axis, normals / safe_n)
    tangent = tangents - unit_n * torch.sum(tangents * unit_n, dim=1, keepdim=True)
    tlen = torch.linalg.norm(tangent, dim=1, keepdim=True)
    short_t = tlen.squeeze(1) < 1e-8
    use_y = torch.abs(unit_n[:, 0]) >= 0.9
    axis = torch.zeros_like(tangents)
    axis[:, 0] = torch.where(use_y, torch.zeros_like(unit_n[:, 0]), torch.ones_like(unit_n[:, 0]))
    axis[:, 1] = torch.where(use_y, torch.ones_like(unit_n[:, 0]), torch.zeros_like(unit_n[:, 0]))
    fallback = axis - unit_n * torch.sum(axis * unit_n, dim=1, keepdim=True)
    tangent = torch.where(short_t.unsqueeze(1), fallback, tangent)
    tlen = torch.linalg.norm(tangent, dim=1, keepdim=True)
    tangent = tangent / torch.where(tlen > 0, tlen, torch.ones_like(tlen))
    bitangent = torch.linalg.cross(unit_n, tangent, dim=1)
    blen = torch.linalg.norm(bitangent, dim=1, keepdim=True)
    short_b = blen.squeeze(1) < 1e-8
    y_axis = torch.zeros_like(bitangent)
    y_axis[:, 1] = 1.0
    bitangent = torch.where(
        short_b.unsqueeze(1),
        y_axis,
        bitangent / torch.where(blen > 0, blen, torch.ones_like(blen)),
    )
    return tangent, bitangent


def _sample_alpha(torch, image, u, v):
    if image is None:
        return torch.ones_like(u)
    height = int(image.shape[0])
    width = int(image.shape[1])
    x = torch.clamp(u, 0.0, 1.0) * (width - 1)
    y = torch.clamp(v, 0.0, 1.0) * (height - 1)
    x0 = torch.floor(x).to(torch.long)
    y0 = torch.floor(y).to(torch.long)
    x1 = torch.clamp(x0 + 1, max=width - 1)
    y1 = torch.clamp(y0 + 1, max=height - 1)
    tx = x - x0.to(dtype=x.dtype)
    ty = y - y0.to(dtype=y.dtype)
    return (
        image[y0, x0] * (1.0 - tx) * (1.0 - ty)
        + image[y0, x1] * tx * (1.0 - ty)
        + image[y1, x0] * (1.0 - tx) * ty
        + image[y1, x1] * tx * ty
    )


def dab_weights(torch, positions, normals, points, radius, spacing, mode, curve, hardness, alpha, brush):
    """Per-vertex stamp or tube weight in 0..1. Outside the radius is 0."""
    if mode == "tube":
        closest, tangent, dist, arc = brush._closest_polyline(torch, positions, points)
        length = _polyline_length(torch, points)
        _tangent, bitangent = _frames(torch, tangent, normals)
        signed = torch.sum((positions - closest) * bitangent, dim=1)
        if length <= 1e-12:
            along = torch.full_like(dist, 0.5)
        else:
            along = torch.clamp(arc / length, 0.0, 1.0)
        across = 0.5 + signed / (2.0 * radius)
        normalized = dist / radius
        inside = normalized <= 1.0
        sampled = _sample_alpha(torch, alpha, along, across)
        falloff = brush._falloff(torch, normalized, curve, hardness)
        return torch.where(inside, sampled * falloff, torch.zeros_like(normalized))

    step = float(spacing) * 2.0 * float(radius)
    dab = torch.zeros((int(positions.shape[0]),), device=positions.device, dtype=positions.dtype)
    for distance in _stamp_distances(_polyline_length(torch, points), step):
        center, tangent = _point_along(torch, points, distance)
        nearest = int(torch.argmin(torch.linalg.norm(positions - center, dim=1)).item())
        tangent, bitangent = _frames(torch, tangent.unsqueeze(0), normals[nearest].unsqueeze(0))
        tangent = tangent[0]
        bitangent = bitangent[0]
        delta = positions - center
        along = torch.mv(delta, tangent)
        across = torch.mv(delta, bitangent)
        normalized = torch.hypot(along, across) / float(radius)
        inside = normalized <= 1.0
        if not bool(torch.any(inside).item()):
            continue
        sampled = _sample_alpha(torch, alpha, 0.5 + along / (2.0 * float(radius)), 0.5 + across / (2.0 * float(radius)))
        falloff = brush._falloff(torch, normalized, curve, hardness)
        dab = torch.maximum(dab, torch.where(inside, sampled * falloff, torch.zeros_like(normalized)))
    return dab


def _hash3(torch, ix, iy, iz, seed: int):
    mask = torch.tensor(0xFFFFFFFF, dtype=torch.int64, device=ix.device)
    mixed = (
        ix * torch.tensor(374761393, dtype=torch.int64, device=ix.device)
        + iy * torch.tensor(668265263, dtype=torch.int64, device=ix.device)
        + iz * torch.tensor(2147483647, dtype=torch.int64, device=ix.device)
        + torch.tensor(int(seed), dtype=torch.int64, device=ix.device)
        * torch.tensor(1274126177, dtype=torch.int64, device=ix.device)
    )
    mixed = mixed & mask
    mixed = mixed ^ (mixed >> 13)
    mixed = (mixed * torch.tensor(1274126177, dtype=torch.int64, device=ix.device)) & mask
    mixed = mixed ^ (mixed >> 16)
    unit = mixed.to(torch.float64) / float(0xFFFFFFFF)
    return unit * 2.0 - 1.0


def _value_noise(torch, points, scale: float, seed: int):
    lattice = points.to(torch.float64) / float(scale)
    base = torch.floor(lattice).to(torch.int64)
    fade = lattice - base.to(torch.float64)
    fade = fade * fade * (3.0 - 2.0 * fade)
    x0 = base[:, 0]
    y0 = base[:, 1]
    z0 = base[:, 2]
    c000 = _hash3(torch, x0, y0, z0, seed)
    c100 = _hash3(torch, x0 + 1, y0, z0, seed)
    c010 = _hash3(torch, x0, y0 + 1, z0, seed)
    c110 = _hash3(torch, x0 + 1, y0 + 1, z0, seed)
    c001 = _hash3(torch, x0, y0, z0 + 1, seed)
    c101 = _hash3(torch, x0 + 1, y0, z0 + 1, seed)
    c011 = _hash3(torch, x0, y0 + 1, z0 + 1, seed)
    c111 = _hash3(torch, x0 + 1, y0 + 1, z0 + 1, seed)
    sx = fade[:, 0]
    sy = fade[:, 1]
    sz = fade[:, 2]
    x00 = c000 * (1.0 - sx) + c100 * sx
    x10 = c010 * (1.0 - sx) + c110 * sx
    low = x00 * (1.0 - sy) + x10 * sy
    x01 = c001 * (1.0 - sx) + c101 * sx
    x11 = c011 * (1.0 - sx) + c111 * sx
    high = x01 * (1.0 - sy) + x11 * sy
    return (low * (1.0 - sz) + high * sz).to(dtype=points.dtype)


def _add_noise(torch, positions, triangles, updated, mask, params, brush):
    if params.get("noise", "none") != "value" or float(params.get("amplitude_m", 0.0)) == 0.0:
        return updated
    active = mask > 0
    if not bool(torch.any(active).item()):
        return updated
    field = _value_noise(torch, positions, float(params.get("scale_m", 0.01)), int(params.get("seed", 0)))
    normals = brush._vertex_normals(torch, positions, triangles)
    amplitude = float(params.get("amplitude_m", 0.0))
    moved = updated + normals * (field * amplitude * mask).unsqueeze(1)
    return torch.where(active.unsqueeze(1), moved, updated)


def _falloff_of(params: dict) -> tuple[str, float]:
    falloff = params.get("falloff")
    if not isinstance(falloff, dict):
        return "smooth", 0.0
    curve = falloff.get("curve", "smooth")
    hardness = falloff.get("hardness", 0.0)
    if not isinstance(curve, str) or isinstance(hardness, bool) or not isinstance(hardness, (int, float)):
        raise StrokeError("INVALID_PARAM: stroke falloff requires curve and hardness.")
    return curve, float(hardness)


def run(torch, positions, triangles, weights, params: dict, alpha, brush):
    """Return updated positions on the same device as ``positions``."""
    if positions.device.type not in ("cuda", "mps", "cpu"):
        raise StrokeError(f"INVALID_PARAM: stroke has no device {positions.device.type}.")
    if not isinstance(params.get("path"), list):
        raise StrokeError("INVALID_PARAM: stroke requires path.")
    if "radius_m" not in params:
        raise StrokeError("INVALID_PARAM: stroke requires radius_m.")
    radius = float(params["radius_m"])
    spacing = float(params.get("spacing", 0.25))
    strength = float(params.get("strength", 1.0))
    mode = params.get("mode", "stamp")
    if mode not in ("stamp", "tube"):
        raise StrokeError(f"INVALID_PARAM: mapping.mode {mode!r} is not stamp or tube.")
    curve, hardness = _falloff_of(params)
    points = brush._as_points(torch, params["path"], positions.device, positions.dtype)
    normals = brush._vertex_normals(torch, positions, triangles)
    dab = dab_weights(
        torch, positions, normals, points, radius, spacing, mode, curve, hardness, alpha, brush
    )
    mask = weights * dab * strength
    base = params.get("base", "clay")
    if base == "clay":
        updated = brush._clay(
            torch,
            positions,
            triangles,
            mask,
            {
                "amount_m": float(params.get("amount_m", 0.0)),
                "plane": params.get("plane", "local_avg"),
                "accumulate": bool(params.get("accumulate", False)),
                "strength": 1.0,
            },
        )
    elif base in ("crease", "pinch"):
        updated = brush._crease(
            torch,
            positions,
            triangles,
            mask,
            {
                "path": params["path"],
                "radius_m": radius,
                "depth_m": float(params.get("depth_m", 0.0)),
                "pinch": float(params.get("pinch", 0.0)),
                "profile": params.get("profile", "v"),
                "sharp_edge": bool(params.get("sharp_edge", False)),
                "strength": 1.0,
            },
            kind=base,
        )
    else:
        raise StrokeError(f"INVALID_PARAM: base op {base!r} is not clay, crease, or pinch.")
    return _add_noise(torch, positions, triangles, updated, mask, params, brush)
