"""fit_mesh closest-point on a torch device.

The caller passes the torch module. This file does not import torch.
``closest_on_triangle`` and the mesh search match ``sculpt/fit.py``.
The goal loop is the same commit rule: a step lands only when mean chamfer
falls. match_measurements and match_volume stay on cpu.
"""

from __future__ import annotations

_LOSS_BETTER = 1e-12
_CHAMFER_DONE = 1e-8
_SCALES = (1.0, 0.5, 0.25, 0.125)


class FitError(ValueError):
    """fit_mesh cannot run with these parameters."""


def _safe_div(torch, numer, denom):
    safe = denom.abs() > 1e-18
    denom_safe = torch.where(safe, denom, torch.ones_like(denom))
    return torch.where(safe, numer / denom_safe, torch.zeros_like(numer))


def closest_on_triangle(torch, points, a, b, c):
    """Closest point on triangle ``abc`` for each row of ``points``."""
    ab = b - a
    ac = c - a
    ap = points - a
    d1 = ap @ ab
    d2 = ap @ ac
    closest = a.expand_as(points).clone()
    decided = (d1 <= 0.0) & (d2 <= 0.0)

    bp = points - b
    d3 = bp @ ab
    d4 = bp @ ac
    region_b = (~decided) & (d3 >= 0.0) & (d4 <= d3)
    closest = torch.where(region_b.unsqueeze(1), b.expand_as(points), closest)
    decided = decided | region_b

    vc = d1 * d4 - d3 * d2
    edge_ab = (~decided) & (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    on_ab = a + _safe_div(torch, d1, d1 - d3).unsqueeze(1) * ab
    closest = torch.where(edge_ab.unsqueeze(1), on_ab, closest)
    decided = decided | edge_ab

    cp = points - c
    d5 = cp @ ab
    d6 = cp @ ac
    region_c = (~decided) & (d6 >= 0.0) & (d5 <= d6)
    closest = torch.where(region_c.unsqueeze(1), c.expand_as(points), closest)
    decided = decided | region_c

    vb = d5 * d2 - d1 * d6
    edge_ac = (~decided) & (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    on_ac = a + _safe_div(torch, d2, d2 - d6).unsqueeze(1) * ac
    closest = torch.where(edge_ac.unsqueeze(1), on_ac, closest)
    decided = decided | edge_ac

    va = d3 * d6 - d5 * d4
    edge_bc = (~decided) & (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    numer = d4 - d3
    on_bc = b + _safe_div(torch, numer, numer + (d5 - d6)).unsqueeze(1) * (c - b)
    closest = torch.where(edge_bc.unsqueeze(1), on_bc, closest)
    decided = decided | edge_bc

    interior = ~decided
    denom = va + vb + vc
    v = _safe_div(torch, vb, denom)
    w = _safe_div(torch, vc, denom)
    on_face = a + ab * v.unsqueeze(1) + ac * w.unsqueeze(1)
    return torch.where(interior.unsqueeze(1), on_face, closest)


def _motion(torch, positions, target) -> float:
    if int(positions.shape[0]) == 0:
        return 0.0
    return float(torch.linalg.norm(target - positions, dim=1).max())


def distances_to_mesh(torch, points, positions, triangles):
    """Distance from each point to the closest point on the triangle mesh."""
    count = int(points.shape[0])
    if count == 0:
        return torch.zeros((0,), device=points.device, dtype=points.dtype)
    if int(triangles.shape[0]) == 0:
        return torch.full((count,), float("inf"), device=points.device, dtype=points.dtype)
    if int(points.shape[0]) == int(positions.shape[0]) and _motion(torch, points, positions) <= 1e-15:
        return torch.zeros((count,), device=points.device, dtype=points.dtype)
    best = torch.full((count,), float("inf"), device=points.device, dtype=points.dtype)
    for tri in triangles:
        a = positions[int(tri[0])]
        b = positions[int(tri[1])]
        c = positions[int(tri[2])]
        area = torch.linalg.norm(torch.linalg.cross(b - a, c - a))
        if float(area) <= 1e-18:
            corners = torch.stack((a, b, c))
            stacked = torch.linalg.norm(points.unsqueeze(1) - corners.unsqueeze(0), dim=2)
            dist = stacked.min(dim=1).values
            best = torch.where(dist < best, dist, best)
            continue
        location = closest_on_triangle(torch, points, a, b, c)
        dist = torch.linalg.norm(points - location, dim=1)
        best = torch.where(dist < best, dist, best)
    return best


def closest_surface(torch, points, positions, triangles):
    """Closest point on ``triangles`` for each row of ``points``."""
    count = int(points.shape[0])
    if count == 0 or int(triangles.shape[0]) == 0:
        return points.clone()
    best = torch.full((count,), float("inf"), device=points.device, dtype=points.dtype)
    chosen = points.clone()
    for tri in triangles:
        a = positions[int(tri[0])]
        b = positions[int(tri[1])]
        c = positions[int(tri[2])]
        area = torch.linalg.norm(torch.linalg.cross(b - a, c - a))
        if float(area) <= 1e-18:
            corners = torch.stack((a, b, c))
            stacked = torch.linalg.norm(points.unsqueeze(1) - corners.unsqueeze(0), dim=2)
            pick = torch.argmin(stacked, dim=1)
            dist = stacked[torch.arange(count, device=points.device), pick]
            better = dist < best
            best = torch.where(better, dist, best)
            chosen = torch.where(better.unsqueeze(1), corners[pick], chosen)
            continue
        location = closest_on_triangle(torch, points, a, b, c)
        dist = torch.linalg.norm(points - location, dim=1)
        better = dist < best
        best = torch.where(better, dist, best)
        chosen = torch.where(better.unsqueeze(1), location, chosen)
    return chosen


def chamfer(torch, source, source_triangles, target, target_triangles) -> float:
    forward = distances_to_mesh(torch, source, target, target_triangles)
    backward = distances_to_mesh(torch, target, source, source_triangles)
    if not bool(torch.isfinite(forward).all()) or not bool(torch.isfinite(backward).all()):
        return float("inf")
    return float(0.5 * (forward.mean() + backward.mean()))


def _blend(torch, positions, target, weights, strength: float):
    mask = weights > 0
    if strength == 0.0 or not bool(mask.any()):
        return positions.clone()
    scale = (weights * float(strength)).unsqueeze(1)
    moved = positions + (target - positions) * scale
    return torch.where(mask.unsqueeze(1), moved, positions)


def _propose(torch, points, target_positions, target_triangles, weights):
    if int(points.shape[0]) == int(target_positions.shape[0]):
        goal = target_positions.clone()
    else:
        goal = closest_surface(torch, points, target_positions, target_triangles)
    held = weights <= 0
    return torch.where(held.unsqueeze(1), points, goal)


def _probe(torch, points):
    if int(points.shape[0]) == 0:
        return points.clone()
    span = points.max(dim=0).values - points.min(dim=0).values
    distance = max(1e-4, 0.01 * float(torch.linalg.norm(span)))
    slide = points.clone()
    slide[:, 0] = slide[:, 0] + distance
    return slide


def run(torch, positions, weights, params: dict, triangles, target_positions, target_triangles):
    """Return ``(positions, info)``. Closest-point and chamfer stay on the device."""
    if positions.device.type not in ("cuda", "mps", "cpu"):
        raise FitError(f"INVALID_PARAM: device {positions.device.type!r} is not cuda, mps, or cpu.")
    iterations = int(params.get("iterations", 30))
    allow_worse = bool(params.get("allow_worse", False))
    strength = float(params.get("strength", 1.0))
    current = positions
    best = chamfer(torch, current, triangles, target_positions, target_triangles)
    if best != best or best == float("inf"):
        raise FitError("INVALID_PARAM: fit_mesh could not measure a finite chamfer loss.")
    losses = []
    refused = False
    committed = 0
    for _index in range(iterations):
        proposal = _propose(torch, current, target_positions, target_triangles, weights)
        if proposal.shape != current.shape or not bool(torch.isfinite(proposal).all()):
            raise FitError("INVALID_PARAM: fit_mesh produced a non-finite step.")
        if _motion(torch, current, proposal) <= 1e-12:
            probe = _blend(torch, current, _probe(torch, current), weights, strength)
            probe_loss = chamfer(torch, probe, triangles, target_positions, target_triangles)
            losses.append(probe_loss)
            if probe_loss > best + _LOSS_BETTER:
                if allow_worse:
                    current = probe
                    best = probe_loss
                    committed += 1
                else:
                    refused = True
            break
        full = _blend(torch, current, proposal, weights, strength)
        if not bool(torch.isfinite(full).all()):
            raise FitError("INVALID_PARAM: fit_mesh produced a non-finite step.")
        chosen = None
        full_loss = None
        scales = (1.0,) if allow_worse else _SCALES
        delta = full - current
        for scale in scales:
            candidate = current + delta * scale
            loss = chamfer(torch, candidate, triangles, target_positions, target_triangles)
            if loss != loss:
                continue
            if scale == 1.0:
                full_loss = loss
            improved = loss < best - _LOSS_BETTER
            if allow_worse or improved:
                if chosen is None or loss < chosen[0]:
                    chosen = (loss, candidate)
                if scale == 1.0 and improved:
                    break
        if chosen is None:
            if full_loss is not None:
                losses.append(float(full_loss))
                if full_loss > best + _LOSS_BETTER:
                    refused = True
            else:
                refused = True
                losses.append(best)
            break
        loss, candidate = chosen
        current = candidate
        best = loss
        losses.append(float(loss))
        committed += 1
        if best <= _CHAMFER_DONE:
            break
    goal = {
        "allow_worse": allow_worse,
        "committed_iterations": committed,
        "iterations": len(losses),
    }
    warning = None
    if refused:
        goal["code"] = "GOAL_WORSE"
        warning = {
            "code": "GOAL_WORSE",
            "message": "Refused a fit_mesh step because the chamfer loss got worse.",
        }
    info = {
        "loss": losses,
        "goal": goal,
        "chamfer_m": chamfer(torch, current, triangles, target_positions, target_triangles),
        "runtime": "torch",
    }
    if warning is not None:
        info["warning"] = warning
    return current, info
