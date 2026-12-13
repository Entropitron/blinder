# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Calibrated photometric stereo for an orthographic material swatch."""

import hashlib
import os
from pathlib import Path
import tempfile

import numpy as np

from . import gloss, surfaces, textures
from .relief import integrate_slopes
from .worker import check_request_timeout


def _exposure(filename, size):
    path = Path(filename)
    data = path.read_bytes()
    width = int.from_bytes(data[16:20], "big")
    if not 16 <= width <= 2048 or data[16:20] != data[20:24] or (size and width != size):
        raise ValueError("Use matching square 16–2048 pixel RGB PNGs")
    rgb = textures._decode_png(data, path.name)
    if rgb.shape[:2] != (width, width) or rgb.shape[2] < 3 or (rgb.shape[2] == 4 and (rgb[..., 3] < 1).any()):
        raise ValueError("Use opaque sRGB captures")
    rgb = rgb[:, :, :3]
    linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    return linear, rgb.max(axis=-1), hashlib.sha256(data).hexdigest()


def _captures(views, *, holdout=False):
    lights = np.array([v["direction"] for v in views], dtype=float)
    gains = np.array([v.get("intensity", 1) for v in views], dtype=float)
    if (not np.isfinite(lights).all()
            or not np.allclose(np.linalg.norm(lights, axis=1), 1, atol=.001)
            or (lights[:, 2] <= 0).any() or not np.all((gains >= .01) & (gains <= 100))):
        raise ValueError("Use 4–16 unit light directions with positive Z and intensities in [0.01,100]")
    lights /= np.linalg.norm(lights, axis=1, keepdims=True)
    if not holdout and (np.linalg.cond(lights) > 20 or np.any(np.triu(lights @ lights.T, 1) > .99999)):
        raise ValueError("Use distinct, well-spread light directions spanning three dimensions")

    records = []
    for i, view in enumerate(views):
        check_request_timeout()
        linear, peak, digest = _exposure(view["image"], len(pixels) if i else None)
        if not i:
            pixels = np.empty((*linear.shape[:2], len(views), 3), dtype=np.float32)
        record = {"sha256": digest, "direction": lights[i].tolist(), "intensity": float(gains[i])}
        clipped = peak >= 1
        if "diffuse_image" in view:
            # Both exposures must have identical radiometric calibration.
            # Subtract before correcting the shared gain, never in sRGB.
            diffuse, background, record["diffuse_sha256"] = _exposure(view["diffuse_image"], len(pixels))
            clipped |= background >= 1
            linear -= diffuse
        # A clipped channel invalidates the entire RGB observation. Keep
        # black pixels in the holdout so unexpected shadows count as error.
        if holdout:
            linear[clipped] = np.nan
        else:
            linear[clipped | (peak <= .01) | (linear.min(axis=-1) < 0)] = 0
        pixels[:, :, i] = linear / gains[i]
        records.append(record)
    return pixels, lights, records


def _compare(view, records, lights, color, normal, valid, stage, *, roughness=None):
    image, direction, (capture,) = _captures([view], holdout=True)
    training = {r[key] for r in records for key in ("sha256", "diffuse_sha256") if key in r}
    if (image.shape[:2] != valid.shape or (lights @ direction[0] > .99999).any()
            or capture["sha256"] in training or capture.get("diffuse_sha256") in training):
        raise ValueError("Use a matching holdout crop under a different light, not a training capture")
    actual = image[:, :, 0]
    measured = valid & np.isfinite(actual[..., 0])
    if not measured.any():
        raise ValueError("No unclipped holdout pixels overlap the recovered material")
    if roughness is None:
        prediction = color * np.maximum(normal @ direction[0], 0)[..., None]
        filename = "error.png"
    else:
        prediction = gloss.predict(normal, direction, roughness, valid)
        filename = "specular_error.png"
    error = np.abs(prediction[measured] - actual[measured])
    # Raw linear error, not sRGB. Alpha distinguishes unknown from exact.
    overlay = np.zeros((*valid.shape, 4), dtype=np.float32)
    overlay[measured, :3] = error
    overlay[measured, 3] = 1
    textures._write_png(Path(stage) / filename, overlay, depth=16)
    return {**capture, "coverage": float(measured.mean()), "linear_rgb_mae": float(error.mean()),
            "p95_max_rgb_error": float(np.percentile(error.max(axis=1), 95))}


def _solve(pixels, lights):
    """Fit I_rgb = (L @ n) * albedo_rgb. Keep at least one redundant light.

    Group equal observation masks to share a small pseudoinverse. Remove
    the worst observation only when the shared RGB fit is inconsistent.
    A noise floor avoids rejecting normal 8-bit sRGB rounding errors.
    """
    count = len(pixels)
    color = np.zeros((count, 3))
    normal = np.zeros_like(color)
    normal[:, 2] = 1
    residual = np.zeros(count)
    support = np.zeros(count, dtype=np.uint8)
    usable = pixels.max(axis=2) > 0
    bits = 1 << np.arange(len(lights))
    pending = np.arange(count)
    while len(pending):
        masks = usable[pending] @ bits
        order = masks.argsort()
        groups, starts = np.unique(masks[order], return_index=True)
        retry = []
        for mask, indices in zip(groups, np.split(pending[order], starts[1:])):
            columns = np.flatnonzero(mask & bits)
            if len(columns) < 4:
                continue
            design = lights[columns]
            if np.linalg.cond(design) > 20:
                continue
            rgb = pixels[indices[:, None], columns]
            scaled = np.linalg.pinv(design) @ rgb
            vector = scaled.sum(axis=2)
            n = vector / np.maximum(np.linalg.norm(vector, axis=1, keepdims=True), 1e-12)
            shade = n @ design.T
            albedo = np.einsum("ij,ijk->ik", shade, rgb) / np.maximum(
                (shade ** 2).sum(axis=1, keepdims=True), 1e-12)
            error = np.abs(shade[:, :, None] * albedo[:, None] - rgb).max(axis=2)
            worst = error.max(axis=1)
            bad = worst > .006 + .025 * rgb.max(axis=(1, 2))
            if bad.any() and len(columns) > max(4, len(lights) // 2):
                usable[indices[bad], columns[error[bad].argmax(axis=1)]] = False
                retry.append(indices[bad])
            good = ~bad & (n[:, 2] >= .2) & (shade.min(axis=1) > 0) & (albedo.max(axis=1) <= 1.05)
            accepted = indices[good]
            normal[accepted] = n[good]
            color[accepted] = np.clip(albedo[good], 0, 1)
            support[accepted] = len(columns)
            residual[accepted] = worst[good]
        if not retry:
            break
        pending = np.concatenate(retry)
    return color, normal, support, residual


def _cavity(height, normal, valid, pitch):
    """Approximate local visibility from eight horizons above the tangent.

    Work in metres, not normalized height codes. Even a steep plane should
    have no self-occlusion. Never sample the opposite edge or missing data.
    """
    occlusion = np.zeros_like(height)
    size = len(height)
    for x, y in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)):
        horizon = np.zeros_like(height)
        for r in (1, 2, 4):
            dx, row = r * x, -r * y
            a = np.s_[max(0, -row):min(size, size - row), max(0, -dx):min(size, size - dx)]
            b = np.s_[max(0, row):min(size, size + row), max(0, dx):min(size, size + dx)]
            dz = height[b] - height[a]
            local = normal[a]
            up = (local[..., 0] * dx - local[..., 1] * row) * pitch + local[..., 2] * dz
            length_sq = (dx * dx + row * row) * pitch ** 2 + dz ** 2
            np.maximum(horizon[a], np.maximum(up, 0) ** 2 / length_sq, out=horizon[a], where=valid[b])
        occlusion += horizon
    return np.where(valid, 1 - occlusion / 8, 1.)


def scan_surface(output_dir, *, views, span_m, roughness, depth=16, pack=None, holdout=None,
                 specular_views=None, specular_holdout=None):
    """Estimate diffuse albedo and normals; integrate the slopes for relative height."""
    if not output_dir.strip() or os.path.lexists(output_dir):
        raise ValueError("output_dir must be a new directory")
    if not 4 <= len(views) <= 16 or not 1e-9 <= span_m <= 100 or not 0 <= roughness <= 1:
        raise ValueError("Use 4–16 captures, span_m in [1e-9,100] and roughness in [0,1]")
    if depth not in (8, 16) or pack not in (None, *surfaces.PACKS):
        raise ValueError("Expected 8/16 bits and optional orm or mrao packing")
    if specular_views is not None and not 4 <= len(specular_views) <= 16:
        raise ValueError("Use 4–16 isolated specular exposures")
    if specular_holdout is not None and specular_views is None:
        raise ValueError("specular_holdout requires specular_views")
    images, lights, records = _captures(views)
    size = len(images)
    color = np.empty((size, size, 3))
    normal = np.empty_like(color)
    support = np.empty((size, size), dtype=np.uint8)
    residual = np.empty_like(support, dtype=float)
    dest = (color.reshape(-1, 3), normal.reshape(-1, 3), support.ravel(), residual.ravel())
    observations = images.reshape(-1, len(views), 3)
    for start in range(0, len(observations), 16384):
        check_request_timeout()
        block = slice(start, start + 16384)
        for array, values in zip(dest, _solve(observations[block], lights)):
            array[block] = values
    del observations, images
    valid = support > 0
    if not valid.any():
        raise ValueError("No supported texels; check exposure, light calibration and capture registration")

    options = {"span_m": span_m, "roughness": roughness, "depth": depth, "pack": pack, "views": records}
    extra = {}
    training = records
    if specular_views is not None:
        specular, directions, captures = _captures(specular_views)
        if specular.shape[:2] != valid.shape:
            raise ValueError("Use the same crop size for specular and diffuse captures")
        if {v["sha256"] for v in records}.intersection(v["sha256"] for v in captures):
            raise ValueError("Use isolated specular images, not the diffuse captures")
        roughness_map, observed = gloss.estimate(specular, directions, normal, valid, roughness)
        del specular
        options["specular_views"] = captures
        training = records + captures
    else:
        roughness_map = np.full(valid.shape, roughness, dtype=float)

    # Invalid texels contribute zero slope, not a fabricated measurement.
    # Use the actual fitted normals, not derivatives of the integrated map.
    dx, dy = (-normal[:, :, :2] / normal[:, :, 2:]).transpose(2, 0, 1)
    height = integrate_slopes(dx, dy, span_m)
    scale = float(2 * np.abs(height).max())
    encoded = height / scale + .5 if scale else np.full_like(height, .5)
    check_request_timeout()
    fields = {"albedo": color, "normal": normal * .5 + .5, "metallic": np.zeros_like(height),
              "roughness": roughness_map, "height": encoded,
              "ao": _cavity(height, normal, valid, span_m / size)}
    directory = Path(output_dir).absolute()
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent, prefix=".scan-") as stage:
        score = _compare(holdout, training, lights, color, normal, valid, stage) if holdout is not None else None
        if score is not None:
            score["error_image"] = str(directory / "error.png")
        if specular_views is not None:
            textures._write_png(Path(stage) / "roughness_observed.png", observed.astype(float), depth=8)
            extra["roughness_coverage"] = float(observed.mean())
            extra["roughness_observed"] = str(directory / "roughness_observed.png")
            if specular_holdout is not None:
                test = _compare(specular_holdout, training, directions, color, normal, observed, stage,
                                roughness=roughness_map)
                extra["specular_holdout"] = {**test, "error_image": str(directory / "specular_error.png")}
        result = surfaces._write_surface(
            directory, fields, staging=stage, tileable=False, depth=depth, pack=pack,
            strength=None, preset="photometric", seed=None, layers=[],
            options={"height_scale": scale, **options})
        textures._write_png(Path(stage) / "observed.png", valid.astype(float), depth=8)
        check_request_timeout()
        if os.path.lexists(directory):
            raise ValueError("output_dir already exists")
        os.rename(stage, directory)
    return {**result, **extra, "observed": str(directory / "observed.png"), "coverage": float(valid.mean()), "holdout": score,
            "support_histogram": np.bincount(support.ravel(), minlength=len(views) + 1).tolist(),
            "p95_max_rgb_residual": float(np.percentile(residual[valid], 95)),
            "assumptions": {"roughness": "supplied" if specular_views is None else "GGX F0=0.04; supplied fallback",
                            "metallic": "dielectric",
                            "height": "integrated slopes, zero mean", "ao": "local height approximation"}}
