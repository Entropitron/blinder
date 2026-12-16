# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CPU goal ops.

``fit_silhouette`` pushes a region toward calibrated silhouette masks.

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

``cpu``, and ``auto`` with no helper, call ``apply_fit``. ``cuda`` and ``mps``
submit the differentiable helper step. ``judge_helper_fit`` re-scores that
result with ``project_silhouette`` and refuses it when the CPU IoU got worse.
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


def gate_helper_score(before_mean, after_mean, allow_worse: bool, info, start: np.ndarray, updated: np.ndarray):
    """Commit a helper fit from the CPU re-score.

    Returns ``(positions, warning, info)``. A worse CPU IoU keeps ``start``
    and reports ``GOAL_WORSE`` unless ``allow_worse`` is true. An equal score
    is not worse. The helper's own warning is kept when the CPU score accepts
    the positions.
    """
    if before_mean is None or not np.isfinite(before_mean):
        _fail("The mesh does not project into the silhouette views.", "views", {})
    finite_after = after_mean is not None and np.isfinite(after_mean)
    worse = (not finite_after) or float(after_mean) < float(before_mean) - _BETTER
    goal = {}
    losses: list[float] = []
    ious: list[float] = []
    helper_warning = None
    if isinstance(info, dict):
        if isinstance(info.get("goal"), dict):
            goal = dict(info["goal"])
        if isinstance(info.get("loss"), list):
            losses = [float(item) for item in info["loss"]]
        if isinstance(info.get("silhouette_iou"), list):
            ious = [float(item) for item in info["silhouette_iou"]]
        if isinstance(info.get("warning"), dict):
            helper_warning = info["warning"]
    if worse and not allow_worse:
        refused = 0.0 if not finite_after else float(after_mean)
        losses.append(float(1.0 - refused))
        ious.append(refused)
        goal["code"] = GOAL_WORSE
        goal["allow_worse"] = allow_worse
        goal["committed_iterations"] = 0
        goal["iterations"] = len(losses)
        warning = {
            "code": GOAL_WORSE,
            "message": "Refused a fit_silhouette step because the silhouette IoU got worse.",
        }
        return np.array(start, dtype=np.float64, copy=True), warning, {
            "loss": losses,
            "silhouette_iou": ious,
            "goal": goal,
        }
    goal["allow_worse"] = allow_worse
    if finite_after:
        goal["cpu_silhouette_iou"] = float(after_mean)
        goal["cpu_loss"] = float(1.0 - float(after_mean))
    return np.array(updated, dtype=np.float64, copy=True), helper_warning, {
        "loss": losses,
        "silhouette_iou": ious,
        "goal": goal,
    }


def judge_helper_fit(obj, start: np.ndarray, updated: np.ndarray, spec: dict, info, path: str):
    """Re-score helper positions with ``project_silhouette`` and restore the mesh.

    The float32 coordinates on ``obj`` are put back before this returns.
    """
    if obj is None:
        _fail("fit_silhouette on the accelerator needs the mesh object.", path, {})
    _keys(spec, path)
    if "views" not in spec:
        _fail("fit_silhouette requires views.", f"{path}.views", {"required": ["views"]})
    views = _parse_views(spec["views"], f"{path}.views")
    allow_worse = _allow_worse(spec, path)
    fields = [_prepare(view, f"{path}.views[{index}]") for index, view in enumerate(views)]
    directory = tempfile.mkdtemp(prefix="blinder-fit-accel-")
    original_f32 = _read_f32(obj)
    try:
        _write_positions(obj, start)
        before = _score_written(obj, fields, directory, path)
        _write_positions(obj, updated)
        after = _score_written(obj, fields, directory, path)
    finally:
        _write_positions(obj, original_f32)
        try:
            for name in os.listdir(directory):
                os.unlink(os.path.join(directory, name))
            os.rmdir(directory)
        except OSError:
            pass
    if before is None:
        _fail("The mesh does not project into the silhouette views.", f"{path}.views", {})
    after_mean = None if after is None else after["mean"]
    return gate_helper_score(before["mean"], after_mean, allow_worse, info, start, updated)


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


# Goal solvers. Lengths are metres. A step is committed only when its loss
# falls. A worse step is refused with GOAL_WORSE and the positions of that
# step stay put. allow_worse must be boolean true to commit a worse step.
# When the correction is already zero, the mesh is at the goal: the attempted
# step is a one percent scale (a small slide for chamfer). That step increases
# the loss, so it is refused unless allow_worse is true.

_GOAL_COMMON = ("op", "region", "strength", "label")
_MEASUREMENT_KEYS = _GOAL_COMMON + ("measurements", "iterations", "allow_worse")
_VOLUME_KEYS = _GOAL_COMMON + ("volume_m3", "iterations", "allow_worse")
_MESH_KEYS = _GOAL_COMMON + ("target", "iterations", "allow_worse")
_GIRTH_KEYS = ("target_m", "axis")
_MEAS_KINDS = ("girth",)
_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}
_LOSS_BETTER = 1e-12
_AT_GOAL = 1e-9
_REL_TOL = 0.001  # 0.1 percent
_CHAMFER_DONE = 1e-8
_PROBE_SCALE = 1.01
_GOAL_REPORT_KEYS = ("silhouette_iou", "measurements", "volume_m3", "chamfer_m")


def copy_goal_fields(entry: dict, info) -> bool:
    """Copy a goal report onto a per-op entry. False when ``info`` is not one."""
    if not isinstance(info, dict) or "goal" not in info:
        return False
    entry["loss"] = info["loss"]
    entry["goal"] = info["goal"]
    for key in _GOAL_REPORT_KEYS:
        if key in info:
            entry[key] = info[key]
    return True


def _unknown(spec: dict, allowed: tuple, path: str) -> None:
    unknown = sorted(set(spec) - set(allowed))
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: {list(allowed)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(allowed), "unknown": unknown},
        )


def _allow_worse_loss(spec: dict, path: str, loss_name: str) -> bool:
    if "allow_worse" not in spec:
        return False
    value = spec["allow_worse"]
    if not isinstance(value, bool):
        _fail(
            f"allow_worse must be boolean true to commit a step whose {loss_name} got worse.",
            f"{path}.allow_worse",
            {},
        )
    return value


def _finite_number(value, path: str, message: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail(message, path, {})
    return float(value)


def _blend_to(positions: np.ndarray, target: np.ndarray, weights: np.ndarray, strength: float) -> np.ndarray:
    """Move toward ``target``. Weight 0 stays bit-equal to ``positions``."""
    result = np.array(positions, dtype=np.float64, copy=True)
    mask = weights > 0.0
    if strength == 0.0 or not np.any(mask):
        return result
    scale = (weights * float(strength))[mask, None]
    result[mask] = positions[mask] + (target[mask] - positions[mask]) * scale
    return result


def _motion(positions: np.ndarray, target: np.ndarray) -> float:
    if len(positions) == 0:
        return 0.0
    return float(np.max(np.linalg.norm(target - positions, axis=1)))


def _scale_masked(positions: np.ndarray, weights: np.ndarray, factor: float, axes: list[int] | None) -> np.ndarray:
    """Scale weighted vertices by ``factor`` about their mean. Weight 0 stays."""
    result = np.array(positions, dtype=np.float64, copy=True)
    mask = weights > 0.0
    if not np.any(mask) or factor == 1.0:
        return result
    chosen = positions[mask]
    if axes is None:
        centre = chosen.mean(axis=0)
        result[mask] = centre + (chosen - centre) * factor
        return result
    centre = chosen[:, axes].mean(axis=0)
    updated = chosen.copy()
    updated[:, axes] = centre + (chosen[:, axes] - centre) * factor
    result[mask] = updated
    return result


def _relative_error(got: float, target: float) -> float:
    if abs(target) < 1e-18:
        return 0.0 if abs(got) < 1e-18 else abs(got)
    return abs(got - target) / abs(target)


def _closest_on_triangle(points: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Closest point on triangle ``abc`` for each row of ``points``."""
    ab = b - a
    ac = c - a
    ap = points - a
    d1 = ap @ ab
    d2 = ap @ ac
    closest = np.empty_like(points)
    closest[:] = a
    decided = (d1 <= 0.0) & (d2 <= 0.0)

    bp = points - b
    d3 = bp @ ab
    d4 = bp @ ac
    region_b = (~decided) & (d3 >= 0.0) & (d4 <= d3)
    closest[region_b] = b
    decided = decided | region_b

    vc = d1 * d4 - d3 * d2
    edge_ab = (~decided) & (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    if np.any(edge_ab):
        denom = d1[edge_ab] - d3[edge_ab]
        v = np.divide(d1[edge_ab], denom, out=np.zeros(int(np.count_nonzero(edge_ab))), where=np.abs(denom) > 1e-18)
        closest[edge_ab] = a + v[:, None] * ab
    decided = decided | edge_ab

    cp = points - c
    d5 = cp @ ab
    d6 = cp @ ac
    region_c = (~decided) & (d6 >= 0.0) & (d5 <= d6)
    closest[region_c] = c
    decided = decided | region_c

    vb = d5 * d2 - d1 * d6
    edge_ac = (~decided) & (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    if np.any(edge_ac):
        denom = d2[edge_ac] - d6[edge_ac]
        w = np.divide(d2[edge_ac], denom, out=np.zeros(int(np.count_nonzero(edge_ac))), where=np.abs(denom) > 1e-18)
        closest[edge_ac] = a + w[:, None] * ac
    decided = decided | edge_ac

    va = d3 * d6 - d5 * d4
    edge_bc = (~decided) & (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    if np.any(edge_bc):
        numer = d4[edge_bc] - d3[edge_bc]
        denom = numer + (d5[edge_bc] - d6[edge_bc])
        w = np.divide(numer, denom, out=np.zeros(int(np.count_nonzero(edge_bc))), where=np.abs(denom) > 1e-18)
        closest[edge_bc] = b + w[:, None] * (c - b)
    decided = decided | edge_bc

    interior = ~decided
    if np.any(interior):
        denom = va[interior] + vb[interior] + vc[interior]
        v = np.divide(vb[interior], denom, out=np.zeros(int(np.count_nonzero(interior))), where=np.abs(denom) > 1e-18)
        w = np.divide(vc[interior], denom, out=np.zeros(int(np.count_nonzero(interior))), where=np.abs(denom) > 1e-18)
        closest[interior] = a + ab * v[:, None] + ac * w[:, None]
    return closest


def _distances_to_mesh(points: np.ndarray, positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Distance from each point to the closest point on the triangle mesh."""
    count = int(len(points))
    if count == 0:
        return np.zeros((0,), dtype=np.float64)
    if len(triangles) == 0:
        return np.full((count,), np.inf, dtype=np.float64)
    if len(points) == len(positions) and _motion(points, positions) <= 1e-15:
        return np.zeros((count,), dtype=np.float64)
    best = np.full((count,), np.inf, dtype=np.float64)
    for tri in triangles:
        a = positions[int(tri[0])]
        b = positions[int(tri[1])]
        c = positions[int(tri[2])]
        if float(np.linalg.norm(np.cross(b - a, c - a))) <= 1e-18:
            for corner in (a, b, c):
                dist = np.linalg.norm(points - corner, axis=1)
                better = dist < best
                best[better] = dist[better]
            continue
        dist = np.linalg.norm(points - _closest_on_triangle(points, a, b, c), axis=1)
        better = dist < best
        best[better] = dist[better]
    return best


def chamfer_m(
    source: np.ndarray,
    source_triangles: np.ndarray,
    target: np.ndarray,
    target_triangles: np.ndarray,
) -> float:
    """Mean chamfer, metres: ``0.5 * (mean source-to-target + mean target-to-source)``.

    Each directed mean is the mean distance from vertices to the other mesh's
    triangles, the same definition as ``meshtools.compare``.
    """
    forward = _distances_to_mesh(source, target, target_triangles)
    backward = _distances_to_mesh(target, source, source_triangles)
    if not np.isfinite(forward).all() or not np.isfinite(backward).all():
        return float("inf")
    return float(0.5 * (np.mean(forward) + np.mean(backward)))


def _goal_result(positions, losses, committed, allow_worse, refused, loss_name, op_name):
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
            "message": f"Refused a {op_name} step because the {loss_name} got worse.",
        }
    return positions, warning, {"loss": losses, "goal": goal}


def _run_goal(
    positions: np.ndarray,
    weights: np.ndarray,
    loss_of,
    propose,
    probe_target,
    iterations: int,
    allow_worse: bool,
    strength: float,
    done,
    loss_name: str,
    op_name: str,
    path: str,
):
    """Commit a proposed step only when ``loss_of`` decreases.

    ``propose`` returns the full correction. ``probe_target`` is the step used
    when that correction does not move the mesh: it leaves the goal, so the
    loss gets worse and the step is refused unless ``allow_worse`` is true.
    """
    current = np.array(positions, dtype=np.float64, copy=True)
    best = float(loss_of(current))
    if not np.isfinite(best):
        _fail(f"{op_name} could not measure a finite {loss_name}.", path, {})
    losses: list[float] = []
    refused = False
    committed = 0
    for _index in range(iterations):
        proposal = np.asarray(propose(current), dtype=np.float64)
        if proposal.shape != current.shape or not np.isfinite(proposal).all():
            _fail(f"{op_name} produced a non-finite step.", path, {})
        if _motion(current, proposal) <= 1e-12:
            probe = _blend_to(current, np.asarray(probe_target(current), dtype=np.float64), weights, strength)
            probe_loss = float(loss_of(probe))
            losses.append(probe_loss)
            if probe_loss > best + _LOSS_BETTER:
                if allow_worse:
                    current = probe
                    best = probe_loss
                    committed += 1
                else:
                    refused = True
            break
        full = _blend_to(current, proposal, weights, strength)
        if not np.isfinite(full).all():
            _fail(f"{op_name} produced a non-finite step.", path, {})
        chosen = None
        full_loss = None
        scales = (1.0,) if allow_worse else _SCALES
        delta = full - current
        for scale in scales:
            candidate = current + delta * scale
            loss = float(loss_of(candidate))
            if not np.isfinite(loss):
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
        if done(best):
            break
    return _goal_result(current, losses, committed, allow_worse, refused, loss_name, op_name)


def _parse_girth(body, path: str) -> dict:
    if not isinstance(body, dict):
        _fail(
            "girth must be {target_m, axis}. axis defaults to z.",
            path,
            {"valid_keys": list(_GIRTH_KEYS)},
        )
    _unknown(body, _GIRTH_KEYS, path)
    if "target_m" not in body:
        _fail("girth requires target_m.", f"{path}.target_m", {"required": ["target_m"]})
    target = _finite_number(
        body["target_m"],
        f"{path}.target_m",
        "target_m must be a finite length in metres greater than 0.",
    )
    if target <= 0.0:
        _fail("target_m must be a finite length in metres greater than 0.", f"{path}.target_m", {})
    axis = body.get("axis", "z")
    if axis not in _AXIS_INDEX:
        _fail("axis must be x, y, or z.", f"{path}.axis", {"valid": ["x", "y", "z"]})
    return {"kind": "girth", "target_m": target, "axis": axis}


def _parse_measurements(value, path: str) -> list[dict]:
    if not isinstance(value, list) or not value:
        _fail(
            "measurements must be a non-empty list of {girth: {target_m, axis}}.",
            path,
            {"valid_keys": list(_MEAS_KINDS)},
        )
    parsed = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(item, dict) or len(item) != 1:
            _fail(
                f"Each measurement needs exactly one of {list(_MEAS_KINDS)}.",
                item_path,
                {"valid_keys": list(_MEAS_KINDS)},
            )
        kind = next(iter(item))
        if kind not in _MEAS_KINDS:
            _fail(
                f"Unknown measurement {kind!r}. Valid keys: {list(_MEAS_KINDS)}.",
                f"{item_path}.{kind}",
                {"valid_keys": list(_MEAS_KINDS), "unknown": [kind]},
            )
        parsed.append(_parse_girth(item[kind], f"{item_path}.{kind}"))
    return parsed


def _girth_now(positions: np.ndarray, specs: list[dict], weights: np.ndarray) -> list[dict]:
    from .measure import girth_m

    measured = []
    for spec in specs:
        value = girth_m(positions, spec["axis"], weights)
        measured.append({
            "kind": "girth",
            "axis": spec["axis"],
            "value_m": float(value),
            "target_m": float(spec["target_m"]),
            "unit": "m",
        })
    return measured


def _measurement_loss(positions: np.ndarray, specs: list[dict], weights: np.ndarray) -> float:
    rows = _girth_now(positions, specs, weights)
    errors = [_relative_error(row["value_m"], row["target_m"]) for row in rows]
    return float(np.mean(errors))


def _measurement_proposal(positions: np.ndarray, specs: list[dict], weights: np.ndarray, path: str) -> np.ndarray:
    from .measure import girth_m

    current = np.array(positions, dtype=np.float64, copy=True)
    for index, spec in enumerate(specs):
        measured = girth_m(current, spec["axis"], weights)
        if measured <= 1e-18:
            _fail(
                "Girth is 0, so a radial scale cannot match target_m.",
                f"{path}.measurements[{index}].girth",
                {"girth_m": measured},
            )
        factor = spec["target_m"] / measured
        if abs(factor - 1.0) <= _AT_GOAL:
            continue
        free = [item for item in range(3) if item != _AXIS_INDEX[spec["axis"]]]
        current = _scale_masked(current, weights, factor, free)
    return current


def _radial_probe(positions: np.ndarray, axis: str, weights: np.ndarray) -> np.ndarray:
    free = [item for item in range(3) if item != _AXIS_INDEX[axis]]
    return _scale_masked(positions, weights, _PROBE_SCALE, free)


def _apply_measurements(spec: dict, positions: np.ndarray, weights: np.ndarray, path: str):
    _unknown(spec, _MEASUREMENT_KEYS, path)
    if "measurements" not in spec:
        _fail(
            "match_measurements requires measurements.",
            f"{path}.measurements",
            {"required": ["measurements"]},
        )
    specs = _parse_measurements(spec["measurements"], f"{path}.measurements")
    iterations = _iterations(spec, path)
    allow_worse = _allow_worse_loss(spec, path, "measurement loss")
    strength = _strength(spec, path)

    def loss_of(pts):
        return _measurement_loss(pts, specs, weights)

    def propose(pts):
        return _measurement_proposal(pts, specs, weights, path)

    def probe(pts):
        return _radial_probe(pts, specs[0]["axis"], weights)

    updated, warning, info = _run_goal(
        positions,
        weights,
        loss_of,
        propose,
        probe,
        iterations,
        allow_worse,
        strength,
        lambda loss: loss <= _REL_TOL,
        "measurement loss",
        "match_measurements",
        path,
    )
    info["measurements"] = _girth_now(updated, specs, weights)
    return updated, warning, info


def _volume_factor(current: float, target: float, path: str) -> float:
    if abs(current) < 1e-18:
        if abs(target) < 1e-18:
            return 1.0
        _fail(
            "Signed volume is 0, so a scale cannot match volume_m3.",
            f"{path}.volume_m3",
            {"volume_m3": current, "target_m3": target},
        )
    ratio = target / current
    if ratio == 0.0:
        return 0.0
    return float(np.copysign(abs(ratio) ** (1.0 / 3.0), ratio))


def _apply_volume(spec: dict, positions: np.ndarray, triangles: np.ndarray, weights: np.ndarray, path: str):
    from .mesh import signed_volume

    _unknown(spec, _VOLUME_KEYS, path)
    if "volume_m3" not in spec:
        _fail("match_volume requires volume_m3.", f"{path}.volume_m3", {"required": ["volume_m3"]})
    target = _finite_number(
        spec["volume_m3"],
        f"{path}.volume_m3",
        "volume_m3 must be a finite signed volume in cubic metres.",
    )
    iterations = _iterations(spec, path)
    allow_worse = _allow_worse_loss(spec, path, "volume loss")
    strength = _strength(spec, path)

    def volume_of(pts) -> float:
        return float(signed_volume(pts, triangles))

    def loss_of(pts) -> float:
        return _relative_error(volume_of(pts), target)

    def propose(pts):
        factor = _volume_factor(volume_of(pts), target, path)
        if abs(factor - 1.0) <= _AT_GOAL:
            return np.array(pts, dtype=np.float64, copy=True)
        return _scale_masked(pts, weights, factor, None)

    def probe(pts):
        return _scale_masked(pts, weights, _PROBE_SCALE, None)

    updated, warning, info = _run_goal(
        positions,
        weights,
        loss_of,
        propose,
        probe,
        iterations,
        allow_worse,
        strength,
        lambda loss: loss <= _REL_TOL,
        "volume loss",
        "match_volume",
        path,
    )
    info["volume_m3"] = volume_of(updated)
    return updated, warning, info


def _read_target(name, path: str):
    from .measure import _lookup
    from .mesh import from_object

    obj = _lookup(name, path)
    mesh = from_object(obj)
    if mesh.triangle_count == 0 or mesh.vertex_count == 0:
        _fail(
            "fit_mesh target needs a mesh with vertices and faces.",
            path,
            {"vertices": mesh.vertex_count, "triangles": mesh.triangle_count},
        )
    return mesh


def _solve_fit_mesh(
    positions: np.ndarray,
    triangles: np.ndarray,
    target_positions: np.ndarray,
    target_triangles: np.ndarray,
    weights: np.ndarray,
    iterations: int,
    allow_worse: bool,
    strength: float,
    path: str,
):
    """Move ``positions`` toward ``target_positions``. Loss is mean chamfer, metres."""
    target_positions = np.array(target_positions, dtype=np.float64, copy=True)

    def loss_of(pts) -> float:
        return chamfer_m(pts, triangles, target_positions, target_triangles)

    def propose(pts):
        if len(pts) == len(target_positions):
            goal = np.array(target_positions, dtype=np.float64, copy=True)
        else:
            goal = _closest_surface(pts, target_positions, target_triangles)
        held = weights <= 0.0
        if np.any(held):
            goal[held] = pts[held]
        return goal

    def probe(pts):
        span = pts.max(axis=0) - pts.min(axis=0) if len(pts) else np.zeros(3)
        distance = max(1e-4, 0.01 * float(np.linalg.norm(span)))
        slide = np.array(pts, dtype=np.float64, copy=True)
        if len(slide):
            slide[:, 0] = slide[:, 0] + distance
        return slide

    updated, warning, info = _run_goal(
        positions,
        weights,
        loss_of,
        propose,
        probe,
        iterations,
        allow_worse,
        strength,
        lambda loss: loss <= _CHAMFER_DONE,
        "chamfer loss",
        "fit_mesh",
        path,
    )
    info["chamfer_m"] = loss_of(updated)
    return updated, warning, info


def _apply_fit_mesh(spec: dict, positions: np.ndarray, triangles: np.ndarray, weights: np.ndarray, path: str):
    _unknown(spec, _MESH_KEYS, path)
    if "target" not in spec:
        _fail("fit_mesh requires target.", f"{path}.target", {"required": ["target"]})
    target_name = spec["target"]
    if not isinstance(target_name, str) or not target_name:
        _fail("target must be a mesh object name.", f"{path}.target", {})
    if len(triangles) == 0 or len(positions) == 0:
        _fail(
            "fit_mesh needs a mesh with vertices and faces.",
            path,
            {"vertices": int(len(positions)), "triangles": int(len(triangles))},
        )
    target = _read_target(target_name, f"{path}.target")
    return _solve_fit_mesh(
        positions,
        triangles,
        target.positions,
        target.triangles,
        weights,
        _iterations(spec, path),
        _allow_worse_loss(spec, path, "chamfer loss"),
        _strength(spec, path),
        path,
    )


def _closest_surface(points: np.ndarray, positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Closest point on ``triangles`` for each row of ``points``."""
    count = int(len(points))
    if count == 0 or len(triangles) == 0:
        return np.array(points, dtype=np.float64, copy=True)
    best = np.full((count,), np.inf, dtype=np.float64)
    chosen = np.array(points, dtype=np.float64, copy=True)
    for tri in triangles:
        a = positions[int(tri[0])]
        b = positions[int(tri[1])]
        c = positions[int(tri[2])]
        if float(np.linalg.norm(np.cross(b - a, c - a))) <= 1e-18:
            corners = (a, b, c)
            stacked = np.linalg.norm(points[:, None, :] - np.stack(corners)[None, :, :], axis=2)
            pick = np.argmin(stacked, axis=1)
            dist = stacked[np.arange(count), pick]
            better = dist < best
            if np.any(better):
                best[better] = dist[better]
                chosen[better] = np.stack(corners)[pick[better]]
            continue
        location = _closest_on_triangle(points, a, b, c)
        dist = np.linalg.norm(points - location, axis=1)
        better = dist < best
        best[better] = dist[better]
        chosen[better] = location[better]
    return chosen


def apply_goal(name: str, spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, obj, path: str):
    """Return ``(positions, warning, info)`` for one goal op.

    ``warning`` is ``{code: GOAL_WORSE, ...}`` when a step was refused, else None.
    ``info`` carries ``loss`` per attempted iteration and ``goal``. Weight 0
    vertices stay equal to ``positions``. Connectivity is not changed.
    """
    if not isinstance(spec, dict):
        _fail("Each op must be an object.", path, {})
    if name == "match_measurements":
        return _apply_measurements(spec, positions, weights, path)
    if name == "match_volume":
        if mesh is None:
            _fail("match_volume requires the mesh triangles.", path, {})
        return _apply_volume(spec, positions, mesh.triangles, weights, path)
    if name == "fit_mesh":
        if obj is None or mesh is None:
            _fail("fit_mesh requires the mesh object.", path, {})
        return _apply_fit_mesh(spec, positions, mesh.triangles, weights, path)
    _fail(f"Unknown goal op {name!r}.", f"{path}.op", {})
