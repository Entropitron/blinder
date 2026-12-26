# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared helpers for procedural material map writers.

These functions keep the original per-module math and Blinder image I/O so
preset hashes, node graphs, and export payloads stay deterministic.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np


def write_png(path: Path, image: np.ndarray) -> None:
    """Write a top-down RGBA float image as an 8-bit PNG through Blinder."""
    import blinder

    height, width = image.shape[:2]
    datablock = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        datablock.pixels.foreach_set(
            np.ascontiguousarray(np.clip(image[::-1], 0.0, 1.0)).astype(np.float32).ravel()
        )
        datablock.filepath_raw = str(path)
        datablock.file_format = "PNG"
        datablock.save()
    finally:
        blinder.data.images.remove(datablock)


def data_image(path: str):
    """Load an image and mark it Non-Color so map channels stay linear."""
    import blinder

    loaded = blinder.data.images.load(path)
    loaded.colorspace_settings.name = "Non-Color"
    return loaded


def gray_rgba(values: np.ndarray) -> np.ndarray:
    """Pack a scalar field as opaque grayscale RGBA without clipping."""
    packed = np.zeros(values.shape + (4,), dtype=np.float64)
    packed[..., 0] = values
    packed[..., 1] = values
    packed[..., 2] = values
    packed[..., 3] = 1.0
    return packed


def rgb_to_rgba(rgb: np.ndarray) -> np.ndarray:
    """Pack RGB as opaque RGBA, clipping color channels to 0..1."""
    packed = np.zeros(rgb.shape[:2] + (4,), dtype=np.float64)
    packed[..., :3] = np.clip(rgb, 0.0, 1.0)
    packed[..., 3] = 1.0
    return packed


def hash2d(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    """Deterministic 2D hash used by the shared Voronoi sampler."""
    n = np.sin(x * 127.1 + y * 311.7 + seed * 74.7) * 43758.5453
    return n - np.floor(n)


def voronoi2d(u: np.ndarray, v: np.ndarray, scale: float, seed: int):
    """Return F1, F2, and cell id for a jittered 3x3 Voronoi neighborhood."""
    x = u * scale
    y = v * scale
    ix = np.floor(x).astype(np.int32)
    iy = np.floor(y).astype(np.int32)
    f1 = np.full(u.shape, 1.0e9, dtype=np.float64)
    f2 = np.full(u.shape, 1.0e9, dtype=np.float64)
    cid = np.zeros(u.shape, dtype=np.float64)
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            cx = ix + ox
            cy = iy + oy
            jitter_x = hash2d(cx, cy, seed)
            jitter_y = hash2d(cx, cy, seed + 19)
            dx = x - (cx + jitter_x)
            dy = y - (cy + jitter_y)
            dist = np.sqrt(dx * dx + dy * dy)
            closer = dist < f1
            f2 = np.where(closer, f1, np.minimum(f2, dist))
            cid = np.where(closer, jitter_x + 2.0 * jitter_y, cid)
            f1 = np.where(closer, dist, f1)
    return f1, f2, cid


def make_swatch_target(
    name: str | None,
    prefix: str,
    preset: str,
    *,
    half_extent: float = 0.5,
):
    """Look up a mesh by name, or build a UV-mapped quad named ``prefix_preset``."""
    import blinder

    if name:
        target = blinder.data.objects.get(name)
        if target is None or target.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return target
    mesh = blinder.data.meshes.new(f"{prefix}_{preset}")
    extent = float(half_extent)
    mesh.from_pydata(
        [(-extent, -extent, 0.0), (extent, -extent, 0.0), (extent, extent, 0.0), (-extent, extent, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, coord in zip(uv.data, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        loop.uv = coord
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def set_shader_input(shader, name, value) -> None:
    """Assign a shader socket default when that input exists."""
    if name in shader.inputs:
        shader.inputs[name].default_value = value


def check_preset_create(
    output_dir,
    preset,
    presets,
    *,
    resolution=None,
    seed=None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake=None,
    displacement_scale=None,
    check_displacement: bool = True,
) -> None:
    """Validate the repeated preset ``create()`` arguments.

    Families keep their own map writers and node graphs. This only covers the
    mechanical checks those ``create()`` functions already shared.
    """
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in presets:
        raise ValueError(f"preset must be one of {list(presets)}")
    if resolution is not None and (
        isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096
    ):
        raise ValueError("resolution must be an integer from 16 to 4096")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or seed < 0):
        raise ValueError("seed must be an integer >= 0")
    from blinder.material_publish import check_flags

    check_flags(export=export, create_object=create_object, overwrite=overwrite)
    if bake is not None:
        from blinder.material_graph import check_bake

        check_bake(bake)
    if check_displacement and displacement_scale is not None:
        from blinder.material_graph import check_displacement_scale

        check_displacement_scale(displacement_scale)


def normal_from_height(height: np.ndarray) -> np.ndarray:
    """Derive a tangent-space normal map from a height field."""
    dx = np.zeros_like(height)
    dy = np.zeros_like(height)
    dx[:, 1:-1] = height[:, 2:] - height[:, :-2]
    dy[1:-1, :] = height[2:, :] - height[:-2, :]
    normal = np.zeros(height.shape + (4,), dtype=np.float64)
    normal[..., 0] = np.clip(0.5 - dx, 0.0, 1.0)
    normal[..., 1] = np.clip(0.5 - dy, 0.0, 1.0)
    normal[..., 2] = 1.0
    normal[..., 3] = 1.0
    return normal
