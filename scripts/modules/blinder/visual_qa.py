# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Perceptual comparison of a reference image against a render.

``visual_qa`` loads PNG, JPG, or EXR plates through Blinder's image API, resamples
the render onto the reference grid with bilinear interpolation in NumPy, and
returns SSIM, edge alignment, silhouette IoU, color distance, PSNR, MAE, a
weighted overall score, pass/fail against optional thresholds, and actionable
issues. An optional ``diff_output_path`` writes a per-pixel difference heatmap.
"""

from __future__ import annotations

import math
import os
from typing import Any

import numpy as np

_LUMA = np.array((0.2126, 0.7152, 0.0722), dtype=np.float64)
_SSIM_C1 = 0.01 ** 2
_SSIM_C2 = 0.03 ** 2
_SSIM_WINDOW = 11
_SSIM_SIGMA = 1.5
_HIST_BINS = 32
_WEIGHTS = {
    "ssim": 0.35,
    "edge_alignment": 0.25,
    "silhouette_iou": 0.25,
    "color": 0.15,
}
_image_serial = 0


def visual_qa(
    reference_path: str,
    render_path: str,
    thresholds: dict[str, Any] | None = None,
    diff_output_path: str | None = None,
) -> dict[str, Any]:
    """Score ``render_path`` against ``reference_path`` and return a JSON object."""
    if not isinstance(reference_path, str) or not reference_path.strip():
        raise ValueError("reference_path must be a non-empty image path")
    if not isinstance(render_path, str) or not render_path.strip():
        raise ValueError("render_path must be a non-empty image path")

    reference = _load_rgba(reference_path)
    render = _load_rgba(render_path)
    resampled = False
    if render.shape[:2] != reference.shape[:2]:
        render = _resize_bilinear(render, int(reference.shape[0]), int(reference.shape[1]))
        resampled = True

    reference = _prepare_rgba(reference)
    render = _prepare_rgba(render)

    ssim_global, ssim_windowed = _ssim_pair(reference, render)
    ssim = 0.5 * (ssim_global + ssim_windowed)
    edge_alignment = _edge_alignment(reference, render)
    silhouette_iou = _silhouette_iou(reference, render)
    color = _color_metrics(reference, render)
    overall = (
        _WEIGHTS["ssim"] * ssim
        + _WEIGHTS["edge_alignment"] * edge_alignment
        + _WEIGHTS["silhouette_iou"] * silhouette_iou
        + _WEIGHTS["color"] * (1.0 - color["color_distance"])
    )
    overall = float(min(1.0, max(0.0, overall)))

    parsed_thresholds = _parse_thresholds(thresholds)
    issues = _collect_issues(
        ssim=ssim,
        edge_alignment=edge_alignment,
        silhouette_iou=silhouette_iou,
        color_distance=color["color_distance"],
        thresholds=parsed_thresholds,
    )
    if parsed_thresholds:
        passed = not issues
    else:
        passed = True
        issues = _advisory_issues(
            ssim=ssim,
            edge_alignment=edge_alignment,
            silhouette_iou=silhouette_iou,
            color_distance=color["color_distance"],
        )

    heatmap_path = None
    if isinstance(diff_output_path, str) and diff_output_path.strip():
        heatmap_path = _write_heatmap(diff_output_path, reference, render)

    result = {
        "ok": True,
        "reference": {
            "path": os.path.abspath(reference_path),
            "width": int(reference.shape[1]),
            "height": int(reference.shape[0]),
        },
        "render": {
            "path": os.path.abspath(render_path),
            "width": int(render.shape[1]),
            "height": int(render.shape[0]),
            "resampled": resampled,
        },
        "ssim": float(ssim),
        "ssim_global": float(ssim_global),
        "ssim_windowed": float(ssim_windowed),
        "edge_alignment": float(edge_alignment),
        "silhouette_iou": float(silhouette_iou),
        "color_distance": float(color["color_distance"]),
        "color_js": float(color["js"]),
        "color_l1": float(color["l1"]),
        "psnr_db": float(color["psnr_db"]),
        "mae": float(color["mae"]),
        "overall_score": float(overall),
        "passed": bool(passed),
        "issues": issues,
        "thresholds": parsed_thresholds,
        "diff_output_path": heatmap_path,
    }
    return _jsonable(result)


def _parse_thresholds(thresholds: dict[str, Any] | None) -> dict[str, float]:
    if thresholds is None:
        return {}
    if not isinstance(thresholds, dict):
        raise TypeError("thresholds must be an object")
    allowed = ("min_ssim", "min_edge_alignment", "min_silhouette_iou", "max_color_distance")
    parsed: dict[str, float] = {}
    for key, value in thresholds.items():
        if key not in allowed:
            raise ValueError(f"Unknown threshold {key!r}. Valid: {', '.join(allowed)}")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"thresholds.{key} must be a finite number")
        parsed[key] = number
    return parsed


def _collect_issues(
    *,
    ssim: float,
    edge_alignment: float,
    silhouette_iou: float,
    color_distance: float,
    thresholds: dict[str, float],
) -> list[str]:
    issues: list[str] = []
    if "min_ssim" in thresholds and ssim < thresholds["min_ssim"]:
        issues.append(
            f"SSIM {ssim:.2f} below {thresholds['min_ssim']:.2f} — check structure, lighting, or camera match"
        )
    if "min_edge_alignment" in thresholds and edge_alignment < thresholds["min_edge_alignment"]:
        issues.append(
            f"edge alignment {edge_alignment:.2f} below {thresholds['min_edge_alignment']:.2f} — "
            "check contours, pose, or silhouette edges"
        )
    if "min_silhouette_iou" in thresholds and silhouette_iou < thresholds["min_silhouette_iou"]:
        issues.append(
            f"silhouette IoU {silhouette_iou:.2f} below {thresholds['min_silhouette_iou']:.2f} — "
            "check framing or proportions"
        )
    if "max_color_distance" in thresholds and color_distance > thresholds["max_color_distance"]:
        issues.append(
            f"color distance {color_distance:.2f} above {thresholds['max_color_distance']:.2f} — "
            "check materials, lighting, or color grade"
        )
    return issues


def _advisory_issues(
    *,
    ssim: float,
    edge_alignment: float,
    silhouette_iou: float,
    color_distance: float,
) -> list[str]:
    issues: list[str] = []
    if ssim < 0.85:
        issues.append(f"SSIM {ssim:.2f} is low — check structure, lighting, or camera match")
    if edge_alignment < 0.85:
        issues.append(f"edge alignment {edge_alignment:.2f} is low — check contours, pose, or silhouette edges")
    if silhouette_iou < 0.85:
        issues.append(f"silhouette IoU {silhouette_iou:.2f} is low — check framing or proportions")
    if color_distance > 0.15:
        issues.append(f"color distance {color_distance:.2f} is high — check materials, lighting, or color grade")
    return issues


def _load_rgba(path: str) -> np.ndarray:
    import blinder

    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(abs_path)
    image = blinder.data.images.load(abs_path, check_existing=False)
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1:
            raise ValueError(f"{abs_path} has no pixels")
        channels = int(getattr(image, "channels", 4) or 4)
        buffer = np.empty(width * height * channels, dtype=np.float32)
        image.pixels.foreach_get(buffer)
    finally:
        blinder.data.images.remove(image)
    if channels == 4:
        rgba = buffer.reshape((height, width, 4))
    elif channels == 3:
        rgb = buffer.reshape((height, width, 3))
        alpha = np.ones((height, width, 1), dtype=np.float32)
        rgba = np.concatenate((rgb, alpha), axis=2)
    elif channels == 1:
        gray = buffer.reshape((height, width, 1))
        rgb = np.repeat(gray, 3, axis=2)
        alpha = np.ones((height, width, 1), dtype=np.float32)
        rgba = np.concatenate((rgb, alpha), axis=2)
    else:
        packed = buffer.reshape((height, width, channels))
        rgb = packed[:, :, :3] if channels >= 3 else np.repeat(packed[:, :, :1], 3, axis=2)
        alpha = packed[:, :, 3:4] if channels >= 4 else np.ones((height, width, 1), dtype=np.float32)
        rgba = np.concatenate((rgb, alpha), axis=2)
    # Blinder stores the first row at the bottom of the displayed image.
    return np.ascontiguousarray(rgba[::-1], dtype=np.float64)


def _prepare_rgba(rgba: np.ndarray) -> np.ndarray:
    out = np.array(rgba, dtype=np.float64, copy=True)
    rgb = out[:, :, :3]
    peak = float(np.max(rgb)) if rgb.size else 0.0
    if peak > 1.0 + 1e-6:
        rgb = rgb / (1.0 + rgb)
        out[:, :, :3] = rgb
    out[:, :, :3] = np.clip(out[:, :, :3], 0.0, 1.0)
    out[:, :, 3] = np.clip(out[:, :, 3], 0.0, 1.0)
    return out


def _resize_bilinear(image: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    in_h, in_w = int(image.shape[0]), int(image.shape[1])
    if in_h == out_h and in_w == out_w:
        return image
    if out_h < 1 or out_w < 1:
        raise ValueError("resampled image dimensions must be positive")
    ys = (np.arange(out_h, dtype=np.float64) + 0.5) * (in_h / float(out_h)) - 0.5
    xs = (np.arange(out_w, dtype=np.float64) + 0.5) * (in_w / float(out_w)) - 0.5
    ys = np.clip(ys, 0.0, max(in_h - 1, 0))
    xs = np.clip(xs, 0.0, max(in_w - 1, 0))
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    y1 = np.minimum(y0 + 1, in_h - 1)
    x1 = np.minimum(x0 + 1, in_w - 1)
    wy = (ys - y0).reshape((-1, 1, 1))
    wx = (xs - x0).reshape((1, -1, 1))
    Ia = image[y0[:, None], x0[None, :], :]
    Ib = image[y0[:, None], x1[None, :], :]
    Ic = image[y1[:, None], x0[None, :], :]
    Id = image[y1[:, None], x1[None, :], :]
    top = Ia * (1.0 - wx) + Ib * wx
    bottom = Ic * (1.0 - wx) + Id * wx
    return np.ascontiguousarray(top * (1.0 - wy) + bottom * wy, dtype=np.float64)


def _to_gray(rgba: np.ndarray) -> np.ndarray:
    return np.tensordot(rgba[:, :, :3], _LUMA, axes=([2], [0]))


def _ssim_pair(reference: np.ndarray, render: np.ndarray) -> tuple[float, float]:
    gray_a = _to_gray(reference)
    gray_b = _to_gray(render)
    global_ssim = _ssim_global(gray_a, gray_b)
    windowed = _ssim_windowed(gray_a, gray_b)
    return float(np.clip(global_ssim, 0.0, 1.0)), float(np.clip(windowed, 0.0, 1.0))


def _ssim_global(a: np.ndarray, b: np.ndarray) -> float:
    mu_a = float(np.mean(a))
    mu_b = float(np.mean(b))
    var_a = float(np.var(a))
    var_b = float(np.var(b))
    cov = float(np.mean((a - mu_a) * (b - mu_b)))
    numerator = (2.0 * mu_a * mu_b + _SSIM_C1) * (2.0 * cov + _SSIM_C2)
    denominator = (mu_a * mu_a + mu_b * mu_b + _SSIM_C1) * (var_a + var_b + _SSIM_C2)
    if denominator <= 0.0:
        return 1.0 if np.allclose(a, b) else 0.0
    return numerator / denominator


def _ssim_windowed(a: np.ndarray, b: np.ndarray) -> float:
    height, width = a.shape
    win = min(_SSIM_WINDOW, height, width)
    if win < 3:
        return _ssim_global(a, b)
    if win % 2 == 0:
        win -= 1
    kernel = _gaussian_kernel(win, _SSIM_SIGMA)
    mu_a = _separable_filter(a, kernel)
    mu_b = _separable_filter(b, kernel)
    mu_a2 = mu_a * mu_a
    mu_b2 = mu_b * mu_b
    mu_ab = mu_a * mu_b
    sigma_a2 = _separable_filter(a * a, kernel) - mu_a2
    sigma_b2 = _separable_filter(b * b, kernel) - mu_b2
    sigma_ab = _separable_filter(a * b, kernel) - mu_ab
    numerator = (2.0 * mu_ab + _SSIM_C1) * (2.0 * sigma_ab + _SSIM_C2)
    denominator = (mu_a2 + mu_b2 + _SSIM_C1) * (sigma_a2 + sigma_b2 + _SSIM_C2)
    ssim_map = numerator / np.maximum(denominator, 1e-12)
    return float(np.mean(ssim_map))


def _gaussian_kernel(size: int, sigma: float) -> np.ndarray:
    radius = size // 2
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(x * x) / (2.0 * sigma * sigma))
    kernel /= np.sum(kernel)
    return kernel


def _separable_filter(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    radius = int(kernel.shape[0] // 2)
    padded = np.pad(image, ((0, 0), (radius, radius)), mode="edge")
    horiz = np.zeros_like(image, dtype=np.float64)
    for index, weight in enumerate(kernel):
        horiz += weight * padded[:, index : index + image.shape[1]]
    padded = np.pad(horiz, ((radius, radius), (0, 0)), mode="edge")
    out = np.zeros_like(image, dtype=np.float64)
    for index, weight in enumerate(kernel):
        out += weight * padded[index : index + image.shape[0], :]
    return out


def _sobel_magnitude(gray: np.ndarray) -> np.ndarray:
    kx = np.array(((-1.0, 0.0, 1.0), (-2.0, 0.0, 2.0), (-1.0, 0.0, 1.0)), dtype=np.float64)
    ky = np.array(((-1.0, -2.0, -1.0), (0.0, 0.0, 0.0), (1.0, 2.0, 1.0)), dtype=np.float64)
    gx = _convolve3(gray, kx)
    gy = _convolve3(gray, ky)
    return np.sqrt(gx * gx + gy * gy)


def _convolve3(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    padded = np.pad(image, 1, mode="edge")
    out = np.zeros_like(image, dtype=np.float64)
    for row in range(3):
        for col in range(3):
            out += kernel[row, col] * padded[row : row + image.shape[0], col : col + image.shape[1]]
    return out


def _edge_alignment(reference: np.ndarray, render: np.ndarray) -> float:
    mag_a = _sobel_magnitude(_to_gray(reference)).ravel()
    mag_b = _sobel_magnitude(_to_gray(render)).ravel()
    norm_a = float(np.linalg.norm(mag_a))
    norm_b = float(np.linalg.norm(mag_b))
    if norm_a <= 1e-12 and norm_b <= 1e-12:
        return 1.0
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    cosine = float(np.dot(mag_a, mag_b) / (norm_a * norm_b))
    # Normalized cross-correlation after mean subtraction, mapped to [0, 1].
    centered_a = mag_a - float(np.mean(mag_a))
    centered_b = mag_b - float(np.mean(mag_b))
    denom = float(np.linalg.norm(centered_a) * np.linalg.norm(centered_b))
    ncc = float(np.dot(centered_a, centered_b) / denom) if denom > 1e-12 else cosine
    score = 0.5 * (max(0.0, cosine) + max(0.0, 0.5 * (ncc + 1.0)))
    return float(min(1.0, max(0.0, score)))


def _silhouette_mask(rgba: np.ndarray) -> np.ndarray:
    alpha = rgba[:, :, 3]
    if float(np.max(alpha) - np.min(alpha)) > 0.02 or float(np.min(alpha)) < 0.99:
        return alpha >= 0.5
    rgb = rgba[:, :, :3]
    if rgb.shape[0] < 2 or rgb.shape[1] < 2:
        return np.zeros(rgb.shape[:2], dtype=bool)
    border = np.concatenate(
        (rgb[0, :, :], rgb[-1, :, :], rgb[1:-1, 0, :], rgb[1:-1, -1, :]),
        axis=0,
    )
    background = np.median(border, axis=0)
    distance = np.sqrt(np.sum((rgb - background) ** 2, axis=2))
    border_distance = np.sqrt(np.sum((border - background) ** 2, axis=1))
    noise = float(np.percentile(border_distance, 95)) if border_distance.size else 0.0
    peak = float(np.max(distance)) if distance.size else 0.0
    if peak < 1e-4:
        return np.zeros(rgb.shape[:2], dtype=bool)
    threshold = max(0.08, noise * 2.5 if noise <= 0.05 else 0.0, min(0.18, peak * 0.25))
    return distance >= threshold


def _silhouette_iou(reference: np.ndarray, render: np.ndarray) -> float:
    mask_a = _silhouette_mask(reference)
    mask_b = _silhouette_mask(render)
    intersection = float(np.logical_and(mask_a, mask_b).sum())
    union = float(np.logical_or(mask_a, mask_b).sum())
    if union <= 0.0:
        return 1.0
    return intersection / union


def _color_metrics(reference: np.ndarray, render: np.ndarray) -> dict[str, float]:
    rgb_a = np.clip(reference[:, :, :3], 0.0, 1.0)
    rgb_b = np.clip(render[:, :, :3], 0.0, 1.0)
    mae = float(np.mean(np.abs(rgb_a - rgb_b)))
    mse = float(np.mean((rgb_a - rgb_b) ** 2))
    if mse <= 1e-16:
        psnr = 99.0
    else:
        psnr = float(10.0 * math.log10(1.0 / mse))
    hist_a = _rgb_histogram(rgb_a)
    hist_b = _rgb_histogram(rgb_b)
    js = _jensen_shannon(hist_a, hist_b)
    l1 = float(0.5 * np.sum(np.abs(hist_a - hist_b)))
    color_distance = float(min(1.0, max(0.0, 0.5 * (js + l1))))
    return {
        "mae": mae,
        "psnr_db": psnr,
        "js": js,
        "l1": l1,
        "color_distance": color_distance,
    }


def _rgb_histogram(rgb: np.ndarray) -> np.ndarray:
    bins = []
    for channel in range(3):
        hist, _ = np.histogram(rgb[:, :, channel].ravel(), bins=_HIST_BINS, range=(0.0, 1.0), density=False)
        hist = hist.astype(np.float64)
        total = float(np.sum(hist))
        bins.append(hist / total if total > 0.0 else hist)
    stacked = np.concatenate(bins, axis=0)
    total = float(np.sum(stacked))
    return stacked / total if total > 0.0 else stacked


def _jensen_shannon(p: np.ndarray, q: np.ndarray) -> float:
    p = np.clip(p, 0.0, None)
    q = np.clip(q, 0.0, None)
    p_sum = float(np.sum(p))
    q_sum = float(np.sum(q))
    if p_sum <= 0.0 and q_sum <= 0.0:
        return 0.0
    if p_sum > 0.0:
        p = p / p_sum
    if q_sum > 0.0:
        q = q / q_sum
    m = 0.5 * (p + q)
    divergence = 0.5 * _kl_div(p, m) + 0.5 * _kl_div(q, m)
    # JS divergence with log2 is in [0, 1]; take the square root for a metric.
    return float(min(1.0, max(0.0, math.sqrt(max(divergence, 0.0)))))


def _kl_div(p: np.ndarray, q: np.ndarray) -> float:
    mask = p > 0.0
    if not np.any(mask):
        return 0.0
    q_safe = np.maximum(q[mask], 1e-12)
    return float(np.sum(p[mask] * np.log2(p[mask] / q_safe)))


def _write_heatmap(path: str, reference: np.ndarray, render: np.ndarray) -> str:
    import blinder

    global _image_serial
    abs_path = os.path.abspath(path)
    directory = os.path.dirname(abs_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    delta = np.mean(np.abs(reference[:, :, :3] - render[:, :, :3]), axis=2)
    peak = float(np.max(delta)) if delta.size else 0.0
    norm = delta / peak if peak > 1e-12 else delta
    heat = _colorize_heat(norm)
    height, width = int(heat.shape[0]), int(heat.shape[1])
    _image_serial += 1
    image = blinder.data.images.new(
        f"__blinder_visual_qa_{_image_serial}",
        width=width,
        height=height,
        alpha=True,
    )
    try:
        image.colorspace_settings.name = "Non-Color"
        stored = np.ascontiguousarray(np.clip(heat[::-1], 0.0, 1.0), dtype=np.float32)
        image.pixels.foreach_set(stored.ravel())
        image.filepath_raw = abs_path
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)
    return abs_path


def _colorize_heat(norm: np.ndarray) -> np.ndarray:
    t = np.clip(norm, 0.0, 1.0)
    red = np.clip(1.5 * t, 0.0, 1.0)
    green = np.clip(1.5 * t - 0.4, 0.0, 1.0)
    blue = np.clip(1.0 - 1.8 * t, 0.0, 1.0) * 0.35 + np.clip(t - 0.75, 0.0, 1.0)
    alpha = np.ones_like(t)
    return np.stack((red, green, blue, alpha), axis=2)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if not math.isfinite(number):
            return 0.0
        return number
    if isinstance(value, str):
        return value
    return value
