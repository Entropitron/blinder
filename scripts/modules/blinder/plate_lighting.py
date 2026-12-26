# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Estimate world lighting from a calibrated plate and apply it as an HDRI world.

This is a practical brightest-region solve, not inverse rendering. The plate's
brightest blob supplies key direction, color, and strength. Image up is treated
as +Z unless a camera projection, landmark calibration, or the active scene
camera supplies a world basis. The result is applied through the existing
``hdri_environment`` lighting path. A ground or proxy mesh can be marked as a
Cycles shadow catcher so plate lookdev keeps contact shadows.
"""

from __future__ import annotations

import json
import math
import os
import struct
import zlib
from typing import Any, Sequence

import numpy as np

_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)
_DEFAULT_HFOV_DEG = 60.0
_HDR_WIDTH = 64
_HDR_HEIGHT = 32
_METHOD = "brightest_region"


def match_plate_lighting(
    plate_path: str,
    output_dir: str,
    *,
    world: Sequence[Sequence[float]] | None = None,
    pixels: Sequence[Sequence[float]] | None = None,
    projection: Sequence[Sequence[float]] | None = None,
    camera: Any = None,
    hdri_path: str | None = None,
    apply: bool = True,
    shadow_catcher: str | None = None,
) -> dict[str, Any]:
    """Estimate plate lighting, write lookdev files, and optionally apply the world."""
    if not isinstance(plate_path, str) or not plate_path.strip():
        raise ValueError("'plate_path' must be a non-empty image path")
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("'output_dir' must be a non-empty directory path")
    if not isinstance(apply, bool):
        raise TypeError("'apply' must be a boolean")
    if shadow_catcher is not None and (not isinstance(shadow_catcher, str) or not shadow_catcher.strip()):
        raise ValueError("'shadow_catcher' must be a mesh object name when supplied")

    plate_abs = os.path.abspath(plate_path)
    if not os.path.isfile(plate_abs):
        raise ValueError(f"plate_path does not exist or is not a file: {plate_path!r}")
    out_abs = os.path.abspath(output_dir)
    os.makedirs(out_abs, exist_ok=True)

    rgb = _load_plate_rgb(plate_abs)
    height, width = int(rgb.shape[0]), int(rgb.shape[1])
    calibration = _resolve_calibration(
        world=world,
        pixels=pixels,
        projection=projection,
        camera=camera,
        width=width,
        height=height,
    )
    estimate = estimate_plate_lighting(rgb, calibration=calibration)

    supplied_hdri = None
    if hdri_path is not None:
        if not isinstance(hdri_path, str) or not hdri_path.strip():
            raise ValueError("'hdri_path' must be a non-empty path when supplied")
        supplied_hdri = os.path.abspath(hdri_path)
        if not os.path.isfile(supplied_hdri):
            raise ValueError(f"hdri_path does not exist or is not a file: {hdri_path!r}")

    generated_hdri = None
    applied_hdri = supplied_hdri
    applied_rotation = float(estimate["rotation_deg"])
    if supplied_hdri is None:
        generated_hdri = os.path.join(out_abs, "plate_lighting.hdr")
        # Bake the key at the unrotated +X equator so lighting rotation_deg
        # is the only yaw applied through the existing HDRI mapping node.
        _write_latlong_hdr(
            generated_hdri,
            direction=(1.0, 0.0, 0.0),
            color=estimate["color"],
            strength=1.0,
        )
        applied_hdri = generated_hdri
        applied_rotation = float(estimate["rotation_deg"])

    report_path = os.path.join(out_abs, "plate_lighting.json")
    result: dict[str, Any] = {
        "method": _METHOD,
        "inverse_rendering": False,
        "plate_path": plate_abs,
        "output_dir": out_abs,
        "rotation_deg": estimate["rotation_deg"],
        "elevation_deg": estimate["elevation_deg"],
        "direction": estimate["direction"],
        "color": estimate["color"],
        "strength": estimate["strength"],
        "bright_pixel": estimate["bright_pixel"],
        "used_calibration": calibration is not None,
        "calibration_source": None if calibration is None else calibration.get("source"),
        "scene_camera": None if calibration is None else calibration.get("camera"),
        "shadow_catcher": None,
        "hdri_path": applied_hdri,
        "generated_hdri": generated_hdri,
        "supplied_hdri": supplied_hdri,
        "applied": False,
        "world": None,
        "lighting": None,
        "files": {
            "report": report_path,
            "hdri": applied_hdri,
        },
    }

    if apply:
        lighting = _apply_hdri_world(
            hdri_path=applied_hdri or "",
            rotation_deg=applied_rotation,
            strength=float(estimate["strength"]),
            color=estimate["color"],
        )
        result["applied"] = True
        result["lighting"] = lighting
        result["world"] = {
            "preset": "hdri_environment",
            "hdri": applied_hdri,
            "hdri_path": applied_hdri,
            "strength": float(estimate["strength"]),
            "rotation_deg": applied_rotation,
            "color": estimate["color"],
            "world": lighting.get("world"),
        }

    if shadow_catcher is not None:
        result["shadow_catcher"] = mark_shadow_catcher(shadow_catcher)

    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def estimate_plate_lighting(
    rgb: np.ndarray,
    *,
    calibration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return yaw, elevation, color, and strength from the brightest plate region."""
    image = np.asarray(rgb, dtype=np.float64)
    if image.ndim != 3 or image.shape[2] < 3:
        raise ValueError("Plate image must be an HxWx3 RGB array")
    height, width = int(image.shape[0]), int(image.shape[1])
    if height < 2 or width < 2:
        raise ValueError("Plate image must be at least 2x2 pixels")
    rgb3 = np.clip(image[:, :, :3], 0.0, None)
    luma = rgb3 @ _LUMA
    peak = float(np.max(luma))
    if not math.isfinite(peak) or peak <= 0.0:
        raise ValueError("Plate image has no usable luminance")

    threshold = max(peak * 0.82, float(np.percentile(luma, 99.0)))
    mask = luma >= threshold
    if int(mask.sum()) < 1:
        flat = int(np.argmax(luma))
        cy, cx = divmod(flat, width)
        mask = np.zeros_like(luma, dtype=bool)
        mask[cy, cx] = True

    weights = np.where(mask, luma, 0.0)
    weight_sum = float(weights.sum())
    ys, xs = np.nonzero(mask)
    cx = float(np.sum(xs * weights[mask]) / weight_sum)
    cy = float(np.sum(ys * weights[mask]) / weight_sum)
    key_rgb = np.average(rgb3[mask], axis=0, weights=luma[mask])
    key_luma = float(np.mean(luma[mask]))
    base_luma = float(np.median(luma))
    strength = float(np.clip((key_luma / max(base_luma, 1e-4)) * 0.35, 0.15, 8.0))
    color = [round(float(c), 6) for c in key_rgb.tolist()]

    direction = _direction_from_pixel(cx, cy, width, height, calibration)
    rotation_deg = _hdri_rotation_deg(direction)
    elevation_deg = math.degrees(math.atan2(direction[2], math.hypot(direction[0], direction[1])))
    return {
        "rotation_deg": round(float(rotation_deg), 6),
        "elevation_deg": round(float(elevation_deg), 6),
        "direction": [round(float(v), 6) for v in direction],
        "color": color,
        "strength": round(strength, 6),
        "bright_pixel": [round(cx, 4), round(cy, 4)],
        "image_size": [width, height],
    }


def mark_shadow_catcher(name: str, *, include_in_lookdev: bool = True) -> dict[str, Any]:
    """Mark a ground or proxy mesh as a Cycles shadow catcher for plate lookdev."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'shadow_catcher' must be a mesh object name")
    if not isinstance(include_in_lookdev, bool):
        raise TypeError("'include_in_lookdev' must be a boolean")
    try:
        import blinder
    except ImportError as exc:
        raise RuntimeError("Marking a shadow catcher requires a live Blinder scene") from exc
    obj = blinder.data.objects.get(name.strip())
    if obj is None:
        raise ValueError(f"shadow catcher object {name!r} was not found")
    if obj.type != "MESH":
        raise ValueError(f"shadow catcher {name!r} is {obj.type}, expected MESH")
    if not hasattr(obj, "is_shadow_catcher"):
        raise RuntimeError("This Blinder build does not expose Cycles shadow catchers")
    obj.is_shadow_catcher = True
    if include_in_lookdev:
        obj.hide_render = False
        if hasattr(obj, "visible_shadow"):
            obj.visible_shadow = True
        if hasattr(obj, "visible_camera"):
            obj.visible_camera = True
    film_transparent = None
    scene = getattr(blinder.context, "scene", None)
    if scene is not None:
        scene.render.film_transparent = True
        film_transparent = True
        cycles = getattr(scene, "cycles", None)
        view_layer = getattr(blinder.context, "view_layer", None)
        if view_layer is not None and hasattr(view_layer, "cycles"):
            if hasattr(view_layer.cycles, "use_pass_shadow_catcher"):
                view_layer.cycles.use_pass_shadow_catcher = True
        if cycles is not None and hasattr(cycles, "film_transparent_glass"):
            cycles.film_transparent_glass = True
    return {
        "name": obj.name,
        "is_shadow_catcher": bool(obj.is_shadow_catcher),
        "hide_render": bool(obj.hide_render),
        "film_transparent": film_transparent,
        "included_in_lookdev": include_in_lookdev,
    }


def _scene_camera_projection(width: int, height: int) -> dict[str, Any] | None:
    """Build a 3x4 world-to-pixel matrix from the active scene camera, if any."""
    try:
        import blinder
    except Exception:
        return None
    scene = getattr(getattr(blinder, "context", None), "scene", None)
    if scene is None:
        return None
    camera = getattr(scene, "camera", None)
    if camera is None or getattr(camera, "type", None) != "CAMERA":
        return None
    previous = (
        int(scene.render.resolution_x),
        int(scene.render.resolution_y),
        int(scene.render.resolution_percentage),
    )
    try:
        scene.render.resolution_x = int(width)
        scene.render.resolution_y = int(height)
        scene.render.resolution_percentage = 100
        try:
            blinder.context.view_layer.update()
        except Exception:
            pass
        matrix = _projection_from_blender_camera(camera, scene, int(width), int(height))
    except Exception:
        return None
    finally:
        scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = previous
    if matrix is None or matrix.shape != (3, 4) or not np.isfinite(matrix).all():
        return None
    return {"projection": matrix, "source": "scene_camera", "camera": camera.name}


def _projection_from_blender_camera(camera, scene, width: int, height: int) -> np.ndarray | None:
    """3x4 world-to-pixel matrix from a live camera, matching top-left pixels."""
    rows = np.array(camera.matrix_world.normalized().inverted(), dtype=np.float64)[:3, :]
    frame = [np.array(corner, dtype=np.float64) for corner in camera.data.view_frame(scene=scene)[:3]]
    ortho = str(camera.data.type) == "ORTHO"
    if ortho:
        min_x, max_x = float(frame[2][0]), float(frame[1][0])
        min_y, max_y = float(frame[1][1]), float(frame[0][1])
        span_x = max_x - min_x
        span_y = max_y - min_y
        if span_x <= 1e-12 or span_y <= 1e-12:
            return None
        sx = float(width) / span_x
        sy = float(height) / span_y
        row0 = sx * rows[0]
        row0 = row0.copy()
        row0[3] -= sx * min_x
        row1 = -sy * rows[1]
        row1 = row1.copy()
        row1[3] += sy * max_y
        row2 = np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float64)
        return np.stack((row0, row1, row2), axis=0)
    depths = [-float(corner[2]) for corner in frame]
    if min(depths) <= 1e-12:
        return None
    min_x = float(frame[2][0]) / depths[2]
    max_x = float(frame[1][0]) / depths[1]
    min_y = float(frame[1][1]) / depths[1]
    max_y = float(frame[0][1]) / depths[0]
    span_x = max_x - min_x
    span_y = max_y - min_y
    if span_x <= 1e-12 or span_y <= 1e-12:
        return None
    sx = float(width) / span_x
    sy = float(height) / span_y
    row0 = sx * rows[0] + (sx * min_x) * rows[2]
    row1 = -sy * rows[1] - (sy * max_y) * rows[2]
    row2 = -rows[2]
    return np.stack((row0, row1, row2), axis=0)


def _resolve_calibration(
    *,
    world: Sequence[Sequence[float]] | None,
    pixels: Sequence[Sequence[float]] | None,
    projection: Sequence[Sequence[float]] | None,
    camera: Any,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any] | None:
    if camera is not None:
        if isinstance(camera, dict):
            if camera.get("projection") is not None:
                projection = camera.get("projection")
            elif camera.get("world") is not None and camera.get("pixels") is not None:
                world = camera.get("world")
                pixels = camera.get("pixels")
            else:
                raise ValueError("camera must contain 'projection' or matching 'world' and 'pixels'")
        else:
            projection = camera

    if projection is not None:
        matrix = np.asarray(projection, dtype=np.float64)
        if matrix.shape != (3, 4) or not np.isfinite(matrix).all():
            raise ValueError("projection must be a finite 3x4 world-to-pixel matrix")
        return {"projection": matrix, "source": "projection"}

    if world is None and pixels is None:
        if width is not None and height is not None:
            return _scene_camera_projection(int(width), int(height))
        return None
    if world is None or pixels is None:
        raise ValueError("Camera landmarks need both 'world' and 'pixels'")
    fitted = _calibrate_landmarks(world, pixels)
    matrix = np.asarray(fitted["projection"], dtype=np.float64)
    return {
        "projection": matrix,
        "source": "landmarks",
        "rms_px": fitted.get("rms_px"),
        "max_error_px": fitted.get("max_error_px"),
    }


def _calibrate_landmarks(world: Sequence[Sequence[float]], pixels: Sequence[Sequence[float]]) -> dict[str, Any]:
    try:
        from .reconstruct import calibrate
    except ImportError:
        calibrate = _calibrate_dlt
    return calibrate(world, pixels)


def _calibrate_dlt(world: Sequence[Sequence[float]], pixels: Sequence[Sequence[float]]) -> dict[str, Any]:
    """Same normalized DLT as reconstruct.calibrate, without importing Blinder."""
    xyz = np.asarray(world, dtype=float)
    uv = np.asarray(pixels, dtype=float)
    if (
        xyz.shape != (len(world), 3)
        or uv.shape != (len(world), 2)
        or len(world) < 6
        or not np.isfinite(xyz).all()
        or not np.isfinite(uv).all()
    ):
        raise ValueError("Expected six or more corresponding finite XYZ and pixel landmarks")

    def _normalize(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        center = points.mean(axis=0)
        rms = np.sqrt(np.mean(np.sum((points - center) ** 2, axis=1)))
        if rms < 1e-12:
            raise ValueError("Landmarks must span a nonzero extent")
        scale = np.sqrt(points.shape[1]) / rms
        transform = np.eye(points.shape[1] + 1)
        transform[:-1, :-1] *= scale
        transform[:-1, -1] = -center * scale
        return (points - center) * scale, transform

    points, transform = _normalize(xyz)
    image, screen = _normalize(uv)
    homogeneous = np.column_stack((points, np.ones(len(world))))
    zeros = np.zeros_like(homogeneous)
    system = np.vstack(
        (
            np.hstack((homogeneous, zeros, -image[:, :1] * homogeneous)),
            np.hstack((zeros, homogeneous, -image[:, 1:] * homogeneous)),
        )
    )
    _, singular, vectors = np.linalg.svd(system, full_matrices=False)
    if singular[-2] < singular[0] * 1e-10:
        raise ValueError("Degenerate camera fit; add non-coplanar landmarks")
    matrix = np.linalg.solve(screen, vectors[-1].reshape(3, 4)) @ transform
    if np.median(xyz @ matrix[2, :3] + matrix[2, 3]) < 0:
        matrix = -matrix
    projected = xyz @ matrix[:, :3].T + matrix[:, 3]
    depth = projected[:, 2]
    if not np.all(depth > 0):
        raise ValueError("Inconsistent correspondences: some landmarks are behind the camera")
    predicted = projected[:, :2] / depth[:, None]
    errors = np.linalg.norm(predicted - uv, axis=1)
    return {
        "projection": matrix.tolist(),
        "rms_px": float(np.sqrt(np.mean(errors ** 2))),
        "max_error_px": float(errors.max()),
        "errors_px": errors.tolist(),
    }


def _direction_from_pixel(
    cx: float,
    cy: float,
    width: int,
    height: int,
    calibration: dict[str, Any] | None,
) -> np.ndarray:
    if calibration is not None:
        return _unproject_direction(calibration["projection"], cx + 0.5, cy + 0.5)
    hfov = math.radians(_DEFAULT_HFOV_DEG)
    vfov = 2.0 * math.atan(math.tan(hfov * 0.5) * (height / float(width)))
    nx = ((cx + 0.5) / float(width)) * 2.0 - 1.0
    ny = 1.0 - ((cy + 0.5) / float(height)) * 2.0
    # Default plate camera looks along +Y, image right is +X, image up is +Z.
    direction = np.array(
        [nx * math.tan(hfov * 0.5), 1.0, ny * math.tan(vfov * 0.5)],
        dtype=np.float64,
    )
    norm = float(np.linalg.norm(direction))
    if norm <= 1e-12:
        raise ValueError("Could not form a light direction from the bright region")
    return direction / norm


def _unproject_direction(projection: np.ndarray, u: float, v: float) -> np.ndarray:
    linear = projection[:, :3]
    try:
        direction = np.linalg.solve(linear, np.array([u, v, 1.0], dtype=np.float64))
    except np.linalg.LinAlgError as exc:
        raise ValueError("Camera projection is singular") from exc
    if float(projection[2, :3] @ direction) < 0.0:
        direction = -direction
    norm = float(np.linalg.norm(direction))
    if norm <= 1e-12 or not np.isfinite(direction).all():
        raise ValueError("Could not unproject the bright region through the camera")
    return direction / norm


def _hdri_rotation_deg(direction: Sequence[float]) -> float:
    """Yaw that rotates a +X equatorial HDRI key onto ``direction`` about world +Z.

    Blinder's environment node maps
    ``u = -atan2(dir.y, dir.x) / (2*pi) + 0.5``. The lighting Mapping node
    applies ``rotation_deg`` about Z, so the applied yaw is the world azimuth
    of the estimated key measured from +X toward -Y.
    """
    dx, dy, _dz = (float(direction[0]), float(direction[1]), float(direction[2]))
    return math.degrees(math.atan2(-dy, dx))


def _apply_hdri_world(
    *,
    hdri_path: str,
    rotation_deg: float,
    strength: float,
    color: Sequence[float],
) -> dict[str, Any]:
    try:
        from .lighting import setup_lighting
    except ImportError as exc:
        raise RuntimeError("Applying plate lighting requires a live Blinder scene") from exc
    background = [float(color[0]), float(color[1]), float(color[2]), 1.0]
    return setup_lighting(
        "hdri_environment",
        hdri_path=hdri_path,
        rotation_deg=rotation_deg,
        strength=strength,
        background_color=background,
    )


def _load_plate_rgb(path: str) -> np.ndarray:
    try:
        import blinder

        if hasattr(blinder, "data"):
            return _load_plate_rgb_blinder(path)
    except Exception:
        pass
    try:
        from PIL import Image

        with Image.open(path) as image:
            rgb = np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0
        return rgb
    except Exception:
        pass
    lower = path.lower()
    if lower.endswith(".png"):
        return _read_png_rgb(path)
    raise ValueError(f"Could not read plate image {path!r}")


def _load_plate_rgb_blinder(path: str) -> np.ndarray:
    import blinder

    image = blinder.data.images.load(path, check_existing=False)
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1:
            raise ValueError(f"{path} has no pixels")
        channels = int(getattr(image, "channels", 4) or 4)
        buffer = np.empty(width * height * channels, dtype=np.float32)
        image.pixels.foreach_get(buffer)
    finally:
        blinder.data.images.remove(image)
    packed = buffer.reshape((height, width, channels))
    rgb = packed[:, :, :3] if channels >= 3 else np.repeat(packed[:, :, :1], 3, axis=2)
    # Blinder stores the first row at the bottom of the displayed image.
    return np.ascontiguousarray(rgb[::-1], dtype=np.float64)


def _read_png_rgb(path: str) -> np.ndarray:
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    pos = 8
    width = height = bit = color = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if comp != 0 or inter != 0 or bit != 8 or color not in (2, 6):
                raise ValueError(f"{path} must be an 8-bit RGB or RGBA PNG")
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    if width is None or height is None or color is None:
        raise ValueError(f"{path} is missing PNG headers")
    channels = 3 if color == 2 else 4
    raw = zlib.decompress(idat)
    stride = width * channels
    rows = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        filter_type = raw[offset]
        scan = bytearray(raw[offset + 1 : offset + 1 + stride])
        offset += 1 + stride
        _png_unfilter(filter_type, scan, prev, channels)
        rows.append(scan)
        prev = scan
    packed = np.frombuffer(b"".join(rows), dtype=np.uint8).reshape((height, width, channels))
    return packed[:, :, :3].astype(np.float64) / 255.0


def _png_unfilter(filter_type: int, scan: bytearray, prev: bytearray, channels: int) -> None:
    stride = len(scan)
    if filter_type == 0:
        return
    for i in range(stride):
        left = scan[i - channels] if i >= channels else 0
        up = prev[i]
        up_left = prev[i - channels] if i >= channels else 0
        if filter_type == 1:
            scan[i] = (scan[i] + left) & 255
        elif filter_type == 2:
            scan[i] = (scan[i] + up) & 255
        elif filter_type == 3:
            scan[i] = (scan[i] + ((left + up) // 2)) & 255
        elif filter_type == 4:
            scan[i] = (scan[i] + _paeth(left, up, up_left)) & 255
        else:
            raise ValueError(f"Unsupported PNG filter {filter_type}")


def _paeth(left: int, up: int, up_left: int) -> int:
    estimate = left + up - up_left
    dist_left = abs(estimate - left)
    dist_up = abs(estimate - up)
    dist_up_left = abs(estimate - up_left)
    if dist_left <= dist_up and dist_left <= dist_up_left:
        return left
    if dist_up <= dist_up_left:
        return up
    return up_left


def _write_latlong_hdr(
    path: str,
    *,
    direction: Sequence[float],
    color: Sequence[float],
    strength: float,
    width: int = _HDR_WIDTH,
    height: int = _HDR_HEIGHT,
) -> str:
    key = np.asarray(direction, dtype=np.float64)
    key = key / max(float(np.linalg.norm(key)), 1e-12)
    tint = np.clip(np.asarray(color[:3], dtype=np.float64), 0.0, None)
    if float(np.max(tint)) <= 1e-8:
        tint = np.array([1.0, 1.0, 1.0], dtype=np.float64)
    tint = tint / float(np.max(tint))
    ambient = 0.08 * tint
    peak = max(float(strength), 0.0) * 4.0
    pixels = np.zeros((height, width, 3), dtype=np.float64)
    for y in range(height):
        v = (y + 0.5) / float(height)
        elevation = (v - 0.5) * math.pi
        cos_e = math.cos(elevation)
        sin_e = math.sin(elevation)
        for x in range(width):
            u = (x + 0.5) / float(width)
            # Inverse of Blinder equirectangular: u = -atan2(y, x)/(2pi) + 0.5
            azimuth = -(u - 0.5) * 2.0 * math.pi
            direction_px = np.array(
                [cos_e * math.cos(azimuth), cos_e * math.sin(azimuth), sin_e],
                dtype=np.float64,
            )
            lobe = max(0.0, float(direction_px @ key)) ** 32
            pixels[y, x] = ambient + peak * lobe * tint
    _write_rgbe(path, pixels)
    return path


def _write_rgbe(path: str, rgb: np.ndarray) -> None:
    height, width = int(rgb.shape[0]), int(rgb.shape[1])
    header = (
        "#?RADIANCE\n"
        "# Practical plate-matched lat-long, not an inverse-rendering HDRI\n"
        "FORMAT=32-bit_rle_rgbe\n"
        "\n"
        f"-Y {height} +X {width}\n"
    )
    body = bytearray()
    for y in range(height):
        for x in range(width):
            body.extend(_float_to_rgbe(rgb[y, x]))
    with open(path, "wb") as handle:
        handle.write(header.encode("ascii"))
        handle.write(body)


def _float_to_rgbe(rgb: Sequence[float]) -> bytes:
    red, green, blue = (max(float(c), 0.0) for c in rgb[:3])
    peak = max(red, green, blue)
    if peak < 1e-32:
        return b"\x00\x00\x00\x00"
    mantissa, exponent = math.frexp(peak)
    scale = mantissa * 256.0 / peak
    return bytes(
        (
            min(255, int(red * scale)),
            min(255, int(green * scale)),
            min(255, int(blue * scale)),
            exponent + 128,
        )
    )
