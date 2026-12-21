# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Looping water surfaces, ripples, and waterfall sheets.

Ocean and pond meshes use periodic Gerstner waves. Impact ripples expand from
seeded centers. A waterfall is a vertical sheet with downward flow. Each bake
writes shape-key frames, a position VAT, and seamless normal and foam maps.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

_MODES = ("ocean", "pond", "ripple", "waterfall")


def generate(
    output_dir: str,
    *,
    mode: str = "ocean",
    frames: int = 16,
    fps: float = 24.0,
    size: float = 2.0,
    resolution: int = 16,
    amplitude: float | None = None,
    seed: int = 0,
    impacts: int = 3,
) -> dict:
    """Build a looping water mesh and write maps, VAT, glTF, and USDZ."""
    import blinder
    from .usd_package import package_usdz

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if mode not in _MODES:
        raise ValueError(f"mode must be one of {list(_MODES)}")
    frames = _int(frames, "frames", 2, 48)
    resolution = _int(resolution, "resolution", 4, 64)
    seed = _int(seed, "seed", 0, 1_000_000)
    impacts = _int(impacts, "impacts", 1, 16)
    fps = _positive(fps, "fps")
    size = _positive(size, "size")
    amp = {"ocean": 0.12, "pond": 0.035, "ripple": 0.06, "waterfall": 0.04}[mode] if amplitude is None else float(amplitude)
    if not math.isfinite(amp) or amp <= 0.0:
        raise ValueError("amplitude must be a finite number > 0")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    rest, faces, uvs = _grid(mode, size, resolution)
    centers = _impacts(size, impacts, seed) if mode == "ripple" else []
    samples = []
    for frame in range(frames):
        phase = frame / frames
        samples.append(_displace(mode, rest, size, amp, phase, centers))

    mesh = blinder.data.meshes.new(f"Water_{mode}")
    mesh.from_pydata(samples[0].tolist(), [], faces)
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop in mesh.loops:
        uv.data[loop.index].uv = uvs[loop.vertex_index]
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis")
    keys = []
    for frame, points in enumerate(samples, start=1):
        key = obj.shape_key_add(name=f"Frame{frame:02d}")
        for index, co in enumerate(points):
            key.data[index].co = tuple(float(v) for v in co)
        keys.append(key)

    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = frames
    for frame in range(1, frames + 1):
        for index, key in enumerate(keys, start=1):
            key.value = 1.0 if index == frame else 0.0
            key.keyframe_insert("value", frame=frame)

    maps = []
    for frame in range(frames):
        height = _height_map(mode, size, resolution * 2, amp, frame / frames, centers)
        normal = _normal_map(height)
        foam = _foam_map(height)
        normal_path = out / f"{mode}_normal_{frame:02d}.png"
        foam_path = out / f"{mode}_foam_{frame:02d}.png"
        _write_png(normal_path, normal)
        _write_png(foam_path, foam)
        maps.append({"normal": str(normal_path), "foam": str(foam_path)})

    vat = _write_vat(out, mode, samples, fps)
    loop_error = float(np.max(np.abs(samples[0] - _displace(mode, rest, size, amp, 1.0, centers))))
    tile_error = _tile_error(mode, size, resolution, amp, centers)
    heights = np.asarray([points[:, 2] if mode != "waterfall" else points[:, 1] for points in samples])
    displacement = float(heights.max() - heights.min())

    glb = out / f"{mode}.glb"
    usda = out / f"{mode}.usda"
    packed = out / f"{mode}_usdz"
    blinder.ops.export_scene.gltf(
        filepath=str(glb),
        export_format="GLB",
        export_animations=True,
        export_morph=True,
        export_force_sampling=True,
        export_optimize_animation_size=False,
    )
    blinder.ops.wm.usd_export(filepath=str(usda), export_animation=True, export_shapekeys=True)
    package_usdz(str(usda), str(packed))
    usdz = packed / "asset.usdz"
    meta = {
        "mode": mode,
        "frames": frames,
        "fps": fps,
        "resolution": resolution,
        "displacement_m": displacement,
        "loop_error_m": loop_error,
        "tile_error_m": tile_error,
        "maps": maps,
        "vat": vat,
    }
    meta_path = out / f"{mode}.json"
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "mode": mode,
        "object": obj.name,
        "frames": frames,
        "vertices": int(len(mesh.vertices)),
        "displacement_m": displacement,
        "loop_error_m": loop_error,
        "tile_error_m": tile_error,
        "files": {
            "glb": str(glb),
            "usd": str(usda),
            "usdz": str(usdz) if usdz.exists() else None,
            "json": str(meta_path),
            "normal": maps[0]["normal"],
            "foam": maps[0]["foam"],
            "vat": vat["position_texture"],
        },
        "foam_span": float(_foam_map(_height_map(mode, size, resolution * 2, amp, 0.0, centers))[..., 0].max()
                           - _foam_map(_height_map(mode, size, resolution * 2, amp, 0.0, centers))[..., 0].min()),
    }


def _grid(mode: str, size: float, resolution: int):
    verts = []
    uvs = []
    for row in range(resolution + 1):
        for col in range(resolution + 1):
            u = col / resolution
            v = row / resolution
            x = (u - 0.5) * size
            y = (v - 0.5) * size
            if mode == "waterfall":
                verts.append((x, 0.0, v * size))
            else:
                verts.append((x, y, 0.0))
            uvs.append((u, v))
    faces = []
    stride = resolution + 1
    for row in range(resolution):
        for col in range(resolution):
            a = row * stride + col
            faces.append((a, a + 1, a + stride + 1, a + stride))
    return np.asarray(verts, dtype=np.float64), faces, uvs


def _displace(mode, rest, size, amp, phase, centers) -> np.ndarray:
    points = rest.copy()
    t = phase * math.tau
    for index, point in enumerate(rest):
        if mode == "waterfall":
            x, _, z = point
            flow = math.sin(math.tau * (z / size - phase) + 0.4 * math.sin(x * 3.0))
            points[index, 1] = amp * flow
            continue
        x, y, _ = point
        if mode == "ripple":
            height = 0.0
            for cx, cy, start in centers:
                radius = math.hypot(x - cx, y - cy)
                wave = math.sin(math.tau * (radius / (size * 0.35) - phase - start))
                height += amp * wave * math.exp(-radius / size)
            points[index, 2] = height
            continue
        waves = _waves(mode, size)
        dx = dy = dz = 0.0
        for wave_amp, wavelength, direction, steep in waves:
            kx = math.tau / wavelength * direction[0]
            ky = math.tau / wavelength * direction[1]
            angle = kx * x + ky * y - t * (1.0 if mode == "ocean" else 0.5)
            dz += wave_amp * amp / 0.12 * math.sin(angle) if mode == "ocean" else wave_amp * amp / 0.035 * math.sin(angle)
            dx += steep * wave_amp * direction[0] * math.cos(angle)
            dy += steep * wave_amp * direction[1] * math.cos(angle)
        points[index] = (x + dx, y + dy, dz)
    return points


def _waves(mode: str, size: float):
    if mode == "ocean":
        return (
            (0.07, size / 2.0, (1.0, 0.0), 0.4),
            (0.04, size / 3.0, (0.0, 1.0), 0.3),
            (0.02, size / 4.0, (1.0, 0.0), 0.2),
        )
    return (
        (0.02, size / 2.0, (1.0, 0.0), 0.15),
        (0.012, size / 3.0, (0.0, 1.0), 0.1),
    )


def _impacts(size: float, count: int, seed: int):
    rng = np.random.default_rng(seed)
    centers = []
    for _ in range(count):
        centers.append((
            float(rng.uniform(-0.3 * size, 0.3 * size)),
            float(rng.uniform(-0.3 * size, 0.3 * size)),
            float(rng.uniform(0.0, 1.0)),
        ))
    return centers


def _height_map(mode, size, resolution, amp, phase, centers) -> np.ndarray:
    height = np.zeros((resolution, resolution), dtype=np.float64)
    rest, _, _ = _grid(mode, size, resolution - 1)
    displaced = _displace(mode, rest, size, amp, phase, centers)
    axis = 1 if mode == "waterfall" else 2
    height[:, :] = displaced[:, axis].reshape(resolution, resolution)
    return height


def _normal_map(height: np.ndarray) -> np.ndarray:
    dx = np.zeros_like(height)
    dy = np.zeros_like(height)
    dx[:, :] = np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)
    dy[:, :] = np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)
    normal = np.zeros(height.shape + (4,), dtype=np.float64)
    normal[..., 0] = np.clip(0.5 - dx * 4.0, 0.0, 1.0)
    normal[..., 1] = np.clip(0.5 - dy * 4.0, 0.0, 1.0)
    normal[..., 2] = 1.0
    normal[..., 3] = 1.0
    return normal


def _foam_map(height: np.ndarray) -> np.ndarray:
    crest = height - height.min()
    span = float(crest.max()) or 1.0
    foam = np.clip(crest / span, 0.0, 1.0)
    rough = 1.0 - foam * 0.65
    image = np.zeros(height.shape + (4,), dtype=np.float64)
    image[..., 0] = foam
    image[..., 1] = foam
    image[..., 2] = rough
    image[..., 3] = 1.0
    return image


def _tile_error(mode, size, resolution, amp, centers) -> float:
    if mode == "waterfall":
        return 0.0
    rest, _, _ = _grid(mode, size, resolution)
    points = _displace(mode, rest, size, amp, 0.0, centers)
    stride = resolution + 1
    axis = 2
    left = points[0:stride * stride:stride, axis]
    right = points[stride - 1:stride * stride:stride, axis]
    # Periodic waves match opposite edges only when the wavelength divides the tile
    # and Gerstner horizontal shift is ignored. Compare the undisplaced sample grid.
    height = _height_map(mode, size, resolution + 1, amp, 0.0, centers)
    return float(max(np.max(np.abs(height[:, 0] - height[:, -1])), np.max(np.abs(height[0, :] - height[-1, :]))))


def _write_vat(out: Path, mode: str, samples: list[np.ndarray], fps: float) -> dict:
    rest = samples[0]
    frames = len(samples)
    offsets = np.stack([points - rest for points in samples], axis=0)
    bounds = {
        "min": offsets.reshape(-1, 3).min(axis=0).tolist(),
        "max": offsets.reshape(-1, 3).max(axis=0).tolist(),
    }
    encoded = np.zeros_like(offsets)
    span = np.maximum(np.asarray(bounds["max"]) - np.asarray(bounds["min"]), 1e-8)
    encoded = (offsets - np.asarray(bounds["min"])) / span
    path = out / f"{mode}_vat.exr"
    _write_exr(path, encoded)
    decoded = encoded * span + np.asarray(bounds["min"])
    error = float(np.max(np.abs(decoded - offsets)))
    meta = {"fps": fps, "frames": frames, "vertices": int(len(rest)), "bounds": bounds, "decode_error": error}
    (out / f"{mode}_vat.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"position_texture": str(path), "decode_error": error, "bounds": bounds}


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).astype(np.float32).ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _write_exr(path: Path, rgb: np.ndarray) -> None:
    import blinder

    height, width = rgb.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=False, float_buffer=True)
    try:
        rgba = np.ones((height, width, 4), dtype=np.float32)
        rgba[..., :3] = rgb.astype(np.float32)
        image.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).ravel())
        image.filepath_raw = str(path)
        image.file_format = "OPEN_EXR"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


def _positive(value, name) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return number
