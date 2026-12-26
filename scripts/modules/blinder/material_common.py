# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared helpers and periodic procedural signals for material builders.

Legacy helpers (`hash2d`, `voronoi2d`, `normal_from_height`) preserve exact
numeric behavior for existing callers. New periodic helpers (`periodic_fbm`,
`periodic_ridged`, `periodic_voronoi`, `periodic_gabor`, `periodic_domain_warp`,
`periodic_normal_from_height`, `height_ao`, `write_png_16`) provide seamless,
resolution-independent synthesis and 16-bit linear data export.
"""

from __future__ import annotations

import math
import struct
import zlib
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


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def write_png_16(path: Path, image: np.ndarray) -> None:
    """Write a top-down float array (2D gray or 3D RGB/RGBA) as a linear 16-bit PNG.

    Writes PNG bytes directly so display color management cannot quantize or
    transform 16-bit displacement or tangent-normal data.
    """
    arr = np.asarray(image, dtype=np.float64)
    if arr.ndim == 2:
        height, width = arr.shape
        channels = 1
        color_type = 0
        clipped = np.clip(arr, 0.0, 1.0)
    elif arr.ndim == 3 and arr.shape[2] in (3, 4):
        height, width, channels = arr.shape
        color_type = 2 if channels == 3 else 6
        clipped = np.clip(arr, 0.0, 1.0)
    else:
        raise ValueError(f"write_png_16 expects (H, W) or (H, W, 3|4), got {arr.shape}")

    quantized = np.rint(clipped * 65535.0).astype(">u2")
    rows = quantized.reshape((height, width * channels)).view(np.uint8)
    raw = bytearray()
    for row in rows:
        raw.append(0)
        raw.extend(row.tobytes())

    ihdr = struct.pack(">IIBBBBB", width, height, 16, color_type, 0, 0, 0)
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), level=6))
        + _png_chunk(b"IEND", b"")
    )
    Path(path).write_bytes(payload)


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


def _fade(t: np.ndarray) -> np.ndarray:
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def periodic_value_noise(resolution: int, cells: int, seed: int) -> np.ndarray:
    """Seamless periodic value noise on a toroidal lattice in [0, 1]."""
    period = max(int(cells), 1)
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    lattice = rng.random((period, period), dtype=np.float64)
    coords = (np.arange(resolution, dtype=np.float64) + 0.5) * period / float(resolution)
    i0 = np.floor(coords).astype(np.int64) % period
    i1 = (i0 + 1) % period
    f = _fade(coords - np.floor(coords))
    fy = f[:, None]
    fx = f[None, :]
    v00 = lattice[i0[:, None], i0[None, :]]
    v01 = lattice[i0[:, None], i1[None, :]]
    v10 = lattice[i1[:, None], i0[None, :]]
    v11 = lattice[i1[:, None], i1[None, :]]
    top = v00 * (1.0 - fx) + v01 * fx
    bot = v10 * (1.0 - fx) + v11 * fx
    return top * (1.0 - fy) + bot * fy


def periodic_fbm(
    resolution: int,
    cells: int = 4,
    seed: int = 0,
    *,
    octaves: int = 4,
    persistence: float = 0.5,
    lacunarity: int = 2,
) -> np.ndarray:
    """Resolution-independent tileable fractional Brownian motion in [0, 1]."""
    total = np.zeros((resolution, resolution), dtype=np.float64)
    weight = 0.0
    amp = 1.0
    freq = max(int(cells), 1)
    max_freq = max(resolution // 2, 1)
    for octave in range(max(int(octaves), 1)):
        total += amp * periodic_value_noise(resolution, min(freq, max_freq), seed + octave * 131)
        weight += amp
        amp *= float(persistence)
        freq = max(freq * max(int(lacunarity), 2), 1)
    return np.clip(total / max(weight, 1e-12), 0.0, 1.0)


def periodic_ridged(
    resolution: int,
    cells: int = 4,
    seed: int = 0,
    *,
    octaves: int = 4,
    persistence: float = 0.5,
) -> np.ndarray:
    """Resolution-independent tileable ridged multifractal noise in [0, 1]."""
    total = np.zeros((resolution, resolution), dtype=np.float64)
    weight = 0.0
    amp = 1.0
    freq = max(int(cells), 1)
    max_freq = max(resolution // 2, 1)
    for octave in range(max(int(octaves), 1)):
        n = periodic_value_noise(resolution, min(freq, max_freq), seed + octave * 197)
        ridge = 1.0 - np.abs(2.0 * n - 1.0)
        total += amp * ridge * ridge
        weight += amp
        amp *= float(persistence)
        freq *= 2
    return np.clip(total / max(weight, 1e-12), 0.0, 1.0)


def _sample_torus(field: np.ndarray, ux: np.ndarray, uy: np.ndarray) -> np.ndarray:
    h, w = field.shape
    x = np.mod(ux * w - 0.5, w)
    y = np.mod(uy * h - 0.5, h)
    x0 = np.floor(x).astype(np.int64) % w
    y0 = np.floor(y).astype(np.int64) % h
    x1 = (x0 + 1) % w
    y1 = (y0 + 1) % h
    tx = x - np.floor(x)
    ty = y - np.floor(y)
    top = field[y0, x0] * (1.0 - tx) + field[y0, x1] * tx
    bot = field[y1, x0] * (1.0 - tx) + field[y1, x1] * tx
    return top * (1.0 - ty) + bot * ty


def periodic_domain_warp(
    resolution: int,
    cells: int = 4,
    seed: int = 0,
    *,
    strength: float = 0.25,
    octaves: int = 4,
) -> np.ndarray:
    """Tileable domain-warped FBM field in [0, 1]."""
    base = periodic_fbm(resolution, cells, seed, octaves=octaves)
    wx = periodic_fbm(resolution, max(cells // 2, 1), seed + 37, octaves=max(octaves - 1, 1)) - 0.5
    wy = periodic_fbm(resolution, max(cells // 2, 1), seed + 73, octaves=max(octaves - 1, 1)) - 0.5
    axis = (np.arange(resolution, dtype=np.float64) + 0.5) / float(resolution)
    uu, vv = np.meshgrid(axis, axis, indexing="xy")
    return np.clip(_sample_torus(base, uu + wx * float(strength), vv + wy * float(strength)), 0.0, 1.0)


def periodic_voronoi(
    resolution: int,
    cells: int = 6,
    seed: int = 0,
    *,
    jitter: float = 1.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Tileable Voronoi on a periodic cell grid.

    Returns ``(f1, f2, edge_dist, cell_id)`` where ``edge_dist = f2 - f1`` is
    zero along cell boundaries and all arrays tile seamlessly on [0, 1)^2.
    """
    period = max(int(cells), 1)
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    j = float(np.clip(jitter, 0.0, 1.0))
    px = 0.5 * (1.0 - j) + j * rng.random((period, period), dtype=np.float64)
    py = 0.5 * (1.0 - j) + j * rng.random((period, period), dtype=np.float64)
    cid_grid = rng.random((period, period), dtype=np.float64)

    axis = (np.arange(resolution, dtype=np.float64) + 0.5) * period / float(resolution)
    x = axis[None, :]
    y = axis[:, None]
    ix = np.floor(x).astype(np.int64)
    iy = np.floor(y).astype(np.int64)

    f1 = np.full((resolution, resolution), 1.0e9, dtype=np.float64)
    f2 = np.full((resolution, resolution), 1.0e9, dtype=np.float64)
    cid = np.zeros((resolution, resolution), dtype=np.float64)
    for oy in (-1, 0, 1):
        cy_raw = iy + oy
        cy = np.mod(cy_raw, period)
        for ox in (-1, 0, 1):
            cx_raw = ix + ox
            cx = np.mod(cx_raw, period)
            dx = x - (cx_raw + px[cy, cx])
            dy = y - (cy_raw + py[cy, cx])
            dist = np.sqrt(dx * dx + dy * dy)
            closer = dist < f1
            f2 = np.where(closer, f1, np.minimum(f2, dist))
            cid = np.where(closer, cid_grid[cy, cx], cid)
            f1 = np.where(closer, dist, f1)
    edge_dist = np.maximum(f2 - f1, 0.0)
    return f1, f2, edge_dist, cid


def periodic_gabor(
    resolution: int,
    *,
    freq_u: int = 8,
    freq_v: int = 32,
    angle: float = 0.0,
    seed: int = 0,
) -> np.ndarray:
    """Periodic anisotropic directional noise via spectral Gabor filtering."""
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    white = rng.standard_normal((resolution, resolution))
    spec = np.fft.rfft2(white)
    ky = np.fft.fftfreq(resolution) * resolution
    kx = np.fft.rfftfreq(resolution) * resolution
    kxx, kyy = np.meshgrid(kx, ky, indexing="xy")
    ca = math.cos(float(angle))
    sa = math.sin(float(angle))
    ku = kxx * ca + kyy * sa
    kv = -kxx * sa + kyy * ca
    su = max(float(freq_u), 1.0)
    sv = max(float(freq_v), 1.0)
    # Band-limited anisotropic Gaussian kernel around directional ridge frequencies.
    band = np.exp(-0.5 * ((ku / su) ** 2 + ((np.abs(kv) - sv) / max(sv * 0.35, 1.0)) ** 2))
    band[0, 0] = 0.0
    field = np.fft.irfft2(spec * band, s=(resolution, resolution))
    span = float(field.max() - field.min())
    if span <= 1e-12:
        return np.full((resolution, resolution), 0.5, dtype=np.float64)
    return np.clip((field - field.min()) / span, 0.0, 1.0)


def periodic_normal_from_height(height: np.ndarray, *, strength: float = 2.0) -> np.ndarray:
    """Resolution-consistent, periodic, unit-normalized OpenGL tangent normal map (RGBA).

    Uses periodic Scharr gradients scaled by resolution so the apparent bevel
    slope is consistent from 32px through 4096px with zero border seams.
    """
    h = np.asarray(height, dtype=np.float64)
    res_y, res_x = h.shape
    # Periodic Scharr kernel for low-aliasing isotropic gradients.
    h_u = np.roll(h, 1, axis=0)
    h_d = np.roll(h, -1, axis=0)
    h_l = np.roll(h, 1, axis=1)
    h_r = np.roll(h, -1, axis=1)
    h_ul = np.roll(h_u, 1, axis=1)
    h_ur = np.roll(h_u, -1, axis=1)
    h_dl = np.roll(h_d, 1, axis=1)
    h_dr = np.roll(h_d, -1, axis=1)

    gx = ((3.0 * h_ur + 10.0 * h_r + 3.0 * h_dr) - (3.0 * h_ul + 10.0 * h_l + 3.0 * h_dl)) / 32.0
    gy = ((3.0 * h_ul + 10.0 * h_u + 3.0 * h_ur) - (3.0 * h_dl + 10.0 * h_d + 3.0 * h_dr)) / 32.0

    # Scale derivatives relative to a 64px reference grid so smooth features retain
    # consistent physical tilt across resolutions.
    scale_x = float(strength) * (res_x / 64.0)
    scale_y = float(strength) * (res_y / 64.0)
    nx = -gx * scale_x
    ny = -gy * scale_y
    nz = np.ones_like(h)
    inv_len = 1.0 / np.maximum(np.sqrt(nx * nx + ny * ny + nz * nz), 1e-8)

    normal = np.zeros((res_y, res_x, 4), dtype=np.float64)
    normal[..., 0] = np.clip(0.5 + 0.5 * nx * inv_len, 0.0, 1.0)
    normal[..., 1] = np.clip(0.5 + 0.5 * ny * inv_len, 0.0, 1.0)
    normal[..., 2] = np.clip(0.5 + 0.5 * nz * inv_len, 0.0, 1.0)
    normal[..., 3] = 1.0
    return normal


def height_ao(height: np.ndarray, *, radius: int = 3, strength: float = 0.65) -> np.ndarray:
    """Periodic multi-ring height ambient occlusion in [0, 1]."""
    h = np.asarray(height, dtype=np.float64)
    occ = np.zeros_like(h)
    rings = max(int(radius), 1)
    samples = 0
    for step in range(1, rings + 1):
        for dy, dx in ((step, 0), (-step, 0), (0, step), (0, -step), (step, step), (-step, -step), (step, -step), (-step, step)):
            neighbor = np.roll(np.roll(h, dy, axis=0), dx, axis=1)
            occ += np.maximum(neighbor - h, 0.0) / float(step)
            samples += 1
    occ /= max(samples, 1)
    return np.clip(1.0 - occ * float(strength) * 6.0, 0.0, 1.0)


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
