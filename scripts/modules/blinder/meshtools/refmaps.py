# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_ref_maps``: color, direction, length, and density from reference images.

Samples land on visible mesh attributes (default prefix ``ref_``). They are not
wired into an exporter. ``to_groom`` is route (a): guide curves described as a
call to the existing ``blinder_groom_guides``. Route (b), attribute sockets on
``blinder_groom``, is T14 and is not added here.

A vertex is projected with the same world-to-pixel model as
``bpy_extras.object_utils.world_to_camera_view`` (top-left pixels) and
``reconstruct._project``. Image taps go through ``reference_project._sample``.
Rays for the direction lift go through ``pixel_probe._rays``. Direction is a
structure tensor at ``scale_px``, combined across views by doubled-angle
(outer-product) averaging. The sign comes from ``priors.direction_root``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from typing import Any

import numpy as np

DESCRIPTION = (
    "Sample color, density, length, direction, and confidence from reference images onto visible mesh attributes. "
    "The default prefix is ref_. The attributes are ref_color, ref_density, ref_length, ref_direction, "
    "ref_confidence, and ref_length_source. They are not exported. "
    "Vertices are projected with the camera's world-to-pixel model (the same one as world_to_camera_view) "
    "and tapped with the existing image sampler. "
    "Direction is a structure tensor at scale_px, lifted onto the tangent plane, and averaged across views "
    "with doubled-angle tensors. The sign comes from priors.direction_root. "
    "Length is a silhouette offset of the bare mesh, then a prior. Density is a coverage index with absolute false. "
    "textures and export need a UV map and return NO_UV when the mesh has none. "
    "to_groom builds guide curves from direction, length, and density and describes a blinder_groom_guides call. "
    "dry_run returns the guide count and that call and does not create curves or change a groom. "
    "It does not add density_attribute, length_attribute, or direction_attribute to blinder_groom. "
    "Errors are {ok: false, error: {code, message, path, details}}."
)

_KIND_MAPS = {
    "fur": ("color", "density", "length", "direction", "confidence"),
    "hair": ("color", "density", "length", "direction", "confidence"),
    "feathers": ("color", "direction", "length", "confidence"),
    "grass": ("color", "density", "confidence"),
    "scatter": ("color", "density", "confidence"),
    "albedo": ("color", "confidence"),
    "custom": ("color", "confidence"),
}
_LENGTH_DEFAULT = {
    "fur": 0.02,
    "hair": 0.08,
    "feathers": 0.04,
    "grass": 0.05,
    "scatter": 0.02,
    "albedo": 0.0,
    "custom": 0.02,
}
_MAPS = ("color", "density", "length", "direction", "confidence", "region_id")
_SOURCE_SILHOUETTE = 0
_SOURCE_DIFFUSED = 1
_SOURCE_PRIOR = 2
_SAMPLE_KEYS = (
    "object",
    "references",
    "kind",
    "maps",
    "region",
    "regions",
    "priors",
    "blend",
    "fill",
    "color",
    "direction",
    "density",
    "length",
    "attributes",
    "textures",
    "verify",
    "write",
    "dry_run",
    "device",
    "threads",
    "seed",
    "timeout_s",
    "request_id",
)
_REFERENCE_KEYS = ("image", "camera", "mask", "weight", "name", "white_balance", "exposure", "role")
_PRIOR_KEYS = ("length_m", "direction_root", "direction_field", "guides", "density_default")
_BLEND_KEYS = ("weight", "cos_pow", "min_cos", "edge_margin_px", "occlusion_bias_m", "stat", "seam")
_FILL_KEYS = ("low_confidence", "min_conf", "mirror", "diffusion_iters")
_COLOR_KEYS = ("space", "delight", "lightness_match", "palette", "target_color")
_DIRECTION_KEYS = ("scale_px", "min_coherence", "smooth_iters", "axial")
_DENSITY_KEYS = ("mode", "normalize")
_LENGTH_KEYS = ("mode", "reference_body", "max_m")
_ATTR_KEYS = ("prefix", "color", "density", "length", "direction", "confidence")
_TEXTURE_KEYS = ("resolution", "uv", "margin_px", "dir", "format")
_VERIFY_KEYS = ("reproject", "holdout", "renders", "fail_if")
_PROP = "blinder_ref_maps"


class RefMapError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}

    def as_dict(self, request_id=None) -> dict:
        return {
            "ok": False,
            "request_id": request_id,
            "committed": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "path": self.path,
                "details": self.details,
            },
        }


def _fail(code: str, message: str, path: str, details: dict | None = None) -> None:
    raise RefMapError(code, message, path, details)


def _keys(value, path: str, allowed: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        _fail("INVALID_PARAM", f"{path} must be an object.", path, {"valid_keys": list(allowed)})
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: {list(allowed)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(allowed), "unknown": unknown},
        )
    return value


def _number(value, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _fail("INVALID_PARAM", f"{path} must be a finite number.", path, {})
    return float(value)


def _vec3(value, path: str) -> np.ndarray:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail("INVALID_PARAM", f"{path} must be [x, y, z].", path, {})
    out = np.array([_number(item, f"{path}[{index}]") for index, item in enumerate(value)], dtype=np.float64)
    return out


def _srgb_from_linear(rgb: np.ndarray) -> np.ndarray:
    c = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * np.power(c, 1.0 / 2.4) - 0.055)


def _lab_from_linear(rgb: np.ndarray) -> np.ndarray:
    """CIE Lab (D65) from linear sRGB. ``rgb`` is (..., 3)."""
    matrix = np.array(
        [
            [0.4124564, 0.3575761, 0.1804375],
            [0.2126729, 0.7151522, 0.0721750],
            [0.0193339, 0.1191920, 0.9503041],
        ],
        dtype=np.float64,
    )
    xyz = np.asarray(rgb, dtype=np.float64) @ matrix.T
    white = np.array([0.95047, 1.0, 1.08883], dtype=np.float64)
    t = xyz / white
    delta = 6.0 / 29.0
    f = np.where(t > delta ** 3, np.cbrt(np.maximum(t, 0.0)), t / (3.0 * delta * delta) + 4.0 / 29.0)
    return np.stack((116.0 * f[..., 1] - 16.0, 500.0 * (f[..., 0] - f[..., 1]), 200.0 * (f[..., 1] - f[..., 2])), axis=-1)


def _delta_e(lab_a: np.ndarray, lab_b: np.ndarray) -> np.ndarray:
    return np.linalg.norm(np.asarray(lab_a) - np.asarray(lab_b), axis=-1)


def _hex_from_linear(rgb: np.ndarray) -> str:
    level = np.clip(np.rint(_srgb_from_linear(rgb) * 255.0), 0, 255).astype(int)
    return f"#{int(level[0]):02X}{int(level[1]):02X}{int(level[2]):02X}"


def _gaussian_kernel(sigma: float) -> np.ndarray:
    sigma = float(sigma)
    if sigma <= 1e-6:
        return np.ones(1, dtype=np.float64)
    radius = max(1, int(math.ceil(sigma * 3.0)))
    coord = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (coord / sigma) ** 2)
    kernel /= kernel.sum()
    return kernel


def _blur_axis(values: np.ndarray, kernel: np.ndarray, axis: int) -> np.ndarray:
    radius = (int(kernel.size) - 1) // 2
    arr = np.moveaxis(np.asarray(values, dtype=np.float64), axis, 0)
    if radius == 0:
        return np.moveaxis(arr, 0, axis)
    flat = arr.reshape(arr.shape[0], -1)
    padded = np.pad(flat, ((radius, radius), (0, 0)), mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, kernel.size, axis=0)
    blurred = windows @ kernel
    return np.moveaxis(blurred.reshape(arr.shape), 0, axis)


def _gaussian_blur(values: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    out = _blur_axis(values, kernel, 0)
    return _blur_axis(out, kernel, 1)


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    out = np.array(mask, dtype=bool, copy=True)
    for _ in range(max(0, int(radius))):
        grown = out.copy()
        grown[1:] |= out[:-1]
        grown[:-1] |= out[1:]
        grown[:, 1:] |= out[:, :-1]
        grown[:, :-1] |= out[:, 1:]
        grown[1:, 1:] |= out[:-1, :-1]
        grown[1:, :-1] |= out[:-1, 1:]
        grown[:-1, 1:] |= out[1:, :-1]
        grown[:-1, :-1] |= out[1:, 1:]
        out = grown
    return out


def _erode(mask: np.ndarray, radius: int) -> np.ndarray:
    if int(radius) <= 0:
        return np.array(mask, dtype=bool, copy=True)
    return np.array(mask, dtype=bool) & ~_dilate(~np.array(mask, dtype=bool), int(radius))


def structure_orientation(luma: np.ndarray, sigma: float, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Stripe direction ``(cos u, sin v)`` and coherence. ``v`` grows down the image.

    The structure tensor's major axis is the luminance gradient. Stripes run
    along the minor axis, a quarter turn from that gradient. Coherence is
    ``(λ1-λ2)/(λ1+λ2)`` and is zero on pixels eroded by ``sigma`` so the
    silhouette edge does not vote.
    """
    sigma = max(float(sigma), 0.5)
    kernel = _gaussian_kernel(sigma)
    mask = np.asarray(valid, dtype=bool)
    image = np.array(luma, dtype=np.float64, copy=True)
    fill = float(image[mask].mean()) if mask.any() else 0.0
    image = np.where(mask, image, fill)
    eroded = _erode(mask, max(1, int(math.ceil(sigma))))
    smooth = _gaussian_blur(image, kernel)
    gy, gx = np.gradient(smooth)
    jxx = _gaussian_blur(gx * gx, kernel)
    jxy = _gaussian_blur(gx * gy, kernel)
    jyy = _gaussian_blur(gy * gy, kernel)
    diff = jxx - jyy
    theta = 0.5 * np.arctan2(2.0 * jxy, diff)
    stripe = theta + (math.pi / 2.0)
    root = np.sqrt(np.maximum((0.5 * diff) ** 2 + jxy * jxy, 0.0))
    trace = jxx + jyy
    major = 0.5 * trace + root
    minor = 0.5 * trace - root
    coherence = (major - minor) / np.maximum(major + minor, 1e-8)
    coherence = np.where(eroded, np.clip(coherence, 0.0, 1.0), 0.0)
    return np.cos(stripe), np.sin(stripe), coherence


def average_tangent_field(tangents: np.ndarray, weights: np.ndarray, normals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Doubled-angle average of axial tangents.

    ``tangents`` is ``(V, K, 3)`` and ``weights`` is ``(V, K)``. ``t`` and
    ``-t`` add the same outer product, so opposite observations agree instead
    of cancelling. The result is an unsigned unit tangent and a coherence.
    """
    vectors = np.asarray(tangents, dtype=np.float64)
    weight = np.asarray(weights, dtype=np.float64)
    normal = np.asarray(normals, dtype=np.float64)
    nlen = np.linalg.norm(normal, axis=1, keepdims=True)
    unit = normal / np.maximum(nlen, 1e-12)
    helper = np.where(np.abs(unit[:, 2:3]) > 0.9, np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0]))
    e1 = np.cross(helper, unit)
    e1 /= np.maximum(np.linalg.norm(e1, axis=1, keepdims=True), 1e-12)
    e2 = np.cross(unit, e1)
    projected = vectors - np.sum(vectors * unit[:, None, :], axis=2, keepdims=True) * unit[:, None, :]
    length = np.linalg.norm(projected, axis=2, keepdims=True)
    usable = (length[..., 0] > 1e-8) & (weight > 0.0) & np.isfinite(weight)
    projected = projected / np.maximum(length, 1e-12)
    cosine = np.sum(projected * e1[:, None, :], axis=2)
    sine = np.sum(projected * e2[:, None, :], axis=2)
    used = np.where(usable, weight, 0.0)
    acc_xx = np.sum(used * cosine * cosine, axis=1)
    acc_xy = np.sum(used * cosine * sine, axis=1)
    acc_yy = np.sum(used * sine * sine, axis=1)
    diff = acc_xx - acc_yy
    root = np.sqrt(np.maximum((0.5 * diff) ** 2 + acc_xy * acc_xy, 0.0))
    trace = acc_xx + acc_yy
    major = 0.5 * trace + root
    minor = 0.5 * trace - root
    coherence = (major - minor) / np.maximum(major + minor, 1e-12)
    theta = 0.5 * np.arctan2(2.0 * acc_xy, diff)
    direction = np.cos(theta)[:, None] * e1 + np.sin(theta)[:, None] * e2
    has = np.sum(used, axis=1) > 0.0
    coherence = np.where(has, np.clip(coherence, 0.0, 1.0), 0.0)
    direction = np.where(has[:, None], direction, 0.0)
    dlen = np.linalg.norm(direction, axis=1, keepdims=True)
    direction = np.where(dlen > 1e-12, direction / np.maximum(dlen, 1e-12), 0.0)
    return direction, coherence


def projection_matrix(cam_from_world, frame, width: float, height: float, *, ortho: bool = False) -> np.ndarray:
    """3x4 world-to-pixel matrix matching ``world_to_camera_view``, top-left origin.

    ``frame`` is the first three corners from ``camera.view_frame``, in camera
    space. ``cam_from_world`` is the first three rows of the normalized
    camera-matrix inverse. Perspective pixels match ``reconstruct._project``.
    """
    linear = np.asarray(cam_from_world, dtype=np.float64)
    if linear.shape != (3, 4) or not np.isfinite(linear).all():
        _fail("CAMERA_NOT_CALIBRATED", "The camera matrix is not a finite 3x4.", "references", {})
    corners = [np.asarray(corner, dtype=np.float64) for corner in frame]
    if len(corners) < 3 or any(corner.shape != (3,) or not np.isfinite(corner).all() for corner in corners):
        _fail("CAMERA_NOT_CALIBRATED", "The camera frame is not three finite corners.", "references", {})
    width = float(width)
    height = float(height)
    if ortho:
        min_x, max_x = float(corners[2][0]), float(corners[1][0])
        min_y, max_y = float(corners[1][1]), float(corners[0][1])
        span_x = max_x - min_x
        span_y = max_y - min_y
        if span_x <= 1e-12 or span_y <= 1e-12:
            _fail("CAMERA_NOT_CALIBRATED", "The orthographic frame has no area.", "references", {})
        sx = width / span_x
        sy = height / span_y
        row0 = sx * linear[0]
        row0 = row0.copy()
        row0[3] -= sx * min_x
        row1 = -sy * linear[1]
        row1 = row1.copy()
        row1[3] += sy * max_y
        row2 = np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float64)
        return np.stack((row0, row1, row2), axis=0)
    depths = [-float(corner[2]) for corner in corners]
    if min(depths) <= 1e-12:
        _fail("CAMERA_NOT_CALIBRATED", "The camera frame is not in front of the camera.", "references", {})
    min_x = float(corners[2][0]) / depths[2]
    max_x = float(corners[1][0]) / depths[1]
    min_y = float(corners[1][1]) / depths[1]
    max_y = float(corners[0][1]) / depths[0]
    span_x = max_x - min_x
    span_y = max_y - min_y
    if span_x <= 1e-12 or span_y <= 1e-12:
        _fail("CAMERA_NOT_CALIBRATED", "The camera frame has no area.", "references", {})
    sx = width / span_x
    sy = height / span_y
    row0 = sx * linear[0] + (sx * min_x) * linear[2]
    row1 = -sy * linear[1] - (sy * max_y) * linear[2]
    row2 = -linear[2]
    matrix = np.stack((row0, row1, row2), axis=0)
    if not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix) < 3:
        _fail("CAMERA_NOT_CALIBRATED", "The camera projection is singular.", "references", {})
    return matrix


def focal_pixels(frame, width: float, height: float) -> tuple[float, float]:
    """Pixels per camera-space unit of slope, from the same frame corners."""
    corners = [np.asarray(corner, dtype=np.float64) for corner in frame]
    depths = [-float(corner[2]) for corner in corners]
    if min(depths) <= 1e-12:
        return float(width), float(height)
    span_x = float(corners[1][0]) / depths[1] - float(corners[2][0]) / depths[2]
    span_y = float(corners[0][1]) / depths[0] - float(corners[1][1]) / depths[1]
    if span_x <= 1e-12 or span_y <= 1e-12:
        return float(width), float(height)
    return float(width) / span_x, float(height) / span_y


def lift_from_rays(
    origins: np.ndarray,
    directions: np.ndarray,
    points: np.ndarray,
    normals: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Intersect each ray with the vertex tangent plane. ``origins`` is ``(2V, 3)``."""
    count = int(len(points))
    origin0, origin1 = origins[:count], origins[count:]
    dir0, dir1 = directions[:count], directions[count:]
    unit = normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)

    def hit(origin, direction):
        denom = np.sum(direction * unit, axis=1)
        safe = np.abs(denom) > 1e-8
        travel = np.zeros(count, dtype=np.float64)
        travel[safe] = np.sum((points[safe] - origin[safe]) * unit[safe], axis=1) / denom[safe]
        return origin + travel[:, None] * direction, safe

    hit0, ok0 = hit(origin0, dir0)
    hit1, ok1 = hit(origin1, dir1)
    tangent = hit1 - hit0
    tangent -= np.sum(tangent * unit, axis=1, keepdims=True) * unit
    length = np.linalg.norm(tangent, axis=1, keepdims=True)
    ok = ok0 & ok1 & (length[:, 0] > 1e-8)
    tangent = np.where(ok[:, None], tangent / np.maximum(length, 1e-12), 0.0)
    return tangent, ok


def _apply_project(points: np.ndarray, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Same divide as ``reconstruct._project``, so the self-check needs no Blender."""
    projected = np.asarray(points, dtype=np.float64) @ matrix[:, :3].T + matrix[:, 3]
    depth = projected[:, 2]
    pixels = projected[:, :2] / np.where(depth > 0.0, depth, 1.0)[:, None]
    return pixels, depth > 0.0


def _axis_from_bbox(low: np.ndarray, high: np.ndarray, sign: float) -> np.ndarray:
    extents = np.asarray(high, dtype=np.float64) - np.asarray(low, dtype=np.float64)
    axis = int(np.argmax(extents)) if extents.size else 2
    direction = np.zeros(3, dtype=np.float64)
    direction[axis] = sign
    return direction


def _flow_targets(root, positions: np.ndarray, low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """Per-vertex vector the fur should point along, before the tangent projection."""
    count = len(positions)
    if isinstance(root, str):
        key = root.strip().lower()
        if key == "up":
            return np.tile(np.array([0.0, 0.0, 1.0]), (count, 1))
        if key == "down":
            return np.tile(np.array([0.0, 0.0, -1.0]), (count, 1))
        if key == "+axis":
            return np.tile(_axis_from_bbox(low, high, 1.0), (count, 1))
        if key == "-axis":
            return np.tile(_axis_from_bbox(low, high, -1.0), (count, 1))
        _fail(
            "INVALID_PARAM",
            "direction_root must be up, down, +axis, -axis, a point, or a region.",
            "priors.direction_root",
            {"valid_values": ["up", "down", "+axis", "-axis"]},
        )
    if isinstance(root, (list, tuple)) and len(root) == 3 and not isinstance(root[0], (list, tuple, dict)):
        point = _vec3(root, "priors.direction_root")
        return positions - point
    return positions - positions.mean(axis=0)


def _sign_tangents(direction: np.ndarray, flow: np.ndarray, normals: np.ndarray) -> tuple[np.ndarray, int]:
    unit = normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    tangent_flow = flow - np.sum(flow * unit, axis=1, keepdims=True) * unit
    signed = direction.copy()
    dots = np.sum(signed * tangent_flow, axis=1)
    present = np.linalg.norm(signed, axis=1) > 1e-8
    flow_ok = np.linalg.norm(tangent_flow, axis=1) > 1e-8
    flip = present & flow_ok & (dots < 0.0)
    signed[flip] *= -1.0
    return signed, int(flip.sum())


def _neighbor_smooth(values: np.ndarray, adjacency, iters: int, mask: np.ndarray | None = None) -> np.ndarray:
    out = np.array(values, dtype=np.float64, copy=True)
    if iters <= 0:
        return out
    for _ in range(int(iters)):
        nxt = out.copy()
        for index, pairs in enumerate(adjacency):
            if mask is not None and not mask[index]:
                continue
            if not pairs:
                continue
            acc = out[index].astype(np.float64) * 0.0
            weight = 0.0
            for neighbor, length in pairs:
                edge = max(float(length), 1e-8)
                acc = acc + out[int(neighbor)] / edge
                weight += 1.0 / edge
            if weight > 0.0:
                nxt[index] = acc / weight
        out = nxt
    return out


def _diffuse_fixed(values: np.ndarray, adjacency, fixed: np.ndarray, iters: int) -> np.ndarray:
    """Jacobi fill. Vertices in ``fixed`` stay put."""
    out = np.array(values, dtype=np.float64, copy=True)
    if iters <= 0 or not np.any(~fixed):
        return out
    for _ in range(int(iters)):
        nxt = out.copy()
        for index, pairs in enumerate(adjacency):
            if fixed[index] or not pairs:
                continue
            acc = np.zeros(out.shape[1:], dtype=np.float64) if out.ndim > 1 else 0.0
            count = 0
            for neighbor, _length in pairs:
                acc = acc + out[int(neighbor)]
                count += 1
            if count:
                nxt[index] = acc / count
        out = nxt
    return out


# --- Blender-facing helpers -------------------------------------------------


def _fresh_world_matrix(obj):
    """matrix_world stays the identity until the view layer evaluates the object.

    Location and rotation written on a newly linked object are not in that
    cache, so a camera placed at z=4 still reports translation zero. An object
    with no parent is composed from its channels. A parent needs one update.
    """
    if obj.parent is None:
        from mathutils import Matrix

        obj.matrix_world = Matrix.LocRotScale(obj.location, obj.rotation_euler, obj.scale)
        return obj.matrix_world
    import blinder

    blinder.context.view_layer.update()
    return obj.matrix_world


def _camera_rows(camera) -> np.ndarray:
    matrix = np.array(_fresh_world_matrix(camera).normalized().inverted(), dtype=np.float64)
    return matrix[:3, :]


def project_world(camera, world_points, width: int, height: int):
    """Project world points to top-left pixels through ``reconstruct._project``.

    The 3x4 is built from ``camera.view_frame`` at ``width`` x ``height``, which
    is the frame ``world_to_camera_view`` uses. Returns pixels, a front mask,
    the matrix, and ``(fx, fy)`` in pixels.
    """
    from ..reconstruct import _project

    points = np.asarray(world_points, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        _fail("INVALID_PARAM", "world points must be Nx3.", "object", {})
    rows = _camera_rows(camera)
    with _render_resolution(width, height) as scene:
        frame = [np.array(corner, dtype=np.float64) for corner in camera.data.view_frame(scene=scene)[:3]]
        ortho = str(camera.data.type) == "ORTHO"
        matrix = projection_matrix(rows, frame, width, height, ortho=ortho)
        fx, fy = focal_pixels(frame, width, height)
    if ortho:
        projected = points @ matrix[:, :3].T + matrix[:, 3]
        cam = points @ rows[:, :3].T + rows[:, 3]
        front = (-cam[:, 2]) > 1e-8
        return projected[:, :2], front, matrix, (fx, fy)
    pixels, front = _project(points, matrix)
    return pixels, front, matrix, (fx, fy)


def _render_resolution(width: int, height: int):
    import contextlib

    import blinder

    @contextlib.contextmanager
    def _guard():
        scene = blinder.context.scene
        render = scene.render
        saved = (
            render.resolution_x,
            render.resolution_y,
            render.resolution_percentage,
            render.pixel_aspect_x,
            render.pixel_aspect_y,
        )
        render.resolution_x = int(width)
        render.resolution_y = int(height)
        render.resolution_percentage = 100
        render.pixel_aspect_x = 1.0
        render.pixel_aspect_y = 1.0
        try:
            yield scene
        finally:
            (
                render.resolution_x,
                render.resolution_y,
                render.resolution_percentage,
                render.pixel_aspect_x,
                render.pixel_aspect_y,
            ) = saved

    return _guard()


def _mesh_object(name: str, path: str):
    from .. import api

    try:
        obj = api.get_object(name)
    except (KeyError, TypeError) as exc:
        _fail("INVALID_PARAM", str(exc), path, {})
    try:
        api._require_mesh(obj)
    except TypeError as exc:
        _fail("INVALID_PARAM", str(exc), path, {})
    return obj


def _world_positions(obj) -> np.ndarray:
    mesh = obj.data
    count = len(mesh.vertices)
    local = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", local.ravel())
    linear = np.array(_fresh_world_matrix(obj), dtype=np.float64)
    return local @ linear[:3, :3].T + linear[:3, 3]


def _world_normals(obj) -> np.ndarray:
    mesh = obj.data
    count = len(mesh.vertices)
    local = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("normal", local.ravel())
    linear = np.array(_fresh_world_matrix(obj), dtype=np.float64)[:3, :3]
    try:
        transformed = local @ np.linalg.inv(linear)
    except np.linalg.LinAlgError:
        transformed = local
    length = np.linalg.norm(transformed, axis=1, keepdims=True)
    fallback = np.zeros_like(transformed)
    fallback[:, 2] = 1.0
    return np.where(length > 1e-12, transformed / np.maximum(length, 1e-12), fallback)


def _triangles(obj) -> np.ndarray:
    mesh = obj.data
    mesh.calc_loop_triangles()
    count = len(mesh.loop_triangles)
    if count == 0:
        return np.zeros((0, 3), dtype=np.int32)
    raw = np.empty(count * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", raw)
    return raw.reshape(-1, 3)


def _uv_layer(mesh, name: str | None):
    if name:
        layer = mesh.uv_layers.get(name)
        if layer is None:
            _fail("NO_UV", f"UV map {name!r} is not on the mesh.", "textures.uv", {"uv": name})
        return layer
    layer = mesh.uv_layers.active
    if layer is None and len(mesh.uv_layers):
        layer = mesh.uv_layers[0]
    return layer


def _active_uv_name(mesh) -> str | None:
    layer = mesh.uv_layers.active
    if layer is None and len(mesh.uv_layers):
        layer = mesh.uv_layers[0]
    return None if layer is None else layer.name


def _hash_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def _load_view_image(path: str):
    """Linear RGB, top-left, plus an alpha mask. Uses ``render._load_rgba``."""
    from ..render import _load_rgba

    try:
        raw = _load_rgba(path, linear=True)[::-1]
    except (OSError, ValueError, FileNotFoundError) as exc:
        _fail("INVALID_PARAM", f"Could not read reference image {path!r}: {exc}", "references.image", {"image": path})
    rgb = np.asarray(raw[..., :3], dtype=np.float64)
    alpha = np.asarray(raw[..., 3], dtype=np.float64)
    if float(alpha.min()) < 0.99:
        valid = alpha >= 0.5
    else:
        valid = np.ones(alpha.shape, dtype=bool)
    return rgb, valid


def _apply_mask(valid: np.ndarray, mask_path: str) -> np.ndarray:
    from ..render import _load_rgba

    try:
        mask = _load_rgba(mask_path, linear=False)[::-1]
    except (OSError, ValueError, FileNotFoundError) as exc:
        _fail("INVALID_PARAM", f"Could not read mask {mask_path!r}: {exc}", "references.mask", {"mask": mask_path})
    if mask.shape[:2] != valid.shape:
        _fail(
            "INVALID_PARAM",
            "The mask and the reference image must be the same size.",
            "references.mask",
            {"mask": list(mask.shape[:2]), "image": list(valid.shape)},
        )
    if float(mask[..., 3].min()) < 0.99:
        keep = mask[..., 3] >= 0.5
    else:
        keep = mask[..., :3].mean(axis=2) >= 0.5
    return valid & keep


def _exposure_and_balance(rgb: np.ndarray, spec: dict, path: str) -> np.ndarray:
    out = rgb
    if "exposure" in spec:
        out = out * (2.0 ** _number(spec["exposure"], path + ".exposure"))
    balance = spec.get("white_balance")
    if balance is None:
        return out
    balance = _keys(balance, path + ".white_balance", ("patch", "target"))
    patch = balance.get("patch")
    if not isinstance(patch, (list, tuple)) or len(patch) != 4:
        _fail("INVALID_PARAM", "white_balance.patch must be [x, y, w, h].", path + ".white_balance.patch", {})
    x, y, w, h = (int(round(_number(item, path + ".white_balance.patch"))) for item in patch)
    height, width = out.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(width, x + max(w, 1)), min(height, y + max(h, 1))
    if x1 <= x0 or y1 <= y0:
        _fail("INVALID_PARAM", "white_balance.patch is outside the image.", path + ".white_balance.patch", {})
    mean = out[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)
    if "target" in balance:
        target = np.array(balance["target"], dtype=np.float64)
        if target.shape != (3,):
            _fail("INVALID_PARAM", "white_balance.target must be [r, g, b].", path + ".white_balance.target", {})
    else:
        target = np.full(3, float(np.mean(mean)))
    scale = target / np.maximum(mean, 1e-4)
    return out * scale


def _delight(rgb: np.ndarray, valid: np.ndarray, mode: str) -> tuple[np.ndarray, str]:
    if mode in (None, "none"):
        return rgb, "none"
    if mode == "shading_from_render":
        return rgb, "none"
    if mode != "low_freq_ratio":
        _fail("INVALID_PARAM", "color.delight must be none, low_freq_ratio, or shading_from_render.", "color.delight", {})
    luma = rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722
    kernel = _gaussian_kernel(max(rgb.shape[0], rgb.shape[1]) / 32.0)
    low = _gaussian_blur(luma, kernel)
    if valid.any():
        target = float(luma[valid].mean())
    else:
        target = 1.0
    ratio = np.maximum(low, 1e-3)
    corrected = rgb * (target / ratio)[..., None]
    return np.clip(corrected, 0.0, None), "approximate"


def _sample_bilinear(rgb: np.ndarray, valid: np.ndarray, pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    from ..reference_project import _sample

    color, keep = _sample(np.asarray(rgb, dtype=np.float64), np.asarray(valid, dtype=bool), np.asarray(pixels, dtype=np.float64))
    return np.asarray(color, dtype=np.float64), np.asarray(keep, dtype=bool)


def _footprint_average(rgb, valid, pixels, radius: int) -> tuple[np.ndarray, np.ndarray]:
    """Average bilinear taps on a small grid. The tap is ``reference_project._sample``."""
    radius = int(radius)
    if radius <= 0:
        return _sample_bilinear(rgb, valid, pixels)
    offsets = [(dx, dy) for dy in range(-radius, radius + 1) for dx in range(-radius, radius + 1)]
    acc = np.zeros((len(pixels), 3), dtype=np.float64)
    weight = np.zeros(len(pixels), dtype=np.float64)
    for dx, dy in offsets:
        shifted = pixels + np.array([dx, dy], dtype=np.float64)
        color, keep = _sample_bilinear(rgb, valid, shifted)
        acc[keep] += color[keep]
        weight[keep] += 1.0
    ok = weight > 0.0
    acc[ok] /= weight[ok, None]
    return acc, ok


def _visibility(obj, world: np.ndarray, origin: np.ndarray, bias_m: float) -> np.ndarray:
    from mathutils.bvhtree import BVHTree

    from ..pixel_probe import _world_triangles

    import blinder

    graph = blinder.context.evaluated_depsgraph_get()
    points, faces = _world_triangles(obj.evaluated_get(graph))
    if len(faces) == 0:
        return np.ones(len(world), dtype=bool)
    tree = BVHTree.FromPolygons(np.asarray(points), np.asarray(faces), all_triangles=True)
    visible = np.zeros(len(world), dtype=bool)
    start = np.asarray(origin, dtype=np.float64)
    for index, point in enumerate(world):
        delta = point - start
        dist = float(np.linalg.norm(delta))
        if dist < 1e-8:
            continue
        hit = tree.ray_cast(start.tolist(), (delta / dist).tolist())
        if hit[0] is None or hit[3] is None:
            continue
        depth = float(hit[3])
        tol = max(1e-4, dist * 1e-3, float(bias_m))
        visible[index] = abs(depth - dist) <= tol
    return visible


def _edge_reject(valid: np.ndarray, pixels: np.ndarray, margin: int) -> np.ndarray:
    if margin <= 0:
        return np.ones(len(pixels), dtype=bool)
    near = _dilate(~np.asarray(valid, dtype=bool), int(margin))
    col = np.clip(np.floor(pixels[:, 0]).astype(int), 0, valid.shape[1] - 1)
    row = np.clip(np.floor(pixels[:, 1]).astype(int), 0, valid.shape[0] - 1)
    return ~near[row, col]


def _raster_body(pixels: np.ndarray, front: np.ndarray, triangles: np.ndarray, height: int, width: int) -> np.ndarray:
    from ..reconstruct import _rasterize

    if len(triangles) == 0:
        return np.zeros((height, width), dtype=bool)
    ok = front[triangles].all(axis=1)
    if not np.any(ok):
        return np.zeros((height, width), dtype=bool)
    spans = np.zeros((height, width + 1), dtype=np.int32)
    _rasterize(spans, np.asarray(pixels, dtype=np.float64)[triangles[ok]])
    return np.cumsum(spans[:, :-1], axis=1) > 0


def _weighted_mean(stack: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """Weighted mean over views. ``stack`` is ``(K, V)`` or ``(K, V, C)``."""
    total = np.maximum(weight.sum(axis=0), 1e-12)
    if stack.ndim == weight.ndim:
        return np.sum(stack * weight, axis=0) / total
    acc = np.zeros(stack.shape[1:], dtype=np.float64)
    for channel in range(stack.shape[-1]):
        acc[..., channel] = np.sum(stack[..., channel] * weight, axis=0) / total
    return acc


def _stat_combine(samples: list[np.ndarray], weights: list[np.ndarray], stat: str) -> np.ndarray:
    stack = np.stack(samples, axis=0)
    weight = np.stack(weights, axis=0)
    if stat == "median":
        mask = weight[..., None] > 0.0 if stack.ndim == weight.ndim + 1 else weight > 0.0
        masked = np.where(mask, stack, np.nan)
        with np.errstate(all="ignore"):
            median = np.nanmedian(masked, axis=0)
        missing = ~np.isfinite(median)
        median = np.where(missing, _weighted_mean(stack, weight), median)
        return np.nan_to_num(median, nan=0.0)
    if stat == "trimmed_mean":
        # Drop the lightest and darkest view when at least three contribute.
        order_key = stack if stack.ndim == weight.ndim else stack[..., 0]
        order = np.argsort(order_key, axis=0)
        keep = weight.copy()
        counts = (weight > 0.0).sum(axis=0)
        if stack.shape[0] >= 3:
            low = order[0]
            high = order[-1]
            idx = np.arange(stack.shape[1])
            enough = counts >= 3
            keep[low[enough], idx[enough]] = 0.0
            keep[high[enough], idx[enough]] = 0.0
        return _weighted_mean(stack, keep)
    return _weighted_mean(stack, weight)


def _attribute_names(spec: dict | None) -> dict[str, str]:
    spec = spec or {}
    prefix = spec.get("prefix", "ref_")
    if not isinstance(prefix, str) or prefix == "" or prefix.startswith(".") or "\x00" in prefix:
        _fail("INVALID_PARAM", "attributes.prefix must be a visible non-empty string.", "attributes.prefix", {})
    names = {
        "color": prefix + "color",
        "density": prefix + "density",
        "length": prefix + "length",
        "direction": prefix + "direction",
        "confidence": prefix + "confidence",
        "length_source": prefix + "length_source",
        "region_id": prefix + "region",
    }
    for key in ("color", "density", "length", "direction", "confidence"):
        if key in spec and spec[key] is not None:
            custom = spec[key]
            if not isinstance(custom, str) or custom == "" or custom.startswith(".") or "\x00" in custom:
                _fail("INVALID_PARAM", f"attributes.{key} must be a visible attribute name.", f"attributes.{key}", {})
            names[key] = custom
    for name in names.values():
        if len(name.encode("utf-8")) > 63:
            _fail("INVALID_PARAM", f"Attribute name {name!r} is longer than 63 bytes.", "attributes", {"name": name})
    return names


def _write_color(mesh, name: str, rgb: np.ndarray) -> None:
    existing = mesh.color_attributes.get(name)
    if existing is not None:
        mesh.color_attributes.remove(existing)
    layer = mesh.color_attributes.new(name, "FLOAT_COLOR", "POINT")
    count = len(mesh.vertices)
    data = np.ones((count, 4), dtype=np.float32)
    data[:, :3] = np.asarray(rgb, dtype=np.float32)
    layer.data.foreach_set("color", np.ascontiguousarray(data).ravel())
    try:
        mesh.color_attributes.active_color = layer
    except (AttributeError, TypeError):
        pass


def _write_float(mesh, name: str, values: np.ndarray) -> None:
    existing = mesh.attributes.get(name)
    if existing is not None:
        mesh.attributes.remove(existing)
    attr = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
    if len(values):
        attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.float32).ravel())


def _write_vector(mesh, name: str, values: np.ndarray) -> None:
    existing = mesh.attributes.get(name)
    if existing is not None:
        mesh.attributes.remove(existing)
    attr = mesh.attributes.new(name=name, type="FLOAT_VECTOR", domain="POINT")
    if len(values):
        attr.data.foreach_set("vector", np.ascontiguousarray(values, dtype=np.float32).ravel())


def _write_int(mesh, name: str, values: np.ndarray) -> None:
    existing = mesh.attributes.get(name)
    if existing is not None:
        mesh.attributes.remove(existing)
    attr = mesh.attributes.new(name=name, type="INT", domain="POINT")
    if len(values):
        attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.int32).ravel())


def _read_color(mesh, name: str) -> np.ndarray | None:
    layer = mesh.color_attributes.get(name)
    if layer is None or len(layer.data) != len(mesh.vertices):
        return None
    data = np.empty((len(mesh.vertices), 4), dtype=np.float32)
    layer.data.foreach_get("color", data.ravel())
    return data[:, :3].astype(np.float64)


def _read_float(mesh, name: str) -> np.ndarray | None:
    attr = mesh.attributes.get(name)
    if attr is None or attr.data_type != "FLOAT" or len(attr.data) != len(mesh.vertices):
        return None
    data = np.empty(len(mesh.vertices), dtype=np.float32)
    attr.data.foreach_get("value", data)
    return data.astype(np.float64)


def _read_vector(mesh, name: str) -> np.ndarray | None:
    attr = mesh.attributes.get(name)
    if attr is None or attr.data_type != "FLOAT_VECTOR" or len(attr.data) != len(mesh.vertices):
        return None
    data = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    attr.data.foreach_get("vector", data.ravel())
    return data.astype(np.float64)


def _read_int(mesh, name: str) -> np.ndarray | None:
    attr = mesh.attributes.get(name)
    if attr is None or attr.data_type != "INT" or len(attr.data) != len(mesh.vertices):
        return None
    data = np.empty(len(mesh.vertices), dtype=np.int32)
    attr.data.foreach_get("value", data)
    return data.astype(np.int32)


def _range_of(values: np.ndarray) -> list[float]:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return [0.0, 0.0]
    return [float(finite.min()), float(finite.max())]


def _undo(label: str) -> bool:
    import blinder

    try:
        blinder.ops.ed.undo_push(message=str(label)[:63])
    except (RuntimeError, AttributeError, TypeError):
        return False
    return True


def _store_provenance(mesh, payload: dict) -> None:
    mesh[_PROP] = json.dumps(payload, separators=(",", ":"))


def _read_provenance(mesh) -> dict | None:
    if _PROP not in mesh.keys():
        return None
    raw = mesh[_PROP]
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _revision(world: np.ndarray) -> str:
    rounded = np.round(np.asarray(world, dtype=np.float64), 6)
    return hashlib.sha256(np.ascontiguousarray(rounded).tobytes()).hexdigest()[:16]


def _region_weights(obj, mesh_arrays, region, path: str) -> np.ndarray:
    from ..sculpt.regions import InputError, evaluate

    try:
        return np.asarray(evaluate(region, mesh_arrays, obj, mesh_arrays.diagonal_m, path), dtype=np.float64)
    except InputError as exc:
        _fail(exc.code, exc.message, exc.path, exc.details)


def _kmeans_palette(rgb: np.ndarray, weights: np.ndarray, k: int, seed: int) -> list[dict]:
    chosen = np.asarray(rgb, dtype=np.float64)
    mass = np.asarray(weights, dtype=np.float64)
    keep = (mass > 0.0) & np.isfinite(chosen).all(axis=1)
    chosen = chosen[keep]
    mass = mass[keep]
    if len(chosen) == 0:
        return []
    k = max(1, min(int(k), len(chosen)))
    rng = np.random.default_rng(int(seed))
    centers = chosen[rng.choice(len(chosen), size=k, replace=False)].copy()
    labels = np.zeros(len(chosen), dtype=np.int32)
    for _ in range(8):
        dist = np.linalg.norm(chosen[:, None, :] - centers[None, :, :], axis=2)
        labels = np.argmin(dist, axis=1)
        for index in range(k):
            group = labels == index
            if np.any(group):
                centers[index] = np.average(chosen[group], axis=0, weights=np.maximum(mass[group], 1e-8))
    total = float(mass.sum())
    palette = []
    for index in range(k):
        group = labels == index
        frac = float(mass[group].sum() / total) if total > 0.0 else 0.0
        palette.append({"hex": _hex_from_linear(centers[index]), "frac": frac})
    palette.sort(key=lambda item: -item["frac"])
    return palette


def _resolution_pair(value, path: str) -> tuple[int, int]:
    if isinstance(value, bool):
        _fail("INVALID_PARAM", f"{path} must be a size or [width, height].", path, {})
    if isinstance(value, int):
        if value < 2:
            _fail("INVALID_PARAM", f"{path} must be at least 2.", path, {})
        return value, value
    if isinstance(value, (list, tuple)) and len(value) == 2:
        width = int(_number(value[0], path + "[0]"))
        height = int(_number(value[1], path + "[1]"))
        if width < 2 or height < 2:
            _fail("INVALID_PARAM", f"{path} must be at least 2 on each side.", path, {})
        return width, height
    _fail("INVALID_PARAM", f"{path} must be a size or [width, height].", path, {})
    return 0, 0


def _raster_attributes(obj, arrays: dict[str, np.ndarray], width: int, height: int, uv_name: str | None, margin: int) -> dict[str, np.ndarray]:
    mesh = obj.data
    layer = _uv_layer(mesh, uv_name)
    if layer is None:
        _fail("NO_UV", "textures and export need a UV map. Run blinder_uv or blinder_uv_pipeline.", "textures", {})
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loops)
    uvs = np.empty((len(mesh.loops), 2), dtype=np.float32)
    layer.data.foreach_get("uv", uvs.ravel())
    mesh.calc_loop_triangles()
    raw_loops = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("loops", raw_loops.ravel())
    images = {key: np.zeros((height, width) + values.shape[1:], dtype=np.float64) for key, values in arrays.items()}
    covered = np.zeros((height, width), dtype=bool)
    for tri_loops in raw_loops:
        corners = uvs[tri_loops] * np.array([width, height], dtype=np.float64)
        verts = loops[tri_loops]
        area = (corners[1, 0] - corners[0, 0]) * (corners[2, 1] - corners[0, 1]) - (corners[2, 0] - corners[0, 0]) * (
            corners[1, 1] - corners[0, 1]
        )
        if abs(float(area)) < 1e-8:
            continue
        left = max(int(np.floor(corners[:, 0].min())), 0)
        right = min(int(np.ceil(corners[:, 0].max())), width)
        bottom = max(int(np.floor(corners[:, 1].min())), 0)
        top = min(int(np.ceil(corners[:, 1].max())), height)
        if right <= left or top <= bottom:
            continue
        xs = np.arange(left, right) + 0.5
        ys = np.arange(bottom, top) + 0.5
        grid_x, grid_y = np.meshgrid(xs, ys)
        p0, p1, p2 = corners
        def edge(a, b, px, py):
            return (py - a[1]) * (b[0] - a[0]) - (px - a[0]) * (b[1] - a[1])
        w0 = edge(p1, p2, grid_x, grid_y) / area
        w1 = edge(p2, p0, grid_x, grid_y) / area
        w2 = edge(p0, p1, grid_x, grid_y) / area
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not np.any(inside):
            continue
        rows, cols = np.nonzero(inside)
        rows = rows + bottom
        cols = cols + left
        bary = np.stack((w0[inside], w1[inside], w2[inside]), axis=1)
        covered[rows, cols] = True
        for key, values in arrays.items():
            sample = bary @ values[verts]
            images[key][rows, cols] = sample
    if margin > 0 and covered.any():
        grown = covered.copy()
        for _ in range(int(margin)):
            nxt = grown.copy()
            nxt[1:] |= grown[:-1]
            nxt[:-1] |= grown[1:]
            nxt[:, 1:] |= grown[:, :-1]
            nxt[:, :-1] |= grown[:, 1:]
            new = nxt & ~grown
            for key, image in images.items():
                acc = image.copy()
                count = grown.astype(np.float64)
                for shift_y, shift_x in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    src = np.zeros_like(image)
                    src_c = np.zeros_like(count)
                    ys = slice(max(0, shift_y), image.shape[0] + min(0, shift_y))
                    xs = slice(max(0, shift_x), image.shape[1] + min(0, shift_x))
                    oy = slice(max(0, -shift_y), image.shape[0] + min(0, -shift_y))
                    ox = slice(max(0, -shift_x), image.shape[1] + min(0, -shift_x))
                    src[ys, xs] = image[oy, ox]
                    src_c[ys, xs] = count[oy, ox]
                    acc = acc + src
                    count = count + src_c
                fill = count > 0
                image[new & fill] = acc[new & fill] / np.maximum(count[new & fill], 1.0)[..., None] if image.ndim == 3 else acc[new & fill] / np.maximum(count[new & fill], 1.0)
            grown = nxt
    return images


def _write_image(path: str, values: np.ndarray, fmt: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    if fmt == "png":
        from ..textures import _write_png

        data = np.asarray(values, dtype=np.float64)
        if data.ndim == 2:
            _write_png(path, np.clip(data, 0.0, 1.0), depth=8, srgb=False)
        else:
            rgb = data[..., :3]
            _write_png(path, np.clip(rgb, 0.0, 1.0), depth=8, srgb=True)
        return
    if fmt == "exr":
        import blinder

        data = np.asarray(values, dtype=np.float64)
        if data.ndim == 2:
            data = np.repeat(data[..., None], 3, axis=2)
        height, width = data.shape[:2]
        image = blinder.data.images.new("__ref_maps_exr", width, height, alpha=False, float_buffer=True)
        try:
            rgba = np.ones((height, width, 4), dtype=np.float32)
            rgba[..., :3] = np.clip(data[..., :3], 0.0, None).astype(np.float32)
            image.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).ravel())
            image.filepath_raw = os.path.abspath(path)
            image.file_format = "OPEN_EXR"
            image.save()
        finally:
            blinder.data.images.remove(image)
        return
    _fail("INVALID_PARAM", "format must be png or exr.", "textures.format", {})


def _bake_textures(obj, names: dict, arrays: dict[str, np.ndarray], textures: dict, limits: list) -> list[dict]:
    textures = _keys(textures, "textures", _TEXTURE_KEYS)
    if "resolution" not in textures:
        _fail("INVALID_PARAM", "textures.resolution is required.", "textures.resolution", {})
    width, height = _resolution_pair(textures["resolution"], "textures.resolution")
    directory = textures.get("dir")
    if not isinstance(directory, str) or not directory:
        _fail("INVALID_PARAM", "textures.dir must be a directory path.", "textures.dir", {})
    fmt = str(textures.get("format", "png"))
    if fmt not in ("png", "exr"):
        _fail("INVALID_PARAM", "textures.format must be png or exr.", "textures.format", {})
    margin = int(textures.get("margin_px", 0) or 0)
    if _uv_layer(obj.data, textures.get("uv")) is None:
        _fail("NO_UV", "textures need a UV map. Run blinder_uv or blinder_uv_pipeline.", "textures", {})
    baked = _raster_attributes(obj, arrays, width, height, textures.get("uv"), margin)
    written = []
    for key, image in baked.items():
        filename = f"{names.get(key, key)}.{fmt}"
        path = os.path.join(directory, filename)
        _write_image(path, image, fmt)
        written.append({"name": names.get(key, key), "path": os.path.abspath(path), "w": width, "h": height})
    if textures.get("uv") and textures["uv"] != _active_uv_name(obj.data):
        limits.append(f"baked UV map {textures['uv']}")
    return written


def _length_prior(priors: dict, kind: str) -> tuple[float, float, float]:
    spec = priors.get("length_m") or {}
    if spec:
        spec = _keys(spec, "priors.length_m", ("min", "max", "default"))
    default = float(spec["default"]) if "default" in spec else _LENGTH_DEFAULT.get(kind, 0.02)
    low = float(spec["min"]) if "min" in spec else 0.0
    high = float(spec["max"]) if "max" in spec else max(default * 4.0, default)
    return low, high, default


def _silhouette_length(view, world, normals, front_cos, priors_default: float, max_m: float | None) -> tuple[np.ndarray, np.ndarray]:
    """Outline offset in metres. Interior vertices stay at the prior and are not marked silhouette."""
    count = len(world)
    length = np.full(count, priors_default, dtype=np.float64)
    source = np.full(count, _SOURCE_PRIOR, dtype=np.int32)
    pixels = view["pixels"]
    front = view["front"]
    valid = view["valid"]
    fx = max(float(view["fx"]), 1.0)
    origin = view["origin"]
    depth = np.linalg.norm(world - origin, axis=1)
    grazing = np.sqrt(np.clip(1.0 - np.clip(front_cos, 0.0, 1.0) ** 2, 0.0, 1.0))
    body = view.get("body")
    if body is None:
        return length, source
    boundary = body & _dilate(~body, 1)
    for index in range(count):
        if not front[index]:
            continue
        col = int(np.clip(np.floor(pixels[index, 0]), 0, valid.shape[1] - 1))
        row = int(np.clip(np.floor(pixels[index, 1]), 0, valid.shape[0] - 1))
        if not boundary[row, col] and front_cos[index] > 0.35:
            continue
        direction = pixels[index] - view["centroid_px"]
        norm = float(np.linalg.norm(direction))
        if norm < 1e-6:
            continue
        step = direction / norm
        travelled = 0.0
        u, v = float(pixels[index, 0]), float(pixels[index, 1])
        for _ in range(64):
            u += float(step[0])
            v += float(step[1])
            travelled += 1.0
            c = int(np.floor(u))
            r = int(np.floor(v))
            if r < 0 or c < 0 or r >= valid.shape[0] or c >= valid.shape[1] or not valid[r, c]:
                break
        metres = travelled * (float(depth[index]) / fx)
        correction = max(float(grazing[index]), 0.2)
        measured = metres / correction
        if max_m is not None:
            measured = min(measured, float(max_m))
        length[index] = max(0.0, measured)
        source[index] = _SOURCE_SILHOUETTE
    return length, source


def _pick_guides(world, direction, length, density, spacing: float, seed: int) -> list[int]:
    count = len(world)
    if count == 0:
        return []
    score = np.asarray(density, dtype=np.float64).copy()
    score[~np.isfinite(score)] = 0.0
    usable = (np.linalg.norm(direction, axis=1) > 0.5) & (np.asarray(length) > 0.0) & (score > 0.0)
    if not np.any(usable):
        return []
    rng = np.random.default_rng(int(seed))
    jitter = rng.random(count) * 1e-6
    order = np.argsort(-(score + jitter))
    cell = max(float(spacing), 1e-6)
    occupied: dict[tuple[int, int, int], int] = {}
    chosen: list[int] = []
    for index in order.tolist():
        if not usable[index]:
            continue
        key = tuple(np.floor(world[index] / cell).astype(int).tolist())
        blocked = False
        for dz in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    other = occupied.get((key[0] + dx, key[1] + dy, key[2] + dz))
                    if other is None:
                        continue
                    if float(np.linalg.norm(world[index] - world[other])) < cell:
                        blocked = True
                        break
                if blocked:
                    break
            if blocked:
                break
        if blocked:
            continue
        occupied[key] = int(index)
        chosen.append(int(index))
        if len(chosen) >= 256:
            break
    chosen.sort()
    return chosen


def _guide_polylines(world, direction, length, indices: list[int]) -> list[list[list[float]]]:
    polylines = []
    for index in indices:
        root = world[index]
        tangent = direction[index]
        norm = float(np.linalg.norm(tangent))
        if norm < 1e-8:
            continue
        tangent = tangent / norm
        tip = root + tangent * float(length[index])
        line = []
        for step in range(4):
            point = root + (tip - root) * (step / 3.0)
            line.append([float(point[0]), float(point[1]), float(point[2])])
        polylines.append(line)
    return polylines


def _create_guide_object(name: str, polylines: list[list[list[float]]]) -> str:
    import blinder

    curves = blinder.data.hair_curves.new(name)
    curves.name = name
    curves.add_curves([len(line) for line in polylines])
    curves.set_types(type="POLY")
    flat = [float(component) for line in polylines for point in line for component in point]
    curves.points.foreach_set("position", flat)
    obj = blinder.data.objects.new(curves.name, curves)
    blinder.context.scene.collection.objects.link(obj)
    return obj.name


def _default_maps(kind: str, explicit) -> list[str]:
    if explicit is None:
        return list(_KIND_MAPS.get(kind, _KIND_MAPS["custom"]))
    if not isinstance(explicit, list) or not explicit:
        _fail("INVALID_PARAM", "maps must be a non-empty list.", "maps", {"valid_values": list(_MAPS)})
    unknown = [item for item in explicit if item not in _MAPS]
    if unknown:
        _fail("INVALID_PARAM", f"Unknown map {unknown[0]!r}.", "maps", {"valid_values": list(_MAPS)})
    maps = list(dict.fromkeys(explicit))
    if "confidence" not in maps and any(name in maps for name in ("color", "direction", "density", "length")):
        maps.append("confidence")
    return maps


def _prepare_references(references, direction_scale: float) -> list[dict]:
    if not isinstance(references, list) or not references:
        _fail("INVALID_PARAM", "references must be a non-empty list.", "references", {})
    prepared = []
    for index, item in enumerate(references):
        path = f"references[{index}]"
        item = _keys(item, path, _REFERENCE_KEYS)
        image = item.get("image")
        camera_name = item.get("camera")
        if not isinstance(image, str) or not image:
            _fail("INVALID_PARAM", "references.image must be a path.", path + ".image", {})
        if not isinstance(camera_name, str) or not camera_name:
            _fail("CAMERA_NOT_CALIBRATED", "Each reference needs a camera object name.", path + ".camera", {})
        role = item.get("role", "all")
        if role not in ("all", "color", "direction"):
            _fail("INVALID_PARAM", "references.role must be all, color, or direction.", path + ".role", {})
        rgb, valid = _load_view_image(image)
        if "mask" in item:
            mask = item["mask"]
            if isinstance(mask, dict):
                _fail(
                    "INVALID_PARAM",
                    "references.mask must be an image path in this unit.",
                    path + ".mask",
                    {},
                )
            if not isinstance(mask, str) or not mask:
                _fail("INVALID_PARAM", "references.mask must be an image path.", path + ".mask", {})
            valid = _apply_mask(valid, mask)
        rgb = _exposure_and_balance(rgb, item, path)
        weight = float(item.get("weight", 1.0))
        if not math.isfinite(weight) or weight < 0.0:
            _fail("INVALID_PARAM", "references.weight must be >= 0.", path + ".weight", {})
        name = item.get("name") or os.path.splitext(os.path.basename(image))[0]
        luma = rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722
        cosine_u, sine_v, coherence = structure_orientation(luma, direction_scale, valid)
        prepared.append(
            {
                "image": image,
                "camera": camera_name,
                "name": str(name),
                "role": role,
                "weight": weight,
                "rgb": rgb,
                "valid": valid,
                "luma": luma,
                "cos_u": cosine_u,
                "sin_v": sine_v,
                "coherence": coherence,
                "hash": _hash_file(image),
                "width": int(rgb.shape[1]),
                "height": int(rgb.shape[0]),
            }
        )
    return prepared


def _resolve_camera(name: str, path: str):
    from .. import api

    try:
        camera = api.get_object(name)
    except (KeyError, TypeError) as exc:
        _fail("CAMERA_NOT_CALIBRATED", str(exc), path, {})
    if camera.type != "CAMERA" or camera.data is None:
        _fail("CAMERA_NOT_CALIBRATED", f"{name!r} is not a camera.", path, {})
    if str(camera.data.type) == "PANO":
        _fail("CAMERA_NOT_CALIBRATED", "Panoramic cameras are not a pinhole projection.", path, {})
    return camera


def _sample_action(spec: dict) -> dict:
    from ..pixel_probe import _rays
    from ..sculpt.mesh import from_object

    spec = _keys(spec, "sample", _SAMPLE_KEYS)
    request_id = spec.get("request_id") if isinstance(spec.get("request_id"), str) else None
    if "object" not in spec or not isinstance(spec["object"], str) or not spec["object"]:
        _fail("INVALID_PARAM", "sample.object must be a mesh name.", "sample.object", {})
    obj = _mesh_object(spec["object"], "sample.object")
    kind = spec.get("kind", "custom")
    if kind not in _KIND_MAPS:
        _fail("INVALID_PARAM", f"Unknown kind {kind!r}.", "sample.kind", {"valid_values": list(_KIND_MAPS)})
    maps = _default_maps(kind, spec.get("maps"))
    names = _attribute_names(_keys(spec["attributes"], "attributes", _ATTR_KEYS) if "attributes" in spec else None)
    textures = spec.get("textures")
    if textures is not None and _uv_layer(obj.data, (_keys(textures, "textures", _TEXTURE_KEYS).get("uv") if isinstance(textures, dict) else None)) is None:
        _fail("NO_UV", "textures need a UV map. Run blinder_uv or blinder_uv_pipeline.", "textures", {})
    priors = _keys(spec.get("priors") or {}, "priors", _PRIOR_KEYS)
    blend = _keys(spec.get("blend") or {}, "blend", _BLEND_KEYS)
    fill = _keys(spec.get("fill") or {}, "fill", _FILL_KEYS)
    color_spec = _keys(spec.get("color") or {}, "color", _COLOR_KEYS)
    direction_spec = _keys(spec.get("direction") or {}, "direction", _DIRECTION_KEYS)
    density_spec = _keys(spec.get("density") or {}, "density", _DENSITY_KEYS)
    length_spec = _keys(spec.get("length") or {}, "length", _LENGTH_KEYS)
    verify = _keys(spec.get("verify") or {}, "verify", _VERIFY_KEYS)
    limits: list[str] = []
    if blend.get("seam") not in (None, "feather"):
        limits.append("blend.seam is reported and the views are combined by the requested stat")
    if color_spec.get("space") not in (None, "linear_srgb"):
        limits.append("color is sampled in linear sRGB")
    if direction_spec.get("axial") is False:
        limits.append("image direction is axial; the sign still comes from direction_root")
    if verify.get("renders") is not None:
        limits.append("verify.renders is not run by this tool")
    if verify.get("fail_if") is not None:
        limits.append("verify.fail_if is not evaluated")
    if color_spec.get("delight") == "shading_from_render":
        limits.append("delight shading_from_render is not applied; delight stays none")
    scale_px = float(direction_spec.get("scale_px", 3.0))
    if scale_px <= 0.0:
        _fail("INVALID_PARAM", "direction.scale_px must be > 0.", "direction.scale_px", {})
    min_coherence = float(direction_spec.get("min_coherence", 0.15))
    cos_pow = float(blend.get("cos_pow", 3.0))
    min_cos = float(blend.get("min_cos", 0.2))
    edge_margin = int(blend.get("edge_margin_px", 3))
    bias_m = float(blend.get("occlusion_bias_m", 0.0) or 0.0)
    stat = blend.get("stat", "mean")
    if stat not in ("mean", "median", "trimmed_mean"):
        _fail("INVALID_PARAM", "blend.stat must be mean, median, or trimmed_mean.", "blend.stat", {})
    min_conf = float(fill.get("min_conf", 0.1))
    diffusion_iters = int(fill.get("diffusion_iters", 16))
    fill_mode = fill.get("low_confidence", "diffuse")
    if fill_mode not in ("diffuse", "mirror", "prior", "none"):
        _fail("INVALID_PARAM", "fill.low_confidence must be diffuse, mirror, prior, or none.", "fill.low_confidence", {})
    seed = int(spec.get("seed", 0))
    write = bool(spec.get("write", True)) and not bool(spec.get("dry_run", False))
    dry_run = bool(spec.get("dry_run", False))
    world = _world_positions(obj)
    normals = _world_normals(obj)
    count = len(world)
    triangles = _triangles(obj)
    mesh_arrays = from_object(obj)
    region_weight = np.ones(count, dtype=np.float64)
    region_id = np.zeros(count, dtype=np.int32)
    if "region" in spec:
        region_weight = _region_weights(obj, mesh_arrays, spec["region"], "region")
    if "regions" in spec:
        regions = spec["regions"]
        if not isinstance(regions, list) or not regions:
            _fail("INVALID_PARAM", "regions must be a non-empty list.", "regions", {})
        best = np.zeros(count, dtype=np.float64)
        for index, item in enumerate(regions):
            item = _keys(item, f"regions[{index}]", ("name", "region", "kind", "priors"))
            weights = _region_weights(obj, mesh_arrays, item["region"], f"regions[{index}].region")
            take = weights > best
            region_id[take] = index + 1
            best[take] = weights[take]
        if "region" not in spec:
            region_weight = best
    inside = region_weight >= 0.5
    views = _prepare_references(spec.get("references"), scale_px)
    delight_label = "none"
    if color_spec.get("delight") == "low_freq_ratio":
        delight_label = "approximate"
        for view in views:
            view["rgb"], label = _delight(view["rgb"], view["valid"], "low_freq_ratio")
            delight_label = label
            view["luma"] = view["rgb"][..., 0] * 0.2126 + view["rgb"][..., 1] * 0.7152 + view["rgb"][..., 2] * 0.0722
            view["cos_u"], view["sin_v"], view["coherence"] = structure_orientation(view["luma"], scale_px, view["valid"])
    holdout_name = verify.get("holdout")
    if holdout_name is not None and not any(view["name"] == holdout_name or view["camera"] == holdout_name for view in views):
        _fail("INVALID_PARAM", f"holdout {holdout_name!r} does not match a reference.", "verify.holdout", {})

    color_samples = []
    color_weights = []
    tangent_samples = []
    tangent_weights = []
    density_samples = []
    density_weights = []
    length_samples = []
    length_sources = []
    per_view = []
    warnings: list[dict] = []
    luminances = []
    low, high, length_default = _length_prior(priors, kind)
    length_mode = length_spec.get("mode", "silhouette_offset")
    if length_mode not in ("silhouette_offset", "prior_only"):
        _fail("INVALID_PARAM", "length.mode must be silhouette_offset or prior_only.", "length.mode", {})
    if "length" in maps and length_mode == "silhouette_offset" and length_spec.get("reference_body"):
        body_name = length_spec["reference_body"]
        if not isinstance(body_name, str) or not body_name:
            _fail("BARE_BODY_REQUIRED", "length.reference_body must name the bare mesh.", "length.reference_body", {})
        _mesh_object(body_name, "length.reference_body")
    max_length = length_spec.get("max_m")
    if max_length is not None:
        max_length = _number(max_length, "length.max_m")

    for index, view in enumerate(views):
        camera = _resolve_camera(view["camera"], f"references[{index}].camera")
        pixels, front, matrix, (fx, fy) = project_world(camera, world, view["width"], view["height"])
        view["pixels"] = pixels
        view["front"] = front
        view["matrix"] = matrix
        view["fx"] = fx
        view["fy"] = fy
        origin = np.array(_fresh_world_matrix(camera).translation, dtype=np.float64)
        view["origin"] = origin
        visible = _visibility(obj, world, origin, bias_m)
        view_dir = origin - world
        view_dir /= np.maximum(np.linalg.norm(view_dir, axis=1, keepdims=True), 1e-12)
        cosine = np.sum(normals * view_dir, axis=1)
        height, width = view["valid"].shape
        inside_image = (
            front
            & (pixels[:, 0] >= 0.5)
            & (pixels[:, 1] >= 0.5)
            & (pixels[:, 0] < width - 0.5)
            & (pixels[:, 1] < height - 0.5)
        )
        margin_ok = np.zeros(count, dtype=bool)
        if np.any(inside_image):
            margin_ok[inside_image] = _edge_reject(view["valid"], pixels[inside_image], edge_margin)
        use = inside & inside_image & visible & (cosine >= min_cos) & margin_ok
        if view["role"] == "direction":
            use_color = np.zeros(count, dtype=bool)
            use_direction = use
        elif view["role"] == "color":
            use_color = use
            use_direction = np.zeros(count, dtype=bool)
        else:
            use_color = use
            use_direction = use
        sharpness = np.ones(count, dtype=np.float64)
        # Footprint is the mean projected edge, used as the tap radius, not to zero the weight.
        weight = np.where(use, np.clip(cosine, 0.0, 1.0) ** cos_pow * sharpness * view["weight"], 0.0)
        color = np.zeros((count, 3), dtype=np.float64)
        if np.any(use_color):
            chosen = np.flatnonzero(use_color)
            radius = 0
            # A vertex that covers several pixels is averaged over a 1px radius.
            if mesh_arrays.mean_edge_m > 0.0 and fx > 0.0:
                mean_depth = float(np.linalg.norm(world[chosen] - origin, axis=1).mean())
                footprint = mesh_arrays.mean_edge_m * fx / max(mean_depth, 1e-6)
                if footprint > 3.0:
                    radius = 1
            tapped, keep = _footprint_average(view["rgb"], view["valid"], pixels[chosen], radius)
            good = chosen[keep]
            color[good] = tapped[keep]
            weight[chosen[~keep]] = 0.0
            use_color[chosen[~keep]] = False
        color_samples.append(color)
        color_weights.append(np.where(use_color, weight, 0.0))
        tangent = np.zeros((count, 3), dtype=np.float64)
        coherence_w = np.zeros(count, dtype=np.float64)
        if np.any(use_direction) and "direction" in maps:
            chosen = np.flatnonzero(use_direction)
            col = np.clip(np.floor(pixels[chosen, 0]).astype(int), 0, width - 1)
            row = np.clip(np.floor(pixels[chosen, 1]).astype(int), 0, height - 1)
            dir_uv = np.stack((view["cos_u"][row, col], view["sin_v"][row, col]), axis=1)
            pix_coh = view["coherence"][row, col]
            eps = 2.0
            pair = np.concatenate((pixels[chosen] - eps * dir_uv, pixels[chosen] + eps * dir_uv), axis=0)
            origins, directions = _rays(matrix, pair, None)
            lifted, ok = lift_from_rays(origins, directions, world[chosen], normals[chosen])
            tangent[chosen[ok]] = lifted[ok]
            coherence_w[chosen[ok]] = pix_coh[ok] * weight[chosen[ok]]
        tangent_samples.append(tangent)
        tangent_weights.append(coherence_w)
        if "density" in maps:
            mode = density_spec.get("mode", "coverage")
            if mode not in ("coverage", "texture_energy", "mask_only"):
                _fail("INVALID_PARAM", "density.mode must be coverage, texture_energy, or mask_only.", "density.mode", {})
            values = np.zeros(count, dtype=np.float64)
            if mode == "texture_energy":
                gy, gx = np.gradient(view["luma"])
                energy = np.sqrt(gx * gx + gy * gy)
                col = np.clip(np.floor(pixels[:, 0]).astype(int), 0, width - 1)
                row = np.clip(np.floor(pixels[:, 1]).astype(int), 0, height - 1)
                values = np.where(use, energy[row, col], 0.0)
            else:
                col = np.clip(np.floor(pixels[:, 0]).astype(int), 0, width - 1)
                row = np.clip(np.floor(pixels[:, 1]).astype(int), 0, height - 1)
                covered = view["valid"][row, col]
                values = np.where(use & covered, 1.0, 0.0)
            density_samples.append(values)
            density_weights.append(np.where(use, weight, 0.0))
        if "length" in maps and length_mode == "silhouette_offset":
            body = _raster_body(pixels, front, triangles, height, width)
            view["body"] = body
            used_px = pixels[use] if np.any(use) else np.zeros((0, 2))
            view["centroid_px"] = used_px.mean(axis=0) if len(used_px) else np.array([width * 0.5, height * 0.5])
            measured, source = _silhouette_length(view, world, normals, cosine, length_default, max_length)
            length_samples.append(measured)
            length_sources.append(source)
        if np.any(use):
            luminances.append(float(view["luma"][np.clip(np.floor(pixels[use, 1]).astype(int), 0, height - 1), np.clip(np.floor(pixels[use, 0]).astype(int), 0, width - 1)].mean()))
        area = _vertex_area(world, triangles)
        used_area = float(area[use].sum()) if count else 0.0
        total_area = float(area.sum()) if count else 0.0
        per_view.append(
            {
                "reference": view["name"],
                "camera": view["camera"],
                "verts_used": int(use.sum()),
                "area_frac": float(used_area / total_area) if total_area > 0.0 else 0.0,
                "mean_cos": float(cosine[use].mean()) if np.any(use) else 0.0,
            }
        )
        if verify.get("reproject", True):
            body = view.get("body")
            if body is None and np.any(front):
                body = _raster_body(pixels, front, triangles, height, width)
            if body is not None and body.any() and view["valid"].any():
                inter = np.logical_and(body, view["valid"]).sum()
                union = np.logical_or(body, view["valid"]).sum()
                iou = float(inter / union) if union else 1.0
                if iou < 0.9:
                    warnings.append(
                        {
                            "code": "REFERENCE_MISALIGNED",
                            "message": f"{view['name']} silhouette IoU is {iou:.3f}. Run camera calibration before trusting the maps.",
                            "path": f"references[{index}]",
                            "details": {"iou": iou},
                        }
                    )

    if len(luminances) >= 2:
        hi, lo = max(luminances), min(luminances)
        if hi > 1e-6 and (hi - lo) / hi > 0.25:
            warnings.append(
                {
                    "code": "LIGHTING_BIAS",
                    "message": "Per-reference mean luminance differs by more than 25%. Use delight, exposure, or white_balance.",
                    "path": "references",
                    "details": {"mean_luminance": luminances},
                }
            )

    def combined(samples, weights):
        if not samples:
            return None
        present = np.stack(weights, axis=0).sum(axis=0) > 0.0
        merged = _stat_combine(samples, weights, stat)
        return merged, present

    color = None
    color_present = np.zeros(count, dtype=bool)
    if "color" in maps and color_samples:
        # Hold out one reference from the stored color when asked, but still report it.
        use_samples = color_samples
        use_weights = color_weights
        if holdout_name is not None:
            use_samples = []
            use_weights = []
            for view, sample, weight in zip(views, color_samples, color_weights):
                if view["name"] == holdout_name or view["camera"] == holdout_name:
                    continue
                use_samples.append(sample)
                use_weights.append(weight)
        if use_samples:
            color, color_present = combined(use_samples, use_weights)
    confidence = np.zeros(count, dtype=np.float64)
    if color_weights:
        confidence = np.clip(np.stack(color_weights, axis=0).sum(axis=0), 0.0, 1.0)
    direction = np.zeros((count, 3), dtype=np.float64)
    direction_coh = np.zeros(count, dtype=np.float64)
    sign_flips = 0
    if "direction" in maps and tangent_samples:
        stacked = np.stack(tangent_samples, axis=1)
        stacked_w = np.stack(tangent_weights, axis=1)
        direction, direction_coh = average_tangent_field(stacked, stacked_w, normals)
        flow = _flow_targets(priors.get("direction_root", "up"), world, mesh_arrays.bbox_min, mesh_arrays.bbox_max)
        if isinstance(priors.get("direction_root"), dict):
            weights = _region_weights(obj, mesh_arrays, priors["direction_root"], "priors.direction_root")
            if float(weights.sum()) > 0.0:
                root = np.average(world, axis=0, weights=np.maximum(weights, 0.0))
                flow = world - root
        direction, sign_flips = _sign_tangents(direction, flow, normals)
        weak = direction_coh < min_coherence
        if np.any(weak):
            field = priors.get("direction_field", "tangent_toward")
            if field not in ("tangent_toward", "gravity", "curve_guided"):
                _fail("INVALID_PARAM", "priors.direction_field is not a known field.", "priors.direction_field", {})
            fallback_flow = flow
            if field == "gravity":
                fallback_flow = np.tile(np.array([0.0, 0.0, -1.0]), (count, 1))
            elif field == "curve_guided" and priors.get("guides"):
                limits.append("curve_guided uses the nearest guide segment when guides are polylines")
                guides = priors["guides"]
                if isinstance(guides, list) and guides:
                    points = []
                    tangents = []
                    for guide in guides:
                        if not isinstance(guide, list) or len(guide) < 2:
                            continue
                        arr = np.asarray(guide, dtype=np.float64)
                        if arr.ndim != 2 or arr.shape[1] != 3:
                            continue
                        delta = arr[-1] - arr[0]
                        norm = float(np.linalg.norm(delta))
                        if norm < 1e-8:
                            continue
                        points.append(arr.mean(axis=0))
                        tangents.append(delta / norm)
                    if points:
                        cloud = np.stack(points, axis=0)
                        guide_t = np.stack(tangents, axis=0)
                        nearest = np.argmin(np.linalg.norm(world[:, None, :] - cloud[None, :, :], axis=2), axis=1)
                        fallback_flow = guide_t[nearest]
            unit = normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
            fallback = fallback_flow - np.sum(fallback_flow * unit, axis=1, keepdims=True) * unit
            flen = np.linalg.norm(fallback, axis=1, keepdims=True)
            fallback = np.where(flen > 1e-8, fallback / np.maximum(flen, 1e-12), 0.0)
            direction[weak] = fallback[weak]
        smooth_iters = int(direction_spec.get("smooth_iters", 0) or 0)
        if smooth_iters:
            direction = _neighbor_smooth(direction, mesh_arrays.adjacency(), smooth_iters)
            dlen = np.linalg.norm(direction, axis=1, keepdims=True)
            direction = direction / np.maximum(dlen, 1e-12)
        if "color" not in maps:
            confidence = direction_coh.copy()
        else:
            measured = np.linalg.norm(direction, axis=1) > 0.0
            confidence = np.where(measured, np.minimum(confidence, direction_coh), confidence)
        if float(direction_coh[direction_coh > 0].mean()) < min_coherence if np.any(direction_coh > 0) else True:
            warnings.append(
                {
                    "code": "DIRECTION_LOW_COHERENCE",
                    "message": "Direction coherence is below min_coherence. The field falls back to the direction prior.",
                    "path": "direction",
                    "details": {"min_coherence": min_coherence},
                }
            )

    density = None
    if "density" in maps and density_samples:
        density, _present = combined(density_samples, density_weights)
        normalize = density_spec.get("normalize", "none")
        if normalize not in ("minmax", "percentile", "none"):
            _fail("INVALID_PARAM", "density.normalize must be minmax, percentile, or none.", "density.normalize", {})
        active = density[inside] if np.any(inside) else density
        if normalize == "minmax" and active.size:
            lo_v, hi_v = float(active.min()), float(active.max())
            if hi_v > lo_v:
                density = (density - lo_v) / (hi_v - lo_v)
        elif normalize == "percentile" and active.size:
            lo_v, hi_v = np.percentile(active, [5, 95])
            if hi_v > lo_v:
                density = np.clip((density - lo_v) / (hi_v - lo_v), 0.0, 1.0)
        density = np.clip(density, 0.0, 1.0)
        if "color" not in maps and "direction" not in maps:
            confidence = np.clip(np.stack(density_weights, axis=0).sum(axis=0), 0.0, 1.0)

    length = None
    length_source = None
    if "length" in maps:
        if length_mode == "prior_only" or not length_samples:
            length = np.full(count, length_default, dtype=np.float64)
            length_source = np.full(count, _SOURCE_PRIOR, dtype=np.int32)
        else:
            # A vertex is silhouette only when every contributing view says so, else the strongest label.
            stacked = np.stack(length_samples, axis=0)
            sources = np.stack(length_sources, axis=0)
            silhouette = sources == _SOURCE_SILHOUETTE
            length = np.full(count, length_default, dtype=np.float64)
            length_source = np.full(count, _SOURCE_PRIOR, dtype=np.int32)
            any_sil = silhouette.any(axis=0)
            if np.any(any_sil):
                acc = np.where(silhouette, stacked, 0.0).sum(axis=0)
                denom = np.maximum(silhouette.sum(axis=0), 1)
                length[any_sil] = acc[any_sil] / denom[any_sil]
                length_source[any_sil] = _SOURCE_SILHOUETTE
        length = np.clip(length, low, max(high, low))
        if diffusion_iters and length_source is not None and np.any(length_source == _SOURCE_SILHOUETTE):
            fixed = length_source == _SOURCE_SILHOUETTE
            filled = _diffuse_fixed(length[:, None], mesh_arrays.adjacency(), fixed, diffusion_iters)[:, 0]
            newly = (~fixed) & (length_source == _SOURCE_PRIOR)
            # Only mark vertices the diffusion actually reached: one hop per iter, approximate by a change.
            changed = newly & (np.abs(filled - length) > 1e-8)
            length = np.where(fixed, length, filled)
            length_source = np.where(changed, _SOURCE_DIFFUSED, length_source)

    sampled = confidence > 0.0
    if "direction" in maps and "color" not in maps:
        sampled = direction_coh > 0.0
    low_conf = inside & (~sampled | (confidence < min_conf))
    if fill_mode == "diffuse" and diffusion_iters and np.any(~low_conf) and np.any(low_conf):
        fixed = ~low_conf
        if color is not None:
            color = _diffuse_fixed(color, mesh_arrays.adjacency(), fixed, diffusion_iters)
        if density is not None:
            density = _diffuse_fixed(density[:, None], mesh_arrays.adjacency(), fixed, diffusion_iters)[:, 0]
        if direction is not None and "direction" in maps:
            direction = _diffuse_fixed(direction, mesh_arrays.adjacency(), fixed, diffusion_iters)
            dlen = np.linalg.norm(direction, axis=1, keepdims=True)
            direction = np.where(dlen > 1e-8, direction / np.maximum(dlen, 1e-12), direction)
        confidence = np.where(low_conf, confidence * 0.5, confidence)
    elif fill_mode == "prior":
        if density is not None:
            density = np.where(low_conf, float(priors.get("density_default", 0.0)), density)
        confidence = np.where(low_conf, min(min_conf * 0.5, confidence), confidence)
    elif fill_mode == "mirror" and fill.get("mirror"):
        limits.append("fill.mirror reflects low-confidence vertices through X = 0")
        mirrored = _mirror_x(world, color, density, direction, confidence, low_conf)
        color, density, direction, confidence = mirrored

    covered = int(np.logical_and(inside, sampled).sum())
    target = int(inside.sum()) if np.any(inside) else count
    frac = float(covered / target) if target else 0.0
    if frac < 0.5:
        warnings.append(
            {
                "code": "COVERAGE_LOW",
                "message": "Under half of the target vertices received a sample. Add views.",
                "path": "object",
                "details": {"vertices_sampled_frac": frac},
            }
        )
    hist, _edges = np.histogram(np.clip(confidence[inside], 0.0, 1.0) if np.any(inside) else confidence, bins=10, range=(0.0, 1.0))
    filled_frac = float(np.logical_and(low_conf, inside).sum() / target) if target else 0.0

    reproject = None
    if color is not None and color_samples and verify.get("reproject", True):
        per_ref = []
        weighted = []
        wsum = []
        for view, sample, weight in zip(views, color_samples, color_weights):
            if holdout_name is not None and (view["name"] == holdout_name or view["camera"] == holdout_name):
                continue
            mask = weight > 0.0
            if not np.any(mask):
                per_ref.append({"reference": view["name"], "mean_dE": 0.0})
                continue
            de = _delta_e(_lab_from_linear(color[mask]), _lab_from_linear(sample[mask]))
            per_ref.append({"reference": view["name"], "mean_dE": float(np.average(de, weights=weight[mask]))})
            weighted.append(de * weight[mask])
            wsum.append(weight[mask])
        if wsum:
            cat = np.concatenate(weighted)
            weights_cat = np.concatenate(wsum)
            order = np.argsort(cat / np.maximum(weights_cat, 1e-12))
            residual = cat / np.maximum(weights_cat, 1e-12)
            reproject = {
                "mean_dE": float(np.average(residual, weights=weights_cat)),
                "p95_dE": float(residual[order[min(len(order) - 1, int(round(0.95 * (len(order) - 1))))]]),
                "per_reference": per_ref,
            }

    holdout = None
    if holdout_name is not None and color is not None:
        for view, sample, weight in zip(views, color_samples, color_weights):
            if view["name"] != holdout_name and view["camera"] != holdout_name:
                continue
            mask = weight > 0.0
            if np.any(mask):
                de = _delta_e(_lab_from_linear(color[mask]), _lab_from_linear(sample[mask]))
                holdout = {"reference": view["name"], "color_dE_mean": float(np.average(de, weights=weight[mask]))}
            break

    palette = []
    if color is not None:
        k = 6
        if isinstance(color_spec.get("palette"), dict) and "k" in color_spec["palette"]:
            k = int(color_spec["palette"]["k"])
        palette = _kmeans_palette(color, np.maximum(confidence, 1e-6), k, seed)

    per_region = []
    targets = color_spec.get("target_color") or []
    if color is not None and targets:
        if not isinstance(targets, list):
            _fail("INVALID_PARAM", "color.target_color must be a list.", "color.target_color", {})
        for index, target in enumerate(targets):
            target = _keys(target, f"color.target_color[{index}]", ("region", "rgb", "hex", "tolerance_dE"))
            weights = _region_weights(obj, mesh_arrays, target["region"], f"color.target_color[{index}].region")
            mask = weights >= 0.5
            if not np.any(mask):
                continue
            mean = color[mask].mean(axis=0)
            lab = _lab_from_linear(mean)
            entry = {"name": f"target_{index}", "mean_hex": _hex_from_linear(mean), "lab": [float(v) for v in lab]}
            wanted = None
            if "rgb" in target:
                wanted = np.asarray(target["rgb"], dtype=np.float64)
            if wanted is not None and wanted.shape == (3,):
                de = float(_delta_e(_lab_from_linear(wanted), lab))
                entry["dE_to_target"] = de
                tolerance = float(target.get("tolerance_dE", 2.0))
                if de > tolerance:
                    warnings.append(
                        {
                            "code": "TARGET_COLOR_MISS",
                            "message": f"Region {index} is {de:.1f} ΔE from the target. Check exposure or white balance.",
                            "path": f"color.target_color[{index}]",
                            "details": {"dE": de, "mean_hex": entry["mean_hex"]},
                        }
                    )
            per_region.append(entry)

    arrays: dict[str, np.ndarray] = {}
    written = []
    if color is not None and "color" in maps:
        arrays["color"] = np.clip(color, 0.0, 1.0)
    if density is not None and "density" in maps:
        arrays["density"] = density
    if length is not None and "length" in maps:
        arrays["length"] = length
    if "direction" in maps:
        arrays["direction"] = direction
    if "confidence" in maps:
        arrays["confidence"] = np.clip(confidence, 0.0, 1.0)
    if length_source is not None and "length" in maps:
        arrays["length_source"] = length_source
    if "region_id" in maps or "regions" in spec:
        arrays["region_id"] = region_id

    if write:
        mesh = obj.data
        if "color" in arrays:
            _write_color(mesh, names["color"], arrays["color"])
            written.append({"name": names["color"], "domain": "point", "type": "FLOAT_COLOR", "range": _range_of(arrays["color"])})
        if "density" in arrays:
            _write_float(mesh, names["density"], arrays["density"])
            written.append({"name": names["density"], "domain": "point", "type": "FLOAT", "range": _range_of(arrays["density"])})
        if "length" in arrays:
            _write_float(mesh, names["length"], arrays["length"])
            written.append({"name": names["length"], "domain": "point", "type": "FLOAT", "range": _range_of(arrays["length"])})
        if "direction" in arrays:
            _write_vector(mesh, names["direction"], arrays["direction"])
            written.append({"name": names["direction"], "domain": "point", "type": "FLOAT_VECTOR", "range": _range_of(arrays["direction"])})
        if "confidence" in arrays:
            _write_float(mesh, names["confidence"], arrays["confidence"])
            written.append({"name": names["confidence"], "domain": "point", "type": "FLOAT", "range": _range_of(arrays["confidence"])})
        if "length_source" in arrays:
            _write_int(mesh, names["length_source"], arrays["length_source"])
            written.append({"name": names["length_source"], "domain": "point", "type": "INT", "range": _range_of(arrays["length_source"])})
        if "region_id" in arrays and ("region_id" in maps or "regions" in spec):
            _write_int(mesh, names["region_id"], arrays["region_id"])
            written.append({"name": names["region_id"], "domain": "point", "type": "INT", "range": _range_of(arrays["region_id"])})
        _store_provenance(
            mesh,
            {
                "attributes": names,
                "maps": maps,
                "kind": kind,
                "revision": _revision(world),
                "references": [
                    {"image": view["image"], "camera": view["camera"], "name": view["name"], "hash": view["hash"]}
                    for view in views
                ],
                "length_source_encoding": {"silhouette": _SOURCE_SILHOUETTE, "diffused": _SOURCE_DIFFUSED, "prior": _SOURCE_PRIOR},
            },
        )
        mesh.update()

    textures_out = None
    if textures is not None and write:
        textures_out = _bake_textures(obj, names, {key: arrays[key] for key in arrays if key in ("color", "density", "length", "direction", "confidence")}, textures, limits)

    result: dict[str, Any] = {
        "ok": True,
        "committed": bool(write),
        "dry_run": dry_run,
        "request_id": request_id,
        "object": obj.name,
        "kind": kind,
        "maps": maps,
        "attributes_written": written,
        "coverage": {
            "vertices_sampled_frac": frac,
            "conf_hist": [int(bin_count) for bin_count in hist.tolist()],
            "low_conf_frac": float((confidence[inside] < min_conf).mean()) if np.any(inside) else 0.0,
            "filled_frac": filled_frac,
        },
        "per_view": per_view,
        "warnings": warnings,
        "limits": limits,
        "density_absolute": False,
    }
    if color is not None:
        mean = color[sampled].mean(axis=0) if np.any(sampled) else color.mean(axis=0)
        result["color"] = {
            "mean_rgb": [float(v) for v in mean],
            "mean_hex": _hex_from_linear(mean),
            "palette": palette,
            "delight": delight_label,
        }
        if per_region:
            result["color"]["per_region"] = per_region
        if reproject is not None:
            result["color"]["reproject"] = reproject
    if "direction" in maps:
        active = direction_coh[direction_coh > 0]
        result["direction"] = {
            "coherence_mean": float(active.mean()) if active.size else 0.0,
            "coherence_p10": float(np.percentile(active, 10)) if active.size else 0.0,
            "sign_flips_resolved": sign_flips,
            "ambiguous_frac": float((direction_coh < min_coherence).mean()) if count else 0.0,
        }
    if density is not None:
        active = density[inside] if np.any(inside) else density
        result["density"] = {
            "mean": float(active.mean()) if active.size else 0.0,
            "p5": float(np.percentile(active, 5)) if active.size else 0.0,
            "p95": float(np.percentile(active, 95)) if active.size else 0.0,
            "absolute": False,
        }
    if length is not None and length_source is not None:
        active = length[inside] if np.any(inside) else length
        total = max(int(inside.sum()) if np.any(inside) else count, 1)
        result["length"] = {
            "mean_m": float(active.mean()) if active.size else 0.0,
            "p5_m": float(np.percentile(active, 5)) if active.size else 0.0,
            "p95_m": float(np.percentile(active, 95)) if active.size else 0.0,
            "sources": {
                "silhouette": float(np.logical_and(length_source == _SOURCE_SILHOUETTE, inside).sum() / total),
                "diffused": float(np.logical_and(length_source == _SOURCE_DIFFUSED, inside).sum() / total),
                "prior": float(np.logical_and(length_source == _SOURCE_PRIOR, inside).sum() / total),
            },
        }
    if holdout is not None:
        result["holdout"] = holdout
    if textures_out is not None:
        result["textures"] = textures_out
    if write:
        result["checkpoint"] = _undo("ref_maps")
    return result


def _vertex_area(world: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    area = np.zeros(len(world), dtype=np.float64)
    if len(triangles) == 0:
        return area
    tri = world[triangles]
    face = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    for corner in range(3):
        np.add.at(area, triangles[:, corner], face / 3.0)
    return area


def _mirror_x(world, color, density, direction, confidence, low_conf):
    if color is None and density is None and direction is None:
        return color, density, direction, confidence
    mirrored = world.copy()
    mirrored[:, 0] *= -1.0
    # Nearest vertex on the other side of X.
    # A grid hash keeps this linear in the vertex count.
    cell = max(float(np.median(np.linalg.norm(world - world.mean(axis=0), axis=1)) / max(len(world) ** 0.5, 1.0)), 1e-4)
    bins: dict[tuple[int, int, int], list[int]] = {}
    keys = np.floor(world / cell).astype(int)
    for index, key in enumerate(keys.tolist()):
        bins.setdefault(tuple(key), []).append(index)
    partner = np.arange(len(world))
    for index, key in enumerate(np.floor(mirrored / cell).astype(int).tolist()):
        best = index
        best_d = 1e30
        for dz in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for other in bins.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        dist = float(np.linalg.norm(mirrored[index] - world[other]))
                        if dist < best_d:
                            best_d = dist
                            best = other
        partner[index] = best
    if color is not None:
        color = color.copy()
        color[low_conf] = 0.5 * (color[low_conf] + color[partner[low_conf]])
    if density is not None:
        density = density.copy()
        density[low_conf] = 0.5 * (density[low_conf] + density[partner[low_conf]])
    if direction is not None:
        direction = direction.copy()
        reflected = direction[partner].copy()
        reflected[:, 0] *= -1.0
        direction[low_conf] = direction[low_conf] + reflected[low_conf]
        dlen = np.linalg.norm(direction, axis=1, keepdims=True)
        direction = np.where(dlen > 1e-8, direction / np.maximum(dlen, 1e-12), direction)
    confidence = confidence.copy()
    confidence[low_conf] = 0.5 * confidence[low_conf]
    return color, density, direction, confidence


def _inspect_action(spec: dict) -> dict:
    spec = _keys(spec, "inspect", ("object", "maps"))
    obj = _mesh_object(spec["object"], "inspect.object")
    mesh = obj.data
    provenance = _read_provenance(mesh) or {}
    names = provenance.get("attributes") or _attribute_names(None)
    wanted = spec.get("maps")
    catalog = {
        "color": ("FLOAT_COLOR", lambda: _read_color(mesh, names["color"])),
        "density": ("FLOAT", lambda: _read_float(mesh, names["density"])),
        "length": ("FLOAT", lambda: _read_float(mesh, names["length"])),
        "direction": ("FLOAT_VECTOR", lambda: _read_vector(mesh, names["direction"])),
        "confidence": ("FLOAT", lambda: _read_float(mesh, names["confidence"])),
        "length_source": ("INT", lambda: _read_int(mesh, names["length_source"])),
    }
    if wanted is None:
        wanted = [key for key in catalog if catalog[key][1]() is not None]
    stats = []
    warnings = []
    world = _world_positions(obj)
    current = _revision(world)
    stored = provenance.get("revision")
    if stored and stored != current:
        warnings.append(
            {
                "code": "MAPS_STALE",
                "message": "Stored maps were sampled on a different surface revision.",
                "path": "object",
                "details": {"stored": stored, "current": current},
            }
        )
    for key in wanted:
        if key not in catalog:
            _fail("INVALID_PARAM", f"Unknown map {key!r}.", "inspect.maps", {"valid_values": list(catalog)})
        values = catalog[key][1]()
        if values is None:
            continue
        stats.append(
            {
                "map": key,
                "name": names.get(key, key),
                "domain": "point",
                "type": catalog[key][0],
                "range": _range_of(values),
                "mean": float(np.mean(values)) if values.size else 0.0,
            }
        )
    return {
        "ok": True,
        "committed": False,
        "object": obj.name,
        "attributes": stats,
        "warnings": warnings,
        "provenance": {
            "references": provenance.get("references", []),
            "revision": stored,
            "current_revision": current,
        },
    }


def _edit_action(spec: dict) -> dict:
    from ..sculpt.mesh import from_object

    spec = _keys(spec, "edit", ("object", "map", "region", "op", "value", "amount"))
    obj = _mesh_object(spec["object"], "edit.object")
    op = spec.get("op")
    if op not in ("set", "scale", "blend", "smooth", "clamp", "symmetrize"):
        _fail("INVALID_PARAM", "edit.op must be set, scale, blend, smooth, clamp, or symmetrize.", "edit.op", {})
    if "map" not in spec or "region" not in spec:
        _fail("INVALID_PARAM", "edit requires map and region.", "edit", {})
    names = (_read_provenance(obj.data) or {}).get("attributes") or _attribute_names(None)
    key = spec["map"]
    attr_name = names.get(key, key)
    mesh = obj.data
    color = _read_color(mesh, attr_name)
    scalar = _read_float(mesh, attr_name)
    vector = _read_vector(mesh, attr_name)
    if color is None and scalar is None and vector is None:
        _fail("INVALID_PARAM", f"Attribute {attr_name!r} is not on the mesh.", "edit.map", {"attribute": attr_name})
    mesh_arrays = from_object(obj)
    weights = _region_weights(obj, mesh_arrays, spec["region"], "edit.region")
    amount = float(spec.get("amount", 1.0))
    if color is not None:
        values = color
    elif vector is not None:
        values = vector
    else:
        values = scalar
    value = spec.get("value")
    if op in ("set", "blend") and value is None:
        _fail("INVALID_PARAM", f"edit.op {op} requires value.", "edit.value", {})
    if op == "set":
        target = _edit_target(value, values, "edit.value")
        values = values * (1.0 - weights)[:, None] + target * weights[:, None] if values.ndim == 2 else values * (1.0 - weights) + target * weights
    elif op == "scale":
        factor = _number(value if value is not None else amount, "edit.value")
        scale = (1.0 - weights) + weights * factor
        values = values * scale[:, None] if values.ndim == 2 else values * scale
    elif op == "blend":
        target = _edit_target(value, values, "edit.value")
        alpha = np.clip(weights * amount, 0.0, 1.0)
        values = values * (1.0 - alpha)[:, None] + target * alpha[:, None] if values.ndim == 2 else values * (1.0 - alpha) + target * alpha
    elif op == "smooth":
        smoothed = _neighbor_smooth(values if values.ndim == 2 else values[:, None], mesh_arrays.adjacency(), max(1, int(round(amount or 1))))
        if values.ndim == 1:
            smoothed = smoothed[:, 0]
        alpha = np.clip(weights, 0.0, 1.0)
        values = values * (1.0 - alpha)[:, None] + smoothed * alpha[:, None] if values.ndim == 2 else values * (1.0 - alpha) + smoothed * alpha
    elif op == "clamp":
        limit = _number(value if value is not None else 1.0, "edit.value")
        if values.ndim == 2 and values.shape[1] == 3 and color is not None:
            values = np.clip(values, 0.0, limit)
        else:
            values = np.clip(values, min(0.0, limit), max(0.0, limit))
    elif op == "symmetrize":
        color_v = values if color is not None else None
        density_v = values if scalar is not None else None
        direction_v = values if vector is not None else None
        world = _world_positions(obj)
        low = weights >= 0.5
        color_v, density_v, direction_v, _confidence = _mirror_x(
            world,
            color_v,
            density_v,
            direction_v,
            np.ones(len(world)),
            low,
        )
        if color is not None:
            values = color_v
        elif scalar is not None:
            values = density_v
        else:
            values = direction_v
    if color is not None:
        _write_color(mesh, attr_name, values)
    elif vector is not None:
        _write_vector(mesh, attr_name, values)
    else:
        _write_float(mesh, attr_name, values)
    mesh.update()
    return {
        "ok": True,
        "committed": True,
        "object": obj.name,
        "map": key,
        "attribute": attr_name,
        "op": op,
        "range": _range_of(values),
        "checkpoint": _undo("ref_maps_edit"),
    }


def _edit_target(value, values, path: str):
    if values.ndim == 1:
        return _number(value, path)
    target = _vec3(value, path) if not isinstance(value, (int, float)) or isinstance(value, bool) else np.full(values.shape[1], _number(value, path))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return np.full(values.shape[1], float(value))
    return target


def _export_action(spec: dict) -> dict:
    spec = _keys(spec, "export", ("object", "maps", "resolution", "uv", "dir", "format", "margin_px"))
    obj = _mesh_object(spec["object"], "export.object")
    if _uv_layer(obj.data, spec.get("uv")) is None:
        _fail("NO_UV", "export needs a UV map. Run blinder_uv or blinder_uv_pipeline.", "export", {})
    if not isinstance(spec.get("dir"), str) or not spec["dir"]:
        _fail("INVALID_PARAM", "export.dir must be a directory.", "export.dir", {})
    names = (_read_provenance(obj.data) or {}).get("attributes") or _attribute_names(None)
    wanted = spec.get("maps")
    if not isinstance(wanted, list) or not wanted:
        _fail("INVALID_PARAM", "export.maps must be a non-empty list.", "export.maps", {})
    arrays = {}
    for key in wanted:
        attr = names.get(key, key)
        if key == "color":
            values = _read_color(obj.data, attr)
        elif key == "direction":
            values = _read_vector(obj.data, attr)
        elif key == "length_source":
            values = _read_int(obj.data, attr)
        else:
            values = _read_float(obj.data, attr)
        if values is None:
            _fail("INVALID_PARAM", f"Map {key!r} is not on the mesh.", "export.maps", {"attribute": attr})
        arrays[key] = np.asarray(values, dtype=np.float64)
    textures = {
        "resolution": spec["resolution"],
        "uv": spec.get("uv"),
        "dir": spec["dir"],
        "format": spec.get("format", "png"),
        "margin_px": spec.get("margin_px", 0),
    }
    written = _bake_textures(obj, names, arrays, textures, [])
    return {"ok": True, "committed": True, "object": obj.name, "textures": written}


def _to_groom_action(spec: dict) -> dict:
    from ..sculpt.mesh import from_object

    spec = _keys(spec, "to_groom", ("object", "groom", "mapping", "dry_run"))
    obj = _mesh_object(spec["object"], "to_groom.object")
    dry_run = bool(spec.get("dry_run", False))
    names = (_read_provenance(obj.data) or {}).get("attributes") or _attribute_names(None)
    direction = _read_vector(obj.data, names["direction"])
    if direction is None:
        _fail(
            "GROOM_TOOL_INPUT_MISSING",
            "to_groom needs a direction attribute. Sample direction first. Route (b) attribute sockets are not on blinder_groom.",
            "to_groom",
            {"attribute": names["direction"], "route": "guides"},
        )
    length = _read_float(obj.data, names["length"])
    length_note = "attribute"
    if length is None:
        length = np.full(len(direction), _LENGTH_DEFAULT["custom"], dtype=np.float64)
        length_note = "default"
    density = _read_float(obj.data, names["density"])
    if density is None:
        density = np.ones(len(direction), dtype=np.float64)
    world = _world_positions(obj)
    mesh_arrays = from_object(obj)
    spacing = max(mesh_arrays.mean_edge_m * 4.0, mesh_arrays.diagonal_m / 12.0, 1e-4)
    indices = _pick_guides(world, direction, length, density, spacing, seed=0)
    if not indices:
        _fail(
            "GROOM_TOOL_INPUT_MISSING",
            "No vertex has a direction and a length, so there are no guide curves.",
            "to_groom",
            {"route": "guides"},
        )
    polylines = _guide_polylines(world, direction, length, indices)
    curve_name = f"{obj.name}_ref_guides"
    groom_name = spec.get("groom")
    if groom_name is not None and (not isinstance(groom_name, str) or not groom_name):
        _fail("INVALID_PARAM", "to_groom.groom must be a groom object name.", "to_groom.groom", {})
    call = {
        "tool": "blinder_groom_guides",
        "method": "groom.guides",
        "arguments": {
            "name": groom_name,
            "guides": [curve_name],
        },
    }
    hint = {
        "route": "a",
        "guide_count": len(polylines),
        "curve_object": curve_name,
        "points_per_guide": 4,
        "length": length_note,
        "spacing_m": spacing,
        "call": call,
        "guides": [
            {"vertex": int(index), "points": line}
            for index, line in zip(indices, polylines)
        ],
    }
    if dry_run:
        return {
            "ok": True,
            "committed": False,
            "dry_run": True,
            "object": obj.name,
            "guide_count": len(polylines),
            "call": call,
            "groom_hint": hint,
            "created": [],
        }
    if not groom_name:
        _fail(
            "GROOM_TOOL_INPUT_MISSING",
            "Pass groom to commit, or dry_run to preview the blinder_groom_guides call.",
            "to_groom.groom",
            {"route": "guides"},
        )
    from .. import api

    try:
        api.get_object(groom_name)
    except (KeyError, TypeError) as exc:
        _fail("GROOM_TOOL_INPUT_MISSING", str(exc), "to_groom.groom", {})
    created = _create_guide_object(curve_name, polylines)
    from ..groom import groom_guides

    groom_guides(groom_name, [created])
    return {
        "ok": True,
        "committed": True,
        "dry_run": False,
        "object": obj.name,
        "guide_count": len(polylines),
        "call": call,
        "groom_hint": hint,
        "created": [created],
        "checkpoint": _undo("ref_maps_groom"),
    }


def ref_maps(*, action=None, **extra):
    """Run one ``blinder_ref_maps`` action. Returns the report, or ``{ok: false, error}``."""
    request_id = None
    try:
        if extra:
            unknown = sorted(extra)
            _fail("INVALID_PARAM", f"Unknown key {unknown[0]!r}.", unknown[0], {"valid_keys": ["action"]})
        if not isinstance(action, dict):
            _fail("INVALID_PARAM", "action must be an object with one of sample, inspect, edit, export, to_groom.", "action", {})
        unknown = sorted(set(action) - {"sample", "inspect", "edit", "export", "to_groom"})
        if unknown:
            _fail("INVALID_PARAM", f"Unknown action {unknown[0]!r}.", f"action.{unknown[0]}", {})
        chosen = [key for key in ("sample", "inspect", "edit", "export", "to_groom") if key in action]
        if len(chosen) != 1:
            _fail("INVALID_PARAM", "action needs exactly one of sample, inspect, edit, export, to_groom.", "action", {})
        key = chosen[0]
        body = action[key]
        if isinstance(body, dict):
            request_id = body.get("request_id") if isinstance(body.get("request_id"), str) else None
        if key == "sample":
            return _sample_action(body)
        if key == "inspect":
            return _inspect_action(body)
        if key == "edit":
            return _edit_action(body)
        if key == "export":
            return _export_action(body)
        return _to_groom_action(body)
    except RefMapError as exc:
        return exc.as_dict(request_id)


def _self_check() -> None:
    """Numpy checks for the structure tensor, doubled-angle average, and projection."""
    height, width = 64, 64
    y, x = np.mgrid[0:height, 0:width]
    vertical = 0.5 + 0.5 * np.sin(x * (2.0 * math.pi / 8.0))
    valid = np.ones((height, width), dtype=bool)
    valid[:4, :] = False
    valid[-4:, :] = False
    valid[:, :4] = False
    valid[:, -4:] = False
    cos_u, sin_v, coherence = structure_orientation(vertical, 2.0, valid)
    interior = coherence > 0.2
    angle = np.arctan2(sin_v[interior], cos_u[interior])
    delta = np.abs((angle - math.pi / 2.0 + math.pi / 2.0) % math.pi - math.pi / 2.0)
    vertical_deg = float(np.degrees(delta.mean()))
    if vertical_deg > 1.0:
        raise SystemExit(f"vertical stripe error {vertical_deg} deg")
    horizontal = 0.5 + 0.5 * np.sin(y * (2.0 * math.pi / 8.0))
    cos_u, sin_v, coherence = structure_orientation(horizontal, 2.0, valid)
    interior = coherence > 0.2
    angle = np.arctan2(sin_v[interior], cos_u[interior])
    delta = np.abs((angle - 0.0 + math.pi / 2.0) % math.pi - math.pi / 2.0)
    horizontal_deg = float(np.degrees(delta.mean()))
    if horizontal_deg > 1.0:
        raise SystemExit(f"horizontal stripe error {horizontal_deg} deg")
    scalar = _stat_combine(
        [np.array([1.0, 2.0]), np.array([3.0, 4.0])],
        [np.array([1.0, 0.0]), np.array([1.0, 1.0])],
        "mean",
    )
    if not np.allclose(scalar, [2.0, 4.0]):
        raise SystemExit(f"scalar combine {scalar}")
    color_stack = _stat_combine(
        [np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]), np.array([[0.0, 0.0, 1.0], [0.0, 1.0, 0.0]])],
        [np.ones(2), np.array([0.0, 1.0])],
        "median",
    )
    if color_stack.shape != (2, 3) or not np.isfinite(color_stack).all():
        raise SystemExit(f"color median {color_stack}")

    tangents = np.zeros((1, 2, 3), dtype=np.float64)
    tangents[0, 0] = (1.0, 0.0, 0.0)
    tangents[0, 1] = (-1.0, 0.0, 0.0)
    direction, coherence = average_tangent_field(tangents, np.ones((1, 2)), np.array([[0.0, 0.0, 1.0]]))
    if float(coherence[0]) < 0.99 or abs(abs(direction[0, 0]) - 1.0) > 1e-6 or abs(direction[0, 1]) > 1e-6:
        raise SystemExit(f"doubled-angle cancelled: {direction} coherence {coherence}")
    crossed = np.zeros((1, 2, 3), dtype=np.float64)
    crossed[0, 0] = (1.0, 0.0, 0.0)
    crossed[0, 1] = (0.0, 1.0, 0.0)
    _unused, cross_coh = average_tangent_field(crossed, np.ones((1, 2)), np.array([[0.0, 0.0, 1.0]]))
    if float(cross_coh[0]) > 0.05:
        raise SystemExit(f"perpendicular tangents stayed coherent: {cross_coh}")

    # Camera at z=4 looking down -Z. Frame corners follow world_to_camera_view's index rules.
    rows = np.array([[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, -4.0]], dtype=np.float64)
    frame = [np.array([0.0, 1.0, -1.0]), np.array([1.0, -1.0, -1.0]), np.array([-1.0, 0.0, -1.0])]
    matrix = projection_matrix(rows, frame, 100, 100, ortho=False)
    points = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [-0.5, 0.4, 0.0]], dtype=np.float64)
    pixels, front = _apply_project(points, matrix)

    def clone(point):
        cam = rows[:, :3] @ point + rows[:, 3]
        z = -cam[2]
        scaled = []
        for corner in frame:
            scaled.append(-(corner / (corner[2] / z)))
        min_x, max_x = scaled[2][0], scaled[1][0]
        min_y, max_y = scaled[1][1], scaled[0][1]
        ndc_x = (cam[0] - min_x) / (max_x - min_x)
        ndc_y = (cam[1] - min_y) / (max_y - min_y)
        return np.array([ndc_x * 100.0, (1.0 - ndc_y) * 100.0])

    worst = 0.0
    for point, pixel, is_front in zip(points, pixels, front):
        if not is_front:
            raise SystemExit("expected the plane in front of the camera")
        worst = max(worst, float(np.linalg.norm(pixel - clone(point))))
    if worst > 1e-6:
        raise SystemExit(f"projection mismatch {worst}")

    # Image +v (down) on this camera is world -Y. Lift the center pixel's +v through the plane z=0.
    center = np.array([[50.0, 50.0]])
    pair = np.concatenate((center - np.array([[0.0, 2.0]]), center + np.array([[0.0, 2.0]])), axis=0)
    homogeneous = np.column_stack((pair, np.ones(len(pair))))
    origin = np.linalg.solve(matrix[:, :3], -matrix[:, 3])
    rays = np.linalg.solve(matrix[:, :3], homogeneous.T).T
    rays /= np.linalg.norm(rays, axis=1, keepdims=True)
    origins = np.repeat(origin[None, :], len(pair), axis=0)
    point = np.array([[0.0, 0.0, 0.0]])
    normal = np.array([[0.0, 0.0, 1.0]])
    tangent, ok = lift_from_rays(origins, rays, point, normal)
    if not bool(ok[0]):
        raise SystemExit("lift missed the plane")
    tangent = tangent[0]
    # +v is the second sample minus the first, which lift_from_rays already orders as hit1 - hit0.
    if tangent[1] >= -0.9 or abs(tangent[0]) > 0.05 or abs(tangent[2]) > 0.05:
        raise SystemExit(f"image +v did not lift to -Y: {tangent}")
    print(
        f"refmaps self-check: vertical {vertical_deg:.4f} deg, horizontal {horizontal_deg:.4f} deg, "
        f"projection {worst:.3g} px, lift {tangent.tolist()}"
    )


if __name__ == "__main__":
    _self_check()
