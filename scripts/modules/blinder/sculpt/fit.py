# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CPU ``fit_silhouette``: push a region toward calibrated silhouette masks.

Each view is ``{mask, projection}``. ``projection`` is the same full-rank 3x4
world-to-pixel matrix ``reconstruct.project_silhouette`` uses. The push reads a
numpy signed distance transform of the mask and samples it with that camera
math (``reconstruct._project``). IoU is not recomputed here: every score calls
``project_silhouette`` and reads ``metrics.silhouette_iou``.

A step is committed only when the mean IoU across the views gets better.
A worse step is refused with ``GOAL_WORSE``, the positions from before that
step stay, and the refused step's loss is still reported. ``allow_worse`` must
be boolean true to commit a worse step. ``iterations`` is an integer from 1 to
30 and defaults to 30.
"""

from __future__ import annotations

import os
import tempfile

import numpy as np

from .regions import InputError

GOAL_WORSE = "GOAL_WORSE"
MAX_ITERATIONS = 30
MAX_VIEWS = 8
_GAIN = 1.0
_GRAZE_POWER = 4
_SCALES = (1.0, 0.5, 0.25, 0.125)
_BETTER = 1e-6
# Stop early once every view is this close. Callers still cap iterations at 30.
_STOP_IOU = 0.985
_VIEW_KEYS = ("mask", "projection")
_FIT_KEYS = ("op", "region", "strength", "label", "views", "iterations", "allow_worse")
_TRIAL_ERRORS = ("No visible triangles", "behind the camera")


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _matrix(value, path: str) -> np.ndarray:
    if (
        not isinstance(value, list)
        or len(value) != 3
        or not all(isinstance(row, list) and len(row) == 4 for row in value)
    ):
        _fail("projection must be a 3x4 matrix of finite numbers.", path, {})
    numbers = []
    for row in value:
        for item in row:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                _fail("projection must be a 3x4 matrix of finite numbers.", path, {})
            numbers.append(float(item))
    matrix = np.array(numbers, dtype=np.float64).reshape(3, 4)
    if not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix) != 3:
        _fail("projection must be a full-rank 3x4 matrix.", path, {})
    return matrix


def _parse_views(value, path: str) -> list[dict]:
    if not isinstance(value, list) or not value or len(value) > MAX_VIEWS:
        _fail(
            f"views must be a list of 1 to {MAX_VIEWS} {{mask, projection}} objects.",
            path,
            {"min": 1, "max": MAX_VIEWS},
        )
    views = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(item, dict):
            _fail("Each view is {mask, projection}.", item_path, {"valid_keys": list(_VIEW_KEYS)})
        unknown = sorted(set(item) - set(_VIEW_KEYS))
        if unknown:
            _fail(
                f"Unknown view key {unknown[0]!r}. Valid keys: {list(_VIEW_KEYS)}.",
                f"{item_path}.{unknown[0]}",
                {"valid_keys": list(_VIEW_KEYS), "unknown": unknown},
            )
        if "mask" not in item or "projection" not in item:
            _fail("Each view requires mask and projection.", item_path, {"required": list(_VIEW_KEYS)})
        mask = item["mask"]
        if not isinstance(mask, str) or not mask:
            _fail("mask must be a path to a PNG silhouette.", f"{item_path}.mask", {})
        if not os.path.isfile(mask):
            _fail(f"Missing mask file {mask!r}.", f"{item_path}.mask", {"mask": mask})
        views.append({
            "mask": os.path.abspath(mask),
            "projection": _matrix(item["projection"], f"{item_path}.projection"),
        })
    return views


def _iterations(spec: dict, path: str) -> int:
    if "iterations" not in spec:
        return MAX_ITERATIONS
    value = spec["iterations"]
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_ITERATIONS:
        _fail(
            f"iterations must be an integer from 1 to {MAX_ITERATIONS}.",
            f"{path}.iterations",
            {"min": 1, "max": MAX_ITERATIONS},
        )
    return value


def _allow_worse(spec: dict, path: str) -> bool:
    if "allow_worse" not in spec:
        return False
    value = spec["allow_worse"]
    if not isinstance(value, bool):
        _fail(
            "allow_worse must be boolean true to commit a step whose silhouette IoU got worse.",
            f"{path}.allow_worse",
            {},
        )
    return value


def _strength(spec: dict, path: str) -> float:
    value = spec.get("strength", 1)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("strength must be a finite number from 0 to 1.", f"{path}.strength", {})
    if not 0.0 <= float(value) <= 1.0:
        _fail("strength must be from 0 to 1.", f"{path}.strength", {})
    return float(value)


def _keys(spec: dict, path: str) -> None:
    unknown = sorted(set(spec) - set(_FIT_KEYS))
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: {list(_FIT_KEYS)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(_FIT_KEYS), "unknown": unknown},
        )


def _edt_1d(values: np.ndarray) -> np.ndarray:
    """Squared Euclidean distance transform along one axis."""
    count = int(values.shape[0])
    sites = np.zeros(count, dtype=np.int32)
    bounds = np.empty(count + 1, dtype=np.float64)
    distances = np.empty(count, dtype=np.float64)
    site = 0
    sites[0] = 0
    bounds[0] = -np.inf
    bounds[1] = np.inf
    for index in range(1, count):
        previous = int(sites[site])
        place = ((values[index] + index * index) - (values[previous] + previous * previous)) / (
            2.0 * index - 2.0 * previous
        )
        while place <= bounds[site]:
            site -= 1
            previous = int(sites[site])
            place = ((values[index] + index * index) - (values[previous] + previous * previous)) / (
                2.0 * index - 2.0 * previous
            )
        site += 1
        sites[site] = index
        bounds[site] = place
        bounds[site + 1] = np.inf
    site = 0
    for index in range(count):
        while bounds[site + 1] < index:
            site += 1
        previous = int(sites[site])
        delta = index - previous
        distances[index] = delta * delta + values[previous]
    return distances


def _edt(foreground: np.ndarray) -> np.ndarray:
    """Euclidean distance to the nearest True pixel. True pixels are 0."""
    height, width = foreground.shape
    limit = float((height + width) ** 2)
    grid = np.where(foreground, 0.0, limit)
    temporary = np.empty_like(grid)
    for column in range(width):
        temporary[:, column] = _edt_1d(grid[:, column])
    distances = np.empty_like(grid)
    for row in range(height):
        distances[row] = _edt_1d(temporary[row])
    return np.sqrt(distances)


def _load_mask(path: str, item_path: str) -> np.ndarray:
    """Read a silhouette PNG in rasterizer order (row 0 is the top of the file)."""
    from ..textures import _read_png

    try:
        values = _read_png(path)
    except (OSError, ValueError) as exc:
        _fail(f"Could not read mask {path!r}: {exc}", item_path, {"mask": path})
    if values.ndim == 3:
        values = values[:, :, 0] if values.shape[2] == 1 else values[:, :, :3].mean(axis=2)
    height, width = int(values.shape[0]), int(values.shape[1])
    if not (1 <= width <= 4096 and 1 <= height <= 4096):
        _fail(
            "Mask resolution must be between 1 and 4096 on each side.",
            item_path,
            {"width": width, "height": height},
        )
    mask = values >= 0.5
    if not bool(mask.any()):
        _fail(f"Mask {path!r} has no foreground pixels.", item_path, {"mask": path})
    return mask


def _signed_distance(mask: np.ndarray) -> np.ndarray:
    """Positive outside the mask, negative inside, zero when there is no boundary."""
    if bool(mask.all()):
        return np.zeros(mask.shape, dtype=np.float64)
    outside = _edt(mask)
    inside = _edt(~mask)
    distance = outside - inside
    return np.nan_to_num(distance, nan=0.0, posinf=0.0, neginf=0.0)


def _prepare(view: dict, path: str) -> dict:
    mask = _load_mask(view["mask"], path + ".mask")
    distance = _signed_distance(mask)
    gradient_v, gradient_u = np.gradient(distance)
    return {
        "mask": view["mask"],
        "projection": view["projection"],
        "distance": distance,
        "gradient_u": gradient_u,
        "gradient_v": gradient_v,
        "width": int(mask.shape[1]),
        "height": int(mask.shape[0]),
    }


def _world_projection(projection: np.ndarray, obj) -> np.ndarray:
    world = np.array(obj.matrix_world, dtype=np.float64)
    if world.shape != (4, 4) or not np.isfinite(world).all():
        _fail("The object world matrix must be a finite 4x4.", "object", {})
    return projection @ world


def _sample(field: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Bilinear sample. Pixel (column, row) is centered at (column + 0.5, row + 0.5)."""
    height, width = field.shape
    x = u - 0.5
    y = v - 0.5
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = x0 + 1
    y1 = y0 + 1
    tx = x - x0
    ty = y - y0

    def grab(yy: np.ndarray, xx: np.ndarray) -> np.ndarray:
        return field[np.clip(yy, 0, height - 1), np.clip(xx, 0, width - 1)]

    top = grab(y0, x0) * (1.0 - tx) + grab(y0, x1) * tx
    bottom = grab(y1, x0) * (1.0 - tx) + grab(y1, x1) * tx
    return top * (1.0 - ty) + bottom * ty


def _lift(points: np.ndarray, matrix: np.ndarray, delta_uv: np.ndarray) -> np.ndarray:
    """Minimum-norm object-space move whose projection is ``delta_uv`` pixels."""
    linear = matrix[:, :3]
    translation = matrix[:, 3]
    projected = points @ linear.T + translation
    depth = projected[:, 2]
    inverse = 1.0 / np.maximum(depth * depth, 1e-12)
    du = (linear[0] * depth[:, None] - linear[2] * projected[:, 0:1]) * inverse[:, None]
    dv = (linear[1] * depth[:, None] - linear[2] * projected[:, 1:2]) * inverse[:, None]
    uu = np.sum(du * du, axis=1)
    uv = np.sum(du * dv, axis=1)
    vv = np.sum(dv * dv, axis=1)
    determinant = uu * vv - uv * uv
    safe = np.abs(determinant) > 1e-18
    column_u = np.zeros(len(points), dtype=np.float64)
    column_v = np.zeros(len(points), dtype=np.float64)
    column_u[safe] = (vv[safe] * delta_uv[safe, 0] - uv[safe] * delta_uv[safe, 1]) / determinant[safe]
    column_v[safe] = (-uv[safe] * delta_uv[safe, 0] + uu[safe] * delta_uv[safe, 1]) / determinant[safe]
    return du * column_u[:, None] + dv * column_v[:, None]


def _rays(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    linear = matrix[:, :3]
    translation = matrix[:, 3]
    if abs(float(np.linalg.det(linear))) > 1e-8:
        center = -np.linalg.solve(linear, translation)
        rays = points - center
    else:
        _unused, _singular, axes = np.linalg.svd(linear)
        rays = np.repeat(axes[-1][None, :], len(points), axis=0)
    length = np.linalg.norm(rays, axis=1, keepdims=True)
    return rays / np.maximum(length, 1e-12)


def _image_delta(points: np.ndarray, field: dict, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    from ..reconstruct import _project

    uv, front = _project(points, matrix)
    finite = np.isfinite(uv).all(axis=1) & front
    height, width = field["distance"].shape
    inside = finite & (uv[:, 0] >= 0.0) & (uv[:, 0] < width) & (uv[:, 1] >= 0.0) & (uv[:, 1] < height)
    safe_u = np.where(finite, uv[:, 0], 0.0)
    safe_v = np.where(finite, uv[:, 1], 0.0)
    distance = _sample(field["distance"], safe_u, safe_v)
    gradient_u = _sample(field["gradient_u"], safe_u, safe_v)
    gradient_v = _sample(field["gradient_v"], safe_u, safe_v)
    magnitude = np.maximum(np.hypot(gradient_u, gradient_v), 1e-8)
    # Negative distance is inside the mask. Moving along +gradient leaves the mask.
    delta = np.stack((-distance * gradient_u / magnitude, -distance * gradient_v / magnitude), axis=1)
    delta[~inside] = 0.0
    limit = float(np.hypot(height, width))
    length = np.linalg.norm(delta, axis=1)
    over = length > limit
    if np.any(over):
        delta[over] *= (limit / length[over])[:, None]
    return delta, inside


def _displacement(points: np.ndarray, triangles: np.ndarray, fields: list[dict], matrices: list[np.ndarray], weights: np.ndarray, strength: float) -> np.ndarray:
    from .ops import vertex_normals

    normals = vertex_normals(points, triangles)
    total = np.zeros_like(points)
    weight_sum = np.zeros(len(points), dtype=np.float64)
    for field, matrix in zip(fields, matrices):
        delta_uv, inside = _image_delta(points, field, matrix)
        delta = _lift(points, matrix, delta_uv)
        graze = np.clip(1.0 - np.abs(np.sum(normals * _rays(points, matrix), axis=1)), 0.0, 1.0) ** _GRAZE_POWER
        graze = np.where(inside, graze, 0.0)
        total += delta * graze[:, None]
        weight_sum += graze
    active = weight_sum > 1e-8
    total[active] /= weight_sum[active, None]
    total *= _GAIN * strength
    if strength != 0.0:
        total *= weights[:, None]
    else:
        total[:] = 0.0
    return total


def _read_f32(obj) -> np.ndarray:
    count = len(obj.data.vertices)
    coords = np.empty((count, 3), dtype=np.float32)
    if count:
        obj.data.vertices.foreach_get("co", coords.ravel())
    return coords


def _write_positions(obj, positions: np.ndarray) -> None:
    coords = np.ascontiguousarray(positions, dtype=np.float32)
    obj.data.vertices.foreach_set("co", coords.ravel())
    obj.data.update()


def _score_written(obj, fields: list[dict], directory: str, path: str):
    """IoU of the mesh as it sits in the scene. Returns None when a trial leaves the frame."""
    from ..reconstruct import project_silhouette

    ious = []
    for index, field in enumerate(fields):
        handle, name = tempfile.mkstemp(suffix=".png", dir=directory)
        os.close(handle)
        os.unlink(name)
        try:
            try:
                result = project_silhouette(
                    targets=[obj.name],
                    projection=field["projection"].tolist(),
                    resolution=[field["width"], field["height"]],
                    output=name,
                    reference_path=field["mask"],
                )
            except ValueError as exc:
                text = str(exc)
                if any(token in text for token in _TRIAL_ERRORS):
                    return None
                _fail(f"View {index} could not be scored: {exc}", f"{path}.views[{index}]", {})
            metrics = result.get("metrics") if isinstance(result, dict) else None
            if not isinstance(metrics, dict) or "silhouette_iou" not in metrics:
                _fail("project_silhouette did not return silhouette_iou.", f"{path}.views[{index}]", {})
            ious.append(float(metrics["silhouette_iou"]))
        finally:
            if os.path.exists(name):
                os.unlink(name)
    mean = float(sum(ious) / len(ious))
    return {"mean": mean, "views": ious, "loss": float(1.0 - mean)}


def _candidate(points: np.ndarray, delta: np.ndarray, scale: float) -> np.ndarray:
    if scale == 0.0 or not np.any(delta):
        return np.array(points, dtype=np.float64, copy=True)
    proposed = np.array(points, dtype=np.float64, copy=True)
    active = np.any(delta != 0.0, axis=1)
    proposed[active] = points[active] + delta[active] * scale
    return proposed


def _solve(obj, positions, triangles, weights, fields, matrices, iterations, allow_worse, strength, path: str):
    directory = tempfile.mkdtemp(prefix="blinder-fit-")
    try:
        _write_positions(obj, positions)
        current_score = _score_written(obj, fields, directory, path)
        if current_score is None:
            _fail("The mesh does not project into the silhouette views.", f"{path}.views", {})
        best = current_score["mean"]
        losses: list[float] = []
        ious: list[float] = []
        refused = False
        current = np.array(positions, dtype=np.float64, copy=True)
        committed = 0
        for _index in range(iterations):
            delta = _displacement(current, triangles, fields, matrices, weights, strength)
            if not np.isfinite(delta).all():
                _fail("fit_silhouette produced a non-finite step.", path, {})
            chosen = None
            full_loss = None
            scales = (1.0,) if allow_worse else _SCALES
            for scale in scales:
                proposed = _candidate(current, delta, scale)
                if not np.isfinite(proposed).all():
                    continue
                _write_positions(obj, proposed)
                score = _score_written(obj, fields, directory, path)
                if score is None:
                    continue
                if scale == 1.0:
                    full_loss = score
                improved = score["mean"] > best + _BETTER
                if allow_worse or improved:
                    if chosen is None or score["mean"] > chosen[0]["mean"]:
                        chosen = (score, proposed)
                    if scale == 1.0 and improved:
                        break
            if chosen is None:
                # Every attempted iteration reports its loss. Equal IoU is not
                # a worse loss: stop without moving and without GOAL_WORSE.
                if full_loss is not None:
                    losses.append(float(full_loss["loss"]))
                    ious.append(float(full_loss["mean"]))
                    if full_loss["mean"] < best - _BETTER:
                        refused = True
                else:
                    refused = True
                    losses.append(1.0)
                    ious.append(0.0)
                break
            score, proposed = chosen
            current = proposed
            best = score["mean"]
            losses.append(float(score["loss"]))
            ious.append(float(score["mean"]))
            committed += 1
            if min(score["views"]) >= _STOP_IOU:
                break
        goal = {
            "allow_worse": allow_worse,
            "committed_iterations": committed,
            "iterations": len(losses),
        }
        warning = None
        if refused:
            goal["code"] = GOAL_WORSE
            warning = {
                "code": GOAL_WORSE,
                "message": "Refused a fit_silhouette step because the silhouette IoU got worse.",
            }
        return current, warning, {"loss": losses, "silhouette_iou": ious, "goal": goal}
    finally:
        try:
            for name in os.listdir(directory):
                os.unlink(os.path.join(directory, name))
            os.rmdir(directory)
        except OSError:
            pass


def apply_fit(spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, obj, path: str):
    """Return ``(positions, warning, info)`` for one ``fit_silhouette`` op.

    ``warning`` is ``{code: GOAL_WORSE, ...}`` when a step was refused, else None.
    ``info`` always carries ``loss`` and ``silhouette_iou`` per attempted iteration.
    Weight 0 vertices stay equal to ``positions``.
    """
    if obj is None:
        _fail("fit_silhouette requires the mesh object.", path, {})
    _keys(spec, path)
    if "views" not in spec:
        _fail("fit_silhouette requires views.", f"{path}.views", {"required": ["views"]})
    views = _parse_views(spec["views"], f"{path}.views")
    iterations = _iterations(spec, path)
    allow_worse = _allow_worse(spec, path)
    strength = _strength(spec, path)
    fields = [_prepare(view, f"{path}.views[{index}]") for index, view in enumerate(views)]
    matrices = [_world_projection(field["projection"], obj) for field in fields]
    from ..reconstruct import _project

    for index, matrix in enumerate(matrices):
        _uv, front = _project(positions, matrix)
        if not front.all() or not np.isfinite(_uv).all():
            _fail(
                "A view leaves vertices behind the camera or produces a non-finite projection.",
                f"{path}.views[{index}].projection",
                {},
            )
    original_f32 = _read_f32(obj)
    try:
        updated, warning, info = _solve(
            obj,
            positions,
            mesh.triangles,
            weights,
            fields,
            matrices,
            iterations,
            allow_worse,
            strength,
            path,
        )
    finally:
        _write_positions(obj, original_f32)
    return updated, warning, info


def measure_silhouette(body, obj, path: str) -> dict:
    """Mean silhouette IoU of ``obj`` against ``{views: [{mask, projection}]}``.

    This does not write vertex positions. Loss is ``1 - mean(iou)``.
    """
    if not isinstance(body, dict):
        _fail("silhouette_iou must be {views: [{mask, projection}]}.", path, {"valid_keys": ["views"]})
    unknown = sorted(set(body) - {"views"})
    if unknown:
        _fail(
            f"Unknown silhouette_iou key {unknown[0]!r}. Valid keys: ['views'].",
            f"{path}.{unknown[0]}",
            {"valid_keys": ["views"], "unknown": unknown},
        )
    if "views" not in body:
        _fail("silhouette_iou requires views.", f"{path}.views", {"required": ["views"]})
    views = _parse_views(body["views"], f"{path}.views")
    fields = [_prepare(view, f"{path}.views[{index}]") for index, view in enumerate(views)]
    directory = tempfile.mkdtemp(prefix="blinder-fit-measure-")
    try:
        score = _score_written(obj, fields, directory, path)
    finally:
        try:
            for name in os.listdir(directory):
                os.unlink(os.path.join(directory, name))
            os.rmdir(directory)
        except OSError:
            pass
    if score is None:
        _fail("The mesh does not project into the silhouette views.", f"{path}.views", {})
    return {
        "kind": "silhouette_iou",
        "value": score["mean"],
        "unit": "1",
        "loss": score["loss"],
        "views": [
            {"mask": field["mask"], "iou": float(iou), "loss": float(1.0 - iou)}
            for field, iou in zip(fields, score["views"])
        ],
    }
