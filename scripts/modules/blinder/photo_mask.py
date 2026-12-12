# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Extract binary silhouettes from cutouts and photographs on plain backdrops."""

import os
from pathlib import Path
import tempfile

import numpy as np

from .reference_fit import _load_rgba
from .textures import _write_png


def _dilate(mask, radius):
    """A square dilation using separable sliding counts, clipped at the frame."""
    for axis in (0, 1):
        lines = np.moveaxis(mask, axis, 0)
        length, width = lines.shape
        summed = np.zeros((length + 1, width), dtype=np.int32)
        np.cumsum(lines, axis=0, dtype=np.int32, out=summed[1:])
        centers = np.arange(length)
        end = np.minimum(length, centers + radius + 1)
        start = np.maximum(0, centers - radius)
        mask = np.moveaxis(summed[end] > summed[start], 0, axis)
    return mask


def extract_mask(image, output, *, threshold=.19, channel="luma", invert=False, dilate_px=0, erode_px=0):
    """Threshold encoded byte samples or linear float samples, without color conversion."""
    path = Path(output).absolute()
    if path.suffix.lower() != ".png" or path.exists():
        raise ValueError("Choose a new .png output file")
    if not 0 <= threshold <= 1 or not all(0 <= r <= 32 for r in (dilate_px, erode_px)):
        raise ValueError("Expected threshold in 0..1 and morphology radii in 0..32")
    rgba = _load_rgba(image, max_pixels=4096**2)
    height, width = rgba.shape[:2]
    if not np.isfinite(rgba).all():
        raise ValueError("Expected finite image samples")
    if channel == "luma":
        values = rgba[..., :3] @ [.2126, .7152, .0722]
    elif channel == "max":
        values = rgba[..., :3].max(axis=2)
    elif channel == "alpha":
        values = rgba[..., 3]
    else:
        raise ValueError("Choose luma, max or alpha")
    mask = values >= threshold
    del values, rgba
    if invert:
        mask = ~mask
    if dilate_px:
        mask = _dilate(mask, dilate_px)
    if erode_px:
        mask = ~_dilate(~mask, erode_px)
    count = int(mask.sum())
    if count in (0, mask.size):
        raise ValueError("Mask is empty or fills the frame; check the threshold and channel")
    edges = {"left": mask[:, 0], "right": mask[:, -1], "top": mask[0], "bottom": mask[-1]}
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / "mask.png"
        _write_png(str(staged), mask, depth=8)
        os.link(staged, path)
    return {"output": str(path), "resolution": [width, height], "foreground_pixels": count,
            "touched_edges": [side for side, samples in edges.items() if samples.any()]}
