# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample a reference photo into a base color and a flake-paint coat.

The body color is the median of the darker pixels. Flakes are the pixels that
are clearly brighter than that body. Those colors drive Principled Base Color,
Coat Tint, Coat Weight, and Metallic on one material.
"""

from __future__ import annotations

import os
from typing import Any

from . import api

_LUMA = (0.2126, 0.7152, 0.0722)


def sample_paint(
    filepath: str,
    *,
    material: str | None = None,
    roughness: float = 0.32,
    target: api.ObjectRef | None = None,
) -> dict[str, Any]:
    """Read ``filepath`` and create or replace a flake-paint material."""
    import blinder
    import numpy as np

    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty image path")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Reference image not found: {abs_path!r}")
    rough = float(roughness)
    if rough != rough or rough < 0.0 or rough > 1.0:
        raise ValueError(f"roughness must be between 0 and 1, got {roughness!r}")

    rgb = _load_rgb(abs_path)
    base, flake, coat, metallic, flake_pixels = _colors(rgb)
    label = material or os.path.splitext(os.path.basename(abs_path))[0] or "Paint"
    mat = api.create_pbr_material(
        label,
        base_color=(*base, 1.0),
        metallic=metallic,
        roughness=rough,
        coat=coat,
        coat_roughness=0.12,
        replace=True,
    )
    bsdf = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    tint = (*flake, 1.0)
    if "Coat Tint" in bsdf.inputs:
        try:
            bsdf.inputs["Coat Tint"].default_value = tint
        except TypeError:
            bsdf.inputs["Coat Tint"].default_value = flake
    mat["blinder_base_color"] = [round(channel, 6) for channel in base]
    mat["blinder_flake_color"] = [round(channel, 6) for channel in flake]
    if target is not None:
        api.assign_material(target, mat)
    api.sync()
    return {
        "material": mat.name,
        "base_color": [round(channel, 6) for channel in (*base, 1.0)],
        "flake_color": [round(channel, 6) for channel in (*flake, 1.0)],
        "coat": round(coat, 6),
        "metallic": round(metallic, 6),
        "roughness": rough,
        "samples": int(rgb.shape[0]),
        "flake_pixels": int(flake_pixels),
        "object": api.get_object(target).name if target is not None else None,
    }


def _load_rgba(path: str):
    """Load ``path`` as top-down HxWx4 floats.

    Blinder stores the first pixel row at the bottom of the displayed image,
    matching ``plate_lighting._load_plate_rgb_blinder``.
    """
    import blinder
    import numpy as np

    image = blinder.data.images.load(path, check_existing=False)
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1:
            raise ValueError(f"Reference image {path!r} has no pixels")
        raw = np.array(image.pixels[:], dtype=np.float64)
    finally:
        blinder.data.images.remove(image)
    if raw.size != width * height * 4:
        raise ValueError(f"Reference image {path!r} did not load as RGBA")
    packed = raw.reshape((height, width, 4))
    return np.ascontiguousarray(packed[::-1], dtype=np.float64)


def _load_rgb(path: str):
    import numpy as np

    packed = _load_rgba(path)
    raw = packed.reshape((packed.shape[0] * packed.shape[1], 4))
    rgb = raw[raw[:, 3] > 0.02, :3]
    if rgb.shape[0] == 0:
        raise ValueError(f"Reference image {path!r} has no opaque pixels")
    return np.clip(rgb, 0.0, 1.0)


def _colors(rgb):
    import numpy as np

    luma = rgb @ np.array(_LUMA, dtype=np.float64)
    body_cut = float(np.quantile(luma, 0.8))
    body = rgb[luma <= body_cut]
    if body.shape[0] == 0:
        body = rgb
    base = np.median(body, axis=0)
    base_luma = float(base @ np.array(_LUMA))
    spark = rgb[luma > base_luma + 0.12]
    if spark.shape[0] < 4:
        return base, base.copy(), 0.0, 0.0, 0
    flake = np.median(spark, axis=0)
    fraction = spark.shape[0] / rgb.shape[0]
    coat = float(np.clip(fraction * 8.0, 0.15, 0.85))
    metallic = float(np.clip((float(np.mean(flake)) - float(np.mean(base))) * 2.5, 0.0, 1.0))
    return base, flake, coat, metallic, spark.shape[0]
