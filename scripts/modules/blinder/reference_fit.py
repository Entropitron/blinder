# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Align a candidate image to a reference and score the residual.

``compare_images`` loads both images through Blinder's image API and returns a
JSON object. Coordinates start at the top-left of the image as displayed, with
``x`` to the right and ``y`` down.

The fitted model maps a candidate pixel onto the reference::

    x_ref = scale * x_candidate + translation[0]
    y_ref = scale * y_candidate + translation[1]

Scale is uniform. Rotation is not part of the model. Two or more landmarks
determine the scale and translation by least squares. Without landmarks the
scale is the ratio of foreground RMS radii about the centroids, and the
translation aligns those centroids. ``fit=False`` keeps scale 1 and a zero
translation. Images of the same size are compared on that grid. Images of
different sizes are placed with that same uniform scale, centered, onto the
reference grid first; that path is reported as ``fit.source`` ``resample``
and does not change a same-size comparison. The placement does not stretch
a 4:3 image into a square.

An explicit mask is a bool or float array, or an image path. A float mask is
foreground at 0.5 only when some pixels are clearly foreground (at or above
0.75). A mask with no clear foreground is rejected: values sitting between
0.25 and 0.75 are an ambiguous empty mask, and a blank mask is empty. With no
explicit mask, the silhouette uses alpha when the image is not fully opaque.
An opaque image uses distance from the border color, so a flat studio
backdrop is background and a bright subject on black stays foreground.

Residual overlays tint each region by photometric error inside the silhouette
overlap and by full error where the silhouettes disagree. ``overlay_dir``
writes ``reference_residual.png`` and ``candidate_residual.png``.

``fit_calibrated_cameras`` estimates an independent OpenCV pose for each view
from 2D-3D correspondences and known intrinsics. The camera looks along +Z,
with +X right and +Y down, so ``X_camera = R @ X_world + t``. Each view needs
at least six non-planar correspondences. Lens distortion is not modeled, the
3D points stay fixed, and poses are not a Blender camera matrix (Blender looks
down -Z with Y up).
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping, Sequence
from typing import Any

import blinder
import numpy as np

_MIN_FOREGROUND = 4
_CLEAR_FOREGROUND = 0.75
_CLEAR_BACKGROUND = 0.25
_EDGE_TOLERANCE_PX = 1.5
_REGION_COLORS = (
    (0.90, 0.25, 0.20),
    (0.20, 0.75, 0.35),
    (0.25, 0.45, 0.95),
    (0.95, 0.75, 0.15),
)
_LUMA = np.array((0.2126, 0.7152, 0.0722), dtype=np.float64)

_image_serial = 0


def compare_images(
    reference_path: str,
    candidate_path: str,
    *,
    mask: str | np.ndarray | None = None,
    reference_mask: str | np.ndarray | None = None,
    candidate_mask: str | np.ndarray | None = None,
    reference_envelope: Mapping[str, str] | None = None,
    fit: bool = True,
    landmarks: Sequence[Mapping[str, Any]] | None = None,
    regions: Sequence[Mapping[str, Any]] | None = None,
    overlay_dir: str | None = None,
) -> dict[str, Any]:
    """Compare ``candidate_path`` to ``reference_path`` and return a JSON object.

    ``reference_mask`` overrides ``mask`` for the reference, and
    ``candidate_mask`` overrides it for the candidate. A shared ``mask`` is
    applied in each image's own pixel grid, so both images must match its size.
    With ``fit=False``, optional inner and outer masks bound the reference
    labels. They never change the nominal score or registration.

    The object has ``reference``, ``candidate``, ``masks``, ``fit``,
    ``metrics``, ``regions``, and ``overlays``. ``fit`` reports ``scale`` and
    ``translation`` as ``[x, y]`` in reference pixels. ``metrics`` holds
    ``silhouette_iou``, ``mean_abs_residual``, ``edges``, and ``landmarks``.
    """
    reference = _load_rgba(reference_path)
    candidate = _load_rgba(candidate_path)
    resampled = False
    if (
        not fit
        and mask is None
        and reference_mask is None
        and candidate_mask is None
        and reference.shape[:2] != candidate.shape[:2]
    ):
        candidate = letterbox_rgba(candidate, int(reference.shape[0]), int(reference.shape[1]))
        resampled = True
    ref_mask, ref_source = _resolve_mask(mask, reference_mask, reference, "reference")
    cand_mask, cand_source = _resolve_mask(mask, candidate_mask, candidate, "candidate")
    parsed = _parse_landmarks(landmarks) if landmarks is not None else None
    scale, translation, fit_source = _solve_image_fit(
        ref_mask,
        cand_mask,
        reference.shape,
        candidate.shape,
        parsed,
        fit=fit,
    )
    ref_rgb = reference[:, :, :3]
    cand_rgb = candidate[:, :, :3]
    warped_rgb, warped_mask = _warp_candidate(cand_rgb, cand_mask, scale, translation, reference.shape[:2])
    bounds = None
    if reference_envelope is not None:
        if fit:
            raise ValueError("Use fit=false for fixed-registration IoU bounds")
        inner = _explicit_mask(reference_envelope["inner"], ref_mask.shape, "inner")
        outer = _explicit_mask(reference_envelope["outer"], ref_mask.shape, "outer")
        if (inner & ~ref_mask).any() or (ref_mask & ~outer).any():
            raise ValueError("Expected inner ⊆ reference foreground ⊆ outer")
        # Worst: omit ambiguous hits and include every ambiguous miss.
        # Best: include ambiguous hits only. These extrema are attainable
        # over *arbitrary* masks between the two supplied sets.
        bounds = {
            "minimum": float((inner & warped_mask).sum() / (outer | warped_mask).sum()),
            "maximum": float((outer & warped_mask).sum() / (inner | warped_mask).sum()),
            "uncertain_pixels": int((outer ^ inner).sum()),
            "definite_false_positive_pixels": int((warped_mask & ~outer).sum()),
            "definite_false_negative_pixels": int((inner & ~warped_mask).sum()),
        }
    photometric, overlap = _photometric(ref_rgb, warped_rgb, ref_mask, warped_mask)
    region_rows = _region_table(
        regions,
        reference.shape[1],
        reference.shape[0],
        ref_mask,
        warped_mask,
        photometric,
        overlap,
    )
    payload: dict[str, Any] = {
        "reference": _image_record(reference_path, reference),
        "candidate": _image_record(candidate_path, candidate),
        "masks": {
            "reference": {"source": ref_source, "pixels": int(np.count_nonzero(ref_mask))},
            "candidate": {"source": cand_source, "pixels": int(np.count_nonzero(cand_mask))},
        },
        "fit": {
            "model": "scale_translation",
            "enabled": bool(fit),
            "source": "resample" if resampled else fit_source,
            "scale": float(scale),
            "translation": [float(translation[0]), float(translation[1])],
        },
        "metrics": {
            "silhouette_iou": _iou(ref_mask, warped_mask),
            "mean_abs_residual": _mean_or_none(photometric, overlap),
            "edges": _edge_metrics(ref_mask, warped_mask),
            "landmarks": _landmark_metrics(parsed, ref_mask, cand_mask, scale, translation),
        },
        "regions": region_rows,
        "overlays": _write_overlays(
            overlay_dir,
            ref_rgb,
            cand_rgb,
            ref_mask,
            cand_mask,
            scale,
            translation,
            region_rows,
        ),
    }
    if bounds is not None:
        payload["metrics"]["silhouette_iou_bounds"] = bounds
    return _json_object(payload)


def fit_calibrated_cameras(
    views: Sequence[Mapping[str, Any]],
    *,
    intrinsics: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Fit one calibrated OpenCV pose per view. Returns a JSON object.

    Each view supplies ``points_2d`` (N x 2) and ``points_3d`` (N x 3). Intrinsics
    are ``fx``, ``fy``, ``cx``, ``cy``, and optional ``skew``, either on the view
    or in the shared ``intrinsics`` argument. ``points_3d`` are in world units and
    are not refined.
    """
    if isinstance(views, Mapping) or isinstance(views, (str, bytes)) or not isinstance(views, Sequence):
        raise ValueError("views must be a sequence of view correspondences")
    if len(views) == 0:
        raise ValueError("views must contain at least one camera")
    solved: list[dict[str, Any]] = []
    square_error = 0.0
    point_count = 0
    for index, view in enumerate(views):
        record, sse, count = _fit_one_camera(view, index, intrinsics)
        solved.append(record)
        square_error += sse
        point_count += count
    pooled = math.sqrt(square_error / point_count)
    return _json_object(
        {
            "convention": "opencv",
            "views": solved,
            "reprojection_rmse_px": pooled,
        }
    )


def _image_record(path: str, rgba: np.ndarray) -> dict[str, Any]:
    return {"path": os.path.abspath(path), "width": int(rgba.shape[1]), "height": int(rgba.shape[0])}


def _json_object(payload: dict[str, Any]) -> dict[str, Any]:
    encoded = json.dumps(payload, allow_nan=False)
    decoded = json.loads(encoded)
    if not isinstance(decoded, dict):
        raise TypeError("result must be a JSON object")
    return decoded


def _load_rgba(path: str, *, max_pixels: int | None = None) -> np.ndarray:
    """Load an image as float64 HxWx4 with row 0 at the top of the display."""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(abs_path)
    image = blinder.data.images.load(abs_path, check_existing=False)
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1:
            raise ValueError(f"{abs_path} has no pixels")
        if max_pixels is not None and width * height > max_pixels:
            raise ValueError(f"Expected at most {max_pixels} pixels, got {width}x{height}")
        buffer = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buffer)
    finally:
        blinder.data.images.remove(image)
    if buffer.size != width * height * 4:
        raise ValueError(f"{abs_path} is not an RGBA image ({width}x{height})")
    # Blinder stores the first row at the bottom of the displayed image.
    bottom_up = buffer.reshape((height, width, 4))
    return np.ascontiguousarray(bottom_up[::-1], dtype=np.float64)


def _save_rgba(path: str, rgba: np.ndarray) -> str:
    global _image_serial
    abs_path = os.path.abspath(path)
    directory = os.path.dirname(abs_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    height, width = int(rgba.shape[0]), int(rgba.shape[1])
    _image_serial += 1
    image = blinder.data.images.new(f"__blinder_reference_fit_{_image_serial}", width=width, height=height, alpha=True)
    try:
        image.colorspace_settings.name = "Non-Color"
        stored = np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0), dtype=np.float32)
        image.pixels.foreach_set(stored.ravel())
        image.filepath_raw = abs_path
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)
    return abs_path


def _resolve_mask(
    shared: str | np.ndarray | None,
    explicit: str | np.ndarray | None,
    rgba: np.ndarray,
    label: str,
) -> tuple[np.ndarray, str]:
    chosen = explicit if explicit is not None else shared
    if chosen is None:
        return _require_foreground(_silhouette(rgba), f"{label} silhouette"), "silhouette"
    return _explicit_mask(chosen, rgba.shape[:2], label), "explicit"


def _explicit_mask(chosen: str | np.ndarray, shape: tuple[int, int], label: str) -> np.ndarray:
    if isinstance(chosen, str):
        loaded = _load_rgba(chosen)
        if loaded.shape[:2] != shape:
            raise ValueError(
                f"{label} mask is {loaded.shape[1]}x{loaded.shape[0]} and the image is {shape[1]}x{shape[0]}"
            )
        return _foreground_from_soft(_mask_channel(loaded), f"{label} mask")
    array = np.asarray(chosen)
    if array.shape[:2] != shape:
        width = int(array.shape[1]) if array.ndim >= 2 else 0
        height = int(array.shape[0]) if array.ndim >= 1 else 0
        raise ValueError(f"{label} mask is {width}x{height} and the image is {shape[1]}x{shape[0]}")
    if array.dtype == np.bool_ and array.ndim == 2:
        return _require_foreground(np.array(array, dtype=bool, copy=True), f"{label} mask")
    return _foreground_from_soft(_soft_values(array), f"{label} mask")


def _mask_channel(rgba: np.ndarray) -> np.ndarray:
    alpha = rgba[:, :, 3]
    if float(np.max(alpha) - np.min(alpha)) > 0.02:
        return alpha
    return rgba[:, :, :3] @ _LUMA


def _soft_values(array: np.ndarray) -> np.ndarray:
    if array.ndim == 3:
        channels = int(array.shape[2])
        if channels == 1:
            values = array[:, :, 0]
        elif channels >= 3:
            values = _mask_channel(_as_rgba(array))
        else:
            raise ValueError("mask array must be HxW, HxWx1, HxWx3, or HxWx4")
    elif array.ndim == 2:
        values = array
    else:
        raise ValueError("mask array must be HxW or HxWxC")
    integer = np.issubdtype(array.dtype, np.integer)
    soft = np.asarray(values, dtype=np.float64)
    if integer and soft.size and float(np.max(soft)) > 1.0:
        soft = soft / 255.0
    return soft


def _as_rgba(array: np.ndarray) -> np.ndarray:
    channels = int(array.shape[2])
    if channels == 4:
        return np.asarray(array, dtype=np.float64)
    rgba = np.zeros((array.shape[0], array.shape[1], 4), dtype=np.float64)
    rgba[:, :, :3] = np.asarray(array[:, :, :3], dtype=np.float64)
    rgba[:, :, 3] = 1.0
    return rgba


def _foreground_from_soft(values: np.ndarray, label: str) -> np.ndarray:
    if values.ndim != 2:
        raise ValueError(f"{label} must be a 2D mask")
    soft = np.asarray(values, dtype=np.float64)
    if not np.isfinite(soft).all():
        raise ValueError(f"{label} contains a non-finite value")
    clear_foreground = soft >= _CLEAR_FOREGROUND
    clear_background = soft <= _CLEAR_BACKGROUND
    band = ~(clear_foreground | clear_background)
    if int(np.count_nonzero(clear_foreground)) < _MIN_FOREGROUND:
        if int(np.count_nonzero(band)) > 0:
            raise ValueError(
                f"{label} is an ambiguous empty mask: "
                f"{int(np.count_nonzero(clear_foreground))} pixels are clearly foreground and "
                f"{int(np.count_nonzero(band))} pixels lie between {_CLEAR_BACKGROUND} and {_CLEAR_FOREGROUND}"
            )
        raise ValueError(f"{label} is empty ({int(np.count_nonzero(clear_foreground))} foreground pixels)")
    return soft >= 0.5


def _require_foreground(mask: np.ndarray, label: str) -> np.ndarray:
    if int(np.count_nonzero(mask)) < _MIN_FOREGROUND:
        raise ValueError(f"{label} is empty ({int(np.count_nonzero(mask))} foreground pixels)")
    return mask


def _backdrop_distance(rgb: np.ndarray, bg: np.ndarray) -> np.ndarray:
    """Rec. 601 distance from ``bg``. A flat studio gray and a black field both sit at 0."""
    diff = rgb - bg
    return np.sqrt(0.299 * diff[..., 0] ** 2 + 0.587 * diff[..., 1] ** 2 + 0.114 * diff[..., 2] ** 2)


def _silhouette(rgba: np.ndarray) -> np.ndarray:
    """Foreground mask.

    A cutout uses alpha. An opaque image on a near-black field uses luminance
    ``>= 0.02``, including a binary mask whose subject crosses the frame edge.
    A field with no near-black pixels (a studio backdrop around 0.08 gray, or
    brighter after the view transform) uses distance from the border color.
    The old luminance cut scored that backdrop as the mesh, so a subject that
    covered a fraction of the frame scored that fraction as its IoU.
    """
    alpha = rgba[:, :, 3]
    if float(np.min(alpha)) < 0.99:
        return alpha >= 0.5
    rgb = rgba[:, :, :3]
    if int(rgb.shape[0]) < 2 or int(rgb.shape[1]) < 2:
        return np.zeros(rgb.shape[:2], dtype=bool)
    luma = rgb @ _LUMA
    # A real black field. Luminance keeps a light or dark subject, and it
    # still works when that subject runs off the frame.
    if float(np.percentile(luma, 5)) < 0.02 and float(np.mean(luma >= 0.02)) > 0.001:
        return luma >= 0.02
    border = np.concatenate(
        (rgb[0, :, :], rgb[-1, :, :], rgb[1:-1, 0, :], rgb[1:-1, -1, :]),
        axis=0,
    )
    bg = np.median(border, axis=0)
    dist = _backdrop_distance(rgb, bg)
    max_dist = float(dist.max()) if dist.size else 0.0
    if max_dist < 1e-4:
        return np.zeros(rgb.shape[:2], dtype=bool)
    border_dist = _backdrop_distance(border, bg)
    bg_noise = float(np.percentile(border_dist, 95))
    # A subject that crosses the border is not backdrop noise. Scaling the
    # cut by that spread erases the whole mask.
    noise_term = bg_noise * 2.5 if bg_noise <= 0.05 else 0.0
    auto_thresh = max(0.08, noise_term, min(0.18, max_dist * 0.25))
    return dist >= auto_thresh


def _parse_landmarks(landmarks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(landmarks, (str, bytes)) or not isinstance(landmarks, Sequence):
        raise ValueError("landmarks must be a sequence of correspondences")
    parsed: list[dict[str, Any]] = []
    for index, item in enumerate(landmarks):
        if not isinstance(item, Mapping):
            raise ValueError(f"landmark {index} must be a mapping with reference and candidate points")
        try:
            reference = (float(item["reference"][0]), float(item["reference"][1]))
            candidate = (float(item["candidate"][0]), float(item["candidate"][1]))
        except (KeyError, TypeError, IndexError, ValueError) as exc:
            raise ValueError(f"landmark {index} needs reference and candidate [x, y] points") from exc
        if not all(math.isfinite(value) for value in reference + candidate):
            raise ValueError(f"landmark {index} contains a non-finite coordinate")
        name = item.get("name", f"landmark_{index}")
        if not isinstance(name, str) or not name:
            raise ValueError(f"landmark {index} name must be a non-empty string")
        parsed.append({"name": name, "reference": reference, "candidate": candidate})
    if len(parsed) < 2:
        raise ValueError("scale and translation need at least two landmarks")
    return parsed


def _solve_image_fit(
    ref_mask: np.ndarray,
    cand_mask: np.ndarray,
    ref_shape: tuple[int, ...],
    cand_shape: tuple[int, ...],
    landmarks: list[dict[str, Any]] | None,
    *,
    fit: bool,
) -> tuple[float, np.ndarray, str]:
    if not fit:
        if ref_shape[:2] != cand_shape[:2]:
            raise ValueError("images differ in size and fit is disabled")
        return 1.0, np.zeros(2, dtype=np.float64), "identity"
    if landmarks is not None:
        scale, translation = _fit_landmarks(landmarks)
        source = "landmarks"
    else:
        scale, translation = _fit_moments(ref_mask, cand_mask)
        source = "mask_moments"
    if not math.isfinite(scale) or scale <= 1e-6 or scale > 1e6:
        raise ValueError(f"fitted scale {scale} is not usable")
    if not np.isfinite(translation).all():
        raise ValueError("fitted translation is not finite")
    return scale, translation, source


def _fit_landmarks(landmarks: list[dict[str, Any]]) -> tuple[float, np.ndarray]:
    count = len(landmarks)
    design = np.zeros((count * 2, 3), dtype=np.float64)
    target = np.zeros(count * 2, dtype=np.float64)
    for index, landmark in enumerate(landmarks):
        cx, cy = landmark["candidate"]
        rx, ry = landmark["reference"]
        design[index * 2, 0] = cx
        design[index * 2, 1] = 1.0
        design[index * 2 + 1, 0] = cy
        design[index * 2 + 1, 2] = 1.0
        target[index * 2] = rx
        target[index * 2 + 1] = ry
    if np.linalg.matrix_rank(design, tol=1e-8) < 3:
        raise ValueError("landmarks do not determine a scale and translation")
    scale, tx, ty = np.linalg.lstsq(design, target, rcond=None)[0]
    if float(scale) <= 0.0:
        raise ValueError("fitted scale is not positive")
    return float(scale), np.array((float(tx), float(ty)), dtype=np.float64)


def _mask_moments(mask: np.ndarray) -> tuple[float, float, float]:
    ys, xs = np.nonzero(mask)
    xs = xs.astype(np.float64)
    ys = ys.astype(np.float64)
    cx = float(xs.mean())
    cy = float(ys.mean())
    rms = float(np.sqrt(np.mean((xs - cx) ** 2 + (ys - cy) ** 2)))
    return cx, cy, rms


def _fit_moments(ref_mask: np.ndarray, cand_mask: np.ndarray) -> tuple[float, np.ndarray]:
    cx_r, cy_r, rms_r = _mask_moments(ref_mask)
    cx_c, cy_c, rms_c = _mask_moments(cand_mask)
    if rms_c <= 1e-8 or rms_r <= 1e-8:
        raise ValueError("mask is ambiguous: foreground has no spatial extent")
    scale = rms_r / rms_c
    if scale <= 0.0:
        raise ValueError("fitted scale is not positive")
    translation = np.array((cx_r - scale * cx_c, cy_r - scale * cy_c), dtype=np.float64)
    return float(scale), translation


def _bilinear(image: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    height, width = int(image.shape[0]), int(image.shape[1])
    valid = (xs >= 0.0) & (ys >= 0.0) & (xs <= width - 1) & (ys <= height - 1)
    x_clip = np.clip(xs, 0.0, width - 1)
    y_clip = np.clip(ys, 0.0, height - 1)
    x0 = np.floor(x_clip).astype(np.int64)
    y0 = np.floor(y_clip).astype(np.int64)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    tx = x_clip - x0
    ty = y_clip - y0
    if image.ndim == 2:
        sample = (
            image[y0, x0] * (1.0 - tx) * (1.0 - ty)
            + image[y0, x1] * tx * (1.0 - ty)
            + image[y1, x0] * (1.0 - tx) * ty
            + image[y1, x1] * tx * ty
        )
        return np.where(valid, sample, 0.0), valid
    tx = tx[..., None]
    ty = ty[..., None]
    sample = (
        image[y0, x0] * (1.0 - tx) * (1.0 - ty)
        + image[y0, x1] * tx * (1.0 - ty)
        + image[y1, x0] * (1.0 - tx) * ty
        + image[y1, x1] * tx * ty
    )
    return np.where(valid[..., None], sample, 0.0), valid


def letterbox_rgba(image: np.ndarray, height: int, width: int) -> np.ndarray:
    """Place ``image`` inside ``height`` by ``width`` with one uniform scale, centered.

    The leftover bars stay empty. A square source filling a square target matches
    a plain resample. A 4:3 source keeps its aspect.
    """
    src_h, src_w = int(image.shape[0]), int(image.shape[1])
    if src_h == height and src_w == width:
        return image
    scale = min(float(height) / float(src_h), float(width) / float(src_w))
    new_h = max(1, min(int(height), int(round(src_h * scale))))
    new_w = max(1, min(int(width), int(round(src_w * scale))))
    resized = resample_rgba(image, new_h, new_w)
    out = np.zeros((int(height), int(width), int(image.shape[2])), dtype=np.float64)
    y0 = (int(height) - new_h) // 2
    x0 = (int(width) - new_w) // 2
    out[y0 : y0 + new_h, x0 : x0 + new_w] = resized
    return out


def resample_rgba(image: np.ndarray, height: int, width: int) -> np.ndarray:
    """Bilinear resample onto ``height`` by ``width``. The same shape is returned unchanged."""
    src_h, src_w = int(image.shape[0]), int(image.shape[1])
    if src_h == height and src_w == width:
        return image
    rows, cols = np.mgrid[0:height, 0:width]
    xs = (cols.astype(np.float64) + 0.5) * src_w / float(width) - 0.5
    ys = (rows.astype(np.float64) + 0.5) * src_h / float(height) - 0.5
    sampled, valid = _bilinear(image, xs, ys)
    if image.ndim == 2:
        return np.where(valid, sampled, 0.0)
    return np.where(valid[..., None], sampled, 0.0)


def _warp_candidate(
    cand_rgb: np.ndarray,
    cand_mask: np.ndarray,
    scale: float,
    translation: np.ndarray,
    out_shape: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray]:
    height, width = out_shape
    rows, cols = np.mgrid[0:height, 0:width]
    xs = (cols.astype(np.float64) - float(translation[0])) / scale
    ys = (rows.astype(np.float64) - float(translation[1])) / scale
    warped_rgb, valid = _bilinear(cand_rgb, xs, ys)
    warped_soft, mask_valid = _bilinear(cand_mask.astype(np.float64), xs, ys)
    return warped_rgb, (warped_soft >= 0.5) & valid & mask_valid


def _photometric(
    ref_rgb: np.ndarray,
    warped_rgb: np.ndarray,
    ref_mask: np.ndarray,
    warped_mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    overlap = ref_mask & warped_mask
    residual = np.mean(np.abs(ref_rgb - warped_rgb), axis=2)
    return residual, overlap


def _mean_or_none(values: np.ndarray, mask: np.ndarray) -> float | None:
    count = int(np.count_nonzero(mask))
    if count == 0:
        return None
    return float(np.mean(values[mask]))


def _iou(reference: np.ndarray, candidate: np.ndarray) -> float:
    intersection = int(np.count_nonzero(reference & candidate))
    union = int(np.count_nonzero(reference | candidate))
    if union == 0:
        raise ValueError("silhouette comparison is empty")
    return intersection / union


def _boundary(mask: np.ndarray) -> np.ndarray:
    above = np.zeros_like(mask)
    below = np.zeros_like(mask)
    left = np.zeros_like(mask)
    right = np.zeros_like(mask)
    above[1:] = mask[:-1]
    below[:-1] = mask[1:]
    left[:, 1:] = mask[:, :-1]
    right[:, :-1] = mask[:, 1:]
    return mask & ~(above & below & left & right)


def _edge_distances(query: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Only boundary pixels contribute; avoid dense Python distance transforms."""
    from mathutils.kdtree import KDTree

    tree = KDTree(len(edges))
    for index, (y, x) in enumerate(edges.tolist()):
        tree.insert((x, y, 0), index)
    tree.balance()
    return np.fromiter((tree.find((x, y, 0))[2] for y, x in query.tolist()), dtype=float, count=len(query))


def _edge_metrics(ref_mask: np.ndarray, cand_mask: np.ndarray) -> dict[str, Any]:
    ref_edges = np.argwhere(_boundary(ref_mask))
    cand_edges = np.argwhere(_boundary(cand_mask))
    if not len(ref_edges) or not len(cand_edges):
        raise ValueError("edge map is empty")
    to_candidate = _edge_distances(ref_edges, cand_edges)
    to_reference = _edge_distances(cand_edges, ref_edges)
    precision = float(np.mean(to_reference <= _EDGE_TOLERANCE_PX))
    recall = float(np.mean(to_candidate <= _EDGE_TOLERANCE_PX))
    f1 = 0.0 if precision + recall == 0.0 else (2.0 * precision * recall) / (precision + recall)
    chamfer = 0.5 * (float(np.mean(to_candidate)) + float(np.mean(to_reference)))
    return {
        "chamfer_px": float(chamfer),
        "precision": precision,
        "recall": recall,
        "f1": float(f1),
        "tolerance_px": _EDGE_TOLERANCE_PX,
    }


def _extrema(mask: np.ndarray) -> list[dict[str, Any]]:
    ys, xs = np.nonzero(mask)
    picks = {
        "left": int(np.argmin(xs)),
        "right": int(np.argmax(xs)),
        "top": int(np.argmin(ys)),
        "bottom": int(np.argmax(ys)),
    }
    points = [
        {"name": "centroid", "x": float(xs.mean()), "y": float(ys.mean())},
    ]
    for name, index in picks.items():
        points.append({"name": name, "x": float(xs[index]), "y": float(ys[index])})
    return points


def _landmark_metrics(
    landmarks: list[dict[str, Any]] | None,
    ref_mask: np.ndarray,
    cand_mask: np.ndarray,
    scale: float,
    translation: np.ndarray,
) -> dict[str, Any]:
    if landmarks is not None:
        source = "explicit"
        pairs = [(item["reference"], item["candidate"]) for item in landmarks]
    else:
        source = "mask_extrema"
        reference_points = _extrema(ref_mask)
        candidate_points = _extrema(cand_mask)
        pairs = [
            ((item["x"], item["y"]), (other["x"], other["y"]))
            for item, other in zip(reference_points, candidate_points, strict=True)
        ]
    errors = []
    for reference, candidate in pairs:
        predicted_x = scale * candidate[0] + float(translation[0])
        predicted_y = scale * candidate[1] + float(translation[1])
        errors.append(math.hypot(predicted_x - reference[0], predicted_y - reference[1]))
    array = np.array(errors, dtype=np.float64)
    return {
        "source": source,
        "count": int(array.size),
        "rmse_px": float(np.sqrt(np.mean(array ** 2))),
        "median_px": float(np.median(array)),
        "mean_px": float(np.mean(array)),
        "max_px": float(np.max(array)),
    }


def _default_regions(width: int, height: int) -> list[dict[str, Any]]:
    mid_x = width // 2
    mid_y = height // 2
    return [
        {"name": "top_left", "bbox": [0, 0, mid_x, mid_y]},
        {"name": "top_right", "bbox": [mid_x, 0, width, mid_y]},
        {"name": "bottom_left", "bbox": [0, mid_y, mid_x, height]},
        {"name": "bottom_right", "bbox": [mid_x, mid_y, width, height]},
    ]


def _region_table(
    regions: Sequence[Mapping[str, Any]] | None,
    width: int,
    height: int,
    ref_mask: np.ndarray,
    warped_mask: np.ndarray,
    photometric: np.ndarray,
    overlap: np.ndarray,
) -> list[dict[str, Any]]:
    boxes = _coerce_regions(regions, width, height)
    rows: list[dict[str, Any]] = []
    for region in boxes:
        x0, y0, x1, y1 = region["bbox"]
        region_overlap = overlap[y0:y1, x0:x1]
        region_ref = ref_mask[y0:y1, x0:x1]
        region_cand = warped_mask[y0:y1, x0:x1]
        union = int(np.count_nonzero(region_ref | region_cand))
        rows.append(
            {
                "name": region["name"],
                "bbox": [x0, y0, x1, y1],
                "overlap_pixels": int(np.count_nonzero(region_overlap)),
                "mean_abs_residual": _mean_or_none(photometric[y0:y1, x0:x1], region_overlap),
                "silhouette_iou": None if union == 0 else _iou(region_ref, region_cand),
            }
        )
    return rows


def _coerce_regions(regions: Sequence[Mapping[str, Any]] | None, width: int, height: int) -> list[dict[str, Any]]:
    if regions is None:
        return _default_regions(width, height)
    if isinstance(regions, (str, bytes)) or not isinstance(regions, Sequence) or len(regions) == 0:
        raise ValueError("regions must be a non-empty sequence of named boxes")
    coerced: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, region in enumerate(regions):
        if not isinstance(region, Mapping):
            raise ValueError(f"region {index} must be a mapping with name and bbox")
        name = region.get("name")
        bbox = region.get("bbox")
        if not isinstance(name, str) or not name:
            raise ValueError(f"region {index} name must be a non-empty string")
        if name in seen:
            raise ValueError(f"region name {name!r} is repeated")
        seen.add(name)
        if not isinstance(bbox, Sequence) or isinstance(bbox, (str, bytes)) or len(bbox) != 4:
            raise ValueError(f"region {name!r} bbox must be [x0, y0, x1, y1]")
        try:
            x0 = max(0, int(math.floor(float(bbox[0]))))
            y0 = max(0, int(math.floor(float(bbox[1]))))
            x1 = min(width, int(math.ceil(float(bbox[2]))))
            y1 = min(height, int(math.ceil(float(bbox[3]))))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"region {name!r} bbox must be four numbers") from exc
        if x1 <= x0 or y1 <= y0:
            raise ValueError(f"region {name!r} bbox is empty")
        coerced.append({"name": name, "bbox": [x0, y0, x1, y1]})
    return coerced


def _labels_for_reference(shape: tuple[int, int], regions: list[dict[str, Any]]) -> np.ndarray:
    labels = np.full(shape, -1, dtype=np.int32)
    for index, region in enumerate(regions):
        x0, y0, x1, y1 = region["bbox"]
        block = labels[y0:y1, x0:x1]
        labels[y0:y1, x0:x1] = np.where(block < 0, index, block)
    return labels


def _labels_for_candidate(
    cand_shape: tuple[int, int],
    regions: list[dict[str, Any]],
    scale: float,
    translation: np.ndarray,
) -> np.ndarray:
    height, width = cand_shape
    rows, cols = np.mgrid[0:height, 0:width]
    xs = scale * cols.astype(np.float64) + float(translation[0])
    ys = scale * rows.astype(np.float64) + float(translation[1])
    labels = np.full((height, width), -1, dtype=np.int32)
    for index, region in enumerate(regions):
        x0, y0, x1, y1 = region["bbox"]
        inside = (xs >= x0) & (xs < x1) & (ys >= y0) & (ys < y1) & (labels < 0)
        labels[inside] = index
    return labels


def _residual_magnitude(
    own_rgb: np.ndarray,
    other_rgb: np.ndarray,
    own_mask: np.ndarray,
    other_mask: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
) -> np.ndarray:
    sampled_rgb, valid = _bilinear(other_rgb, xs, ys)
    sampled_mask, mask_valid = _bilinear(other_mask.astype(np.float64), xs, ys)
    other = (sampled_mask >= 0.5) & valid & mask_valid
    overlap = own_mask & other
    disagree = np.logical_xor(own_mask, other)
    magnitude = np.zeros(own_mask.shape, dtype=np.float64)
    if np.any(overlap):
        magnitude[overlap] = np.mean(np.abs(own_rgb - sampled_rgb), axis=2)[overlap]
    magnitude[disagree] = 1.0
    return magnitude


def _paint_overlay(
    base_rgb: np.ndarray,
    magnitude: np.ndarray,
    labels: np.ndarray,
    regions: list[dict[str, Any]],
    *,
    boxes: bool,
) -> np.ndarray:
    out = np.array(base_rgb, dtype=np.float64, copy=True)
    alpha = np.clip(magnitude, 0.0, 1.0)
    for index, _region in enumerate(regions):
        selected = labels == index
        if not np.any(selected):
            continue
        color = np.array(_REGION_COLORS[index % len(_REGION_COLORS)], dtype=np.float64)
        weight = alpha[selected][..., None]
        out[selected] = out[selected] * (1.0 - weight) + color * weight
    if boxes:
        for index, region in enumerate(regions):
            _draw_box(out, region["bbox"], _REGION_COLORS[index % len(_REGION_COLORS)])
    else:
        _draw_label_edges(out, labels)
    rgba = np.empty((out.shape[0], out.shape[1], 4), dtype=np.float64)
    rgba[:, :, :3] = np.clip(out, 0.0, 1.0)
    rgba[:, :, 3] = 1.0
    return rgba


def _draw_box(rgb: np.ndarray, bbox: list[int], color: tuple[float, float, float]) -> None:
    x0, y0, x1, y1 = bbox
    rgb[y0, x0:x1] = color
    rgb[y1 - 1, x0:x1] = color
    rgb[y0:y1, x0] = color
    rgb[y0:y1, x1 - 1] = color


def _draw_label_edges(rgb: np.ndarray, labels: np.ndarray) -> None:
    horizontal = np.zeros(labels.shape, dtype=bool)
    vertical = np.zeros(labels.shape, dtype=bool)
    horizontal[:, 1:] = (labels[:, 1:] != labels[:, :-1]) & (labels[:, 1:] >= 0) & (labels[:, :-1] >= 0)
    vertical[1:, :] = (labels[1:, :] != labels[:-1, :]) & (labels[1:, :] >= 0) & (labels[:-1, :] >= 0)
    edges = horizontal | vertical
    highest = int(labels.max())
    for index in range(highest + 1):
        selected = edges & (labels == index)
        if np.any(selected):
            rgb[selected] = _REGION_COLORS[index % len(_REGION_COLORS)]


def _write_overlays(
    overlay_dir: str | None,
    ref_rgb: np.ndarray,
    cand_rgb: np.ndarray,
    ref_mask: np.ndarray,
    cand_mask: np.ndarray,
    scale: float,
    translation: np.ndarray,
    regions: list[dict[str, Any]],
) -> dict[str, str | None]:
    if overlay_dir is None:
        return {"reference": None, "candidate": None}
    if not isinstance(overlay_dir, str) or not overlay_dir:
        raise ValueError("overlay_dir must be a directory path")
    ref_height, ref_width = ref_rgb.shape[:2]
    cand_height, cand_width = cand_rgb.shape[:2]
    ref_rows, ref_cols = np.mgrid[0:ref_height, 0:ref_width]
    cand_rows, cand_cols = np.mgrid[0:cand_height, 0:cand_width]
    ref_magnitude = _residual_magnitude(
        ref_rgb,
        cand_rgb,
        ref_mask,
        cand_mask,
        (ref_cols.astype(np.float64) - float(translation[0])) / scale,
        (ref_rows.astype(np.float64) - float(translation[1])) / scale,
    )
    cand_magnitude = _residual_magnitude(
        cand_rgb,
        ref_rgb,
        cand_mask,
        ref_mask,
        scale * cand_cols.astype(np.float64) + float(translation[0]),
        scale * cand_rows.astype(np.float64) + float(translation[1]),
    )
    ref_labels = _labels_for_reference((ref_height, ref_width), regions)
    cand_labels = _labels_for_candidate((cand_height, cand_width), regions, scale, translation)
    reference_path = _save_rgba(
        os.path.join(overlay_dir, "reference_residual.png"),
        _paint_overlay(ref_rgb, ref_magnitude, ref_labels, regions, boxes=True),
    )
    candidate_path = _save_rgba(
        os.path.join(overlay_dir, "candidate_residual.png"),
        _paint_overlay(cand_rgb, cand_magnitude, cand_labels, regions, boxes=False),
    )
    return {"reference": reference_path, "candidate": candidate_path}


def _fit_one_camera(
    view: Mapping[str, Any],
    index: int,
    shared_intrinsics: Mapping[str, float] | None,
) -> tuple[dict[str, Any], float, int]:
    if not isinstance(view, Mapping):
        raise ValueError(f"view {index} must be a mapping")
    name = view.get("name", f"view_{index}")
    if not isinstance(name, str) or not name:
        raise ValueError(f"view {index} name must be a non-empty string")
    points_2d = _point_array(view.get("points_2d"), 2, f"view {name!r} points_2d")
    points_3d = _point_array(view.get("points_3d"), 3, f"view {name!r} points_3d")
    if points_2d.shape[0] != points_3d.shape[0]:
        raise ValueError(f"view {name!r} points_2d and points_3d have different lengths")
    if points_2d.shape[0] < 6:
        raise ValueError(f"view {name!r} needs at least 6 correspondences")
    _require_volume(points_3d, name)
    matrix, intrinsics = _intrinsics_matrix(view.get("intrinsics", shared_intrinsics), f"view {name!r}")
    normalized = _normalize_pixels(points_2d, matrix)
    projection = _dlt(normalized, points_3d)
    rotation, translation, in_front = _pose_from_projection(projection, points_3d)
    rotation, translation, rmse, sse = _refine_pose(rotation, translation, points_3d, points_2d, matrix)
    in_front = int(np.count_nonzero(points_3d @ rotation[2] + translation[2] > 0))
    if in_front != len(points_3d):
        raise ValueError(f"view {name!r} has landmarks behind the fitted camera")
    record = {
        "name": name,
        "intrinsics": intrinsics,
        "rotation": [[float(value) for value in row] for row in rotation],
        "translation": [float(value) for value in translation],
        "projection": (matrix @ np.column_stack((rotation, translation))).tolist(),
        "reprojection_rmse_px": float(rmse),
        "correspondences": int(points_2d.shape[0]),
        "points_in_front": int(in_front),
    }
    return record, sse, int(points_2d.shape[0])


def _point_array(value: Any, width: int, label: str) -> np.ndarray:
    array = np.array(value, dtype=np.float64)
    if array.ndim != 2 or array.shape[1] != width or array.shape[0] == 0:
        raise ValueError(f"{label} must be an N x {width} list of points")
    if not np.isfinite(array).all():
        raise ValueError(f"{label} contains a non-finite value")
    return array


def _require_volume(points: np.ndarray, name: str) -> None:
    centered = points - points.mean(axis=0)
    singular = np.linalg.svd(centered, compute_uv=False)
    if float(singular[-1]) <= 1e-6 * max(float(singular[0]), 1e-12):
        raise ValueError(f"view {name!r} correspondences are coplanar; the calibrated fit needs a non-planar point set")


def _intrinsics_matrix(raw: Any, label: str) -> tuple[np.ndarray, dict[str, float]]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label} intrinsics must include fx, fy, cx, and cy")
    try:
        fx = float(raw["fx"])
        fy = float(raw["fy"])
        cx = float(raw["cx"])
        cy = float(raw["cy"])
        skew = float(raw.get("skew", 0.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{label} intrinsics must include fx, fy, cx, and cy") from exc
    if fx <= 0.0 or fy <= 0.0 or not all(math.isfinite(value) for value in (fx, fy, cx, cy, skew)):
        raise ValueError(f"{label} intrinsics need finite values and positive fx and fy")
    matrix = np.array([[fx, skew, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]], dtype=np.float64)
    return matrix, {"fx": fx, "fy": fy, "cx": cx, "cy": cy, "skew": skew}


def _normalize_pixels(points: np.ndarray, intrinsics: np.ndarray) -> np.ndarray:
    homogeneous = np.concatenate((points, np.ones((points.shape[0], 1), dtype=np.float64)), axis=1)
    camera = (np.linalg.inv(intrinsics) @ homogeneous.T).T
    return camera[:, :2] / camera[:, 2:3]


def _dlt(normalized: np.ndarray, points: np.ndarray) -> np.ndarray:
    count = points.shape[0]
    homogeneous = np.concatenate((points, np.ones((count, 1), dtype=np.float64)), axis=1)
    x = normalized[:, 0]
    y = normalized[:, 1]
    design = np.zeros((count * 2, 12), dtype=np.float64)
    design[0::2, 0:4] = homogeneous
    design[0::2, 8:12] = -x[:, None] * homogeneous
    design[1::2, 4:8] = -homogeneous
    design[1::2, 8:12] = y[:, None] * homogeneous
    _u, _s, vt = np.linalg.svd(design, full_matrices=False)
    return vt[-1].reshape(3, 4)


def _factor_pose(projection: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
    matrix = projection[:, :3]
    u, _s, vt = np.linalg.svd(matrix)
    rotation = u @ vt
    if np.linalg.det(rotation) < 0.0:
        u = np.array(u, copy=True)
        u[:, -1] *= -1.0
        rotation = u @ vt
    scale = float(np.trace(rotation.T @ matrix) / 3.0)
    if abs(scale) < 1e-12:
        return None
    translation = projection[:, 3] / scale
    if scale < 0.0:
        rotation = -rotation
        u, _s, vt = np.linalg.svd(rotation)
        rotation = u @ vt
        if np.linalg.det(rotation) < 0.0:
            u = np.array(u, copy=True)
            u[:, -1] *= -1.0
            rotation = u @ vt
        scale = float(np.trace(rotation.T @ matrix) / 3.0)
        if abs(scale) < 1e-12:
            return None
        translation = projection[:, 3] / scale
    return rotation, translation, scale


def _pose_from_projection(projection: np.ndarray, points: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    best_front = -1
    best_error = math.inf
    best: tuple[np.ndarray, np.ndarray, int] | None = None
    for signed in (projection, -projection):
        factored = _factor_pose(signed)
        if factored is None:
            continue
        rotation, translation, scale = factored
        depth = points @ rotation.T + translation
        front = int(np.count_nonzero(depth[:, 2] > 0.0))
        residual = float(np.linalg.norm(signed[:, :3] - scale * rotation))
        if front > best_front or (front == best_front and residual < best_error):
            best_front = front
            best_error = residual
            best = (rotation, translation, front)
    if best is None or best[2] <= points.shape[0] / 2.0:
        raise ValueError("calibrated camera fit left most points behind the camera")
    return best


def _rodrigues(vector: np.ndarray) -> np.ndarray:
    theta = float(np.linalg.norm(vector))
    if theta < 1e-14:
        return np.eye(3, dtype=np.float64)
    axis = vector / theta
    skew = np.array(
        (
            (0.0, -axis[2], axis[1]),
            (axis[2], 0.0, -axis[0]),
            (-axis[1], axis[0], 0.0),
        ),
        dtype=np.float64,
    )
    return np.eye(3) + math.sin(theta) * skew + (1.0 - math.cos(theta)) * (skew @ skew)


def _project(
    rotation: np.ndarray,
    translation: np.ndarray,
    points: np.ndarray,
    intrinsics: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    camera = points @ rotation.T + translation
    depth = camera[:, 2]
    safe = np.where(np.abs(depth) < 1e-12, 1e-12, depth)
    pixels = np.empty((points.shape[0], 2), dtype=np.float64)
    pixels[:, 0] = intrinsics[0, 0] * camera[:, 0] / safe + intrinsics[0, 1] * camera[:, 1] / safe + intrinsics[0, 2]
    pixels[:, 1] = intrinsics[1, 1] * camera[:, 1] / safe + intrinsics[1, 2]
    return pixels, depth


def _refine_pose(
    rotation: np.ndarray,
    translation: np.ndarray,
    points_3d: np.ndarray,
    points_2d: np.ndarray,
    intrinsics: np.ndarray,
    *,
    warp=None,
) -> tuple[np.ndarray, np.ndarray, float, float]:
    def evaluate(params: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
        predicted, depth = _project(_rodrigues(params[:3]) @ rotation, params[3:], points_3d, intrinsics)
        if np.any(depth <= 1e-8):
            residual = np.full(points_2d.size, 1e6, dtype=np.float64)
            return predicted, residual, 1e12
        if warp is not None:
            predicted = warp(predicted)
        residual = (predicted - points_2d).ravel()
        return predicted, residual, float(residual @ residual)

    # Refine relative to the seed, avoiding the log-map singularity at 180°.
    params = np.concatenate((np.zeros(3), np.array(translation, dtype=np.float64)))
    damping = 1e-3
    predicted, residual, cost = evaluate(params)
    for _iteration in range(15):
        jacobian = np.empty((residual.size, 6), dtype=np.float64)
        for axis in range(6):
            step = np.zeros(6, dtype=np.float64)
            step[axis] = 1e-6
            _shifted, shifted_residual, _shifted_cost = evaluate(params + step)
            jacobian[:, axis] = (shifted_residual - residual) / 1e-6
        normal = jacobian.T @ jacobian
        diag = np.maximum(np.diag(normal), 1e-8)
        delta = np.linalg.solve(normal + damping * np.diag(diag), -jacobian.T @ residual)
        trial_predicted, trial_residual, trial_cost = evaluate(params + delta)
        if trial_cost < cost:
            params = params + delta
            predicted, residual, cost = trial_predicted, trial_residual, trial_cost
            damping = max(damping * 0.3, 1e-10)
            if float(np.linalg.norm(delta)) < 1e-12:
                break
        else:
            damping = min(damping * 8.0, 1e8)
    refined = _rodrigues(params[:3]) @ rotation
    refined_t = params[3:]
    pixel_error = np.sum((predicted - points_2d) ** 2, axis=1)
    rmse = float(np.sqrt(np.mean(pixel_error)))
    return refined, refined_t, rmse, float(np.sum(pixel_error))


__all__ = [
    "compare_images",
    "fit_calibrated_cameras",
]
