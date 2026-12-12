# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Undistort one calibrated reference image. Coefficients are an input, not a fit.

Pixels use the same top-left frame as calibrated camera fits: the origin is the
top-left corner of the image, x increases right, y increases down, and the center
of pixel ``i`` is at ``i + 0.5``. Intrinsics are ``[[fx, skew, cx], [0, fy, cy],
[0, 0, 1]]``. Supplied Brown-Conrady coefficients map an ideal normalized point
``(x, y)`` to the distorted normalized point

    radial = 1 + k1 r^2 + k2 r^4 + k3 r^6
    x' = x * radial + 2 p1 x y + p2 (r^2 + 2 x^2)
    y' = y * radial + p1 (r^2 + 2 y^2) + 2 p2 x y

with ``r^2 = x^2 + y^2``. Each output pixel is that ideal pinhole sample. The
output keeps the input size and the same intrinsics, so board fit, profile fit
and projection can consume it with no distortion term. Color samples are
associated in linear light, filtered, then stored as straight-alpha sRGB so a
transparent texel's color does not fringe. A sample is valid only when its
whole bilinear footprint (or the single categorical pixel) lies inside the
captured frame. Float dust at that boundary, such as ``-1e-14``, stays inside.
Nonfinite, folded, and grossly scaled warps are rejected. HDR float images are
rejected: the color conversion is 8-bit sRGB only.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import tempfile

import numpy as np

_MAX_DIMENSION = 4096
_ROW_BLOCK = 32
# A nonpositive Jacobian is a fold. Local scale outside this band is not a
# usable reference lens: it stretches or collapses the pinhole by more than 8x.
_FOLD_DET = 1e-8
_MAX_SINGULAR = 8.0
_MIN_SINGULAR = 1.0 / 8.0
# Float dust around a pixel center or the closed sample span. Large enough to
# keep -1e-14, far smaller than a real out-of-frame sample.
_BOUND = 1e-8
_KEYS = ("k1", "k2", "p1", "p2", "k3")


def undistort_reference(image, output_dir, intrinsics, distortion, categorical=False):
    """Write a same-size undistorted image and a conservative validity mask.

    ``categorical`` selects nearest-neighbor samples for label or silhouette
    masks. Color is interpolated as premultiplied linear RGB and written as
    straight-alpha 8-bit sRGB. The result's ``ideal_camera`` is the pinhole
    for the written image.
    """
    if not isinstance(categorical, bool):
        raise ValueError("categorical must be a boolean")
    camera = _camera(intrinsics)
    coeff = _coefficients(distortion)
    destination = _destination(output_dir)
    source, srgb = _load_top_left(image, categorical=categorical)
    corrected, validity = _resample(source, camera, coeff, categorical=categorical, srgb=srgb)
    paths = _stage(destination, corrected, validity, srgb=srgb and not categorical)
    valid_pixels = int(np.count_nonzero(validity))
    fx, fy, cx, cy, skew = camera
    return {
        "image": paths["image"],
        "validity": paths["validity"],
        "width": int(source.shape[1]),
        "height": int(source.shape[0]),
        "categorical": categorical,
        "coverage": float(valid_pixels / validity.size),
        "valid_pixels": valid_pixels,
        "ideal_camera": {
            "model": "pinhole",
            "intrinsics": {"fx": fx, "fy": fy, "cx": cx, "cy": cy, "skew": skew},
            "camera_matrix": [[fx, skew, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]],
            "width": int(source.shape[1]),
            "height": int(source.shape[0]),
            "pixel_origin": "top-left",
            "pixel_centers": "half-integers",
            "distortion": None,
        },
        "distortion": {"model": "brown-conrady", **dict(zip(_KEYS, coeff))},
        "limitations": "Same-size ideal pinhole with the supplied intrinsics and no distortion. "
                       "Multiply camera_matrix by an extrinsic [R|t] for profile fit and projection. "
                       "Board fitting assumes square pixels and defaults to a centered principal point. "
                       "Color is filtered as premultiplied linear RGB and written as straight 8-bit sRGB. "
                       "Validity requires the bilinear support, or the categorical source pixel, to lie "
                       "inside the capture; float dust within 1e-8 px of that span is kept. "
                       "Folds and local scales outside 1/8..8 are rejected. Coefficients are used as given. "
                       "HDR float images are rejected.",
    }


def _camera(raw):
    if not isinstance(raw, dict):
        raise ValueError("intrinsics must include fx, fy, cx, and cy")
    try:
        fx, fy, cx, cy = (float(raw[key]) for key in ("fx", "fy", "cx", "cy"))
        skew = float(raw.get("skew", 0.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("intrinsics must include fx, fy, cx, and cy") from exc
    if min(fx, fy) <= 0.0 or not all(math.isfinite(value) for value in (fx, fy, cx, cy, skew)):
        raise ValueError("intrinsics need finite values and positive fx and fy")
    return fx, fy, cx, cy, skew


def _coefficients(raw):
    if not isinstance(raw, dict):
        raise ValueError("distortion must include finite k1, k2, p1, p2, and k3")
    try:
        values = tuple(float(raw[key]) for key in _KEYS)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("distortion must include finite k1, k2, p1, p2, and k3") from exc
    if not all(math.isfinite(value) for value in values):
        raise ValueError("distortion must include finite k1, k2, p1, p2, and k3")
    return values


def _destination(output_dir):
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("output_dir must be a new directory")
    destination = Path(output_dir).absolute()
    if os.path.lexists(destination):
        raise ValueError("output_dir must be a new directory")
    return destination


def _load_top_left(path, *, categorical):
    """Return top-left float RGBA in 0..1 and whether byte RGB is sRGB."""
    import blinder

    if not isinstance(path, str) or not path.strip() or not os.path.isfile(path):
        raise ValueError(f"Invalid image path: {path}")
    abs_path = os.path.abspath(path)
    image = None
    try:
        try:
            image = blinder.data.images.load(abs_path, check_existing=False)
        except (RuntimeError, ValueError, OSError) as exc:
            raise ValueError(f"Invalid image path: {abs_path}") from exc
        width, height = int(image.size[0]), int(image.size[1])
        # A text file can "load" as an empty image. That is not a reference frame.
        if width < 1 or height < 1:
            raise ValueError(f"Invalid image path: {abs_path}")
        if width > _MAX_DIMENSION or height > _MAX_DIMENSION:
            raise ValueError(f"Image dimensions must be between 1 and {_MAX_DIMENSION}")
        if len(image.pixels) != width * height * 4:
            raise ValueError(f"Invalid image path: {abs_path}")
        buffer = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buffer)
        colorspace = image.colorspace_settings.name
        is_float = bool(image.is_float)
    finally:
        if image is not None:
            blinder.data.images.remove(image)
    if not np.isfinite(buffer).all():
        raise ValueError("Nonfinite image pixels")
    # Float buffers are scene-referred HDR. Quantizing them to 8-bit sRGB is not
    # a color conversion we implement, so they are refused rather than clipped.
    if is_float:
        raise ValueError("HDR float images are not supported; color conversion is 8-bit sRGB only")
    if not categorical and colorspace != "sRGB":
        raise ValueError(f"Unsupported colorspace {colorspace!r}; expected 8-bit sRGB for color conversion")
    # Blender stores the first row at the bottom of the displayed image.
    top = np.ascontiguousarray(buffer.reshape(height, width, 4)[::-1])
    return top, colorspace == "sRGB"


def _warp_jacobian(u, v, camera, coeff):
    """Ideal pixel centers to distorted pixels, plus the pixel-space Jacobian."""
    fx, fy, cx, cy, skew = camera
    k1, k2, p1, p2, k3 = coeff
    y = (v - cy) / fy
    x = (u - cx - skew * y) / fx
    r2 = x * x + y * y
    r4 = r2 * r2
    radial = 1.0 + k1 * r2 + k2 * r4 + k3 * r4 * r2
    xy = x * y
    xd = x * radial + 2.0 * p1 * xy + p2 * (r2 + 2.0 * x * x)
    yd = y * radial + p1 * (r2 + 2.0 * y * y) + 2.0 * p2 * xy
    ud = fx * xd + skew * yd + cx
    vd = fy * yd + cy
    # Tangential terms make the normalized Jacobian symmetric, so one
    # off-diagonal covers both d(x')/dy and d(y')/dx.
    kr = k1 + 2.0 * k2 * r2 + 3.0 * k3 * r4
    jxx = radial + 2.0 * x * x * kr + 2.0 * p1 * y + 6.0 * p2 * x
    jxy = 2.0 * xy * kr + 2.0 * p1 * x + 2.0 * p2 * y
    jyy = radial + 2.0 * y * y * kr + 6.0 * p1 * y + 2.0 * p2 * x
    b00, b01, b11 = 1.0 / fx, -skew / (fx * fy), 1.0 / fy
    jb00 = jxx * b00
    jb01 = jxx * b01 + jxy * b11
    jb10 = jxy * b00
    jb11 = jxy * b01 + jyy * b11
    a = fx * jb00 + skew * jb10
    b = fx * jb01 + skew * jb11
    c = fy * jb10
    d = fy * jb11
    return ud, vd, a, b, c, d


def _map_pixels(u, v, camera, coeff):
    """Forward map with local area and scale bounds for warp validation."""
    ud, vd, a, b, c, d = _warp_jacobian(u, v, camera, coeff)
    det = a * d - b * c
    trace = a * a + b * b + c * c + d * d
    disc = np.maximum(trace * trace - 4.0 * det * det, 0.0)
    root = np.sqrt(disc)
    smax = np.sqrt((trace + root) * 0.5)
    smin = np.sqrt(np.maximum(trace - root, 0.0) * 0.5)
    return ud, vd, det, smin, smax


def _ideal_marks(pixels, camera, coeff):
    """Invert only measured marks, not a full image. Drop non-invertible seeds."""
    x, y = pixels.T
    u, v = x.copy(), y.copy()
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        for _ in range(16):
            ud, vd, a, b, c, d = _warp_jacobian(u, v, camera, coeff)
            det = a * d - b * c
            dx, dy = ud - x, vd - y
            if np.all(np.hypot(dx, dy) < 1e-7):
                break
            # Stay on the positive, locally invertible branch of the lens.
            det = np.where((det > _FOLD_DET) & (a + d > 0), det, np.nan)
            u -= (d * dx - b * dy) / det
            v -= (a * dy - c * dx) / det
        ud, vd, det, lo, hi = _map_pixels(u, v, camera, coeff)
        usable = ((np.hypot(ud - x, vd - y) < 1e-5) & (det > _FOLD_DET)
                  & (lo >= _MIN_SINGULAR) & (hi <= _MAX_SINGULAR))
    return np.column_stack((u, v)), usable


def _reject_warp(ud, vd, det, smin, smax):
    finite = (np.isfinite(ud).all() and np.isfinite(vd).all() and np.isfinite(det).all()
              and np.isfinite(smin).all() and np.isfinite(smax).all())
    if not finite:
        raise ValueError("Nonfinite lens warp")
    if np.any(det <= _FOLD_DET):
        raise ValueError("Folded lens warp")
    if np.any((smax > _MAX_SINGULAR) | (smin < _MIN_SINGULAR)):
        raise ValueError("Grossly invalid lens warp")


def _center_span(coord, limit):
    """Pixel-center coordinates in ``[0, limit - 1]``, plus float dust such as ``-1e-14``."""
    upper = float(limit) - 1.0
    return (coord >= -_BOUND) & (coord <= upper + _BOUND)


def _stabilize(coord, limit):
    """Snap dust onto the closed center span and onto exact pixel centers."""
    upper = float(limit) - 1.0
    coord = np.where((coord < 0.0) & (coord >= -_BOUND), 0.0, coord)
    coord = np.where((coord > upper) & (coord <= upper + _BOUND), upper, coord)
    nearest = np.rint(coord)
    inside = (coord >= 0.0) & (coord <= upper)
    return np.where(inside & (np.abs(coord - nearest) <= _BOUND), nearest, coord)


def _associate(sample, srgb):
    """Straight stored samples to premultiplied linear RGB and straight alpha."""
    rgb = sample[..., :3]
    alpha = sample[..., 3]
    if srgb:
        rgb = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    out = np.empty(sample.shape, dtype=np.float64)
    out[..., :3] = rgb * alpha[..., None]
    out[..., 3] = alpha
    return out


def _dissociate(sample, srgb):
    """Premultiplied linear RGB back to straight sRGB, or zeros where alpha vanishes."""
    alpha = np.clip(sample[..., 3], 0.0, 1.0)
    rgb = np.zeros(sample[..., :3].shape, dtype=np.float64)
    np.divide(sample[..., :3], alpha[..., None], out=rgb, where=alpha[..., None] > _BOUND)
    rgb = np.clip(rgb, 0.0, 1.0)
    if srgb:
        rgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(rgb, 1.0 / 2.4) - 0.055)
    out = np.empty(sample.shape, dtype=np.float64)
    out[..., :3] = rgb
    out[..., 3] = alpha
    return out


def _quantize(sample):
    return np.clip(np.rint(sample * 255.0), 0, 255).astype(np.uint8)


def _bilinear(source, ud, vd, srgb):
    height, width = source.shape[:2]
    raw_s, raw_t = ud - 0.5, vd - 0.5
    valid = _center_span(raw_s, width) & _center_span(raw_t, height)
    s, t = _stabilize(raw_s, width), _stabilize(raw_t, height)
    x0 = np.floor(s).astype(np.int32)
    y0 = np.floor(t).astype(np.int32)
    tx = s - np.floor(s)
    ty = t - np.floor(t)
    x0s = np.clip(x0, 0, width - 1)
    y0s = np.clip(y0, 0, height - 1)
    x1s = np.clip(x0 + 1, 0, width - 1)
    y1s = np.clip(y0 + 1, 0, height - 1)
    # A center that landed on an integer after dust removal copies the stored
    # straight sample. Fractional taps associate before the blend.
    on_center = valid & (tx <= _BOUND) & (ty <= _BOUND)
    taps = (source[y0s, x0s], source[y0s, x1s], source[y1s, x0s], source[y1s, x1s])
    taps = tuple(_associate(tap, srgb) for tap in taps)
    weights = ((1.0 - tx) * (1.0 - ty), tx * (1.0 - ty), (1.0 - tx) * ty, tx * ty)
    mixed = np.zeros(taps[0].shape, dtype=np.float64)
    for tap, weight in zip(taps, weights):
        mixed += tap * weight[..., None]
    mixed = _dissociate(mixed, srgb)
    mixed = np.where(on_center[..., None], source[y0s, x0s], mixed)
    mixed = np.where(valid[..., None], mixed, 0.0)
    return _quantize(mixed), valid


def _nearest(source, ud, vd):
    """Pixel ``i`` owns ``[i, i+1)``. Dust just below 0 still belongs to pixel 0."""
    height, width = source.shape[:2]
    ud = np.where((ud < 0.0) & (ud >= -_BOUND), 0.0, ud)
    vd = np.where((vd < 0.0) & (vd >= -_BOUND), 0.0, vd)
    valid = (ud >= 0.0) & (vd >= 0.0) & (ud < width) & (vd < height)
    ix = np.clip(np.floor(ud), 0, width - 1).astype(np.int32)
    iy = np.clip(np.floor(vd), 0, height - 1).astype(np.int32)
    return _quantize(np.where(valid[..., None], source[iy, ix], 0.0)), valid


def _resample(source, camera, coeff, *, categorical, srgb):
    height, width = source.shape[:2]
    corrected = np.zeros((height, width, 4), dtype=np.uint8)
    validity = np.zeros((height, width), dtype=np.uint8)
    cols = np.arange(width, dtype=np.float64) + 0.5
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        for start in range(0, height, _ROW_BLOCK):
            stop = min(height, start + _ROW_BLOCK)
            rows = np.arange(start, stop, dtype=np.float64) + 0.5
            ud, vd, det, smin, smax = _map_pixels(cols[None, :], rows[:, None], camera, coeff)
            _reject_warp(ud, vd, det, smin, smax)
            if categorical:
                block, valid = _nearest(source, ud, vd)
            else:
                block, valid = _bilinear(source, ud, vd, srgb)
            corrected[start:stop] = block
            validity[start:stop] = np.where(valid, 255, 0).astype(np.uint8)
    return corrected, validity


def _stage(destination, corrected, validity, *, srgb):
    from .textures import _write_png

    destination.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(destination):
        raise ValueError("output_dir must be a new directory")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".lens-") as tmp:
        stage = Path(tmp) / "frame"
        stage.mkdir()
        _write_png(str(stage / "image.png"), corrected.astype(np.float64) / 255.0, depth=8, srgb=srgb)
        _write_png(str(stage / "validity.png"), validity.astype(np.float64) / 255.0, depth=8)
        os.replace(stage, destination)
    return {"image": str(destination / "image.png"), "validity": str(destination / "validity.png")}
