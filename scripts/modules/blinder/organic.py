# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Organic creature modeling primitives: uncalibrated ortho profile extraction, profile lofting, and anatomical merge."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import bmesh
import blinder
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import api, remesh
from .reference_fit import _load_rgba

_LUMA = np.array((0.2126, 0.7152, 0.0722), dtype=np.float64)
_VALID_VIEWS = frozenset({"side", "left", "right", "front", "back", "top"})
_SIDE_VIEWS = frozenset({"side", "left", "right"})
_FRONT_VIEWS = frozenset({"front", "back"})
_TOP_VIEWS = frozenset({"top"})
_MAX_IMAGE_PIXELS = 4096 * 4096


def _finite_positive(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive number, got {value!r}")
    out = float(value)
    if not math.isfinite(out) or out <= 0.0:
        raise ValueError(f"{name} must be a finite positive number, got {value!r}")
    return out


def _finite_unit(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number in [0, 1], got {value!r}")
    out = float(value)
    if not math.isfinite(out) or out < 0.0 or out > 1.0:
        raise ValueError(f"{name} must be in [0, 1], got {value!r}")
    return out


def _parse_ortho_views(views: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """Normalize dict or list view specifications into ``[(view_name, filepath), ...]``."""
    parsed: list[tuple[str, str]] = []
    if isinstance(views, Mapping):
        for raw_view, raw_spec in views.items():
            view = str(raw_view).strip().lower()
            if isinstance(raw_spec, str):
                image = raw_spec
            elif isinstance(raw_spec, Mapping) and isinstance(raw_spec.get("image"), str):
                image = raw_spec["image"]
            else:
                raise ValueError(f"View {raw_view!r} must map to an image filepath string or {{'image': path}}")
            parsed.append((view, image))
    elif isinstance(views, Sequence) and not isinstance(views, (str, bytes)):
        for index, item in enumerate(views):
            if not isinstance(item, Mapping):
                raise ValueError(f"views[{index}] must be a mapping with 'view' and 'image'")
            raw_view = item.get("view")
            image = item.get("image")
            if not isinstance(raw_view, str) or not raw_view.strip():
                raise ValueError(f"views[{index}].view must be a non-empty string")
            if not isinstance(image, str) or not image.strip():
                raise ValueError(f"views[{index}].image must be a non-empty filepath string")
            parsed.append((raw_view.strip().lower(), image))
    else:
        raise ValueError("views must be a mapping of view->path or a list of {'view', 'image'} dicts")

    if not parsed:
        raise ValueError("views must contain at least one orthographic reference view")

    seen_roles: dict[str, str] = {}
    for view, image in parsed:
        if view not in _VALID_VIEWS:
            raise ValueError(f"Unsupported view {view!r}; expected one of {sorted(_VALID_VIEWS)}")
        if not image.strip():
            raise ValueError(f"View {view!r} has an empty image filepath")
        role = "side" if view in _SIDE_VIEWS else "front" if view in _FRONT_VIEWS else "top"
        if role in seen_roles:
            raise ValueError(
                f"Duplicate {role} view: got both {seen_roles[role]!r} and {view!r}; provide at most one per axis"
            )
        seen_roles[role] = view
    return parsed


def _extract_silhouette(
    rgba: np.ndarray,
    *,
    threshold: float | None = None,
    invert: bool = False,
) -> np.ndarray:
    """Extract a 2D boolean foreground mask from an RGBA cutout, plain backdrop photo, or binary mask."""
    if not np.isfinite(rgba).all():
        raise ValueError("Reference image contains non-finite pixel values")
    alpha = rgba[:, :, 3]
    has_alpha_contrast = float(alpha.max() - alpha.min()) > 0.05

    if threshold is not None:
        thresh = _finite_unit("threshold", threshold)
        if has_alpha_contrast:
            mask = alpha >= thresh
        else:
            luma = rgba[:, :, :3] @ _LUMA
            mask = luma >= thresh
    elif has_alpha_contrast:
        mask = alpha >= 0.5
    else:
        rgb = rgba[:, :, :3]
        border = np.concatenate(
            (rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]),
            axis=0,
        )
        bg_rgb = np.median(border, axis=0)
        diff = rgb - bg_rgb
        dist = np.sqrt(
            0.299 * (diff[:, :, 0] ** 2)
            + 0.587 * (diff[:, :, 1] ** 2)
            + 0.114 * (diff[:, :, 2] ** 2)
        )
        border_diff = border - bg_rgb
        border_dist = np.sqrt(
            0.299 * (border_diff[:, 0] ** 2)
            + 0.587 * (border_diff[:, 1] ** 2)
            + 0.114 * (border_diff[:, 2] ** 2)
        )
        max_dist = float(dist.max())
        if max_dist < 1e-4:
            raise ValueError("Image is uniform; could not detect a silhouette against the backdrop")
        bg_noise = float(np.percentile(border_dist, 95))
        auto_thresh = max(0.08, bg_noise * 2.5, min(0.18, max_dist * 0.25))
        mask = dist >= auto_thresh

    if invert:
        mask = ~mask

    fg_count = int(np.count_nonzero(mask))
    if fg_count < 4 or fg_count == mask.size:
        raise ValueError(
            f"Extracted silhouette is invalid ({fg_count} of {mask.size} pixels); "
            "check image contrast, threshold, or invert"
        )
    return mask


def _mask_pixel_bounds(mask: np.ndarray) -> dict[str, Any]:
    ys, xs = np.nonzero(mask)
    min_x = int(xs.min())
    max_x = int(xs.max())
    min_y = int(ys.min())
    max_y = int(ys.max())
    width_px = max_x - min_x + 1
    height_px = max_y - min_y + 1
    if width_px < 2 or height_px < 2:
        raise ValueError(f"Silhouette bounding box is degenerate ({width_px}x{height_px} px)")
    return {
        "min_x": min_x,
        "max_x": max_x,
        "min_y": min_y,
        "max_y": max_y,
        "width_px": width_px,
        "height_px": height_px,
        "image_size": [int(mask.shape[1]), int(mask.shape[0])],
    }


def _fill_nan_1d(values: np.ndarray) -> np.ndarray:
    valid = np.isfinite(values)
    if not np.any(valid):
        raise ValueError("No valid foreground spans found along profile axis")
    if np.all(valid):
        return values
    idx = np.arange(len(values), dtype=np.float64)
    return np.interp(idx, idx[valid], values[valid])


def _sample_spans_along_columns(mask: np.ndarray, min_x: int, max_x: int) -> tuple[np.ndarray, np.ndarray]:
    """Return per-column ``(first_row, last_row)`` across ``[min_x, max_x]``."""
    count = max_x - min_x + 1
    first = np.full(count, np.nan, dtype=np.float64)
    last = np.full(count, np.nan, dtype=np.float64)
    for offset, col in enumerate(range(min_x, max_x + 1)):
        fg = np.flatnonzero(mask[:, col])
        if fg.size > 0:
            first[offset] = float(fg[0])
            last[offset] = float(fg[-1])
    return _fill_nan_1d(first), _fill_nan_1d(last)


def _sample_spans_along_rows(mask: np.ndarray, min_y: int, max_y: int, *, reverse: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Return per-row ``(first_col, last_col)`` across ``[min_y, max_y]`` (bottom-to-top when ``reverse=True``)."""
    rows = range(max_y, min_y - 1, -1) if reverse else range(min_y, max_y + 1)
    count = max_y - min_y + 1
    first = np.full(count, np.nan, dtype=np.float64)
    last = np.full(count, np.nan, dtype=np.float64)
    for offset, row in enumerate(rows):
        fg = np.flatnonzero(mask[row, :])
        if fg.size > 0:
            first[offset] = float(fg[0])
            last[offset] = float(fg[-1])
    return _fill_nan_1d(first), _fill_nan_1d(last)


def extract_ortho_profiles(
    views: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    *,
    target_length_m: float | None = None,
    target_height_m: float | None = None,
    num_stations: int = 24,
    primary_axis: str = "Y",
    threshold: float | None = None,
    invert: bool = False,
    min_aspect_ratio: float = 0.35,
) -> dict[str, Any]:
    """Extract longitudinal anatomical cross-section stations from 1-3 uncalibrated orthographic views.

    Supports RGBA transparent cutouts, plain light/dark studio backdrops (auto-detected from border
    pixels when ``threshold=None``), and binary masks.
    """
    if isinstance(num_stations, bool) or not isinstance(num_stations, int) or num_stations < 3 or num_stations > 512:
        raise ValueError(f"num_stations must be an integer in [3, 512], got {num_stations!r}")
    axis = str(primary_axis).strip().upper()
    if axis not in ("X", "Y"):
        raise ValueError(f"primary_axis must be 'X' or 'Y', got {primary_axis!r}")
    if not isinstance(invert, bool):
        raise ValueError("invert must be a boolean")
    min_aspect = _finite_positive("min_aspect_ratio", min_aspect_ratio)
    length_target = _finite_positive("target_length_m", target_length_m) if target_length_m is not None else None
    height_target = _finite_positive("target_height_m", target_height_m) if target_height_m is not None else None

    parsed_views = _parse_ortho_views(views)
    masks: dict[str, np.ndarray] = {}
    pixel_bounds: dict[str, dict[str, Any]] = {}
    role_to_view: dict[str, str] = {}

    for view_name, image_path in parsed_views:
        rgba = _load_rgba(image_path, max_pixels=_MAX_IMAGE_PIXELS)
        mask = _extract_silhouette(rgba, threshold=threshold, invert=invert)
        masks[view_name] = mask
        pixel_bounds[view_name] = _mask_pixel_bounds(mask)
        role = "side" if view_name in _SIDE_VIEWS else "front" if view_name in _FRONT_VIEWS else "top"
        role_to_view[role] = view_name

    if "side" not in role_to_view:
        raise ValueError("At least one side view ('side', 'left', or 'right') is required")

    side_view = role_to_view["side"]
    side_mask = masks[side_view]
    sb = pixel_bounds[side_view]
    len_px = float(sb["width_px"])
    height_px = float(sb["height_px"])

    if length_target is not None and height_target is not None:
        scale_len = length_target / len_px
        scale_z = height_target / height_px
        length_m = length_target
        height_m = height_target
    elif length_target is not None:
        scale_len = length_target / len_px
        scale_z = scale_len
        length_m = length_target
        height_m = height_px * scale_z
    elif height_target is not None:
        scale_z = height_target / height_px
        scale_len = scale_z
        height_m = height_target
        length_m = len_px * scale_len
    else:
        scale_len = 1.0 / len_px
        scale_z = scale_len
        length_m = 1.0
        height_m = height_px * scale_z

    top_rows, bot_rows = _sample_spans_along_columns(side_mask, sb["min_x"], sb["max_x"])
    col_indices = np.arange(len(top_rows), dtype=np.float64)

    margin = min(0.02, 0.5 / float(num_stations))
    t_values = np.linspace(margin, 1.0 - margin, num_stations, dtype=np.float64)
    sample_x = t_values * float(len(top_rows) - 1)

    r_top_samples = np.interp(sample_x, col_indices, top_rows)
    r_bot_samples = np.interp(sample_x, col_indices, bot_rows)

    dorsal_z_arr = ((float(sb["max_y"]) + 1.0) - r_top_samples) * scale_z
    ventral_z_arr = (float(sb["max_y"]) - r_bot_samples) * scale_z
    min_r = max(min(scale_len, scale_z) * 0.25, 1e-4)

    z_mid_arr = 0.5 * (dorsal_z_arr + ventral_z_arr)
    rz_arr = np.maximum(0.5 * (dorsal_z_arr - ventral_z_arr), min_r)
    dorsal_z_arr = z_mid_arr + rz_arr
    ventral_z_arr = z_mid_arr - rz_arr

    if "top" in role_to_view:
        top_view = role_to_view["top"]
        top_mask = masks[top_view]
        tb = pixel_bounds[top_view]
        if tb["width_px"] >= tb["height_px"]:
            t_first, t_last = _sample_spans_along_columns(top_mask, tb["min_x"], tb["max_x"])
            top_len_px = float(tb["width_px"])
        else:
            t_first, t_last = _sample_spans_along_rows(top_mask, tb["min_y"], tb["max_y"], reverse=True)
            top_len_px = float(tb["height_px"])
        top_scale = length_m / top_len_px
        top_span_px = (t_last - t_first) + 1.0
        top_idx = np.arange(len(top_span_px), dtype=np.float64)
        sampled_width_px = np.interp(t_values * float(len(top_span_px) - 1), top_idx, top_span_px)
        rx_arr = np.maximum(0.5 * sampled_width_px * top_scale, max(top_scale * 0.25, 1e-4))
        max_width_m = float(np.max(top_span_px) * top_scale)
    elif "front" in role_to_view:
        front_view = role_to_view["front"]
        fb = pixel_bounds[front_view]
        front_scale = height_m / float(fb["height_px"])
        front_width_m = float(fb["width_px"]) * front_scale
        max_rz = float(np.max(rz_arr))
        calibrated_aspect = max(min_aspect, (0.5 * front_width_m) / max(max_rz, 1e-6))
        rx_arr = np.maximum(rz_arr * calibrated_aspect, min_r)
        max_width_m = float(np.max(rx_arr) * 2.0)
    else:
        default_aspect = max(min_aspect, 0.5)
        rx_arr = np.maximum(rz_arr * default_aspect, min_r)
        max_width_m = float(np.max(rx_arr) * 2.0)

    stations: list[dict[str, Any]] = []
    for idx in range(num_stations):
        t = float(t_values[idx])
        s = (t - 0.5) * length_m
        zm = float(z_mid_arr[idx])
        center = [0.0, round(s, 6), round(zm, 6)] if axis == "Y" else [round(s, 6), 0.0, round(zm, 6)]
        stations.append(
            {
                "t": round(t, 6),
                "center": center,
                "rx": round(float(rx_arr[idx]), 6),
                "rz": round(float(rz_arr[idx]), 6),
                "dorsal_z": round(float(dorsal_z_arr[idx]), 6),
                "ventral_z": round(float(ventral_z_arr[idx]), 6),
                "superellipse": 2.0,
            }
        )

    tip_start_z = 0.5 * (((float(sb["max_y"]) + 1.0) - float(top_rows[0])) + (float(sb["max_y"]) - float(bot_rows[0]))) * scale_z
    tip_end_z = 0.5 * (((float(sb["max_y"]) + 1.0) - float(top_rows[-1])) + (float(sb["max_y"]) - float(bot_rows[-1]))) * scale_z
    if axis == "Y":
        dims = [round(max_width_m, 6), round(length_m, 6), round(height_m, 6)]
        tip_start = [0.0, round(-0.5 * length_m, 6), round(tip_start_z, 6)]
        tip_end = [0.0, round(0.5 * length_m, 6), round(tip_end_z, 6)]
    else:
        dims = [round(length_m, 6), round(max_width_m, 6), round(height_m, 6)]
        tip_start = [round(-0.5 * length_m, 6), 0.0, round(tip_start_z, 6)]
        tip_end = [round(0.5 * length_m, 6), 0.0, round(tip_end_z, 6)]

    return {
        "stations": stations,
        "dimensions_m": dims,
        "primary_axis": axis,
        "views_used": [view_name for view_name, _ in parsed_views],
        "pixel_bounds": pixel_bounds,
        "scale_m_per_px": round(float(scale_len), 8),
        "tips": {"start": tip_start, "end": tip_end},
    }


def _parse_station(raw: Mapping[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"stations[{index}] must be a mapping")
    center_raw = raw.get("center")
    if not isinstance(center_raw, Sequence) or isinstance(center_raw, (str, bytes)) or len(center_raw) != 3:
        raise ValueError(f"stations[{index}].center must be a 3-element [x, y, z] vector")
    coords = [float(c) for c in center_raw]
    if not all(math.isfinite(c) for c in coords):
        raise ValueError(f"stations[{index}].center contains non-finite coordinates")
    center = Vector((coords[0], coords[1], coords[2]))

    rx = _finite_positive(f"stations[{index}].rx", raw.get("rx"))
    dorsal_raw = raw.get("dorsal_z")
    ventral_raw = raw.get("ventral_z")
    rz_raw = raw.get("rz")

    if rz_raw is not None:
        rz = _finite_positive(f"stations[{index}].rz", rz_raw)
    elif dorsal_raw is not None and ventral_raw is not None:
        rz = _finite_positive(f"stations[{index}] (dorsal_z - ventral_z)/2", 0.5 * (float(dorsal_raw) - float(ventral_raw)))
    else:
        raise ValueError(f"stations[{index}] requires 'rz' (or both 'dorsal_z' and 'ventral_z')")

    if dorsal_raw is not None:
        dorsal_z = float(dorsal_raw)
        if not math.isfinite(dorsal_z):
            raise ValueError(f"stations[{index}].dorsal_z must be finite")
        rz_top = dorsal_z - center.z
        if rz_top <= 1e-6:
            raise ValueError(f"stations[{index}].dorsal_z ({dorsal_z}) must be above center.z ({center.z})")
    else:
        rz_top = rz

    if ventral_raw is not None:
        ventral_z = float(ventral_raw)
        if not math.isfinite(ventral_z):
            raise ValueError(f"stations[{index}].ventral_z must be finite")
        rz_bot = center.z - ventral_z
        if rz_bot <= 1e-6:
            raise ValueError(f"stations[{index}].ventral_z ({ventral_z}) must be below center.z ({center.z})")
    else:
        rz_bot = rz

    superellipse = _finite_positive(f"stations[{index}].superellipse", raw.get("superellipse", 2.0))
    superellipse = max(0.3, min(12.0, superellipse))
    dorsal_crest = _finite_unit(f"stations[{index}].dorsal_crest", raw.get("dorsal_crest", 0.0))
    ventral_flatten = _finite_unit(f"stations[{index}].ventral_flatten", raw.get("ventral_flatten", 0.0))
    twist_raw = raw.get("twist_deg", 0.0)
    if isinstance(twist_raw, bool) or not isinstance(twist_raw, (int, float)) or not math.isfinite(float(twist_raw)):
        raise ValueError(f"stations[{index}].twist_deg must be a finite number")
    twist_deg = float(twist_raw)

    tangent: Vector | None = None
    if raw.get("tangent") is not None:
        t_raw = raw["tangent"]
        if not isinstance(t_raw, Sequence) or isinstance(t_raw, (str, bytes)) or len(t_raw) != 3:
            raise ValueError(f"stations[{index}].tangent must be a 3-element vector")
        t_vec = Vector((float(t_raw[0]), float(t_raw[1]), float(t_raw[2])))
        if t_vec.length < 1e-9 or not all(math.isfinite(c) for c in t_vec):
            raise ValueError(f"stations[{index}].tangent must be a finite non-zero vector")
        tangent = t_vec.normalized()

    return {
        "center": center,
        "rx": rx,
        "rz": rz,
        "rz_top": rz_top,
        "rz_bot": rz_bot,
        "superellipse": superellipse,
        "dorsal_crest": dorsal_crest,
        "ventral_flatten": ventral_flatten,
        "twist_deg": twist_deg,
        "tangent": tangent,
    }


def _compute_bishop_frames(stations: list[dict[str, Any]]) -> list[tuple[Vector, Vector, Vector]]:
    """Compute smooth parallel-transport ``(right, up, tangent)`` frames with ``right x tangent = up``."""
    count = len(stations)
    tangents: list[Vector] = []
    for i in range(count):
        if stations[i]["tangent"] is not None:
            tangents.append(stations[i]["tangent"].copy())
            continue
        if i == 0:
            diff = stations[1]["center"] - stations[0]["center"]
        elif i == count - 1:
            diff = stations[count - 1]["center"] - stations[count - 2]["center"]
        else:
            prev_seg = stations[i]["center"] - stations[i - 1]["center"]
            next_seg = stations[i + 1]["center"] - stations[i]["center"]
            if prev_seg.length > 1e-9 and next_seg.length > 1e-9:
                diff = prev_seg.normalized() + next_seg.normalized()
                if diff.length < 1e-9:
                    diff = next_seg
            else:
                diff = stations[i + 1]["center"] - stations[i - 1]["center"]
        if diff.length < 1e-9:
            tangents.append(tangents[-1].copy() if tangents else Vector((0.0, 1.0, 0.0)))
        else:
            tangents.append(diff.normalized())

    frames: list[tuple[Vector, Vector, Vector]] = []
    t0 = tangents[0]
    up_hint = Vector((0.0, 0.0, 1.0)) if abs(t0.dot(Vector((0.0, 0.0, 1.0)))) < 0.98 else Vector((0.0, 1.0, 0.0))
    r_prev = t0.cross(up_hint).normalized()
    u_prev = r_prev.cross(t0).normalized()

    for i in range(count):
        ti = tangents[i]
        if i == 0:
            ri = r_prev.copy()
            ui = u_prev.copy()
        else:
            rot = tangents[i - 1].rotation_difference(ti)
            ri = (rot @ r_prev).normalized()
            ui = ri.cross(ti)
            if ui.length < 1e-9:
                hint = Vector((0.0, 0.0, 1.0)) if abs(ti.z) < 0.98 else Vector((0.0, 1.0, 0.0))
                ri = ti.cross(hint).normalized()
                ui = ri.cross(ti).normalized()
            else:
                ui.normalize()
                ri = ti.cross(ui).normalized()
            r_prev = ri.copy()
            u_prev = ui.copy()

        twist = math.radians(stations[i]["twist_deg"])
        if abs(twist) > 1e-9:
            ct = math.cos(twist)
            st = math.sin(twist)
            r_out = (ri * ct + ui * st).normalized()
            u_out = (-ri * st + ui * ct).normalized()
        else:
            r_out = ri
            u_out = ui
        frames.append((r_out, u_out, ti))
    return frames


def _ring_points(
    center: Vector,
    right: Vector,
    up: Vector,
    rx: float,
    rz_top: float,
    rz_bot: float,
    *,
    ring_segments: int,
    superellipse: float,
    dorsal_crest: float,
    ventral_flatten: float,
    scale: float = 1.0,
) -> list[Vector]:
    exp = 2.0 / superellipse
    pts: list[Vector] = []
    for k in range(ring_segments):
        theta = (2.0 * math.pi * k) / float(ring_segments)
        c = math.cos(theta)
        s = math.sin(theta)
        ux = math.copysign(abs(c) ** exp, c) if abs(c) > 1e-12 else 0.0
        uz = math.copysign(abs(s) ** exp, s) if abs(s) > 1e-12 else 0.0

        if uz > 0.0 and dorsal_crest > 0.0:
            ux *= 1.0 - 0.65 * dorsal_crest * (uz * uz)
            uz *= 1.0 + 0.15 * dorsal_crest * (1.0 - abs(ux))
        elif uz < 0.0 and ventral_flatten > 0.0:
            flat_pow = 1.0 / (1.0 + 2.0 * ventral_flatten)
            uz = -(abs(uz) ** flat_pow)

        lx = ux * rx * scale
        lz = uz * (rz_top if uz >= 0.0 else rz_bot) * scale
        pts.append(center + right * lx + up * lz)
    return pts


def _face_components_count(bm: bmesh.types.BMesh) -> int:
    pending = set(bm.faces)
    count = 0
    while pending:
        seed = pending.pop()
        stack = [seed]
        while stack:
            face = stack.pop()
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in pending:
                        pending.remove(other)
                        stack.append(other)
        count += 1
    return count


def _mesh_topology_metrics(obj: blinder.types.Object) -> dict[str, Any]:
    mesh = api._require_mesh(obj)
    mesh.update()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        verts = len(bm.verts)
        faces = len(bm.faces)
        triangles = sum(max(len(f.verts) - 2, 0) for f in bm.faces)
        quads = sum(1 for f in bm.faces if len(f.verts) == 4)
        non_manifold_edges = sum(
            1 for e in bm.edges if len(e.link_faces) != 2 or not e.is_manifold or not e.is_contiguous
        )
        watertight = bool(
            faces > 0
            and verts > 0
            and non_manifold_edges == 0
            and all(v.is_manifold and v.link_edges for v in bm.verts)
        )
        components = _face_components_count(bm) if faces > 0 else 0
        signed_volume = float(bm.calc_volume(signed=True)) if watertight else None
        return {
            "verts": verts,
            "faces": faces,
            "triangles": triangles,
            "quads": quads,
            "non_manifold_edges": non_manifold_edges,
            "watertight": watertight,
            "connected_components": components,
            "signed_volume": signed_volume,
        }
    finally:
        bm.free()


def _ensure_positive_volume(obj: blinder.types.Object) -> None:
    """Ensure consistent outward normals (and positive signed volume when closed)."""
    api.recalc_normals(obj, inside=False)
    mesh = api._require_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if not bm.faces:
            return
        closed = all(len(e.link_faces) == 2 and e.is_manifold for e in bm.edges)
        if closed and bm.calc_volume(signed=True) < 0.0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
            bm.to_mesh(mesh)
            mesh.update()
    finally:
        bm.free()


def create_profile_loft(
    name: str,
    stations: Sequence[Mapping[str, Any]],
    *,
    ring_segments: int = 20,
    cap_ends: str = "rounded",
    smooth_shade: bool = True,
    subdiv_levels: int = 0,
    mirror_x: bool = False,
    auto_uv: bool = True,
    location: Sequence[float] = (0.0, 0.0, 0.0),
    material: str | blinder.types.Material | None = None,
) -> dict[str, Any]:
    """Build a clean, manifold, quad-dominant organic mesh object from cross-section stations."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    if isinstance(stations, (str, bytes)) or not isinstance(stations, Sequence) or len(stations) < 2:
        raise ValueError("stations must be a sequence of at least 2 cross-section station dicts")
    if isinstance(ring_segments, bool) or not isinstance(ring_segments, int) or ring_segments < 4 or ring_segments > 256:
        raise ValueError(f"ring_segments must be an integer in [4, 256], got {ring_segments!r}")
    cap_mode = str(cap_ends).strip().lower()
    if cap_mode not in ("rounded", "flat", "open"):
        raise ValueError(f"cap_ends must be 'rounded', 'flat', or 'open', got {cap_ends!r}")
    if isinstance(subdiv_levels, bool) or not isinstance(subdiv_levels, int) or subdiv_levels < 0 or subdiv_levels > 4:
        raise ValueError(f"subdiv_levels must be an integer in [0, 4], got {subdiv_levels!r}")
    if not isinstance(smooth_shade, bool) or not isinstance(mirror_x, bool) or not isinstance(auto_uv, bool):
        raise ValueError("smooth_shade, mirror_x, and auto_uv must be booleans")
    if not isinstance(location, Sequence) or isinstance(location, (str, bytes)) or len(location) != 3:
        raise ValueError("location must be a 3-element [x, y, z] sequence")
    loc_vec = Vector((float(location[0]), float(location[1]), float(location[2])))

    parsed = [_parse_station(st, idx) for idx, st in enumerate(stations)]
    frames = _compute_bishop_frames(parsed)

    # Assemble ordered rings (including smooth tapered end-cap rings when cap_ends == "rounded").
    ring_specs: list[tuple[Vector, list[Vector]]] = []
    start_pole_pos: Vector | None = None
    end_pole_pos: Vector | None = None

    first_st = parsed[0]
    first_r, first_u, first_t = frames[0]
    first_seg = max((parsed[1]["center"] - first_st["center"]).length, 1e-4)
    start_cap_len = min(0.5 * (first_st["rx"] + 0.5 * (first_st["rz_top"] + first_st["rz_bot"])), 0.5 * first_seg)

    if cap_mode == "rounded":
        start_pole_pos = first_st["center"] - first_t * start_cap_len
        for frac_offset, frac_scale in ((0.82, 0.42), (0.45, 0.78)):
            c_pos = first_st["center"] - first_t * (start_cap_len * frac_offset)
            pts = _ring_points(
                c_pos,
                first_r,
                first_u,
                first_st["rx"],
                first_st["rz_top"],
                first_st["rz_bot"],
                ring_segments=ring_segments,
                superellipse=first_st["superellipse"],
                dorsal_crest=first_st["dorsal_crest"],
                ventral_flatten=first_st["ventral_flatten"],
                scale=frac_scale,
            )
            ring_specs.append((c_pos, pts))
    elif cap_mode == "flat":
        start_pole_pos = first_st["center"].copy()

    for st, (right, up, _tangent) in zip(parsed, frames):
        pts = _ring_points(
            st["center"],
            right,
            up,
            st["rx"],
            st["rz_top"],
            st["rz_bot"],
            ring_segments=ring_segments,
            superellipse=st["superellipse"],
            dorsal_crest=st["dorsal_crest"],
            ventral_flatten=st["ventral_flatten"],
            scale=1.0,
        )
        ring_specs.append((st["center"], pts))

    last_st = parsed[-1]
    last_r, last_u, last_t = frames[-1]
    last_seg = max((last_st["center"] - parsed[-2]["center"]).length, 1e-4)
    end_cap_len = min(0.5 * (last_st["rx"] + 0.5 * (last_st["rz_top"] + last_st["rz_bot"])), 0.5 * last_seg)

    if cap_mode == "rounded":
        for frac_offset, frac_scale in ((0.45, 0.78), (0.82, 0.42)):
            c_pos = last_st["center"] + last_t * (end_cap_len * frac_offset)
            pts = _ring_points(
                c_pos,
                last_r,
                last_u,
                last_st["rx"],
                last_st["rz_top"],
                last_st["rz_bot"],
                ring_segments=ring_segments,
                superellipse=last_st["superellipse"],
                dorsal_crest=last_st["dorsal_crest"],
                ventral_flatten=last_st["ventral_flatten"],
                scale=frac_scale,
            )
            ring_specs.append((c_pos, pts))
        end_pole_pos = last_st["center"] + last_t * end_cap_len
    elif cap_mode == "flat":
        end_pole_pos = last_st["center"].copy()

    # Compute normalized arc-length V coordinates for cylindrical UV0.
    spine_centers: list[Vector] = []
    if start_pole_pos is not None:
        spine_centers.append(start_pole_pos)
    spine_centers.extend(c for c, _ in ring_specs)
    if end_pole_pos is not None:
        spine_centers.append(end_pole_pos)

    arc_v = [0.0]
    for i in range(1, len(spine_centers)):
        arc_v.append(arc_v[-1] + (spine_centers[i] - spine_centers[i - 1]).length)
    total_len = arc_v[-1] if arc_v[-1] > 1e-9 else 1.0
    arc_v = [v / total_len for v in arc_v]

    v_offset = 1 if start_pole_pos is not None else 0
    ring_vs = [arc_v[v_offset + idx] for idx in range(len(ring_specs))]
    start_pole_v = arc_v[0] if start_pole_pos is not None else 0.0
    end_pole_v = arc_v[-1] if end_pole_pos is not None else 1.0

    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new("UVMap") if auto_uv else None
        bm_rings: list[list[bmesh.types.BMVert]] = []
        for _center, pts in ring_specs:
            bm_rings.append([bm.verts.new(p) for p in pts])

        # Loft body quads with outward winding: (ring[i][k], ring[i+1][k], ring[i+1][k+1], ring[i][k+1]).
        for i in range(len(bm_rings) - 1):
            r0 = bm_rings[i]
            r1 = bm_rings[i + 1]
            v0 = ring_vs[i]
            v1 = ring_vs[i + 1]
            for k in range(ring_segments):
                kn = (k + 1) % ring_segments
                u0 = k / float(ring_segments)
                u1 = (k + 1) / float(ring_segments)
                face = bm.faces.new((r0[k], r1[k], r1[kn], r0[kn]))
                if uv_layer is not None:
                    uvs = ((u0, v0), (u0, v1), (u1, v1), (u1, v0))
                    for loop, uv in zip(face.loops, uvs):
                        loop[uv_layer].uv = uv

        # Start cap.
        if start_pole_pos is not None:
            pole_start = bm.verts.new(start_pole_pos)
            r0 = bm_rings[0]
            v0 = ring_vs[0]
            for k in range(ring_segments):
                kn = (k + 1) % ring_segments
                u0 = k / float(ring_segments)
                u1 = (k + 1) / float(ring_segments)
                face = bm.faces.new((pole_start, r0[k], r0[kn]))
                if uv_layer is not None:
                    uvs = ((0.5 * (u0 + u1), start_pole_v), (u0, v0), (u1, v0))
                    for loop, uv in zip(face.loops, uvs):
                        loop[uv_layer].uv = uv

        # End cap.
        if end_pole_pos is not None:
            pole_end = bm.verts.new(end_pole_pos)
            rlast = bm_rings[-1]
            vlast = ring_vs[-1]
            for k in range(ring_segments):
                kn = (k + 1) % ring_segments
                u0 = k / float(ring_segments)
                u1 = (k + 1) / float(ring_segments)
                face = bm.faces.new((pole_end, rlast[kn], rlast[k]))
                if uv_layer is not None:
                    uvs = ((0.5 * (u0 + u1), end_pole_v), (u1, vlast), (u0, vlast))
                    for loop, uv in zip(face.loops, uvs):
                        loop[uv_layer].uv = uv

        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        if cap_mode != "open" and bm.calc_volume(signed=True) < 0.0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))

        mesh = blinder.data.meshes.new(f"{name}_Mesh")
        bm.to_mesh(mesh)
        mesh.validate(verbose=False)
        mesh.update()
    finally:
        bm.free()

    obj = blinder.data.objects.new(name, mesh)
    obj.location = loc_vec
    api._resolve_collection(None).objects.link(obj)
    api.sync()

    if mirror_x:
        xs = [v.co.x for v in obj.data.vertices]
        crosses_zero = bool(xs and min(xs) < -1e-4 and max(xs) > 1e-4)
        mod = api.add_modifier(
            obj,
            "MIRROR",
            name="BlinderOrganicMirror",
            use_axis=(True, False, False),
            use_bisect_axis=(crosses_zero, False, False),
            use_clip=True,
            merge_threshold=1e-4,
        )
        api.apply_modifier(obj, mod.name)

    if subdiv_levels > 0:
        mod = api.add_modifier(
            obj,
            "SUBSURF",
            name="BlinderOrganicSubdiv",
            subdivision_type="CATMULL_CLARK",
            levels=int(subdiv_levels),
            render_levels=int(subdiv_levels),
        )
        api.apply_modifier(obj, mod.name)

    _ensure_positive_volume(obj)
    api.shade_smooth(obj, smooth=bool(smooth_shade))
    if material is not None:
        api.assign_material(obj, material)
    api.sync()

    metrics = _mesh_topology_metrics(obj)
    return {
        "name": obj.name,
        "verts": metrics["verts"],
        "faces": metrics["faces"],
        "triangles": metrics["triangles"],
        "quads": metrics["quads"],
        "non_manifold_edges": metrics["non_manifold_edges"],
        "watertight": metrics["watertight"],
        "bounds": api.bounds(obj, world_space=True, evaluated=True),
        "uv_layers": [layer.name for layer in obj.data.uv_layers],
    }


def _snapshot_part_bvh_and_materials(
    obj: blinder.types.Object,
    depsgraph: blinder.types.Depsgraph,
) -> tuple[BVHTree, list[blinder.types.Material | None]]:
    """Build a world-space triangulated BVHTree and per-triangle material lookup for ``obj``."""
    obj_eval = obj.evaluated_get(depsgraph)
    world_mat = obj_eval.matrix_world.copy()
    mats = list(obj.data.materials) if obj.data is not None else []

    eval_mesh = obj_eval.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(eval_mesh)
        bmesh.ops.transform(bm, matrix=world_mat, verts=list(bm.verts))
        if len(bm.faces) > 0:
            bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.faces.ensure_lookup_table()
        bvh = BVHTree.FromBMesh(bm)
        face_mats: list[blinder.types.Material | None] = []
        for face in bm.faces:
            slot = int(face.material_index)
            face_mats.append(mats[slot] if 0 <= slot < len(mats) else None)
        return bvh, face_mats
    finally:
        bm.free()
        obj_eval.to_mesh_clear()


def merge_anatomical_parts(
    parts: Sequence[api.ObjectRef],
    name: str,
    *,
    voxel_size: float | None = None,
    target_resolution: int = 96,
    adaptivity: float = 0.0,
    smooth_iterations: int = 4,
    smooth_factor: float = 0.5,
    quadriflow_faces: int | None = None,
    preserve_materials: bool = True,
    keep_originals: bool = False,
    auto_uv: bool = False,
) -> dict[str, Any]:
    """Merge multiple intersecting/adjacent organic mesh parts into one watertight, manifold mesh."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    if isinstance(parts, (str, bytes)) or not isinstance(parts, Sequence) or len(parts) < 1:
        raise ValueError("parts must be a non-empty sequence of mesh object names or references")
    if voxel_size is not None:
        voxel_size = _finite_positive("voxel_size", voxel_size)
    if (
        isinstance(target_resolution, bool)
        or not isinstance(target_resolution, int)
        or target_resolution < 8
        or target_resolution > 512
    ):
        raise ValueError(f"target_resolution must be an integer in [8, 512], got {target_resolution!r}")
    adapt = _finite_unit("adaptivity", adaptivity)
    if (
        isinstance(smooth_iterations, bool)
        or not isinstance(smooth_iterations, int)
        or smooth_iterations < 0
        or smooth_iterations > 100
    ):
        raise ValueError(f"smooth_iterations must be an integer in [0, 100], got {smooth_iterations!r}")
    s_factor = _finite_unit("smooth_factor", smooth_factor)
    if quadriflow_faces is not None:
        if isinstance(quadriflow_faces, bool) or not isinstance(quadriflow_faces, int) or quadriflow_faces < 4:
            raise ValueError(f"quadriflow_faces must be an integer >= 4, got {quadriflow_faces!r}")
    if (
        not isinstance(preserve_materials, bool)
        or not isinstance(keep_originals, bool)
        or not isinstance(auto_uv, bool)
    ):
        raise ValueError("preserve_materials, keep_originals, and auto_uv must be booleans")

    source_objs = api._resolve_objects(parts)
    if not source_objs:
        raise ValueError("parts resolved to zero objects")
    for obj in source_objs:
        mesh = api._require_mesh(obj)
        if len(mesh.polygons) < 1:
            raise ValueError(f"Part {obj.name!r} has no faces to merge")

    source_set = set(source_objs)
    existing = blinder.data.objects.get(name)
    if existing is not None and (keep_originals or existing not in source_set):
        raise ValueError(f"Object {name!r} already exists")

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    # Snapshot world-space BVHs & material slots before remeshing.
    snapshots: list[tuple[BVHTree, list[blinder.types.Material | None]]] = []
    palette: list[blinder.types.Material] = []
    palette_seen: set[blinder.types.Material] = set()

    if preserve_materials:
        for src in source_objs:
            bvh, face_mats = _snapshot_part_bvh_and_materials(src, depsgraph)
            snapshots.append((bvh, face_mats))
            for mat in face_mats:
                if mat is not None and mat not in palette_seen:
                    palette_seen.add(mat)
                    palette.append(mat)

    # Combine evaluated world-space meshes into one fresh mesh object.
    combined_bm = bmesh.new()
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    try:
        for src in source_objs:
            obj_eval = src.evaluated_get(depsgraph)
            world_mat = obj_eval.matrix_world.copy()
            eval_mesh = obj_eval.to_mesh()
            part_bm = bmesh.new()
            try:
                part_bm.from_mesh(eval_mesh)
                bmesh.ops.transform(part_bm, matrix=world_mat, verts=list(part_bm.verts))
                if world_mat.determinant() < 0.0:
                    bmesh.ops.reverse_faces(part_bm, faces=list(part_bm.faces))
                bmesh.ops.recalc_face_normals(part_bm, faces=list(part_bm.faces))
                for v in part_bm.verts:
                    co = v.co
                    if co.x < min_v.x:
                        min_v.x = co.x
                    if co.y < min_v.y:
                        min_v.y = co.y
                    if co.z < min_v.z:
                        min_v.z = co.z
                    if co.x > max_v.x:
                        max_v.x = co.x
                    if co.y > max_v.y:
                        max_v.y = co.y
                    if co.z > max_v.z:
                        max_v.z = co.z
                tmp_mesh = blinder.data.meshes.new("__blinder_merge_tmp")
                try:
                    part_bm.to_mesh(tmp_mesh)
                    combined_bm.from_mesh(tmp_mesh)
                finally:
                    blinder.data.meshes.remove(tmp_mesh)
            finally:
                part_bm.free()
                obj_eval.to_mesh_clear()

        diag = (max_v - min_v).length
        if not math.isfinite(diag) or diag <= 1e-8:
            raise ValueError("Combined parts have degenerate bounding volume")
        voxel_used = float(voxel_size) if voxel_size is not None else max(diag / float(target_resolution), 1e-4)

        temp_name = f"__blinder_merge_{name}"
        merged_mesh = blinder.data.meshes.new(f"{temp_name}_Mesh")
        combined_bm.to_mesh(merged_mesh)
        merged_mesh.validate(verbose=False)
        merged_mesh.update()
    finally:
        combined_bm.free()

    merged_obj = blinder.data.objects.new(temp_name, merged_mesh)
    api._resolve_collection(None).objects.link(merged_obj)
    api.sync()

    try:
        # 1. Voxel Remesh for watertight union across intersecting/adjacent parts.
        merged_obj.data.remesh_voxel_size = float(voxel_used)
        merged_obj.data.remesh_voxel_adaptivity = float(adapt)
        if hasattr(merged_obj.data, "use_remesh_fix_poles"):
            merged_obj.data.use_remesh_fix_poles = True
        if hasattr(merged_obj.data, "use_remesh_preserve_volume"):
            merged_obj.data.use_remesh_preserve_volume = True
        with api._scoped_selection([merged_obj], active=merged_obj, mode="OBJECT"):
            res = blinder.ops.object.voxel_remesh()
            if "FINISHED" not in res:
                raise RuntimeError(f"voxel_remesh failed on {name!r}: {sorted(res)}")
        if len(merged_obj.data.polygons) < 1:
            raise RuntimeError(
                f"voxel_remesh produced an empty mesh for {name!r} at voxel_size={voxel_used:.6f}; "
                "try a smaller voxel_size or higher target_resolution"
            )

        # 2. Smooth anatomical seam fillets.
        if smooth_iterations > 0 and s_factor > 0.0:
            mod = api.add_modifier(
                merged_obj,
                "SMOOTH",
                name="BlinderAnatomicalSmooth",
                factor=float(s_factor),
                iterations=int(smooth_iterations),
            )
            api.apply_modifier(merged_obj, mod.name)

        _ensure_positive_volume(merged_obj)

        # 3. Optional QuadriFlow retopology.
        if quadriflow_faces is not None:
            remesh.remesh_quadriflow(merged_obj, target_faces=int(quadriflow_faces))
            _ensure_positive_volume(merged_obj)

        api.shade_smooth(merged_obj, smooth=True)

        # 4. Reassign preserved source materials by nearest world-space surface match.
        if preserve_materials and palette:
            merged_obj.data.materials.clear()
            mat_to_slot: dict[blinder.types.Material, int] = {}
            for slot_idx, mat in enumerate(palette):
                merged_obj.data.materials.append(mat)
                mat_to_slot[mat] = slot_idx
            world_mat = merged_obj.matrix_world
            for poly in merged_obj.data.polygons:
                pt = world_mat @ poly.center
                best_dist = float("inf")
                best_mat: blinder.types.Material | None = None
                for bvh, face_mats in snapshots:
                    loc, _normal, tri_idx, dist = bvh.find_nearest(pt)
                    if loc is not None and dist < best_dist:
                        best_dist = float(dist)
                        best_mat = face_mats[tri_idx] if 0 <= tri_idx < len(face_mats) else None
                if best_mat is not None and best_mat in mat_to_slot:
                    poly.material_index = mat_to_slot[best_mat]
            merged_obj.data.update()

        # 5. Optional Smart UV projection.
        if auto_uv:
            api.uv_smart_project(merged_obj)
    except Exception:
        if merged_obj.name in blinder.data.objects:
            api.delete(merged_obj)
        raise

    parts_merged = [src.name for src in source_objs]
    if not keep_originals:
        api.delete(source_objs)

    merged_obj.name = name
    merged_obj.data.name = f"{name}_Mesh"
    api.sync()

    metrics = _mesh_topology_metrics(merged_obj)
    return {
        "name": merged_obj.name,
        "verts": metrics["verts"],
        "faces": metrics["faces"],
        "triangles": metrics["triangles"],
        "quads": metrics["quads"],
        "non_manifold_edges": metrics["non_manifold_edges"],
        "watertight": metrics["watertight"],
        "connected_components": metrics["connected_components"],
        "material_slots": [mat.name for mat in merged_obj.data.materials if mat is not None],
        "voxel_size_used": round(float(voxel_used), 6),
        "parts_merged": parts_merged,
        "bounds": api.bounds(merged_obj, world_space=True, evaluated=True),
    }


__all__ = [
    "create_profile_loft",
    "extract_ortho_profiles",
    "merge_anatomical_parts",
]
