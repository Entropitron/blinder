# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Differentiable silhouette fit. Numpy reference for the sculpt accelerator.

The loss is one minus the soft IoU of a differentiable triangle coverage
against each reference mask. The step is the gradient of that loss, lifted
from pixels into object space. A step is committed only when the hard
silhouette IoU improves, unless ``allow_worse`` is true. Iterations are
capped at 30. A worse full step that no smaller scale can repair is
``GOAL_WORSE`` and the positions of that step stay put.

The hard rasterizer is the same half-open span fill as
``reconstruct._rasterize`` (pixel centers, winding independent), so the IoU
is the silhouette IoU.

``fit_request`` is the numpy reference. CI calls it and does not import
torch. ``fit_torch`` is the cuda and mps step: the soft silhouette, the soft
IoU loss, backward, and the SGD steps all run on the tensor's device. The
commit check still scores hard IoU. This module does not import torch at
import time. The worker passes the torch module in.
"""

from __future__ import annotations

import numpy as np

MAX_ITERATIONS = 30
MAX_VIEWS = 8
_SCALES = (1.0, 0.5, 0.25, 0.125)
_BETTER = 1e-6
_STOP_IOU = 0.985
# Barycentric units. About one pixel across a triangle that spans the frame.
_SIGMA = 0.045
_TAU = 0.03
_FILL = -4.0
_GOAL_WORSE = "GOAL_WORSE"


class FitDiffError(ValueError):
    """A fit request the helper should reject. The message is the whole error."""


def project(points: np.ndarray, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Same camera split as ``reconstruct._project``. Row 2 is the depth."""
    projected = points @ matrix[:, :3].T + matrix[:, 3]
    depth = projected[:, 2]
    uv = projected[:, :2] / np.where(depth > 0.0, depth, 1.0)[:, None]
    return uv, depth > 0.0


def rasterize_mask(uv: np.ndarray, triangles: np.ndarray, height: int, width: int) -> np.ndarray:
    """Hard silhouette. True where a triangle covers the pixel center."""
    spans = np.zeros((height, width + 1), dtype=np.int32)
    if len(triangles) and len(uv):
        _rasterize(spans, uv[triangles])
    return np.cumsum(spans[:, :-1], axis=1, dtype=np.int32) > 0


def _rasterize(spans: np.ndarray, triangles: np.ndarray) -> None:
    """Half-open horizontal spans at pixel centers. Independent of winding."""
    height, stride = spans.shape
    width = stride - 1
    for start in range(0, len(triangles), 256):
        tri = triangles[start:start + 256]
        x, y = tri[..., 0], tri[..., 1]
        y0 = np.ceil(y.min(axis=1) - 0.5).clip(0, height).astype(int)
        y1 = np.ceil(y.max(axis=1) - 0.5).clip(0, height).astype(int)
        count = y1 - y0
        total = int(count.sum())
        if not total:
            continue
        idx = np.repeat(np.arange(len(tri)), count)
        rows = np.arange(total) + (y0 + count - np.cumsum(count))[idx]
        scan = rows + 0.5
        left = np.full(total, np.inf)
        right = -left
        for edge in range(3):
            a, b = y[idx, edge - 1], y[idx, edge]
            crosses = (a > scan) != (b > scan)
            active = idx[crosses]
            lo, hi = a[crosses], b[crosses]
            forward = lo < hi
            x0 = np.where(forward, x[active, edge - 1], x[active, edge])
            x1 = np.where(forward, x[active, edge], x[active, edge - 1])
            span = np.abs(hi - lo)
            safe = span > 1e-12
            t = np.zeros(int(crosses.sum()), dtype=np.float64)
            t[safe] = (scan[crosses][safe] - np.minimum(lo, hi)[safe]) / span[safe]
            u = x0 + t * (x1 - x0)
            left[crosses] = np.minimum(left[crosses], u)
            right[crosses] = np.maximum(right[crosses], u)
        for end, delta in ((left, 1), (right, -1)):
            cols = np.ceil(end - 0.5).clip(0, width).astype(int)
            np.add.at(spans, (rows, cols), delta)


def silhouette_iou(rendered: np.ndarray, mask: np.ndarray) -> float:
    """Intersection over union of two boolean silhouettes."""
    inter = int(np.logical_and(rendered, mask).sum())
    union = int(np.logical_or(rendered, mask).sum())
    if union == 0:
        return 0.0
    return inter / union


def mean_hard_iou(positions: np.ndarray, triangles: np.ndarray, views: list[dict]) -> float | None:
    """Mean hard IoU. None when a view leaves the mesh off the front side."""
    scores = []
    for view in views:
        uv, front = project(positions, view["projection"])
        if not front.all() or not np.isfinite(uv).all():
            return None
        mask = view["mask"]
        rendered = rasterize_mask(uv, triangles, int(mask.shape[0]), int(mask.shape[1]))
        scores.append(silhouette_iou(rendered, mask))
    return float(sum(scores) / len(scores))


def _sigmoid(values: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.tanh(0.5 * values))


def _barycentric(a: np.ndarray, b: np.ndarray, c: np.ndarray, px: np.ndarray, py: np.ndarray):
    """Barycentric weights on a pixel grid. None when the projected triangle is degenerate."""
    denom = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if not np.isfinite(denom) or abs(float(denom)) < 1e-8:
        return None
    w0 = ((b[1] - c[1]) * (px - c[0]) + (c[0] - b[0]) * (py - c[1])) / denom
    w1 = ((c[1] - a[1]) * (px - c[0]) + (a[0] - c[0]) * (py - c[1])) / denom
    w2 = 1.0 - w0 - w1
    return w0, w1, w2, float(denom)


def _smooth_min(weights: np.ndarray, tau: float) -> tuple[np.ndarray, np.ndarray]:
    """``weights`` is (3, H, W). Returns the smooth min and d(min)/d(weight)."""
    scaled = -weights / tau
    peak = np.max(scaled, axis=0)
    exp = np.exp(scaled - peak)
    total = np.sum(exp, axis=0)
    soft = exp / np.maximum(total, 1e-30)
    value = -tau * (peak + np.log(np.maximum(total, 1e-30)))
    return value, soft


def _soft_coverage(uv: np.ndarray, triangles: np.ndarray, mask: np.ndarray):
    """Soft coverage and the per-triangle fields the backward pass needs."""
    height, width = int(mask.shape[0]), int(mask.shape[1])
    count = len(triangles)
    signed = np.full((count, height, width), _FILL, dtype=np.float64)
    boxes: list[tuple[int, int, int, int] | None] = [None] * count
    ys = np.arange(height, dtype=np.float64) + 0.5
    xs = np.arange(width, dtype=np.float64) + 0.5
    for index, tri in enumerate(triangles):
        corners = [uv[int(tri[0])], uv[int(tri[1])], uv[int(tri[2])]]
        if any(not np.isfinite(corner).all() for corner in corners):
            continue
        x0 = max(0, int(np.floor(min(corner[0] for corner in corners) - 2.0)))
        x1 = min(width, int(np.ceil(max(corner[0] for corner in corners) + 2.0)))
        y0 = max(0, int(np.floor(min(corner[1] for corner in corners) - 2.0)))
        y1 = min(height, int(np.ceil(max(corner[1] for corner in corners) + 2.0)))
        if x1 <= x0 or y1 <= y0:
            continue
        grid_x, grid_y = np.meshgrid(xs[x0:x1], ys[y0:y1])
        bary = _barycentric(corners[0], corners[1], corners[2], grid_x, grid_y)
        if bary is None:
            continue
        w0, w1, w2, _denom = bary
        signed[index, y0:y1, x0:x1], _unused = _smooth_min(np.stack((w0, w1, w2), axis=0), _TAU)
        boxes[index] = (y0, y1, x0, x1)
    peak = np.max(signed, axis=0)
    shifted = (signed - peak) / _TAU
    exp = np.exp(np.clip(shifted, -60.0, 60.0))
    total = np.sum(exp, axis=0)
    mix = exp / np.maximum(total, 1e-30)
    star = peak + _TAU * np.log(np.maximum(total, 1e-30))
    coverage = _sigmoid(star / _SIGMA)
    return coverage, signed, mix, boxes, xs, ys


def soft_loss(uv: np.ndarray, triangles: np.ndarray, mask: np.ndarray) -> float:
    """``1 - soft IoU``. The gradient in :func:`_view_gradient` is this loss."""
    coverage, _signed, _mix, _boxes, _xs, _ys = _soft_coverage(uv, triangles, mask)
    target = mask.astype(np.float64)
    inter = float(np.sum(coverage * target))
    union = float(np.sum(coverage + target - coverage * target))
    if union < 1e-8:
        return 1.0
    return 1.0 - inter / union


def _view_gradient(uv: np.ndarray, triangles: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """d(soft loss)/d(pixel) for one view. ``uv`` is (N, 2)."""
    coverage, _signed, mix, boxes, xs, ys = _soft_coverage(uv, triangles, mask)
    target = mask.astype(np.float64)
    inter = float(np.sum(coverage * target))
    union = float(np.sum(coverage + target - coverage * target))
    grad_uv = np.zeros_like(uv)
    if union < 1e-8:
        return grad_uv
    d_loss = -(target * union - inter * (1.0 - target)) / (union * union)
    prime = coverage * (1.0 - coverage) / _SIGMA
    d_signed = mix * (d_loss * prime)
    eps = 1e-3
    for index, tri in enumerate(triangles):
        box = boxes[index]
        if box is None:
            continue
        y0, y1, x0, x1 = box
        local = d_signed[index, y0:y1, x0:x1]
        if not np.any(local):
            continue
        grid_x, grid_y = np.meshgrid(xs[x0:x1], ys[y0:y1])
        verts = [uv[int(tri[0])].copy(), uv[int(tri[1])].copy(), uv[int(tri[2])].copy()]
        bary = _barycentric(verts[0], verts[1], verts[2], grid_x, grid_y)
        if bary is None:
            continue
        base_w = np.stack(bary[:3], axis=0)
        _value, dw_weight = _smooth_min(base_w, _TAU)
        d_w = dw_weight * local
        for corner in range(3):
            for axis in range(2):
                verts[corner][axis] += eps
                plus = _barycentric(verts[0], verts[1], verts[2], grid_x, grid_y)
                verts[corner][axis] -= 2.0 * eps
                minus = _barycentric(verts[0], verts[1], verts[2], grid_x, grid_y)
                verts[corner][axis] += eps
                if plus is None or minus is None:
                    continue
                dw = (np.stack(plus[:3], axis=0) - np.stack(minus[:3], axis=0)) / (2.0 * eps)
                grad_uv[int(tri[corner]), axis] += float(np.sum(d_w * dw))
    return grad_uv


def _lift_gradient(points: np.ndarray, matrix: np.ndarray, grad_uv: np.ndarray) -> np.ndarray:
    """d(loss)/d(xyz) = J^T d(loss)/d(uv), with the projection Jacobian."""
    linear = matrix[:, :3]
    translation = matrix[:, 3]
    projected = points @ linear.T + translation
    depth = projected[:, 2]
    inv = 1.0 / np.maximum(depth, 1e-8)
    inv2 = inv * inv
    du = (linear[0] * depth[:, None] - linear[2] * projected[:, 0:1]) * inv2[:, None]
    dv = (linear[1] * depth[:, None] - linear[2] * projected[:, 1:2]) * inv2[:, None]
    return du * grad_uv[:, 0:1] + dv * grad_uv[:, 1:2]


def _object_gradient(positions, triangles, views, weights, strength: float) -> np.ndarray:
    grad = np.zeros_like(positions)
    for view in views:
        uv, front = project(positions, view["projection"])
        if not front.all() or not np.isfinite(uv).all():
            raise FitDiffError(
                "INVALID_PARAM: A view leaves vertices behind the camera or produces a non-finite projection."
            )
        grad_uv = _view_gradient(uv, triangles, view["mask"])
        grad += _lift_gradient(positions, view["projection"], grad_uv)
    if strength == 0.0:
        return np.zeros_like(positions)
    grad *= (weights * strength)[:, None]
    return grad


def _candidate(points: np.ndarray, delta: np.ndarray, scale: float) -> np.ndarray:
    if scale == 0.0 or not np.any(delta):
        return np.array(points, dtype=np.float64, copy=True)
    proposed = np.array(points, dtype=np.float64, copy=True)
    active = np.any(delta != 0.0, axis=1)
    proposed[active] = points[active] + delta[active] * scale
    return proposed


def _step_length(grad: np.ndarray, diagonal: float) -> float:
    """Metres for the strongest vertex. Line search scales this down."""
    peak = float(np.max(np.linalg.norm(grad, axis=1))) if len(grad) else 0.0
    if peak < 1e-18:
        return 0.0
    # The raw gradient is per metre and is tiny. Move a few percent of the
    # diagonal so one accepted step is visible on a coarse mesh.
    return 0.04 * max(float(diagonal), 1e-4)


def _as_mask(value, path: str) -> np.ndarray:
    mask = np.asarray(value)
    if mask.ndim != 2 or mask.size == 0:
        raise FitDiffError(f"INVALID_PARAM: {path} mask must be a 2D silhouette.")
    if mask.dtype == np.bool_:
        return np.ascontiguousarray(mask)
    return np.ascontiguousarray(mask.astype(np.float64) >= 0.5)


def _as_matrix(value, path: str) -> np.ndarray:
    matrix = np.asarray(value, dtype=np.float64)
    if matrix.shape != (3, 4) or not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix) != 3:
        raise FitDiffError(f"INVALID_PARAM: {path} projection must be a full-rank 3x4 matrix.")
    return matrix


def prepare_views(views: list[dict]) -> list[dict]:
    """Copy views into ``{mask: bool array, projection: float64 (3, 4)}``."""
    if not isinstance(views, list) or not views or len(views) > MAX_VIEWS:
        raise FitDiffError(
            f"INVALID_PARAM: views must be a list of 1 to {MAX_VIEWS} {{mask, projection}} objects."
        )
    prepared = []
    for index, view in enumerate(views):
        if not isinstance(view, dict) or "mask" not in view or "projection" not in view:
            raise FitDiffError(f"INVALID_PARAM: views[{index}] requires mask and projection.")
        prepared.append({
            "mask": _as_mask(view["mask"], f"views[{index}]"),
            "projection": _as_matrix(view["projection"], f"views[{index}]"),
        })
    return prepared


def fit_differentiable(
    positions: np.ndarray,
    triangles: np.ndarray,
    weights: np.ndarray,
    views: list[dict],
    iterations: int = MAX_ITERATIONS,
    allow_worse: bool = False,
    strength: float = 1.0,
) -> tuple[np.ndarray, dict]:
    """Return ``(positions, info)`` for one differentiable ``fit_silhouette``.

    ``info`` matches the CPU goal report: ``loss``, ``silhouette_iou``, and
    ``goal``. Weight 0 vertices stay equal to ``positions``. ``iterations``
    is an integer from 1 to 30.
    """
    points = np.ascontiguousarray(positions, dtype=np.float64)
    faces = np.ascontiguousarray(triangles, dtype=np.int32)
    region = np.ascontiguousarray(weights, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise FitDiffError("INVALID_PARAM: positions must be (N, 3).")
    if region.shape != (points.shape[0],):
        raise FitDiffError("INVALID_PARAM: weights must be one value per vertex.")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or not 1 <= iterations <= MAX_ITERATIONS:
        raise FitDiffError(f"INVALID_PARAM: iterations must be an integer from 1 to {MAX_ITERATIONS}.")
    if not isinstance(allow_worse, bool):
        raise FitDiffError("INVALID_PARAM: allow_worse must be a boolean.")
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0.0 <= float(strength) <= 1.0:
        raise FitDiffError("INVALID_PARAM: strength must be a finite number from 0 to 1.")
    prepared = prepare_views(views)
    low = points.min(axis=0)
    high = points.max(axis=0)
    diagonal = float(np.linalg.norm(high - low))
    current_score = mean_hard_iou(points, faces, prepared)
    if current_score is None:
        raise FitDiffError("INVALID_PARAM: The mesh does not project into the silhouette views.")
    best = current_score
    losses: list[float] = []
    ious: list[float] = []
    refused = False
    current = np.array(points, dtype=np.float64, copy=True)
    committed = 0
    held = region <= 0.0
    for _index in range(iterations):
        grad = _object_gradient(current, faces, prepared, region, float(strength))
        if not np.isfinite(grad).all():
            raise FitDiffError("INVALID_PARAM: fit_silhouette produced a non-finite step.")
        reach = _step_length(grad, diagonal)
        if reach == 0.0:
            delta = np.zeros_like(current)
        else:
            peak = float(np.max(np.linalg.norm(grad, axis=1)))
            delta = -grad / peak * reach
        delta[held] = 0.0
        chosen = None
        full_loss = None
        scales = (1.0,) if allow_worse else _SCALES
        for scale in scales:
            proposed = _candidate(current, delta, scale)
            if not np.isfinite(proposed).all():
                continue
            score = mean_hard_iou(proposed, faces, prepared)
            if score is None:
                continue
            if scale == 1.0:
                full_loss = score
            improved = score > best + _BETTER
            if allow_worse or improved:
                if chosen is None or score > chosen[0]:
                    chosen = (score, proposed)
                if scale == 1.0 and improved:
                    break
        if chosen is None:
            if full_loss is not None:
                losses.append(float(1.0 - full_loss))
                ious.append(float(full_loss))
                if full_loss < best - _BETTER:
                    refused = True
            else:
                refused = True
                losses.append(1.0)
                ious.append(0.0)
            break
        score, proposed = chosen
        current = proposed
        best = score
        losses.append(float(1.0 - score))
        ious.append(float(score))
        committed += 1
        if score >= _STOP_IOU:
            break
    goal = {
        "allow_worse": allow_worse,
        "committed_iterations": committed,
        "iterations": len(losses),
    }
    warning = None
    if refused:
        goal["code"] = _GOAL_WORSE
        warning = {
            "code": _GOAL_WORSE,
            "message": "Refused a fit_silhouette step because the silhouette IoU got worse.",
        }
    info = {"loss": losses, "silhouette_iou": ious, "goal": goal, "warning": warning}
    return current, info


def fit_request(positions, triangles, weights, parameters: dict, masks_by_name: dict) -> tuple[np.ndarray, dict]:
    """Helper entry. ``parameters`` is the provider request object.

    ``masks_by_name`` maps each view's ``mask`` file name to a loaded array.
    Iterations stay capped at 30. Torch is not used.
    """
    if not isinstance(parameters, dict):
        raise FitDiffError("INVALID_PARAM: parameters must be an object.")
    raw_views = parameters.get("views")
    if not isinstance(raw_views, list):
        raise FitDiffError("INVALID_PARAM: fit_silhouette requires views.")
    views = []
    for index, view in enumerate(raw_views):
        if not isinstance(view, dict) or not isinstance(view.get("mask"), str):
            raise FitDiffError(f"INVALID_PARAM: views[{index}] requires a mask file name.")
        name = view["mask"]
        if name not in masks_by_name:
            raise FitDiffError(f"INVALID_PARAM: Missing mask array {name}.")
        views.append({"mask": masks_by_name[name], "projection": view.get("projection")})
    iterations = parameters.get("iterations", MAX_ITERATIONS)
    allow_worse = parameters.get("allow_worse", False)
    strength = parameters.get("strength", 1.0)
    if not isinstance(allow_worse, bool):
        raise FitDiffError("INVALID_PARAM: allow_worse must be a boolean.")
    return fit_differentiable(
        positions,
        triangles,
        weights,
        views,
        iterations,
        allow_worse,
        strength,
    )


def _torch_box(torch, corners, height: int, width: int):
    """Pixel box around one projected triangle, expanded by 2 pixels. None when empty."""
    if not bool(torch.isfinite(corners).all().item()):
        return None
    low = torch.amin(corners, dim=0)
    high = torch.amax(corners, dim=0)
    x0 = max(0, int(torch.floor(low[0] - 2.0).item()))
    x1 = min(width, int(torch.ceil(high[0] + 2.0).item()))
    y0 = max(0, int(torch.floor(low[1] - 2.0).item()))
    y1 = min(height, int(torch.ceil(high[1] + 2.0).item()))
    if x1 <= x0 or y1 <= y0:
        return None
    return y0, y1, x0, x1


def _torch_denom(a, b, c):
    return (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])


def _torch_box_value(torch, corners, xs, ys, box):
    """Smooth-min of barycentric weights on one pixel box. Differentiable in ``corners``."""
    y0, y1, x0, x1 = box
    a, b, c = corners[0], corners[1], corners[2]
    px = xs[x0:x1].unsqueeze(0)
    py = ys[y0:y1].unsqueeze(1)
    denom = _torch_denom(a, b, c)
    w0 = ((b[1] - c[1]) * (px - c[0]) + (c[0] - b[0]) * (py - c[1])) / denom
    w1 = ((c[1] - a[1]) * (px - c[0]) + (a[0] - c[0]) * (py - c[1])) / denom
    w2 = 1.0 - w0 - w1
    stacked = torch.stack((w0, w1, w2), dim=0)
    scaled = -stacked / _TAU
    local_peak = torch.amax(scaled, dim=0)
    exp = torch.exp(scaled - local_peak)
    total = torch.sum(exp, dim=0).clamp(min=1e-30)
    return -_TAU * (local_peak + torch.log(total))


def _torch_field(torch, uv, tri, xs, ys, height: int, width: int):
    """One triangle's signed field. Outside the box, and for a degenerate triangle, the value is ``_FILL``."""
    field = torch.full((height, width), _FILL, device=uv.device, dtype=uv.dtype)
    corners = uv.index_select(0, tri)
    box = _torch_box(torch, corners, height, width)
    if box is None:
        return field
    a, b, c = corners[0], corners[1], corners[2]
    denom = _torch_denom(a, b, c)
    if not bool(torch.isfinite(denom).item()) or abs(float(denom.item())) < 1e-8:
        return field
    y0, y1, x0, x1 = box
    field = field.clone()
    field[y0:y1, x0:x1] = _torch_box_value(torch, corners, xs, ys, box)
    return field


def _soft_coverage_torch(torch, uv, triangles, height: int, width: int):
    """Soft coverage plus the log-sum-exp state backward reuses. No gradient is recorded."""
    dtype = uv.dtype
    device = uv.device
    ys = torch.arange(height, device=device, dtype=dtype) + 0.5
    xs = torch.arange(width, device=device, dtype=dtype) + 0.5
    peak = torch.full((height, width), -1e30, device=device, dtype=dtype)
    sumexp = torch.zeros((height, width), device=device, dtype=dtype)
    count = int(triangles.shape[0])
    for index in range(count):
        field = _torch_field(torch, uv, triangles[index], xs, ys, height, width)
        new_peak = torch.maximum(peak, field)
        sumexp = sumexp * torch.exp((peak - new_peak) / _TAU) + torch.exp((field - new_peak) / _TAU)
        peak = new_peak
    if count == 0 or not bool(torch.any(sumexp > 0).item()):
        coverage = torch.zeros((height, width), device=device, dtype=dtype)
        return coverage, peak, sumexp
    active = sumexp > 0
    star = torch.where(
        active,
        peak + _TAU * torch.log(sumexp.clamp(min=1e-30)),
        torch.full_like(peak, -1e4),
    )
    coverage = torch.sigmoid(star / _SIGMA)
    return coverage, peak, sumexp


def _project_torch(torch, points, matrix):
    projected = points @ matrix[:, :3].transpose(0, 1) + matrix[None, :, 3]
    depth = projected[:, 2]
    uv = projected[:, :2] / depth.clamp(min=1e-8).unsqueeze(1)
    return uv, depth > 0


def _sync_torch(torch, device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize(device)
    elif device.type == "mps" and hasattr(torch, "mps"):
        torch.mps.synchronize()


def fit_torch(
    torch,
    device,
    dtype,
    positions: np.ndarray,
    triangles: np.ndarray,
    weights: np.ndarray,
    views: list[dict],
    iterations: int = MAX_ITERATIONS,
    allow_worse: bool = False,
    strength: float = 1.0,
) -> tuple[np.ndarray, dict]:
    """Differentiable ``fit_silhouette`` with the soft step on ``device``.

    ``torch`` is the imported module. The caller is the helper worker, after
    it has selected cuda or mps. The soft coverage, the soft IoU loss,
    ``backward``, and ``SGD.step`` run on that device. Hard IoU for the
    commit check is the numpy rasterizer, scored after each device step.
    Weight 0 vertices stay put. The return matches :func:`fit_differentiable`
    and adds ``runtime`` ``torch``.
    """
    import time

    points = np.ascontiguousarray(positions, dtype=np.float64)
    faces = np.ascontiguousarray(triangles, dtype=np.int32)
    region = np.ascontiguousarray(weights, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise FitDiffError("INVALID_PARAM: positions must be (N, 3).")
    if region.shape != (points.shape[0],):
        raise FitDiffError("INVALID_PARAM: weights must be one value per vertex.")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or not 1 <= iterations <= MAX_ITERATIONS:
        raise FitDiffError(f"INVALID_PARAM: iterations must be an integer from 1 to {MAX_ITERATIONS}.")
    if not isinstance(allow_worse, bool):
        raise FitDiffError("INVALID_PARAM: allow_worse must be a boolean.")
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0.0 <= float(strength) <= 1.0:
        raise FitDiffError("INVALID_PARAM: strength must be a finite number from 0 to 1.")
    prepared = prepare_views(views)
    diagonal = float(np.linalg.norm(points.max(axis=0) - points.min(axis=0)))
    current_score = mean_hard_iou(points, faces, prepared)
    if current_score is None:
        raise FitDiffError("INVALID_PARAM: The mesh does not project into the silhouette views.")

    class _SoftCoverage(torch.autograd.Function):
        """Soft coverage whose backward recomputes one triangle box at a time."""

        @staticmethod
        def forward(ctx, uv, tris, height, width):
            with torch.no_grad():
                coverage, peak, sumexp = _soft_coverage_torch(torch, uv, tris, int(height), int(width))
            ctx.save_for_backward(uv, tris, peak, sumexp, coverage)
            ctx.image = (int(height), int(width))
            return coverage

        @staticmethod
        def backward(ctx, grad_output):
            uv, tris, peak, sumexp, coverage = ctx.saved_tensors
            height, width = ctx.image
            grad_uv = torch.zeros_like(uv)
            if grad_output is None or int(tris.shape[0]) == 0:
                return grad_uv, None, None, None
            d_star = grad_output * coverage * (1.0 - coverage) / _SIGMA
            ys = torch.arange(height, device=uv.device, dtype=uv.dtype) + 0.5
            xs = torch.arange(width, device=uv.device, dtype=uv.dtype) + 0.5
            for index in range(int(tris.shape[0])):
                tri = tris[index]
                corners0 = uv.index_select(0, tri).detach()
                box = _torch_box(torch, corners0, height, width)
                if box is None:
                    continue
                a, b, c = corners0[0], corners0[1], corners0[2]
                denom = _torch_denom(a, b, c)
                if not bool(torch.isfinite(denom).item()) or abs(float(denom.item())) < 1e-8:
                    continue
                y0, y1, x0, x1 = box
                with torch.no_grad():
                    local_sum = sumexp[y0:y1, x0:x1]
                with torch.enable_grad():
                    corners = corners0.detach().requires_grad_(True)
                    value = _torch_box_value(torch, corners, xs, ys, box)
                    mix = torch.exp((value.detach() - peak[y0:y1, x0:x1]) / _TAU) / local_sum.clamp(min=1e-30)
                    mix = torch.where(local_sum > 0, mix, torch.zeros_like(mix))
                    local = (mix * d_star[y0:y1, x0:x1]).detach()
                    grad_corners = torch.autograd.grad(value, corners, grad_outputs=local)[0]
                grad_uv.index_add_(0, tri, grad_corners)
            return grad_uv, None, None, None

    base = torch.as_tensor(points, device=device, dtype=dtype)
    param = base.detach().clone().requires_grad_(True)
    weight_t = torch.as_tensor(region, device=device, dtype=dtype)
    held = weight_t <= 0
    faces_t = torch.as_tensor(np.ascontiguousarray(faces, dtype=np.int64), device=device, dtype=torch.long)
    packed = []
    for view in prepared:
        mask_np = np.ascontiguousarray(view["mask"].astype(np.float64))
        packed.append((
            torch.as_tensor(mask_np, device=device, dtype=dtype),
            torch.as_tensor(np.ascontiguousarray(view["projection"], dtype=np.float64), device=device, dtype=dtype),
            int(mask_np.shape[0]),
            int(mask_np.shape[1]),
        ))
    opt = torch.optim.SGD([param], lr=1.0)
    best = current_score
    losses: list[float] = []
    ious: list[float] = []
    refused = False
    committed = 0
    scales = (1.0,) if allow_worse else _SCALES
    started = time.perf_counter()
    for _index in range(iterations):
        opt.zero_grad(set_to_none=True)
        if float(strength) == 0.0:
            with torch.no_grad():
                for _mask, matrix, _height, _width in packed:
                    uv, front = _project_torch(torch, param, matrix)
                    if not bool(torch.isfinite(uv).all().item()) or not bool(front.all().item()):
                        raise FitDiffError(
                            "INVALID_PARAM: A view leaves vertices behind the camera or produces a non-finite projection."
                        )
        if float(strength) != 0.0:
            total = param.new_zeros(())
            for mask, matrix, height, width in packed:
                uv, front = _project_torch(torch, param, matrix)
                if not bool(torch.isfinite(uv).all().item()) or not bool(front.all().item()):
                    raise FitDiffError(
                        "INVALID_PARAM: A view leaves vertices behind the camera or produces a non-finite projection."
                    )
                coverage = _SoftCoverage.apply(
                    uv,
                    faces_t,
                    torch.tensor(height, dtype=torch.long),
                    torch.tensor(width, dtype=torch.long),
                )
                target = mask
                inter = torch.sum(coverage * target)
                union = torch.sum(coverage + target - coverage * target).clamp(min=1e-8)
                total = total + (1.0 - inter / union)
            loss = total / len(packed)
            loss.backward()
        with torch.no_grad():
            raw = None if param.grad is None else param.grad.detach().clone()
            if raw is None or float(strength) == 0.0:
                delta = torch.zeros_like(param)
            else:
                if not bool(torch.isfinite(raw).all().item()):
                    raise FitDiffError("INVALID_PARAM: fit_silhouette produced a non-finite step.")
                raw = raw * (weight_t * float(strength)).unsqueeze(1)
                raw[held] = 0
                peak = torch.linalg.norm(raw, dim=1).amax()
                if float(peak.item()) < 1e-18:
                    delta = torch.zeros_like(param)
                else:
                    reach = 0.04 * max(diagonal, 1e-4)
                    delta = -raw / peak * reach
            delta[held] = 0
            saved = param.detach().clone()
        chosen = None
        full_loss = None
        for scale in scales:
            opt.zero_grad(set_to_none=True)
            with torch.no_grad():
                param.copy_(saved)
            param.grad = (-delta * float(scale)).detach().clone()
            opt.step()
            with torch.no_grad():
                param[held] = base[held]
            # .to(float64) is a view when param is already float64. Copy before
            # param is restored, or the scored step is overwritten.
            proposed = np.array(param.detach().to(device="cpu", dtype=torch.float64).numpy(), copy=True)
            if not np.isfinite(proposed).all():
                with torch.no_grad():
                    param.copy_(saved)
                continue
            score = mean_hard_iou(proposed, faces, prepared)
            with torch.no_grad():
                param.copy_(saved)
            if score is None:
                continue
            if scale == 1.0:
                full_loss = score
            improved = score > best + _BETTER
            if allow_worse or improved:
                if chosen is None or score > chosen[0]:
                    chosen = (score, np.array(proposed, dtype=np.float64, copy=True))
                if scale == 1.0 and improved:
                    break
        if chosen is None:
            if full_loss is not None:
                losses.append(float(1.0 - full_loss))
                ious.append(float(full_loss))
                if full_loss < best - _BETTER:
                    refused = True
            else:
                refused = True
                losses.append(1.0)
                ious.append(0.0)
            break
        score, proposed = chosen
        with torch.no_grad():
            param.copy_(torch.as_tensor(proposed, device=device, dtype=dtype))
            param[held] = base[held]
        best = score
        losses.append(float(1.0 - score))
        ious.append(float(score))
        committed += 1
        if score >= _STOP_IOU:
            break
    _sync_torch(torch, device)
    elapsed = time.perf_counter() - started
    with torch.no_grad():
        updated = np.array(param.detach().to(device="cpu", dtype=torch.float64).numpy(), copy=True)
    updated[region <= 0.0] = points[region <= 0.0]
    goal = {
        "allow_worse": allow_worse,
        "committed_iterations": committed,
        "iterations": len(losses),
    }
    warning = None
    if refused:
        goal["code"] = _GOAL_WORSE
        warning = {
            "code": _GOAL_WORSE,
            "message": "Refused a fit_silhouette step because the silhouette IoU got worse.",
        }
    info = {
        "loss": losses,
        "silhouette_iou": ious,
        "goal": goal,
        "warning": warning,
        "runtime": "torch",
        "device": str(device),
        "seconds": elapsed,
    }
    return updated, info
