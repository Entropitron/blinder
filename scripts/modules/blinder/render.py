# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless Cycles GPU/CPU probe, configuration, and auto-framed multi-view diagnostic renders."""

from __future__ import annotations

import colorsys
import contextlib
import difflib
import hashlib
import json
import math
import os
import shutil
import struct
import tempfile
import time
import zlib
from typing import Any, Iterable, Iterator, Sequence

import blinder
import numpy as np
from mathutils import Vector

from . import api
from .render_modes import RENDER_MODES, mode_names, mode_spec, no_denoise_modes, report_modes

_GPU_BACKEND_PRIORITY = ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI")

# Set BLINDER_DISABLE_GPU=1 to make the probe treat the host as CPU-only. CI
# uses it on hosted macOS runners, where AUTO would otherwise pick the
# paravirtual Metal device and every process recompiles Cycles Metal kernels.
_DISABLE_GPU_ENV = "BLINDER_DISABLE_GPU"


def _wm_report_count() -> int:
    wm = blinder.context.window_manager
    if wm is None:
        return 0
    return len(wm.reports)


def _wm_reports_since(start: int) -> list[tuple[str, str]]:
    wm = blinder.context.window_manager
    if wm is None:
        return []
    found: list[tuple[str, str]] = []
    for report in list(wm.reports)[start:]:
        found.append((str(report.type), str(report.message)))
    return found


def _shader_warnings_since(start: int) -> list[str]:
    warnings: list[str] = []
    for kind, message in _wm_reports_since(start):
        if "WARNING" in kind and "closures exceeded" in message and message not in warnings:
            warnings.append(message)
    return warnings


def render_still(**kwargs: Any) -> list[str]:
    """Run a still render and fail if Cycles could not compile a shader.

    A written file is not success by itself: an SVM stack overflow used to save
    a black frame and return FINISHED. Closure-limit warnings are returned and
    do not fail the render.
    """
    before = _wm_report_count()
    status = blinder.ops.render.render(**kwargs)
    reports = _wm_reports_since(before)
    if "FINISHED" not in status:
        detail = ""
        for kind, message in reports:
            if "ERROR" in kind and message:
                detail = message
                break
        if not detail:
            detail = "Cycles render did not finish"
        raise RuntimeError(detail)
    return _shader_warnings_since(before)


def _gpu_disabled_by_env() -> bool:
    return os.environ.get(_DISABLE_GPU_ENV, "").strip().lower() not in ("", "0", "false", "no", "off")

# Emission color diagnostics encode the answer in exact pixels. OIDN (AUTO when
# compiled in) softens those patterns at low sample counts — the UV checker std
# drops from ~0.259 to ~0.248 — so registry modes with denoise=False stay
# undenoised, like object_id. Beauty, clay, and wireframe still follow the caller.
_NO_DENOISE_MODES = no_denoise_modes()
# object_id already skipped the studio rig. matcap, normal, and attribute do too
# so their emission pixels do not depend on a light. The other modes keep the
# previous lighting path.
_SKIP_STUDIO_LIGHT = frozenset({"object_id", "matcap", "normal", "attribute"})
_SCALAR_ATTRIBUTE_TYPES = frozenset({"FLOAT", "INT", "INT8", "BOOLEAN"})
_COLOR_ATTRIBUTE_TYPES = frozenset({"FLOAT_COLOR", "BYTE_COLOR"})
_ATTRIBUTE_DOMAINS = frozenset({"POINT", "CORNER", "FACE"})
_ATTRIBUTE_PALETTES = ("gray", "turbo", "diverging")
# Fixed linear-RGB stops. "turbo" is a blue-cyan-green-yellow-red ramp, not a
# sampled library colormap. "diverging" is blue, white, red. "gray" is black to white.
_PALETTE_STOPS = {
    "gray": ((0.0, (0.0, 0.0, 0.0)), (1.0, (1.0, 1.0, 1.0))),
    "turbo": (
        (0.0, (0.18995, 0.07176, 0.23217)),
        (0.25, (0.098, 0.445, 0.760)),
        (0.5, (0.165, 0.780, 0.280)),
        (0.75, (0.930, 0.620, 0.090)),
        (1.0, (0.720, 0.080, 0.150)),
    ),
    "diverging": (
        (0.0, (0.12, 0.32, 0.72)),
        (0.5, (0.95, 0.95, 0.95)),
        (1.0, (0.72, 0.12, 0.14)),
    ),
}

# Canonical diagnostic viewpoints: (azimuth_deg from -Y around +Z, elevation_deg from XY plane).
# Azimuth 0 = looking from -Y toward +Y (standard Blinder Front view).
NAMED_VIEWS: dict[str, tuple[float, float]] = {
    "front": (0.0, 0.0),
    "right": (90.0, 0.0),
    "back": (180.0, 0.0),
    "left": (-90.0, 0.0),
    "top": (0.0, 89.5),
    "bottom": (0.0, -89.5),
    "iso": (38.0, 28.0),
    "iso_front_right": (38.0, 28.0),
    "iso_front_left": (-38.0, 28.0),
    "iso_back_right": (142.0, 28.0),
    "iso_back_left": (-142.0, 28.0),
}

# Front, side (camera +X), and three-quarter. Used by the pre-delivery obstruction check.
_OBSTRUCTION_VIEWS: tuple[str, ...] = ("front", "right", "iso")
_VIEW_ALIASES = {
    "side": "right",
    "three_quarter": "iso",
    "three-quarter": "iso",
    "threequarter": "iso",
}
_RENDERABLE_TYPES = frozenset(
    {
        "MESH",
        "CURVE",
        "SURFACE",
        "META",
        "FONT",
        "VOLUME",
        "CURVES",
        "POINTCLOUD",
        "GPENCIL",
        "GREASEPENCIL",
    }
)


def _get_cycles_native_caps() -> dict[str, bool]:
    try:
        import _cycles

        return {
            "openimagedenoise": bool(getattr(_cycles, "with_openimagedenoise", False)),
            "embree": bool(getattr(_cycles, "with_embree", False)),
            "embree_gpu": bool(getattr(_cycles, "with_embree_gpu", False)),
            "osl": bool(getattr(_cycles, "with_osl", False)),
        }
    except Exception:
        return {
            "openimagedenoise": False,
            "embree": False,
            "embree_gpu": False,
            "osl": False,
        }


def _snapshot_cycles_prefs() -> tuple[Any, str, list[tuple[str, str, bool]]] | None:
    addon = blinder.context.preferences.addons.get("cycles")
    if addon is None:
        return None
    cprefs = addon.preferences
    prev_backend = cprefs.compute_device_type
    prev_uses = [(d.name, d.type, bool(d.use)) for d in cprefs.devices]
    return (cprefs, prev_backend, prev_uses)


def _restore_cycles_prefs(snapshot: tuple[Any, str, list[tuple[str, str, bool]]] | None) -> None:
    if snapshot is None:
        return
    cprefs, prev_backend, prev_uses = snapshot
    try:
        cprefs.compute_device_type = prev_backend
        cprefs.get_devices()
        use_map = {(name, dtype): use for name, dtype, use in prev_uses}
        for d in cprefs.devices:
            key = (d.name, d.type)
            if key in use_map:
                d.use = use_map[key]
    except Exception:
        pass


def _driver_requirement_by_identity(cprefs: Any, compute_device_type: str) -> dict[tuple[str, str], bool]:
    """Map ``(device id, device type)`` to ``DeviceInfo.meets_driver_requirement``.

    The Cycles preference collection stores that flag as a Python slot.
    ``get_devices`` refreshes names without filling the slot. Index 8 of each
    ``get_device_list`` tuple is the flag.
    """
    try:
        device_list = cprefs.get_device_list(compute_device_type)
    except Exception:
        return {}
    found: dict[tuple[str, str], bool] = {}
    for device in device_list:
        if len(device) < 9:
            continue
        found[(str(device[2]), str(device[1]))] = bool(device[8])
    return found


def probe_render_devices(*, prefer_gpu: bool = True, apply: bool = False) -> dict[str, Any]:
    """Probe Cycles GPU/CPU availability and report safe device selection with CPU fallback."""
    cycles_built = bool(getattr(blinder.app.build_options, "cycles", False))
    caps = _get_cycles_native_caps()
    addon = blinder.context.preferences.addons.get("cycles") if cycles_built else None

    if not cycles_built or addon is None:
        return {
            "cycles_available": False,
            "selected_device": "CPU",
            "active_backend": "NONE",
            "cpu_fallback": True,
            "compiled_backends": [],
            "devices": [],
            "capabilities": caps,
        }

    cprefs = addon.preferences
    prefs_snapshot = _snapshot_cycles_prefs()

    compiled_backends: list[str] = []
    discovered: list[dict[str, Any]] = []
    chosen_backend = "NONE"
    chosen_device = "CPU"
    gpu_disabled = _gpu_disabled_by_env()

    try:
        for backend in _GPU_BACKEND_PRIORITY:
            try:
                cprefs.compute_device_type = backend
            except TypeError:
                continue
            try:
                cprefs.get_devices()
            except Exception:
                continue
            gpu_devices = [d for d in cprefs.devices if d.type == backend]
            # Assignment succeeding only means the enum accepted the backend.
            # List it when Cycles actually found a GPU for that backend.
            if not gpu_devices:
                continue
            compiled_backends.append(backend)
            if gpu_disabled:
                continue
            driver_ok = _driver_requirement_by_identity(cprefs, backend)
            for d in gpu_devices:
                discovered.append(
                    {
                        "name": d.name,
                        "type": d.type,
                        "backend": backend,
                        "meets_driver_requirement": driver_ok.get((d.id, d.type), False),
                    }
                )
            if prefer_gpu and chosen_backend == "NONE":
                chosen_backend = backend
                chosen_device = "GPU"

        # Always collect CPU devices cleanly.
        cprefs.compute_device_type = "NONE"
        cprefs.get_devices()
        cpu_driver_ok = _driver_requirement_by_identity(cprefs, "NONE")
        for d in cprefs.devices:
            if d.type == "CPU":
                discovered.append(
                    {
                        "name": d.name,
                        "type": "CPU",
                        "backend": "NONE",
                        "meets_driver_requirement": cpu_driver_ok.get((d.id, d.type), True),
                    }
                )

        if apply:
            cprefs.compute_device_type = chosen_backend
            cprefs.get_devices()
            for d in cprefs.devices:
                if chosen_device == "GPU":
                    d.use = d.type == chosen_backend
                else:
                    d.use = d.type == "CPU"
            scene = blinder.context.scene
            if scene is not None and hasattr(scene, "cycles"):
                scene.cycles.device = chosen_device
        else:
            _restore_cycles_prefs(prefs_snapshot)
    except Exception:
        _restore_cycles_prefs(prefs_snapshot)
        raise

    return {
        "cycles_available": True,
        "selected_device": chosen_device,
        "active_backend": chosen_backend,
        "cpu_fallback": bool(prefer_gpu and chosen_device != "GPU"),
        "compiled_backends": compiled_backends,
        "devices": discovered,
        "capabilities": caps,
    }


def enable_gpu(
    device_type: str = "OPTIX",
    *,
    allow_fallback: bool = True,
    use_cpu_with_gpu: bool = False,
    scene: Any = None,
) -> dict[str, Any]:
    """One-liner headless Cycles GPU setup with clean CPU fallback reporting.

    Configures ``preferences.addons["cycles"].preferences.compute_device_type``,
    calls ``get_devices()``, enables matching GPU devices (plus CPU when
    ``use_cpu_with_gpu=True`` or ``"+CPU"`` is appended), and sets
    ``scene.cycles.device = "GPU"`` when a GPU device is enabled.
    """
    if not isinstance(device_type, str) or not device_type.strip():
        raise ValueError("device_type must be a non-empty string")
    if not isinstance(allow_fallback, bool):
        raise ValueError("allow_fallback must be a boolean")
    if not isinstance(use_cpu_with_gpu, bool):
        raise ValueError("use_cpu_with_gpu must be a boolean")

    raw = device_type.strip().upper()
    hybrid_cpu = use_cpu_with_gpu
    if raw.endswith("+CPU"):
        hybrid_cpu = True
        requested_backend = raw[:-4]
    else:
        requested_backend = raw

    valid_backends = {"AUTO", "CPU", "NONE", *_GPU_BACKEND_PRIORITY}
    if requested_backend not in valid_backends:
        raise ValueError(f"device_type must be one of {sorted(valid_backends)} (optionally with '+CPU')")

    target_scene = blinder.context.scene if scene is None else scene
    cycles_built = bool(getattr(blinder.app.build_options, "cycles", False))
    addon = blinder.context.preferences.addons.get("cycles") if cycles_built else None

    if not cycles_built or addon is None:
        return {
            "ok": False,
            "enabled": False,
            "requested": raw,
            "selected_device": "CPU",
            "active_backend": "NONE",
            "hybrid_cpu": False,
            "fallback": False,
            "enabled_devices": [],
            "devices": [],
            "reason": "Cycles addon is not available in this build",
        }

    cprefs = addon.preferences

    def _activate_cpu(reason: str, *, fallback: bool, ok: bool = True) -> dict[str, Any]:
        try:
            cprefs.compute_device_type = "NONE"
            cprefs.get_devices()
            for dev in cprefs.devices:
                dev.use = dev.type == "CPU"
        except Exception:
            pass
        if target_scene is not None and hasattr(target_scene, "cycles"):
            target_scene.cycles.device = "CPU"
        devs = [{"name": d.name, "type": d.type, "use": bool(d.use)} for d in cprefs.devices]
        return {
            "ok": ok,
            "enabled": False,
            "requested": raw,
            "selected_device": "CPU",
            "active_backend": "NONE",
            "hybrid_cpu": False,
            "fallback": fallback,
            "enabled_devices": [d["name"] for d in devs if d["use"]],
            "devices": devs,
            "reason": reason,
        }

    if requested_backend in {"CPU", "NONE"}:
        res = _activate_cpu("CPU explicitly requested", fallback=False, ok=True)
        res["enabled"] = True
        return res

    if _gpu_disabled_by_env():
        return _activate_cpu(
            f"GPU disabled by {_DISABLE_GPU_ENV}; fell back to CPU",
            fallback=allow_fallback,
            ok=allow_fallback,
        )

    candidates: list[str]
    if requested_backend == "AUTO":
        candidates = list(_GPU_BACKEND_PRIORITY)
    elif allow_fallback:
        candidates = [requested_backend] + [b for b in _GPU_BACKEND_PRIORITY if b != requested_backend]
    else:
        candidates = [requested_backend]

    chosen_backend: str | None = None
    for backend in candidates:
        try:
            cprefs.compute_device_type = backend
        except (TypeError, ValueError):
            continue
        try:
            cprefs.get_devices()
        except Exception:
            continue
        matching = [d for d in cprefs.devices if d.type == backend]
        if matching:
            chosen_backend = backend
            break

    if chosen_backend is None:
        return _activate_cpu(
            f"No {requested_backend} GPU devices detected" + ("; fell back to CPU" if allow_fallback else ""),
            fallback=allow_fallback,
            ok=allow_fallback,
        )

    for dev in cprefs.devices:
        dev.use = (dev.type == chosen_backend) or (hybrid_cpu and dev.type == "CPU")
    if target_scene is not None and hasattr(target_scene, "cycles"):
        target_scene.cycles.device = "GPU"

    devs = [{"name": d.name, "type": d.type, "use": bool(d.use)} for d in cprefs.devices]
    used_fallback_backend = requested_backend != "AUTO" and chosen_backend != requested_backend
    reason = (
        f"Enabled {chosen_backend} GPU device(s)"
        if not used_fallback_backend
        else f"No {requested_backend} devices found; enabled fallback {chosen_backend} GPU device(s)"
    )
    return {
        "ok": True,
        "enabled": True,
        "requested": raw,
        "selected_device": "GPU",
        "active_backend": chosen_backend,
        "hybrid_cpu": hybrid_cpu,
        "fallback": used_fallback_backend,
        "enabled_devices": [d["name"] for d in devs if d["use"]],
        "devices": devs,
        "reason": reason,
    }


def configure_render(
    *,
    device: str = "AUTO",
    samples: int = 32,
    resolution: tuple[int, int] = (512, 512),
    transparent: bool = False,
    use_denoising: bool | str = "AUTO",
    file_format: str = "PNG",
    color_mode: str = "RGBA",
    color_depth: str = "8",
    use_adaptive_sampling: bool = False,
    adaptive_threshold: float | None = None,
    adaptive_min_samples: int | None = None,
    denoiser: str | None = None,
    denoising_input_passes: str | None = None,
    denoising_prefilter: str | None = None,
) -> dict[str, Any]:
    """Configure headless Cycles rendering with automatic GPU -> CPU fallback.

    Adaptive sampling stays off unless the caller opts in, so diagnostic
    renders remain deterministic. Denoiser fields are applied only when set.
    """
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")

    dev_mode = str(device).upper()
    if dev_mode not in ("AUTO", "GPU", "CPU"):
        raise ValueError(f"device must be 'AUTO', 'GPU', or 'CPU', got {device!r}")
    if not isinstance(use_adaptive_sampling, bool):
        raise ValueError("use_adaptive_sampling must be a boolean")

    probe = probe_render_devices(prefer_gpu=(dev_mode != "CPU"), apply=True)
    if not probe["cycles_available"]:
        raise RuntimeError("Cycles is not compiled or enabled in this Blinder build")

    scene.render.engine = "CYCLES"
    scene.cycles.device = probe["selected_device"]
    scene.cycles.samples = max(int(samples), 1)
    scene.cycles.use_adaptive_sampling = bool(use_adaptive_sampling)
    if adaptive_threshold is not None:
        threshold = float(adaptive_threshold)
        if not math.isfinite(threshold) or threshold < 0.0:
            raise ValueError("adaptive_threshold must be a finite number >= 0")
        scene.cycles.adaptive_threshold = threshold
    if adaptive_min_samples is not None:
        if isinstance(adaptive_min_samples, bool) or not isinstance(adaptive_min_samples, int) or adaptive_min_samples < 0:
            raise ValueError("adaptive_min_samples must be an integer >= 0")
        scene.cycles.adaptive_min_samples = adaptive_min_samples

    oidn_available = probe["capabilities"]["openimagedenoise"]
    if use_denoising == "AUTO":
        scene.cycles.use_denoising = bool(oidn_available)
    elif bool(use_denoising):
        scene.cycles.use_denoising = bool(oidn_available)
    else:
        scene.cycles.use_denoising = False
    if denoiser is not None:
        scene.cycles.denoiser = str(denoiser)
    if denoising_input_passes is not None:
        scene.cycles.denoising_input_passes = str(denoising_input_passes)
    if denoising_prefilter is not None:
        scene.cycles.denoising_prefilter = str(denoising_prefilter)

    w, h = int(resolution[0]), int(resolution[1])
    if w < 4 or h < 4 or w > 65536 or h > 65536:
        raise ValueError(f"Render resolution must be within [4..65536], got {resolution!r}")
    scene.render.resolution_x = w
    scene.render.resolution_y = h
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = bool(transparent)
    scene.render.image_settings.file_format = file_format
    scene.render.image_settings.color_mode = color_mode
    scene.render.image_settings.color_depth = str(color_depth)
    return probe


def _is_lighting_rig_object(obj: blinder.types.Object) -> bool:
    """True for backdrop/light objects owned by a Blinder lighting rig."""
    try:
        return bool(obj.get("blinder_lighting_rig"))
    except (ReferenceError, AttributeError):
        return False


def _object_has_surface(obj: blinder.types.Object, depsgraph: blinder.types.Depsgraph) -> bool:
    """True when the evaluated object has a face or is a non-mesh drawable."""
    if obj.type in ("CURVE", "SURFACE", "FONT", "META", "VOLUME"):
        return True
    ev = obj.evaluated_get(depsgraph)
    if ev.type != "MESH" and obj.type != "MESH":
        return False
    mesh = ev.to_mesh()
    try:
        return len(mesh.polygons) > 0
    finally:
        ev.to_mesh_clear()


def _collect_target_corners(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None,
) -> tuple[list[Vector], dict[str, list[float]]]:
    """Return world-space AABB corners and bounds dict for targets (or all scene meshes)."""
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    if targets is not None:
        objs = api._resolve_objects(targets)
        if not objs:
            raise ValueError("targets must not be empty; pass targets=None to frame the scene")
    else:
        # Cyclorama meshes are tagged and must not pull the camera away from the subject.
        objs = [
            o
            for o in api.list_objects()
            if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT", "VOLUME")
            and not o.hide_render
            and not _is_lighting_rig_object(o)
        ]
        if not objs:
            objs = [
                o
                for o in api.list_objects()
                if not o.hide_render and not _is_lighting_rig_object(o) and o.type not in ("LIGHT", "CAMERA")
            ]

    depsgraph = blinder.context.evaluated_depsgraph_get()
    objs = [obj for obj in objs if _object_has_surface(obj, depsgraph)]
    if not objs:
        raise ValueError(
            "No renderable objects. compile_scene left no mesh, curve, or other geometry to draw, "
            "so render_view will not write a blank PNG."
        )

    all_corners: list[Vector] = []
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))

    for obj in objs:
        ev = obj.evaluated_get(depsgraph)
        mat = ev.matrix_world
        for c in ev.bound_box:
            wc = mat @ Vector(c)
            all_corners.append(wc)
            min_v.x = min(min_v.x, wc.x)
            min_v.y = min(min_v.y, wc.y)
            min_v.z = min(min_v.z, wc.z)
            max_v.x = max(max_v.x, wc.x)
            max_v.y = max(max_v.y, wc.y)
            max_v.z = max(max_v.z, wc.z)

    center = (min_v + max_v) * 0.5
    dims = max_v - min_v
    bounds = {
        "min": [round(min_v.x, 6), round(min_v.y, 6), round(min_v.z, 6)],
        "max": [round(max_v.x, 6), round(max_v.y, 6), round(max_v.z, 6)],
        "center": [round(center.x, 6), round(center.y, 6), round(center.z, 6)],
        "dimensions": [round(dims.x, 6), round(dims.y, 6), round(dims.z, 6)],
    }
    return all_corners, bounds


def _resolve_view_spec(
    view: str | dict[str, Any],
    *,
    azimuth_deg: float | None = None,
    elevation_deg: float | None = None,
) -> tuple[str, float, float]:
    if isinstance(view, dict):
        name = str(view.get("name", "custom"))
        az = float(view.get("azimuth_deg", 38.0))
        el = float(view.get("elevation_deg", 28.0))
        return name, az, el
    key = str(view).strip().lower()
    if azimuth_deg is not None or elevation_deg is not None:
        return (
            key or "custom",
            float(azimuth_deg if azimuth_deg is not None else 38.0),
            float(elevation_deg if elevation_deg is not None else 28.0),
        )
    if key not in NAMED_VIEWS:
        raise ValueError(f"Unknown view {view!r}; supported views: {sorted(NAMED_VIEWS)}")
    az, el = NAMED_VIEWS[key]
    return key, az, el


def _fixed_camera_pose(
    look_at: Sequence[float] | None,
    distance: float | None,
) -> tuple[Vector | None, float | None]:
    """Validate a look-at point and distance. Both are required when either is set."""
    if look_at is None and distance is None:
        return None, None
    if look_at is None or distance is None:
        raise ValueError("look_at and distance must be set together")
    if isinstance(look_at, (str, bytes)) or not isinstance(look_at, Sequence) or len(look_at) != 3:
        raise ValueError("'look_at' must be [x, y, z]")
    aim = Vector((float(look_at[0]), float(look_at[1]), float(look_at[2])))
    if not all(math.isfinite(float(v)) for v in aim):
        raise ValueError("'look_at' must be finite")
    dist = float(distance)
    if isinstance(distance, bool) or not math.isfinite(dist) or dist <= 0.0:
        raise ValueError(f"distance must be a positive finite number, got {distance!r}")
    return aim, dist


def _camera_basis(azimuth_deg: float, elevation_deg: float) -> tuple[Vector, Vector, Vector, Vector]:
    """Return (cam_dir, right, up, forward) for a diagnostic orbit pose.

    ``cam_dir`` points from the subject toward the camera (camera local +Z).
    ``forward`` is the view direction, opposite ``cam_dir``. Azimuth 0 looks
    from -Y toward +Y. Elevation is degrees above the XY plane.
    """
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    cam_dir = Vector(
        (
            math.sin(az) * math.cos(el),
            -math.cos(az) * math.cos(el),
            math.sin(el),
        )
    ).normalized()
    forward = -cam_dir
    world_up = Vector((0.0, 0.0, 1.0))
    if abs(forward.dot(world_up)) > 0.999:
        world_up = Vector((0.0, 1.0, 0.0))
    right = forward.cross(world_up).normalized()
    up = right.cross(forward).normalized()
    return cam_dir, right, up, forward


def _compute_camera_pose(
    corners: Sequence[Vector],
    center: Vector,
    *,
    azimuth_deg: float,
    elevation_deg: float,
    lens: float,
    sensor_width: float,
    width: int,
    height: int,
    margin: float,
    look_at: Vector | None = None,
    distance: float | None = None,
) -> tuple[Vector, Any, float]:
    """Compute exact camera location & rotation quaternion framing all corners with `margin`."""
    cam_dir, right, up, _forward = _camera_basis(azimuth_deg, elevation_deg)

    # Exact camera horizontal/vertical half-tan matching Blinder's `AUTO` sensor fit.
    aspect = float(width) / float(height)
    half_sensor_major = float(sensor_width) * 0.5
    if aspect >= 1.0:
        tan_hx = half_sensor_major / float(lens)
        tan_hy = tan_hx / aspect
    else:
        tan_hy = half_sensor_major / float(lens)
        tan_hx = tan_hy * aspect

    req_dist = 0.0
    for c in corners:
        rel = c - center
        x = abs(rel.dot(right))
        y = abs(rel.dot(up))
        z = rel.dot(cam_dir)  # positive toward camera
        d = z + max(x / tan_hx, y / tan_hy) * float(margin)
        if d > req_dist:
            req_dist = d

    if look_at is not None or distance is not None:
        if look_at is None or distance is None:
            raise ValueError("look_at and distance must be set together")
        aim = look_at if isinstance(look_at, Vector) else Vector(look_at)
        dist = float(distance)
        if not math.isfinite(dist) or dist <= 0.0:
            raise ValueError(f"distance must be a positive finite number, got {distance!r}")
        cam_loc = aim + cam_dir * dist
        req_dist = dist
    else:
        req_dist = max(req_dist, 0.5)
        cam_loc = center + cam_dir * req_dist

    # Build orthonormal camera rotation matrix (+X right, +Y up, +Z back = cam_dir).
    from mathutils import Matrix

    rot_mat = Matrix(
        (
            (right.x, up.x, cam_dir.x),
            (right.y, up.y, cam_dir.y),
            (right.z, up.z, cam_dir.z),
        )
    )
    return cam_loc, rot_mat.to_euler("XYZ"), req_dist


_PROJECTION_MODES = ("perspective", "orthographic")
_VIEW_GROUP_PRESETS: dict[str, tuple[str, ...]] = {
    "front_side_back": ("front", "right", "back"),
}


def _normalize_projection(projection: Any) -> str:
    if projection is None:
        return "perspective"
    if not isinstance(projection, str):
        raise ValueError('projection must be "perspective" or "orthographic"')
    key = projection.strip().lower()
    if key not in _PROJECTION_MODES:
        raise ValueError(f'projection must be "perspective" or "orthographic", got {projection!r}')
    return key


def _normalize_ortho_scale(ortho_scale: Any) -> float | None:
    if ortho_scale is None:
        return None
    if isinstance(ortho_scale, bool) or not isinstance(ortho_scale, (int, float)):
        raise ValueError(f"ortho_scale must be a positive finite number, got {ortho_scale!r}")
    value = float(ortho_scale)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"ortho_scale must be a positive finite number, got {ortho_scale!r}")
    return value


def _ortho_pixel_span(width: int, height: int, sensor_fit: str = "AUTO") -> int:
    """Resolution axis that Blender's ortho_scale maps to under sensor_fit."""
    fit = str(sensor_fit or "AUTO").upper()
    aspect = float(width) / float(max(int(height), 1))
    if fit == "VERTICAL" or (fit == "AUTO" and aspect < 1.0):
        return int(height)
    return int(width)


def _ortho_scale_m_per_px(
    ortho_scale: float,
    width: int,
    height: int,
    sensor_fit: str = "AUTO",
) -> float:
    # scale_m_per_px = ortho_scale / pixel_span, where pixel_span is the
    # resolution dimension Blender's ortho_scale maps to (sensor fit).
    span = _ortho_pixel_span(width, height, sensor_fit)
    if span <= 0:
        raise ValueError("resolution must be positive")
    return float(ortho_scale) / float(span)


def _compute_ortho_scale(
    corners: Sequence[Vector],
    aim: Vector,
    *,
    azimuth_deg: float,
    elevation_deg: float,
    width: int,
    height: int,
    margin: float,
    sensor_fit: str = "AUTO",
) -> float:
    """World size of the fitted camera axis that frames corners with margin."""
    _cam_dir, right, up, _forward = _camera_basis(azimuth_deg, elevation_deg)
    max_x = 0.0
    max_y = 0.0
    for corner in corners:
        rel = corner - aim
        max_x = max(max_x, abs(float(rel.dot(right))))
        max_y = max(max_y, abs(float(rel.dot(up))))
    need_w = 2.0 * max_x * float(margin)
    need_h = 2.0 * max_y * float(margin)
    pixel_span = _ortho_pixel_span(width, height, sensor_fit)
    m_per_px = max(need_w / float(max(width, 1)), need_h / float(max(height, 1)))
    return max(m_per_px * float(pixel_span), 1e-6)


def _expand_multiview_specs(
    views: Sequence[str | dict[str, Any]],
) -> list[str | dict[str, Any]]:
    expanded: list[str | dict[str, Any]] = []
    for spec in views:
        if isinstance(spec, str) and spec.strip().lower() == "front_side_back":
            expanded.extend(_VIEW_GROUP_PRESETS["front_side_back"])
        else:
            expanded.append(spec)
    return expanded


def _create_studio_rig(
    scene: blinder.types.Scene,
    center: Vector,
    radius: float,
    background_color: Sequence[float],
) -> tuple[list[blinder.types.Object], blinder.types.World | None, blinder.types.World | None]:
    """Create temporary 3-point lighting + neutral world when the scene has no lights."""
    import blinder
    temp_objs: list[blinder.types.Object] = []
    has_lights = any(o.type == "LIGHT" and not o.hide_render for o in blinder.data.objects)

    scale_r = max(radius, 1.0)
    if not has_lights:
        rig_specs = [
            ("__blinder_key_light", (1.6, -1.8, 2.0), 45.0 * (scale_r ** 2), (1.0, 0.98, 0.95), 1.4 * scale_r),
            ("__blinder_fill_light", (-2.0, -1.2, 1.2), 18.0 * (scale_r ** 2), (0.85, 0.92, 1.0), 2.0 * scale_r),
            ("__blinder_rim_light", (0.2, 2.2, 1.6), 22.0 * (scale_r ** 2), (0.95, 0.97, 1.0), 1.6 * scale_r),
        ]
        for name, offset, energy, color, size in rig_specs:
            loc = center + Vector(offset) * scale_r
            light = api.create_light(
                name,
                light_type="AREA",
                energy=energy,
                color=color,
                location=loc,
                look_at_point=center,
                size=size,
            )
            temp_objs.append(light)

    prev_world = scene.world
    temp_world: blinder.types.World | None = None
    if prev_world is None:
        temp_world = blinder.data.worlds.new("__blinder_studio_world")
        bg = next((n for n in temp_world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg is not None:
            rgba = api._rgba(background_color)
            bg.inputs["Color"].default_value = rgba
            bg.inputs["Strength"].default_value = 0.6
        scene.world = temp_world

    return temp_objs, prev_world, temp_world


def _build_contact_sheet(
    image_paths: Sequence[str],
    output_path: str,
    *,
    cols: int = 3,
    pad: int = 8,
    bg_rgba: tuple[float, float, float, float] = (0.06, 0.06, 0.07, 1.0),
) -> str:
    """Stitch rendered view PNGs into a single grid contact sheet using pure numpy + blinder.data.images."""
    if not image_paths:
        raise ValueError("Cannot build contact sheet from empty image list")

    tiles: list[np.ndarray] = []
    tile_w = 0
    tile_h = 0
    for path in image_paths:
        img = blinder.data.images.load(path, check_existing=False)
        try:
            w, h = img.size[0], img.size[1]
            if tile_w == 0:
                tile_w, tile_h = w, h
            buf = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            tiles.append(buf.reshape((h, w, 4)))
        finally:
            blinder.data.images.remove(img)

    n = len(tiles)
    ncols = max(1, min(int(cols), n))
    nrows = math.ceil(n / ncols)

    sheet_w = ncols * tile_w + (ncols + 1) * pad
    sheet_h = nrows * tile_h + (nrows + 1) * pad
    canvas = np.empty((sheet_h, sheet_w, 4), dtype=np.float32)
    canvas[:, :, :] = bg_rgba

    # Blinder image buffers are bottom-up (row 0 is bottom), so place row 0 at the top of the sheet.
    for idx, tile in enumerate(tiles):
        r = idx // ncols
        c = idx % ncols
        x0 = pad + c * (tile_w + pad)
        y0 = sheet_h - (r + 1) * (tile_h + pad)
        th, tw = tile.shape[0], tile.shape[1]
        canvas[y0 : y0 + th, x0 : x0 + tw, :] = tile

    out_img = blinder.data.images.new("__blinder_contact_sheet", width=sheet_w, height=sheet_h, alpha=True)
    try:
        out_img.pixels.foreach_set(canvas.ravel())
        out_img.filepath_raw = output_path
        out_img.file_format = "PNG"
        out_img.save()
    finally:
        blinder.data.images.remove(out_img)
    return output_path


def _srgb_to_linear(c: float) -> float:
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _object_id_srgb_color(index: int) -> tuple[float, float, float]:
    # Golden-ratio hue stepping yields maximally distinct saturated colors for any N objects.
    hue = (index * 0.6180339887498949 + 0.05) % 1.0
    sat = 0.82 if (index % 2 == 0) else 0.68
    val = 0.92 if (index % 3 != 2) else 0.78
    r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
    return (round(r, 4), round(g, 4), round(b, 4))


def _mix_rgba_sockets(mix_node: blinder.types.Node) -> tuple[blinder.types.NodeSocket, blinder.types.NodeSocket, blinder.types.NodeSocket]:
    rgba_in = [s for s in mix_node.inputs if s.type == "RGBA"]
    rgba_out = [s for s in mix_node.outputs if s.type == "RGBA"]
    return rgba_in[0], rgba_in[1], rgba_out[0]


class _AttributeShade:
    """Resolved attribute render: one material, per-object missing colour."""

    def __init__(
        self,
        name: str,
        kind: str,
        low: float,
        high: float,
        palette: str,
        missing: tuple[str, ...],
        object_colors: dict[str, tuple[float, float, float, float]],
    ) -> None:
        self.name = name
        self.kind = kind
        self.low = low
        self.high = high
        self.palette = palette
        self.missing = missing
        self.object_colors = object_colors


def _reject_attribute_params(
    mode_key: str,
    attribute: str | None,
    attribute_range: Sequence[float] | None,
    attribute_palette: str | None,
) -> None:
    if mode_key == "attribute":
        return
    named = []
    if attribute is not None:
        named.append("attribute")
    if attribute_range is not None:
        named.append("attribute_range")
    if attribute_palette is not None:
        named.append("attribute_palette")
    if named:
        joined = ", ".join(named)
        raise ValueError(f"{joined} is only valid when mode is 'attribute'")


def _parse_attribute_range(value: Sequence[float] | None) -> tuple[float, float] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("'attribute_range' must be [min, max]")
    low, high = value[0], value[1]
    if isinstance(low, bool) or isinstance(high, bool):
        raise ValueError("'attribute_range' must be two finite numbers with min < max")
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
        raise ValueError("'attribute_range' must be two finite numbers with min < max")
    low_f, high_f = float(low), float(high)
    if not math.isfinite(low_f) or not math.isfinite(high_f) or not low_f < high_f:
        raise ValueError("'attribute_range' must be two finite numbers with min < max")
    return (low_f, high_f)


def _parse_attribute_palette(value: str | None) -> str:
    if value is None:
        return "gray"
    if not isinstance(value, str):
        raise ValueError(
            f"Unknown attribute_palette {value!r}; supported palettes: {list(_ATTRIBUTE_PALETTES)}"
        )
    palette = value.strip().lower()
    if palette not in _ATTRIBUTE_PALETTES:
        raise ValueError(
            f"Unknown attribute_palette {value!r}; supported palettes: {list(_ATTRIBUTE_PALETTES)}"
        )
    return palette


def _mesh_render_targets(targets: api.ObjectRef | Iterable[api.ObjectRef] | None) -> list[blinder.types.Object]:
    if targets is None:
        found = api.list_objects()
        return [obj for obj in found if obj.type == "MESH" and obj.data is not None and not obj.hide_render]
    resolved = api._resolve_objects(targets)
    return [obj for obj in resolved if obj.type == "MESH" and obj.data is not None]


def _domain_count(mesh: blinder.types.Mesh, domain: str) -> int | None:
    if domain == "POINT":
        return len(mesh.vertices)
    if domain == "CORNER":
        return len(mesh.loops)
    if domain == "FACE":
        return len(mesh.polygons)
    if domain == "EDGE":
        return len(mesh.edges)
    return None


def _read_scalar_attribute(attr: blinder.types.Attribute, count: int) -> np.ndarray:
    data_type = str(attr.data_type)
    if data_type == "FLOAT":
        buf = np.zeros(count, dtype=np.float32)
        attr.data.foreach_get("value", buf)
        return buf.astype(np.float64, copy=False)
    if data_type == "INT":
        buf = np.zeros(count, dtype=np.int32)
        attr.data.foreach_get("value", buf)
        return buf.astype(np.float64, copy=False)
    if data_type == "INT8":
        buf = np.zeros(count, dtype=np.int8)
        attr.data.foreach_get("value", buf)
        return buf.astype(np.float64, copy=False)
    if data_type == "BOOLEAN":
        buf = np.zeros(count, dtype=np.bool_)
        attr.data.foreach_get("value", buf)
        return buf.astype(np.float64, copy=False)
    raise ValueError(f"attribute type {data_type!r} is not a colour or scalar")


def _prepare_attribute_shade(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None,
    attribute: str | None,
    attribute_range: Sequence[float] | None,
    attribute_palette: str | None,
) -> _AttributeShade:
    if not isinstance(attribute, str) or not attribute.strip():
        raise ValueError("mode 'attribute' requires 'attribute' (a mesh attribute name)")
    name = attribute.strip()
    palette = _parse_attribute_palette(attribute_palette)
    explicit_range = _parse_attribute_range(attribute_range)
    meshes = _mesh_render_targets(targets)
    if not meshes:
        raise ValueError("mode 'attribute' needs at least one mesh to render")

    present: list[tuple[blinder.types.Object, blinder.types.Attribute]] = []
    missing: list[str] = []
    available: set[str] = set()
    for obj in meshes:
        for attr in obj.data.attributes:
            available.add(str(attr.name))
        found = obj.data.attributes.get(name)
        if found is None:
            missing.append(obj.name)
            continue
        present.append((obj, found))
    if not present:
        raise ValueError(
            f"Attribute {name!r} was not found on any rendered mesh. "
            f"Available attributes: {sorted(available)}"
        )

    kinds: dict[str, str] = {}
    samples: list[np.ndarray] = []
    for obj, attr in present:
        data_type = str(attr.data_type)
        domain = str(attr.domain)
        if domain not in _ATTRIBUTE_DOMAINS:
            raise ValueError(
                f"Attribute {name!r} on {obj.name!r} uses domain {domain!r}. "
                f"The Attribute shader node is used for {sorted(_ATTRIBUTE_DOMAINS)}; "
                "this domain is not read."
            )
        if data_type in _COLOR_ATTRIBUTE_TYPES:
            kind = "color"
        elif data_type in _SCALAR_ATTRIBUTE_TYPES:
            kind = "scalar"
        else:
            raise ValueError(
                f"Attribute {name!r} on {obj.name!r} has type {data_type!r}, "
                "which is not a colour (FLOAT_COLOR, BYTE_COLOR) or a scalar "
                "(FLOAT, INT, INT8, BOOLEAN)"
            )
        kinds[obj.name] = kind
        if kind == "scalar":
            count = _domain_count(obj.data, domain)
            if count is None or count < 1:
                continue
            samples.append(_read_scalar_attribute(attr, count))
    kind_values = set(kinds.values())
    if len(kind_values) != 1:
        detail = ", ".join(f"{obj_name}={kind}" for obj_name, kind in sorted(kinds.items()))
        raise ValueError(f"Attribute {name!r} is not the same type on every mesh: {detail}")
    kind = next(iter(kind_values))
    if kind == "color":
        low, high = 0.0, 1.0
    elif explicit_range is not None:
        low, high = explicit_range
    elif samples:
        stacked = np.concatenate(samples)
        low = float(np.min(stacked))
        high = float(np.max(stacked))
        if not low < high:
            high = low + 1.0
    else:
        low, high = 0.0, 1.0

    colors: dict[str, tuple[float, float, float, float]] = {}
    for obj, _attr in present:
        colors[obj.name] = (0.0, 0.0, 0.0, 1.0)
    for obj_name in missing:
        colors[obj_name] = (1.0, 0.0, 0.0, 1.0)
    return _AttributeShade(name, kind, low, high, palette, tuple(sorted(missing)), colors)


def _camera_space_normal(nt: blinder.types.NodeTree) -> blinder.types.NodeSocket:
    """Geometry normal in camera space, with +Z facing the camera.

    Vector Transform's camera space stores the Cycles convention, which flips
    Z, so a surface facing the camera comes out near (0, 0, -1). Negating Z
    makes that surface (0, 0, 1). ``n * 0.5 + 0.5`` is then about (0.5, 0.5, 1).
    """
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    xform = nt.nodes.new("ShaderNodeVectorTransform")
    xform.vector_type = "NORMAL"
    xform.convert_from = "WORLD"
    xform.convert_to = "CAMERA"
    nt.links.new(geom.outputs["Normal"], xform.inputs["Vector"])
    flip_z = nt.nodes.new("ShaderNodeVectorMath")
    flip_z.operation = "MULTIPLY"
    nt.links.new(xform.outputs["Vector"], flip_z.inputs[0])
    flip_z.inputs[1].default_value = (1.0, 1.0, -1.0)
    return flip_z.outputs["Vector"]


def _emit_surface(nt: blinder.types.NodeTree, out: blinder.types.Node, color: blinder.types.NodeSocket) -> None:
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 1.0
    nt.links.new(color, emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])


def _fill_color_ramp(node: blinder.types.Node, stops: tuple[tuple[float, tuple[float, float, float]], ...]) -> None:
    ramp = node.color_ramp
    ramp.color_mode = "RGB"
    ramp.interpolation = "LINEAR"
    while len(ramp.elements) > len(stops):
        ramp.elements.remove(ramp.elements[-1])
    while len(ramp.elements) < len(stops):
        ramp.elements.new(0.5)
    for elem, (position, rgb) in zip(ramp.elements, stops):
        elem.position = float(position)
        elem.color = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)


def _mix_missing_magenta(nt: blinder.types.NodeTree, color: blinder.types.NodeSocket) -> blinder.types.NodeSocket:
    """Objects painted (1, 0, 0) in ``object.color`` show magenta; others show ``color``.

    The view layer has one override material, so a missing attribute cannot
    pick a second material. The render paints those objects' viewport colour
    red and restores it. Present objects are painted black for the same reason.
    """
    info = nt.nodes.new("ShaderNodeObjectInfo")
    separate = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(info.outputs["Color"], separate.inputs["Color"])
    flag = nt.nodes.new("ShaderNodeMath")
    flag.operation = "GREATER_THAN"
    flag.inputs[1].default_value = 0.5
    nt.links.new(separate.outputs["Red"], flag.inputs[0])
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MIX"
    mix.clamp_factor = True
    present, missing, result = _mix_rgba_sockets(mix)
    nt.links.new(color, present)
    missing.default_value = (1.0, 0.0, 1.0, 1.0)
    nt.links.new(flag.outputs["Value"], mix.inputs["Factor"])
    return result


def _build_matcap_nodes(nt: blinder.types.NodeTree, out: blinder.types.Node) -> None:
    """Soft lit sphere, deterministic, no image and no scene light.

    Camera-space normal ``n``. Facing term ``clamp(n.z, 0, 1)``. Highlight is
    ``max(dot(n, L), 0) ** 16`` with ``L = normalize((0, 0.35, 0.94))``, which
    sits in the camera YZ plane so left and right match. Shade is
    ``0.28 + 0.42 * facing + 0.30 * highlight``, emitted as grey.
    """
    normal = _camera_space_normal(nt)
    separate = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(normal, separate.inputs["Vector"])
    facing_floor = nt.nodes.new("ShaderNodeMath")
    facing_floor.operation = "MAXIMUM"
    facing_floor.inputs[1].default_value = 0.0
    nt.links.new(separate.outputs["Z"], facing_floor.inputs[0])
    facing = nt.nodes.new("ShaderNodeMath")
    facing.operation = "MINIMUM"
    facing.inputs[1].default_value = 1.0
    nt.links.new(facing_floor.outputs["Value"], facing.inputs[0])

    light_y, light_z = 0.35, 0.94
    light_len = math.sqrt(light_y * light_y + light_z * light_z)
    dot = nt.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    nt.links.new(normal, dot.inputs[0])
    dot.inputs[1].default_value = (0.0, light_y / light_len, light_z / light_len)
    ndot = nt.nodes.new("ShaderNodeMath")
    ndot.operation = "MAXIMUM"
    ndot.inputs[1].default_value = 0.0
    nt.links.new(dot.outputs["Value"], ndot.inputs[0])
    highlight = nt.nodes.new("ShaderNodeMath")
    highlight.operation = "POWER"
    highlight.inputs[1].default_value = 16.0
    nt.links.new(ndot.outputs["Value"], highlight.inputs[0])

    body = nt.nodes.new("ShaderNodeMath")
    body.operation = "MULTIPLY_ADD"
    body.inputs[1].default_value = 0.42
    body.inputs[2].default_value = 0.28
    nt.links.new(facing.outputs["Value"], body.inputs[0])
    spec = nt.nodes.new("ShaderNodeMath")
    spec.operation = "MULTIPLY"
    spec.inputs[1].default_value = 0.30
    nt.links.new(highlight.outputs["Value"], spec.inputs[0])
    shade = nt.nodes.new("ShaderNodeMath")
    shade.operation = "ADD"
    nt.links.new(body.outputs["Value"], shade.inputs[0])
    nt.links.new(spec.outputs["Value"], shade.inputs[1])

    color = nt.nodes.new("ShaderNodeCombineColor")
    for channel in ("Red", "Green", "Blue"):
        nt.links.new(shade.outputs["Value"], color.inputs[channel])
    _emit_surface(nt, out, color.outputs["Color"])


def _build_normal_nodes(nt: blinder.types.NodeTree, out: blinder.types.Node) -> None:
    """Emission of ``n * 0.5 + 0.5`` for the camera-space normal ``n``."""
    normal = _camera_space_normal(nt)
    scaled = nt.nodes.new("ShaderNodeVectorMath")
    scaled.operation = "SCALE"
    nt.links.new(normal, scaled.inputs[0])
    scaled.inputs["Scale"].default_value = 0.5
    biased = nt.nodes.new("ShaderNodeVectorMath")
    biased.operation = "ADD"
    nt.links.new(scaled.outputs["Vector"], biased.inputs[0])
    biased.inputs[1].default_value = (0.5, 0.5, 0.5)
    separate = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(biased.outputs["Vector"], separate.inputs["Vector"])
    color = nt.nodes.new("ShaderNodeCombineColor")
    nt.links.new(separate.outputs["X"], color.inputs["Red"])
    nt.links.new(separate.outputs["Y"], color.inputs["Green"])
    nt.links.new(separate.outputs["Z"], color.inputs["Blue"])
    _emit_surface(nt, out, color.outputs["Color"])


def _build_attribute_nodes(nt: blinder.types.NodeTree, out: blinder.types.Node, shade: "_AttributeShade") -> None:
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_type = "GEOMETRY"
    attr.attribute_name = shade.name
    if shade.kind == "color":
        shaded = attr.outputs["Color"]
    else:
        mapped = nt.nodes.new("ShaderNodeMapRange")
        mapped.data_type = "FLOAT"
        mapped.interpolation_type = "LINEAR"
        mapped.clamp = True
        # Float sockets come before the same-named vector sockets.
        mapped.inputs[0].default_value = 0.0
        mapped.inputs[1].default_value = float(shade.low)
        mapped.inputs[2].default_value = float(shade.high)
        mapped.inputs[3].default_value = 0.0
        mapped.inputs[4].default_value = 1.0
        nt.links.new(attr.outputs["Fac"], mapped.inputs[0])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        _fill_color_ramp(ramp, _PALETTE_STOPS[shade.palette])
        nt.links.new(mapped.outputs[0], ramp.inputs["Fac"])
        shaded = ramp.outputs["Color"]
    _emit_surface(nt, out, _mix_missing_magenta(nt, shaded))


# A fixed 1.5 px wire covers every pixel once the median edge is only a few
# pixels long, and the cell reads as solid black. Width is a fraction of that
# edge and never thicker than the old 1.5 px, so a coarse mesh is unchanged.
_WIRE_PX_COARSE = 1.5
_WIRE_EDGE_FRACTION = 0.35
_WIRE_PX_FLOOR = 0.05
_WIRE_EDGE_SAMPLE = 8192


def _build_diagnostic_material(
    mode: str,
    attribute: "_AttributeShade | None" = None,
    normal_image=None,
) -> blinder.types.Material:
    mat = blinder.data.materials.new(name=f"__blinder_diag_{mode}")
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    if mode == "clay":
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
        ao.samples = 8
        ao.inputs["Color"].default_value = (0.72, 0.73, 0.76, 1.0)
        ao.inputs["Distance"].default_value = 0.5
        bsdf.inputs["Roughness"].default_value = 0.65
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.25
        nt.links.new(ao.outputs["Color"], bsdf.inputs["Base Color"])
        if normal_image is not None:
            from .meshtools.normal_transfer import link_normal_map

            link_normal_map(nt, bsdf, normal_image)
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        return mat

    if mode == "face_orientation":
        geom = nt.nodes.new("ShaderNodeNewGeometry")
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        in_a, in_b, res_out = _mix_rgba_sockets(mix)
        # Front-facing = vivid blue; back-facing / inverted = vivid red.
        in_a.default_value = (_srgb_to_linear(0.12), _srgb_to_linear(0.38), _srgb_to_linear(0.96), 1.0)
        in_b.default_value = (_srgb_to_linear(0.96), _srgb_to_linear(0.10), _srgb_to_linear(0.10), 1.0)
        nt.links.new(geom.outputs["Backfacing"], mix.inputs["Factor"])

        # Subtle facing-angle shading (0.65..1.0) preserves 3D form while keeping R vs B unambiguous.
        dot = nt.nodes.new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        nt.links.new(geom.outputs["Normal"], dot.inputs[0])
        nt.links.new(geom.outputs["Incoming"], dot.inputs[1])

        abs_node = nt.nodes.new("ShaderNodeMath")
        abs_node.operation = "ABSOLUTE"
        nt.links.new(dot.outputs["Value"], abs_node.inputs[0])

        mul_add = nt.nodes.new("ShaderNodeMath")
        mul_add.operation = "MULTIPLY_ADD"
        mul_add.inputs[1].default_value = 0.35
        mul_add.inputs[2].default_value = 0.65
        nt.links.new(abs_node.outputs["Value"], mul_add.inputs[0])

        emit = nt.nodes.new("ShaderNodeEmission")
        nt.links.new(res_out, emit.inputs["Color"])
        nt.links.new(mul_add.outputs["Value"], emit.inputs["Strength"])
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        return mat

    if mode == "uv_checker":
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        checker = nt.nodes.new("ShaderNodeTexChecker")
        checker.inputs["Scale"].default_value = 16.0
        checker.inputs["Color1"].default_value = (0.90, 0.90, 0.92, 1.0)
        checker.inputs["Color2"].default_value = (0.10, 0.14, 0.22, 1.0)
        nt.links.new(tex_coord.outputs["UV"], checker.inputs["Vector"])

        emit = nt.nodes.new("ShaderNodeEmission")
        emit.inputs["Strength"].default_value = 1.0
        nt.links.new(checker.outputs["Color"], emit.inputs["Color"])
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        return mat

    if mode == "wireframe":
        wf = nt.nodes.new("ShaderNodeWireframe")
        wf.use_pixel_size = True
        # Coarse-mesh width. Each view replaces this with a width scaled to the
        # median edge, so a dense mesh does not fill the cell solid black.
        wf.inputs["Size"].default_value = _WIRE_PX_COARSE
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        in_a, in_b, res_out = _mix_rgba_sockets(mix)
        in_a.default_value = (0.78, 0.80, 0.83, 1.0)
        in_b.default_value = (0.02, 0.02, 0.03, 1.0)
        nt.links.new(wf.outputs["Factor"], mix.inputs["Factor"])

        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Roughness"].default_value = 0.65
        nt.links.new(res_out, bsdf.inputs["Base Color"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        return mat

    if mode == "object_id":
        obj_info = nt.nodes.new("ShaderNodeObjectInfo")
        emit = nt.nodes.new("ShaderNodeEmission")
        emit.inputs["Strength"].default_value = 1.0
        nt.links.new(obj_info.outputs["Color"], emit.inputs["Color"])
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        return mat

    if mode == "matcap":
        _build_matcap_nodes(nt, out)
        return mat

    if mode == "normal":
        _build_normal_nodes(nt, out)
        return mat

    if mode == "attribute":
        if attribute is None:
            raise ValueError("mode 'attribute' requires 'attribute' (a mesh attribute name)")
        _build_attribute_nodes(nt, out, attribute)
        return mat

    raise ValueError(f"Unsupported diagnostic render mode: {mode!r}")


@contextlib.contextmanager
def _diagnostic_render_override(
    scene: blinder.types.Scene,
    mode: str,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None,
    attribute: _AttributeShade | None = None,
) -> Iterator[list[dict[str, Any]] | None]:
    """Non-destructively apply diagnostic Cycles shader/color/world overrides and restore on exit."""
    import blinder
    if mode == "beauty":
        yield None
        return

    view_layer = blinder.context.view_layer
    if view_layer is None:
        raise RuntimeError("No active view layer available")

    prev_override = view_layer.material_override
    prev_colors: list[tuple[blinder.types.Object, tuple[float, float, float, float]]] = []
    prev_world = scene.world
    temp_world: blinder.types.World | None = None
    normal_image = None
    if mode == "clay":
        from .meshtools.normal_transfer import baked_normal_image

        normal_image = baked_normal_image(targets)
    diag_mat = _build_diagnostic_material(mode, attribute, normal_image)

    neutralize_cm = mode_spec(mode).neutralize_cm
    vs = scene.view_settings
    prev_cm = (
        vs.view_transform,
        vs.look,
        vs.exposure,
        vs.gamma,
        vs.use_curve_mapping,
        getattr(vs, "use_white_balance", False),
    )

    legend: list[dict[str, Any]] | None = None
    try:
        if mode == "object_id":
            if targets is not None:
                mesh_objs = sorted(
                    [o for o in api._resolve_objects(targets) if o.type == "MESH"],
                    key=lambda o: o.name,
                )
            else:
                mesh_objs = sorted(
                    [o for o in api.list_objects() if o.type == "MESH" and not o.hide_render],
                    key=lambda o: o.name,
                )
            legend = []
            for idx, obj in enumerate(mesh_objs):
                prev_colors.append((obj, tuple(float(c) for c in obj.color)))
                sr, sg, sb = _object_id_srgb_color(idx)
                obj.color = (_srgb_to_linear(sr), _srgb_to_linear(sg), _srgb_to_linear(sb), 1.0)
                hex_code = f"#{int(round(sr * 255)):02X}{int(round(sg * 255)):02X}{int(round(sb * 255)):02X}"
                legend.append(
                    {
                        "object": obj.name,
                        "color_rgb": [sr, sg, sb],
                        "color_hex": hex_code,
                    }
                )

            temp_world = blinder.data.worlds.new("__blinder_object_id_world")
            bg = next((n for n in temp_world.node_tree.nodes if n.type == "BACKGROUND"), None)
            if bg is not None:
                bg.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
                bg.inputs["Strength"].default_value = 0.0
            scene.world = temp_world

        if attribute is not None:
            for obj_name, color in attribute.object_colors.items():
                painted = blinder.data.objects.get(obj_name)
                if painted is None:
                    continue
                prev_colors.append((painted, tuple(painted.color)))
                painted.color = color

        if neutralize_cm:
            vs.view_transform = "Standard"
            vs.look = "None"
            vs.exposure = 0.0
            vs.gamma = 1.0
            vs.use_curve_mapping = False
            if hasattr(vs, "use_white_balance"):
                vs.use_white_balance = False

        view_layer.material_override = diag_mat
        yield legend
    finally:
        view_layer.material_override = prev_override
        for obj, orig_col in prev_colors:
            try:
                obj.color = orig_col
            except ReferenceError:
                pass
        if temp_world is not None:
            scene.world = prev_world
            if temp_world.users == 0:
                blinder.data.worlds.remove(temp_world)
        if neutralize_cm:
            # Restore view_transform before look (look depends on active view_transform).
            vs.view_transform = prev_cm[0]
            vs.look = prev_cm[1]
            vs.exposure = prev_cm[2]
            vs.gamma = prev_cm[3]
            vs.use_curve_mapping = prev_cm[4]
            if hasattr(vs, "use_white_balance"):
                vs.use_white_balance = prev_cm[5]
        if diag_mat.users == 0:
            blinder.data.materials.remove(diag_mat)


def _wire_pixel_size(median_edge_m: float, m_per_px: float) -> float:
    """Pixel width of a wireframe line for this view."""
    if (
        not math.isfinite(median_edge_m)
        or median_edge_m <= 0.0
        or not math.isfinite(m_per_px)
        or m_per_px <= 0.0
    ):
        return _WIRE_PX_COARSE
    edge_px = median_edge_m / m_per_px
    return float(min(_WIRE_PX_COARSE, max(_WIRE_PX_FLOOR, _WIRE_EDGE_FRACTION * edge_px)))


def _median_edge_world_m(targets: api.ObjectRef | Iterable[api.ObjectRef] | None) -> float:
    """Median world-space edge length of the meshes being drawn.

    At most ``_WIRE_EDGE_SAMPLE`` edges are measured, strided across the mesh,
    so a multi-million-triangle object does not walk every edge.
    """
    api.sync()
    if targets is not None:
        objs = [obj for obj in api._resolve_objects(targets) if obj.type == "MESH"]
    else:
        objs = [
            obj
            for obj in api.list_objects()
            if obj.type == "MESH" and not obj.hide_render and not _is_lighting_rig_object(obj)
        ]
    samples: list[np.ndarray] = []
    for obj in objs:
        mesh = obj.data
        count = len(mesh.edges)
        if count == 0 or len(mesh.vertices) == 0:
            continue
        step = max(1, count // _WIRE_EDGE_SAMPLE)
        raw = np.empty(count * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", raw)
        edges = raw.reshape(-1, 2)[::step]
        coords = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", coords)
        verts = coords.reshape(-1, 3)
        delta = verts[edges[:, 0]] - verts[edges[:, 1]]
        linear = np.array(obj.matrix_world, dtype=np.float64)[:3, :3]
        samples.append(np.linalg.norm(delta @ linear.T, axis=1))
    if not samples:
        return 0.0
    return float(np.median(np.concatenate(samples)))


def _apply_wire_pixel_size(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None,
    distance: float,
    lens: float,
    width: int,
    height: int,
    m_per_px: float | None = None,
) -> float:
    """Set the override wireframe width from the median edge at this distance."""
    import blinder

    px = _wire_pixel_size(
        _median_edge_world_m(targets),
        m_per_px if m_per_px is not None else _sheet_m_per_px(distance, lens, width, height),
    )
    view_layer = blinder.context.view_layer
    mat = view_layer.material_override if view_layer is not None else None
    tree = mat.node_tree if mat is not None else None
    if tree is not None:
        for node in tree.nodes:
            if node.bl_idname == "ShaderNodeWireframe":
                node.inputs["Size"].default_value = px
                break
    return px


_STILL_FORMATS = {
    "png": ("PNG", "IMAGE", "8", ".png"),
    "jpeg": ("JPEG", "IMAGE", "8", ".jpg"),
    "jpg": ("JPEG", "IMAGE", "8", ".jpg"),
    "exr": ("OPEN_EXR", "IMAGE", "32", ".exr"),
}
_AOV_FLAGS = {
    "depth": "use_pass_z",
    "normal": "use_pass_normal",
    "object_id": "use_pass_object_index",
    "ao": "use_pass_ambient_occlusion",
    "albedo": "use_pass_diffuse_color",
    "cryptomatte": "use_pass_cryptomatte_object",
    "cryptomatte_object": "use_pass_cryptomatte_object",
    "cryptomatte_material": "use_pass_cryptomatte_material",
    "motion": "use_pass_vector",
    "emission": "use_pass_emit",
}
_AOV_ALIASES = {
    "z": "depth",
    "depth": "depth",
    "normal": "normal",
    "normals": "normal",
    "object_id": "object_id",
    "object_index": "object_id",
    "indexob": "object_id",
    "ao": "ao",
    "ambient_occlusion": "ao",
    "albedo": "albedo",
    "diffuse_color": "albedo",
    "diffcol": "albedo",
    "cryptomatte": "cryptomatte",
    "crypto": "cryptomatte",
    "cryptomatte_object": "cryptomatte_object",
    "crypto_object": "cryptomatte_object",
    "cryptomatte_material": "cryptomatte_material",
    "crypto_material": "cryptomatte_material",
    "motion": "motion",
    "motion_vectors": "motion",
    "vector": "motion",
    "speed": "motion",
    "emission": "emission",
    "emit": "emission",
}
_AOV_PASS_NAMES = (
    "depth, normal, object_id, ao, albedo, cryptomatte, cryptomatte_object, "
    "cryptomatte_material, motion, or emission"
)
_VIEW_TRANSFORM_ALIASES = {
    "agx": "AgX",
    "khronos pbr neutral": "Khronos PBR Neutral",
    "khronos_pbr_neutral": "Khronos PBR Neutral",
    "filmic": "Filmic",
    "standard": "Standard",
}


def available_view_transforms(scene: blinder.types.Scene | None = None) -> list[str]:
    """View transform names the current OCIO config accepts."""
    scene = scene or blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    previous = snapshot_color_management(scene)
    names: list[str] = []
    try:
        for name in ("AgX", "Khronos PBR Neutral", "Filmic", "Standard", "Raw", "ACES 1.3", "ACES 2.0"):
            try:
                scene.view_settings.view_transform = name
            except TypeError:
                continue
            if scene.view_settings.view_transform == name and name not in names:
                names.append(name)
    finally:
        restore_color_management(scene, previous)
    return names


def available_looks(scene: blinder.types.Scene | None = None, view_transform: str | None = None) -> list[str]:
    """Look names accepted for ``view_transform``, or for the scene's current transform."""
    scene = scene or blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    vs = scene.view_settings
    prev_view = vs.view_transform
    prev_look = vs.look
    try:
        if view_transform is not None:
            vs.view_transform = view_transform
        looks = ["None"]
        for name in (
            "AgX - Punchy",
            "AgX - Greyscale",
            "AgX - Very High Contrast",
            "AgX - High Contrast",
            "AgX - Medium High Contrast",
            "AgX - Base Contrast",
            "AgX - Medium Low Contrast",
            "AgX - Low Contrast",
            "AgX - Very Low Contrast",
        ):
            try:
                vs.look = name
            except TypeError:
                continue
            if vs.look == name and name not in looks:
                looks.append(name)
        return looks
    finally:
        vs.view_transform = prev_view
        vs.look = prev_look


def _finite_lookdev(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def normalize_color_management(spec: Any, scene: blinder.types.Scene | None = None) -> dict[str, Any] | None:
    """Validate a color-management override. ``None`` leaves the scene unchanged."""
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise ValueError("color_management must be a dict")
    unknown = sorted(set(spec) - {"view_transform", "look", "exposure", "gamma"})
    if unknown:
        raise ValueError(f"unknown color_management fields: {unknown}")
    scene = scene or blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    available = available_view_transforms(scene)
    view_transform = spec.get("view_transform", scene.view_settings.view_transform)
    if not isinstance(view_transform, str) or not view_transform.strip():
        raise ValueError("view_transform must be a non-empty string")
    key = view_transform.strip()
    resolved = _VIEW_TRANSFORM_ALIASES.get(key.lower(), key)
    if resolved not in available:
        raise ValueError(
            f"view_transform {view_transform!r} is not available; supported: {available}"
        )
    looks = available_looks(scene, resolved)
    if "look" in spec:
        look = spec.get("look")
        if look is None:
            look = "None"
        if not isinstance(look, str) or not look.strip():
            raise ValueError("look must be a non-empty string")
        look = look.strip()
    else:
        current_look = str(scene.view_settings.look or "None")
        look = current_look if current_look in looks else "None"
    if look not in looks:
        raise ValueError(f"look {look!r} is not available for {resolved}; supported: {looks}")
    exposure = _finite_lookdev(spec.get("exposure", scene.view_settings.exposure), "exposure")
    gamma = _finite_lookdev(spec.get("gamma", scene.view_settings.gamma), "gamma")
    if gamma <= 0.0:
        raise ValueError("gamma must be > 0")
    return {
        "view_transform": resolved,
        "look": look,
        "exposure": exposure,
        "gamma": gamma,
    }


def set_color_management(
    *,
    view_transform: str | None = None,
    look: str | None = None,
    exposure: float | None = None,
    gamma: float | None = None,
) -> dict[str, Any]:
    """Apply scene color management and return the previous settings."""
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    previous = snapshot_color_management(scene)
    spec = normalize_color_management(
        {
            "view_transform": previous["view_transform"] if view_transform is None else view_transform,
            "look": previous["look"] if look is None else look,
            "exposure": previous["exposure"] if exposure is None else exposure,
            "gamma": previous["gamma"] if gamma is None else gamma,
        },
        scene,
    )
    assert spec is not None
    apply_color_management(scene, spec)
    return previous


def snapshot_color_management(scene: blinder.types.Scene) -> dict[str, Any]:
    vs = scene.view_settings
    return {
        "view_transform": vs.view_transform,
        "look": vs.look,
        "exposure": float(vs.exposure),
        "gamma": float(vs.gamma),
    }


def apply_color_management(scene: blinder.types.Scene, spec: dict[str, Any]) -> None:
    vs = scene.view_settings
    vs.view_transform = spec["view_transform"]
    vs.look = spec["look"]
    vs.exposure = float(spec["exposure"])
    vs.gamma = float(spec["gamma"])


def restore_color_management(scene: blinder.types.Scene, previous: dict[str, Any]) -> None:
    vs = scene.view_settings
    vs.view_transform = previous["view_transform"]
    vs.look = previous["look"]
    vs.exposure = float(previous["exposure"])
    vs.gamma = float(previous["gamma"])


def normalize_bloom(spec: Any) -> dict[str, Any] | None:
    """Validate bloom settings. ``None`` or ``enabled`` false leaves the beauty pass unchanged."""
    if spec is None or spec is False:
        return None
    if spec is True:
        spec = {"enabled": True}
    if not isinstance(spec, dict):
        raise ValueError("bloom must be a dict or a boolean")
    unknown = sorted(set(spec) - {"enabled", "threshold", "intensity", "radius"})
    if unknown:
        raise ValueError(f"unknown bloom fields: {unknown}")
    enabled = spec.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("bloom enabled must be a boolean")
    if not enabled:
        return None
    threshold = _finite_lookdev(spec.get("threshold", 1.0), "bloom threshold")
    intensity = _finite_lookdev(spec.get("intensity", 0.25), "bloom intensity")
    radius = _finite_lookdev(spec.get("radius", 8.0), "bloom radius")
    if threshold < 0.0:
        raise ValueError("bloom threshold must be >= 0")
    if intensity < 0.0:
        raise ValueError("bloom intensity must be >= 0")
    if radius <= 0.0:
        raise ValueError("bloom radius must be > 0")
    return {"enabled": True, "threshold": threshold, "intensity": intensity, "radius": radius}


def normalize_still_format(format: Any, filepath: str | None = None) -> str:
    if format is None or format == "":
        suffix = os.path.splitext(filepath or "")[1].lower()
        if suffix in {".exr"}:
            return "exr"
        if suffix in {".jpg", ".jpeg"}:
            return "jpeg"
        return "png"
    if not isinstance(format, str):
        raise ValueError("format must be png, jpeg, or exr")
    key = format.strip().lower()
    if key not in _STILL_FORMATS:
        raise ValueError("format must be png, jpeg, or exr")
    return "jpeg" if key == "jpg" else key


def normalize_aovs(aovs: Any, passes: Any = None) -> list[str]:
    if aovs is not None and passes is not None and list(aovs) != list(passes):
        raise ValueError("aovs and passes must match when both are set")
    raw = aovs if aovs is not None else passes
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError("aovs must be a non-empty list")
    names: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("each AOV pass name must be a non-empty string")
        key = _AOV_ALIASES.get(item.strip().lower())
        if key is None:
            raise ValueError(f"AOV pass must be {_AOV_PASS_NAMES}")
        if key not in names:
            names.append(key)
    return names


def _box_blur(image: np.ndarray, radius: int) -> np.ndarray:
    if radius < 1:
        return image
    kernel = radius * 2 + 1
    pad = ((radius, radius), (radius, radius)) + ((0, 0),) * (image.ndim - 2)
    padded = np.pad(image, pad, mode="edge")
    summed = np.cumsum(padded, axis=0)
    vertical = summed[kernel - 1 :] - np.concatenate(
        [np.zeros_like(summed[:1]), summed[:-kernel]], axis=0
    )
    summed = np.cumsum(vertical, axis=1)
    horizontal = summed[:, kernel - 1 :] - np.concatenate(
        [np.zeros_like(summed[:, :1]), summed[:, :-kernel]], axis=1
    )
    return horizontal / float(kernel * kernel)


def apply_bloom(linear_rgba: np.ndarray, spec: dict[str, Any]) -> np.ndarray:
    """Add a linear-space bloom halo around pixels brighter than the threshold."""
    rgb = np.array(linear_rgba[..., :3], dtype=np.float32, copy=True)
    luma = rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722
    bright = rgb * (luma > float(spec["threshold"]))[..., None]
    radius = max(1, int(round(float(spec["radius"]))))
    blurred = _box_blur(bright, radius)
    blurred = _box_blur(blurred, max(1, radius // 2))
    out = np.array(linear_rgba, dtype=np.float32, copy=True)
    out[..., :3] = rgb + blurred * float(spec["intensity"])
    return out


_POST_OPS = ("tonemap", "glare", "bloom", "color_balance", "vignette")


def normalize_post(spec: Any) -> list[dict[str, Any]] | None:
    """Validate a declarative post chain. ``None`` leaves the beauty pass unchanged."""
    if spec is None or spec is False:
        return None
    if isinstance(spec, dict):
        spec = [spec]
    if not isinstance(spec, (list, tuple)) or not spec:
        raise ValueError("post must be a non-empty list of ops")
    chain: list[dict[str, Any]] = []
    for index, item in enumerate(spec):
        if not isinstance(item, dict):
            raise ValueError("each post op must be a dict")
        op = item.get("op") or item.get("type")
        if not isinstance(op, str) or op.strip().lower() not in _POST_OPS:
            raise ValueError("post op must be tonemap, glare, bloom, color_balance, or vignette")
        op = op.strip().lower()
        unknown = sorted(set(item) - {"op", "type", "method", "exposure", "threshold", "intensity", "radius",
                                      "lift", "gamma", "gain", "slope", "offset", "power", "amount", "softness"})
        if unknown:
            raise ValueError(f"unknown post fields: {unknown}")
        step: dict[str, Any] = {"op": op}
        if op == "tonemap":
            method = str(item.get("method", "reinhard")).strip().lower()
            if method not in {"reinhard", "aces", "filmic"}:
                raise ValueError("tonemap method must be reinhard, aces, or filmic")
            step["method"] = method
            step["exposure"] = _finite_lookdev(item.get("exposure", 0.0), "tonemap exposure")
        elif op in {"glare", "bloom"}:
            step["threshold"] = _finite_lookdev(item.get("threshold", 1.0), f"{op} threshold")
            step["intensity"] = _finite_lookdev(item.get("intensity", 0.25), f"{op} intensity")
            step["radius"] = _finite_lookdev(item.get("radius", 8.0), f"{op} radius")
            if step["threshold"] < 0.0 or step["intensity"] < 0.0 or step["radius"] <= 0.0:
                raise ValueError(f"{op} threshold/intensity must be >= 0 and radius > 0")
        elif op == "color_balance":
            step["lift"] = _rgb3(item.get("lift", (0.0, 0.0, 0.0)), "lift")
            step["gamma"] = _rgb3(item.get("gamma", (1.0, 1.0, 1.0)), "gamma")
            step["gain"] = _rgb3(item.get("gain", (1.0, 1.0, 1.0)), "gain")
        else:
            step["amount"] = _finite_lookdev(item.get("amount", 0.45), "vignette amount")
            step["softness"] = _finite_lookdev(item.get("softness", 0.65), "vignette softness")
            if not 0.0 <= step["amount"] <= 1.0:
                raise ValueError("vignette amount must be in [0, 1]")
            if step["softness"] <= 0.0:
                raise ValueError("vignette softness must be > 0")
        chain.append(step)
    return chain


def _rgb3(value: Any, name: str) -> list[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = _finite_lookdev(value, name)
        return [number, number, number]
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must be a number or RGB triple")
    return [_finite_lookdev(channel, name) for channel in value]


def apply_post(linear_rgba: np.ndarray, chain: Sequence[dict[str, Any]]) -> np.ndarray:
    """Run a declarative post chain on linear RGBA. Numpy bloom stays the glare kernel."""
    out = np.array(linear_rgba, dtype=np.float32, copy=True)
    for step in chain:
        op = step["op"]
        if op == "tonemap":
            rgb = np.clip(out[..., :3] * (2.0 ** float(step["exposure"])), 0.0, None)
            method = step["method"]
            if method == "reinhard":
                rgb = rgb / (1.0 + rgb)
            elif method == "aces":
                rgb = np.clip((rgb * (2.51 * rgb + 0.03)) / (rgb * (2.43 * rgb + 0.59) + 0.14), 0.0, 1.0)
            else:
                rgb = np.clip(1.0 - np.exp(-rgb), 0.0, 1.0)
            out[..., :3] = rgb
        elif op in {"glare", "bloom"}:
            out = apply_bloom(out, step)
        elif op == "color_balance":
            lift = np.asarray(step["lift"], dtype=np.float32)
            gamma = np.maximum(np.asarray(step["gamma"], dtype=np.float32), 1.0e-4)
            gain = np.asarray(step["gain"], dtype=np.float32)
            rgb = np.clip(out[..., :3] * gain + lift, 0.0, None)
            out[..., :3] = np.power(rgb, 1.0 / gamma)
        else:
            height, width = out.shape[:2]
            yy, xx = np.mgrid[0:height, 0:width]
            nx = (xx + 0.5) / float(width) * 2.0 - 1.0
            ny = (yy + 0.5) / float(height) * 2.0 - 1.0
            radius = np.sqrt(nx * nx + ny * ny)
            fade = np.clip((radius - (1.0 - float(step["softness"]))) / float(step["softness"]), 0.0, 1.0)
            out[..., :3] *= (1.0 - float(step["amount"]) * fade)[..., None]
    return out


_EXR_MAGIC = 20000630
_EXR_MULTI_PART = 0x1000
_EXR_UINT = 0
_EXR_HALF = 1
_EXR_FLOAT = 2
_EXR_PIXEL_SIZE = {_EXR_UINT: 4, _EXR_HALF: 2, _EXR_FLOAT: 4}
_EXR_ZIP_LINES = {2: 16, 3: 16}


def _exr_cstr(data: bytes, offset: int) -> tuple[str, int]:
    end = data.index(b"\x00", offset)
    return data[offset:end].decode("latin1"), end + 1


def _exr_header(data: bytes, offset: int) -> tuple[dict[str, tuple[str, bytes]], int]:
    attrs: dict[str, tuple[str, bytes]] = {}
    while True:
        if data[offset] == 0:
            return attrs, offset + 1
        name, offset = _exr_cstr(data, offset)
        typ, offset = _exr_cstr(data, offset)
        size = struct.unpack_from("<i", data, offset)[0]
        offset += 4
        attrs[name] = (typ, data[offset : offset + size])
        offset += size


def _exr_chlist(raw: bytes) -> list[tuple[str, int]]:
    channels: list[tuple[str, int]] = []
    offset = 0
    while offset < len(raw) and raw[offset] != 0:
        name, offset = _exr_cstr(raw, offset)
        pixel_type = struct.unpack_from("<i", raw, offset)[0]
        offset += 16
        channels.append((name, pixel_type))
    return channels


def _exr_undo_zip(payload: bytes) -> bytes:
    data = np.frombuffer(zlib.decompress(payload), dtype=np.uint8).copy()
    for index in range(1, data.size):
        data[index] = (int(data[index - 1]) + int(data[index]) - 128) & 255
    half = (data.size + 1) // 2
    out = np.empty_like(data)
    out[0::2] = data[:half]
    out[1::2] = data[half:]
    return out.tobytes()


def _exr_chunk_count(header: dict[str, tuple[str, bytes]]) -> int:
    if "chunkCount" in header:
        return struct.unpack("<i", header["chunkCount"][1])[0]
    compression = header["compression"][1][0]
    _xmin, ymin, _xmax, ymax = struct.unpack("<iiii", header["dataWindow"][1])
    height = ymax - ymin + 1
    lines = _EXR_ZIP_LINES.get(compression, 1)
    return (height + lines - 1) // lines


def _exr_channels(path: str) -> dict[str, np.ndarray]:
    """Read scanline OpenEXR channels with the stdlib, including Blender multipart files.

    Packaged releases strip the OpenEXR Python wheel, so lookdev cannot import it.
    """
    with open(path, "rb") as handle:
        data = handle.read()
    magic, version = struct.unpack_from("<II", data, 0)
    if magic != _EXR_MAGIC:
        raise RuntimeError(f"not an OpenEXR file: {path}")
    multipart = bool(version & _EXR_MULTI_PART)
    offset = 8
    headers: list[dict[str, tuple[str, bytes]]] = []
    while True:
        header, offset = _exr_header(data, offset)
        headers.append(header)
        if not multipart:
            break
        if data[offset] == 0:
            offset += 1
            break
    for header in headers:
        offset += 8 * _exr_chunk_count(header)

    chunks_by_part: list[list[tuple[int, bytes]]] = [[] for _ in headers]
    while offset < len(data):
        if multipart:
            part_no = struct.unpack_from("<i", data, offset)[0]
            offset += 4
        else:
            part_no = 0
        y = struct.unpack_from("<i", data, offset)[0]
        offset += 4
        size = struct.unpack_from("<i", data, offset)[0]
        offset += 4
        chunks_by_part[part_no].append((y, data[offset : offset + size]))
        offset += size

    channels_out: dict[str, np.ndarray] = {}
    for header, chunks in zip(headers, chunks_by_part):
        compression = header["compression"][1][0]
        xmin, ymin, xmax, ymax = struct.unpack("<iiii", header["dataWindow"][1])
        width = xmax - xmin + 1
        height = ymax - ymin + 1
        chlist = _exr_chlist(header["channels"][1])
        planes = {name: np.zeros((height, width), dtype=np.float32) for name, _typ in chlist}
        lines_per_chunk = _EXR_ZIP_LINES.get(compression, 1)
        for y, payload in chunks:
            y0 = y - ymin
            nlines = min(lines_per_chunk, height - y0)
            expected = 0
            for _name, pixel_type in chlist:
                expected += width * nlines * _EXR_PIXEL_SIZE[pixel_type]
            if compression == 0 or len(payload) == expected:
                raw = payload
            elif compression in _EXR_ZIP_LINES:
                raw = _exr_undo_zip(payload)
            else:
                raise RuntimeError(f"unsupported EXR compression {compression} in {path}")
            cursor = 0
            for line in range(nlines):
                for name, pixel_type in chlist:
                    nbytes = width * _EXR_PIXEL_SIZE[pixel_type]
                    sample = raw[cursor : cursor + nbytes]
                    cursor += nbytes
                    if pixel_type == _EXR_FLOAT:
                        values = np.frombuffer(sample, dtype="<f4")
                    elif pixel_type == _EXR_HALF:
                        values = np.frombuffer(sample, dtype="<f2").astype(np.float32)
                    elif pixel_type == _EXR_UINT:
                        values = np.frombuffer(sample, dtype="<u4").astype(np.float32)
                    else:
                        raise RuntimeError(f"unsupported EXR pixel type {pixel_type} in {path}")
                    planes[name][y0 + line] = values
        packed: set[str] = set()
        groups: dict[str, dict[str, str]] = {}
        for name, _typ in chlist:
            if "." in name:
                prefix, suffix = name.rsplit(".", 1)
            else:
                prefix, suffix = "", name
            groups.setdefault(prefix, {})[suffix] = name
        for prefix, group in groups.items():
            if {"R", "G", "B", "A"} <= set(group):
                key = prefix if prefix else "RGBA"
                channels_out[key] = np.stack(
                    [planes[group["R"]], planes[group["G"]], planes[group["B"]], planes[group["A"]]],
                    axis=-1,
                )
                packed.update(group[suffix] for suffix in ("R", "G", "B", "A"))
            elif {"R", "G", "B"} <= set(group):
                key = prefix if prefix else "RGB"
                channels_out[key] = np.stack(
                    [planes[group["R"]], planes[group["G"]], planes[group["B"]]],
                    axis=-1,
                )
                packed.update(group[suffix] for suffix in ("R", "G", "B"))
        for name, plane in planes.items():
            if name not in packed:
                channels_out[name] = plane
    return channels_out


def _combined_rgba(channels: dict[str, np.ndarray]) -> np.ndarray:
    for name, pixels in channels.items():
        if name.endswith("Combined") or name.endswith(".Combined"):
            rgba = np.asarray(pixels, dtype=np.float32)
            if rgba.ndim == 3 and rgba.shape[-1] >= 3:
                if rgba.shape[-1] == 3:
                    alpha = np.ones(rgba.shape[:2] + (1,), dtype=np.float32)
                    rgba = np.concatenate([rgba, alpha], axis=-1)
                return rgba
    for name, pixels in channels.items():
        if name in {"RGB", "RGBA"} or name.endswith(".RGBA"):
            rgba = np.asarray(pixels, dtype=np.float32)
            if rgba.ndim == 3:
                if rgba.shape[-1] == 3:
                    alpha = np.ones(rgba.shape[:2] + (1,), dtype=np.float32)
                    rgba = np.concatenate([rgba, alpha], axis=-1)
                return rgba
    raise RuntimeError("render EXR has no Combined pass")


def _pass_array(channels: dict[str, np.ndarray], aov: str) -> np.ndarray:
    if aov == "depth":
        for name, pixels in channels.items():
            if name.endswith("Depth.Z") or name.endswith(".Z"):
                return np.asarray(pixels, dtype=np.float32)
    if aov == "normal":
        axes = []
        for axis in "XYZ":
            match = next((pixels for name, pixels in channels.items() if name.endswith(f"Normal.{axis}")), None)
            if match is None:
                break
            axes.append(np.asarray(match, dtype=np.float32))
        if len(axes) == 3:
            return np.stack(axes, axis=-1)
    if aov == "object_id":
        for name, pixels in channels.items():
            if "Object Index" in name or name.endswith("IndexOB"):
                data = np.asarray(pixels, dtype=np.float32)
                return data[..., 0] if data.ndim == 3 else data
    if aov == "ao":
        for name, pixels in channels.items():
            if name.endswith("Ambient Occlusion"):
                return np.asarray(pixels, dtype=np.float32)
    if aov == "albedo":
        for name, pixels in channels.items():
            if name.endswith("Diffuse Color"):
                return np.asarray(pixels, dtype=np.float32)
    if aov in {"cryptomatte", "cryptomatte_object", "cryptomatte_material"}:
        token = "CryptoMaterial" if aov == "cryptomatte_material" else "CryptoObject"
        packed = _crypto_rgba(channels, token)
        if packed is not None:
            return packed
    if aov == "motion":
        axes = []
        for axis in "XYZW":
            match = next(
                (
                    pixels
                    for name, pixels in channels.items()
                    if name.endswith(f"Vector.{axis}") or name.endswith(f"Speed.{axis}")
                ),
                None,
            )
            if match is None:
                if axis == "W":
                    break
                axes = []
                break
            axes.append(np.asarray(match, dtype=np.float32))
        if len(axes) >= 2:
            if len(axes) == 2:
                zeros = np.zeros_like(axes[0])
                axes.extend([zeros, zeros])
            return np.stack(axes[:4] if len(axes) >= 4 else axes + [np.zeros_like(axes[0])] * (4 - len(axes)), axis=-1)
        for name, pixels in channels.items():
            if "Vector" in name or name.endswith("Speed"):
                data = np.asarray(pixels, dtype=np.float32)
                if data.ndim == 3:
                    return data
    if aov == "emission":
        for name, pixels in channels.items():
            if name.endswith("Emit") or name.endswith("Emission") or name.endswith(".Emission"):
                return np.asarray(pixels, dtype=np.float32)
    raise RuntimeError(f"render EXR is missing the {aov} pass")


def _crypto_rgba(channels: dict[str, np.ndarray], token: str) -> np.ndarray | None:
    ranks: dict[str, dict[str, np.ndarray]] = {}
    for name, pixels in channels.items():
        if token not in name:
            continue
        data = np.asarray(pixels, dtype=np.float32)
        if data.ndim == 3 and data.shape[-1] >= 3:
            return data[..., :4] if data.shape[-1] >= 4 else np.concatenate(
                [data[..., :3], np.ones(data.shape[:2] + (1,), dtype=np.float32)], axis=-1
            )
        suffix = name.rsplit(".", 1)[-1] if "." in name else ""
        ranks.setdefault(name[: -len(suffix) - 1] if suffix else name, {})[suffix.upper()] = data
    for key in sorted(ranks):
        group = ranks[key]
        if {"R", "G", "B"} <= set(group):
            alpha = group.get("A")
            if alpha is None:
                alpha = np.ones_like(group["R"])
            return np.stack([group["R"], group["G"], group["B"], alpha], axis=-1)
        if "R" in group:
            plane = group["R"]
            return np.stack([plane, plane, plane, np.ones_like(plane)], axis=-1)
    return None


def _rgba_from_pass(data: np.ndarray, aov: str) -> np.ndarray:
    if data.ndim == 2:
        plane = data
        if aov == "depth":
            finite = plane[np.isfinite(plane) & (plane < 1.0e9)]
            scale = float(finite.max()) if finite.size else 1.0
            scale = scale if scale > 1.0e-6 else 1.0
            gray = np.clip(plane / scale, 0.0, 1.0)
            gray = np.where(np.isfinite(plane) & (plane < 1.0e9), gray, 0.0)
        elif aov == "object_id":
            gray = np.clip(plane / max(float(np.max(plane)), 1.0), 0.0, 1.0)
        elif aov == "motion":
            gray = np.clip(np.abs(plane) / max(float(np.max(np.abs(plane))), 1.0e-6), 0.0, 1.0)
        else:
            gray = np.clip(plane, 0.0, 1.0)
        rgb = np.repeat(gray[..., None], 3, axis=-1)
    else:
        rgb = np.asarray(data[..., :3], dtype=np.float32)
        if aov == "normal":
            rgb = np.clip(rgb * 0.5 + 0.5, 0.0, 1.0)
        elif aov in {"cryptomatte", "cryptomatte_object", "cryptomatte_material"}:
            hashed = np.abs(np.sin(rgb[..., 0] * 12.9898 + rgb[..., 1] * 78.233) * 43758.5453)
            rgb = np.stack([hashed, np.mod(hashed * 1.7, 1.0), np.mod(hashed * 2.3, 1.0)], axis=-1)
        elif aov == "motion":
            scale = max(float(np.max(np.abs(rgb))), 1.0e-6)
            rgb = np.clip(rgb / scale * 0.5 + 0.5, 0.0, 1.0)
        else:
            rgb = np.clip(rgb, 0.0, 1.0)
    alpha = np.ones(rgb.shape[:2] + (1,), dtype=np.float32)
    return np.concatenate([rgb.astype(np.float32), alpha], axis=-1)


def _exr_rgba(pixels: np.ndarray) -> np.ndarray:
    data = np.ascontiguousarray(pixels, dtype=np.float32)
    if data.ndim == 2:
        rgb = np.repeat(data[..., None], 3, axis=-1)
        alpha = np.ones(data.shape + (1,), dtype=np.float32)
        return np.concatenate([rgb, alpha], axis=-1)
    if data.ndim == 3 and data.shape[-1] == 1:
        return _exr_rgba(data[..., 0])
    if data.ndim == 3 and data.shape[-1] == 3:
        alpha = np.ones(data.shape[:2] + (1,), dtype=np.float32)
        return np.concatenate([data, alpha], axis=-1)
    if data.ndim == 3 and data.shape[-1] >= 4:
        return data[..., :4]
    raise ValueError(f"cannot write EXR pixels with shape {data.shape}")


def _write_exr(path: str, pixels: np.ndarray) -> None:
    """Write a float OpenEXR through Blinder's native image save.

    Packaged releases strip the OpenEXR Python wheel. ``image.save`` keeps
    float values above 1 when the buffer is Linear Rec.709.
    """
    rgba = _exr_rgba(pixels)
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    height, width = int(rgba.shape[0]), int(rgba.shape[1])
    image = blinder.data.images.new(
        "__blinder_lookdev_exr",
        width=width,
        height=height,
        alpha=True,
        float_buffer=True,
    )
    try:
        image.colorspace_settings.name = "Linear Rec.709"
        bottom_up = np.ascontiguousarray(rgba[::-1], dtype=np.float32)
        image.pixels.foreach_set(bottom_up.ravel())
        image.filepath_raw = path
        image.file_format = "OPEN_EXR"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _save_float_image(path: str, rgba_top_down: np.ndarray, *, file_format: str, scene) -> None:
    height, width = int(rgba_top_down.shape[0]), int(rgba_top_down.shape[1])
    image = blinder.data.images.new(
        "__blinder_lookdev",
        width=width,
        height=height,
        alpha=True,
        float_buffer=True,
    )
    try:
        image.colorspace_settings.name = "Linear Rec.709"
        bottom_up = np.ascontiguousarray(rgba_top_down[::-1], dtype=np.float32)
        image.pixels.foreach_set(bottom_up.ravel())
        if file_format == "PNG":
            image.filepath_raw = path
            image.file_format = "PNG"
            image.save()
        else:
            image.save_render(path, scene=scene)
    finally:
        blinder.data.images.remove(image)


def _write_beauty(path: str, rgba_top_down: np.ndarray, still_format: str, scene) -> None:
    file_format, _media, _depth, _suffix = _STILL_FORMATS[still_format]
    if still_format == "exr":
        _write_exr(path, rgba_top_down)
        return
    # save_render uses the scene file format and view transform.
    previous = (
        scene.render.image_settings.media_type,
        scene.render.image_settings.file_format,
        scene.render.image_settings.color_mode,
        scene.render.image_settings.color_depth,
    )
    try:
        scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = file_format
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.image_settings.color_depth = "8"
        _save_float_image(path, rgba_top_down, file_format=file_format, scene=scene)
    finally:
        (
            scene.render.image_settings.media_type,
            scene.render.image_settings.file_format,
            scene.render.image_settings.color_mode,
            scene.render.image_settings.color_depth,
        ) = previous


def _snapshot_passes(view_layer) -> dict[str, bool]:
    flags = []
    for flag in _AOV_FLAGS.values():
        if flag not in flags and hasattr(view_layer, flag):
            flags.append(flag)
    return {flag: bool(getattr(view_layer, flag)) for flag in flags}


def _restore_passes(view_layer, previous: dict[str, bool]) -> None:
    for flag, value in previous.items():
        setattr(view_layer, flag, value)


def _rendered_exr_path(path: str) -> str:
    if os.path.isfile(path):
        return path
    if not path.lower().endswith(".exr") and os.path.isfile(path + ".exr"):
        return path + ".exr"
    raise RuntimeError(f"Render did not write expected EXR: {path}")


def _pass_stats(data: np.ndarray) -> dict[str, Any]:
    finite = data[np.isfinite(data)]
    return {
        "min": float(finite.min()) if finite.size else None,
        "max": float(finite.max()) if finite.size else None,
        "mean": float(finite.mean()) if finite.size else None,
    }


def _render_lookdev_frame(
    scene,
    out_path: str,
    *,
    still_format: str,
    bloom_spec: dict[str, Any] | None,
    aov_names: Sequence[str],
    aov_format: str,
    multilayer_exr: bool | str | None,
    output_dir: str,
    stem: str,
    post_chain: Sequence[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Render a linear EXR, apply bloom and post, and write beauty plus optional AOV files."""
    settings = scene.render.image_settings
    previous = (
        settings.media_type,
        settings.file_format,
        settings.color_mode,
        settings.color_depth,
        scene.render.filepath,
    )
    tmp_dir = tempfile.mkdtemp(prefix="blinder_lookdev_")
    try:
        raw_path = os.path.join(tmp_dir, "linear.exr")
        multilayer = bool(aov_names) or bool(multilayer_exr)
        if multilayer:
            settings.media_type = "MULTI_LAYER_IMAGE"
            settings.file_format = "OPEN_EXR_MULTILAYER"
        else:
            settings.media_type = "IMAGE"
            settings.file_format = "OPEN_EXR"
        settings.color_mode = "RGBA"
        settings.color_depth = "32"
        scene.render.filepath = raw_path
        lookdev_warnings = render_still(write_still=True)
        written = _rendered_exr_path(raw_path)
        channels = _exr_channels(written)
        rgba = _combined_rgba(channels)
        if bloom_spec is not None:
            rgba = apply_bloom(rgba, bloom_spec)
        if post_chain:
            rgba = apply_post(rgba, post_chain)
        _write_beauty(out_path, rgba, still_format, scene)
        if not aov_names and not multilayer_exr:
            return None, lookdev_warnings
        report: dict[str, Any] = {"passes": {}, "files": {}}
        for name in aov_names:
            data = _pass_array(channels, name)
            suffix = ".exr" if aov_format == "exr" else ".png"
            pass_path = os.path.abspath(os.path.join(output_dir, f"{stem}_{name}{suffix}"))
            if aov_format == "exr":
                _write_exr(pass_path, data if data.ndim == 2 else data[..., :3])
            else:
                _save_float_image(pass_path, _rgba_from_pass(data, name), file_format="PNG", scene=scene)
            if not os.path.isfile(pass_path) or os.path.getsize(pass_path) < 16:
                raise RuntimeError(f"AOV pass {name} did not write {pass_path}")
            report["files"][name] = pass_path
            report["passes"][name] = {
                "filepath": pass_path,
                "format": aov_format,
                "width": int(data.shape[1]),
                "height": int(data.shape[0]),
                **_pass_stats(data),
            }
        if multilayer_exr:
            if isinstance(multilayer_exr, str) and multilayer_exr.strip():
                dest = os.path.abspath(multilayer_exr)
            else:
                dest = os.path.abspath(os.path.join(output_dir, f"{stem}_multilayer.exr"))
            parent = os.path.dirname(dest)
            if parent:
                os.makedirs(parent, exist_ok=True)
            shutil.copyfile(written, dest)
            report["multilayer_exr"] = dest
        return report, lookdev_warnings
    finally:
        (
            settings.media_type,
            settings.file_format,
            settings.color_mode,
            settings.color_depth,
            scene.render.filepath,
        ) = previous
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_multiview(
    output_dir: str,
    *,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    views: Sequence[str | dict[str, Any]] = ("front", "right", "back", "left", "top", "iso"),
    resolution: tuple[int, int] = (512, 512),
    samples: int = 32,
    lens: float = 50.0,
    margin: float = 1.18,
    transparent: bool = False,
    auto_light: bool = True,
    background_color: Sequence[float] = (0.08, 0.08, 0.09, 1.0),
    lighting_preset: str | None = None,
    device: str = "AUTO",
    use_denoising: bool | str = "AUTO",
    contact_sheet: bool = True,
    contact_sheet_cols: int = 3,
    prefix: str = "view",
    mode: str = "beauty",
    look_at: Sequence[float] | None = None,
    distance: float | None = None,
    camera: str | None = None,
    check_frame_obstruction: bool = False,
    max_obstructed_fraction: float = 0.05,
    obstruction_grid: int = 8,
    attribute: str | None = None,
    attribute_range: Sequence[float] | None = None,
    attribute_palette: str | None = None,
    dof: dict[str, Any] | None = None,
    motion_blur: bool | None = None,
    shutter: float | None = None,
    sensor_width: float | None = None,
    shift_x: float | None = None,
    shift_y: float | None = None,
    format: str | None = None,
    color_management: dict[str, Any] | None = None,
    bloom: dict[str, Any] | bool | None = None,
    post: Sequence[dict[str, Any]] | dict[str, Any] | None = None,
    aovs: Sequence[str] | None = None,
    passes: Sequence[str] | None = None,
    multilayer_exr: bool | str | None = None,
    aov_format: str = "exr",
    projection: str = "perspective",
    ortho_scale: float | None = None,
) -> dict[str, Any]:
    """Render one or more Cycles diagnostic views cleanly without mutating scene state.

    The camera frames the target bounds unless ``look_at`` and ``distance`` are
    both set, or ``camera`` names an existing camera. ``look_at`` is the point
    the view aims at. ``distance`` is how far the camera sits from that point
    along the view direction. An existing camera is used as-is and is not deleted.

    ``projection`` is ``perspective`` (default) or ``orthographic``. In
    orthographic mode a shared ``ortho_scale`` frames every view; when it is
    omitted the scale is computed from the target bounds and ``margin``.
    ``views`` may include the preset ``front_side_back`` (front, side/right, back).

    An existing ``BlinderLightingRig`` (or any light tagged ``blinder_lighting_rig``) is left
    in place instead of adding the flat fallback studio rig. ``lighting_preset`` temporarily
    builds that preset for the render and removes it before returning.

    ``check_frame_obstruction`` runs the geometric blocker/frustum test for the same
    views before Cycles starts and attaches it as ``frame_obstruction``. The render
    still runs; use ``blinder_check_frame_obstruction`` alone to skip the render.
    """
    import blinder
    if not isinstance(check_frame_obstruction, bool):
        raise ValueError("'check_frame_obstruction' must be a boolean")
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    if not views:
        raise ValueError("views must contain at least one viewpoint")
    views = _expand_multiview_specs(views)
    if not views:
        raise ValueError("views must contain at least one viewpoint")
    projection_key = _normalize_projection(projection)
    ortho_scale_value = _normalize_ortho_scale(ortho_scale)
    orthographic = projection_key == "orthographic"
    mode_key = str(mode).strip().lower()
    if mode_key not in RENDER_MODES:
        raise ValueError(f"Unknown render mode {mode!r}; supported modes: {list(RENDER_MODES)}")
    _reject_attribute_params(mode_key, attribute, attribute_range, attribute_palette)
    dof_spec = _normalize_dof(dof)
    blur_spec = _normalize_motion_blur(motion_blur, shutter)
    still_format = normalize_still_format(format)
    cm_spec = normalize_color_management(color_management, scene)
    bloom_spec = normalize_bloom(bloom)
    post_chain = normalize_post(post)
    aov_names = normalize_aovs(aovs, passes)
    if aov_format not in ("exr", "png"):
        raise ValueError("aov_format must be exr or png")
    if multilayer_exr not in (None, False, True) and not isinstance(multilayer_exr, str):
        raise ValueError("multilayer_exr must be a boolean or a file path")
    if (cm_spec is not None or bloom_spec is not None or post_chain is not None or aov_names or still_format != "png") and mode_key != "beauty":
        raise ValueError("color_management, bloom, post, aovs, and format apply to mode='beauty'")
    lookdev = bool(bloom_spec is not None or post_chain is not None or aov_names or still_format != "png" or multilayer_exr)
    sensor_width = _optional_positive(sensor_width, "sensor_width")
    shift_x = _optional_finite(shift_x, "shift_x")
    shift_y = _optional_finite(shift_y, "shift_y")
    attribute_shade = (
        _prepare_attribute_shade(targets, attribute, attribute_range, attribute_palette)
        if mode_key == "attribute"
        else None
    )

    os.makedirs(output_dir, exist_ok=True)
    started = time.monotonic()
    obstruction_report: dict[str, Any] | None = None
    if check_frame_obstruction:
        obstruction_report = _check_frame_obstruction(
            targets,
            views=None if camera is not None else views,
            camera=camera,
            look_at=look_at,
            distance=distance,
            grid=obstruction_grid,
            max_obstructed_fraction=max_obstructed_fraction,
            resolution=resolution,
            lens=lens,
            margin=margin,
        )

    aim, fixed_distance = _fixed_camera_pose(look_at, distance)
    if camera is not None and (aim is not None or fixed_distance is not None):
        raise ValueError("camera cannot be combined with look_at or distance")
    user_camera = None
    if camera is not None:
        if not isinstance(camera, str) or not camera.strip():
            raise ValueError("'camera' must be a camera object name")
        user_camera = api.get_object(camera)
        if user_camera.type != "CAMERA":
            raise TypeError(f"{user_camera.name!r} is {user_camera.type}, expected CAMERA")

    corners, bounds = _collect_target_corners(targets)
    center = Vector(bounds["center"])
    dims = Vector(bounds["dimensions"])
    radius = max(dims.length * 0.5, 0.5)

    # Snapshot all scene render settings we will temporarily modify.
    prev_state = {
        "engine": scene.render.engine,
        "camera": scene.camera,
        "res_x": scene.render.resolution_x,
        "res_y": scene.render.resolution_y,
        "res_pct": scene.render.resolution_percentage,
        "pixel_aspect_x": scene.render.pixel_aspect_x,
        "pixel_aspect_y": scene.render.pixel_aspect_y,
        "use_sequencer": scene.render.use_sequencer,
        "use_compositing": scene.render.use_compositing,
        "filepath": scene.render.filepath,
        "film_transparent": scene.render.film_transparent,
        "file_format": scene.render.image_settings.file_format,
        "media_type": scene.render.image_settings.media_type,
        "color_mode": scene.render.image_settings.color_mode,
        "color_depth": scene.render.image_settings.color_depth,
        "color_management": snapshot_color_management(scene),
        "passes": _snapshot_passes(blinder.context.view_layer) if blinder.context.view_layer is not None else None,
        "pass_indices": [],
        "samples": scene.cycles.samples if hasattr(scene, "cycles") else None,
        "device": scene.cycles.device if hasattr(scene, "cycles") else None,
        "use_denoising": scene.cycles.use_denoising if hasattr(scene, "cycles") else None,
        "use_adaptive_sampling": scene.cycles.use_adaptive_sampling if hasattr(scene, "cycles") else None,
        "cycles_prefs": _snapshot_cycles_prefs(),
        "use_motion_blur": bool(scene.render.use_motion_blur),
        "motion_blur_shutter": float(scene.render.motion_blur_shutter),
        "camera_optics": None,
    }

    safe_prefix = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(prefix)) or "view"

    temp_objs: list[blinder.types.Object] = []
    prev_world = scene.world
    temp_world: blinder.types.World | None = None
    cam_obj: blinder.types.Object | None = None
    owns_camera = False
    temp_preset = False
    hidden_rig: list[str] = []

    try:
        device_report = configure_render(
            device=device,
            samples=samples,
            resolution=resolution,
            transparent=transparent,
            use_denoising=False if mode_key in _NO_DENOISE_MODES else use_denoising,
            file_format="PNG",
            color_mode="RGBA" if transparent else "RGB",
            color_depth="8",
        )
        scene.render.pixel_aspect_x = 1.0
        scene.render.pixel_aspect_y = 1.0
        scene.render.use_sequencer = False
        scene.render.use_compositing = False
        if cm_spec is not None:
            apply_color_management(scene, cm_spec)
        view_layer = blinder.context.view_layer
        if aov_names:
            if view_layer is None:
                raise RuntimeError("No active view layer available")
            for name in aov_names:
                flag = _AOV_FLAGS[name]
                if not hasattr(view_layer, flag):
                    raise ValueError(f"AOV pass {name} is not available on this view layer")
                setattr(view_layer, flag, True)
            if "object_id" in aov_names:
                meshes = [
                    obj
                    for obj in api.list_objects()
                    if obj.type == "MESH" and not obj.hide_render
                ]
                meshes.sort(key=lambda obj: obj.name)
                for index, obj in enumerate(meshes, start=1):
                    prev_state["pass_indices"].append((obj, int(obj.pass_index)))
                    obj.pass_index = index

        from . import lighting as lighting_mod

        if lighting_preset and mode_key not in _SKIP_STUDIO_LIGHT:
            if not isinstance(lighting_preset, str) or not lighting_preset.strip():
                raise ValueError("'lighting_preset' must be a preset name or None")
            for obj in list(blinder.data.objects):
                if obj.get("blinder_lighting_rig") and not obj.hide_render:
                    obj.hide_render = True
                    hidden_rig.append(obj.name)
            temp_preset = True
            lighting_mod.setup_lighting(
                lighting_preset.strip(),
                targets=targets,
                collection_name="__blinder_render_lighting",
                replace=True,
            )
        elif auto_light and mode_key not in _SKIP_STUDIO_LIGHT and not lighting_mod.scene_has_lighting_rig(scene):
            temp_objs, prev_world, temp_world = _create_studio_rig(
                scene, center, radius, background_color
            )

        owns_camera = user_camera is None
        if user_camera is not None:
            cam_obj = user_camera
            cam_data = user_camera.data
        else:
            cam_data = blinder.data.cameras.new("__blinder_diag_cam_data")
            cam_data.lens = float(lens)
            cam_data.clip_start = max(radius * 0.002, 0.01)
            far = radius * 200.0
            if fixed_distance is not None:
                far = max(far, fixed_distance * 4.0)
            cam_data.clip_end = max(far, 1000.0)
            cam_obj = blinder.data.objects.new("__blinder_diag_cam", cam_data)
            scene.collection.objects.link(cam_obj)
        scene.camera = cam_obj
        if user_camera is not None:
            prev_state["camera_optics"] = _snapshot_camera_optics(cam_data)
        if sensor_width is not None:
            cam_data.sensor_width = float(sensor_width)
        if shift_x is not None:
            cam_data.shift_x = float(shift_x)
        if shift_y is not None:
            cam_data.shift_y = float(shift_y)
        if blur_spec is not None:
            scene.render.use_motion_blur = blur_spec[0]
            scene.render.motion_blur_shutter = blur_spec[1]

        w, h = int(resolution[0]), int(resolution[1])
        rendered_views: list[dict[str, Any]] = []
        image_paths: list[str] = []
        shader_warnings: list[str] = []
        shared_ortho_scale: float | None = None
        if owns_camera:
            cam_data.type = "ORTHO" if orthographic else "PERSP"
            if orthographic:
                if ortho_scale_value is not None:
                    shared_ortho_scale = ortho_scale_value
                else:
                    aim_point = aim if aim is not None else center
                    sensor_fit = str(getattr(cam_data, "sensor_fit", "AUTO") or "AUTO")
                    needed = 0.0
                    for spec in views:
                        _vname, az, el = _resolve_view_spec(spec)
                        needed = max(
                            needed,
                            _compute_ortho_scale(
                                corners,
                                aim_point,
                                azimuth_deg=az,
                                elevation_deg=el,
                                width=w,
                                height=h,
                                margin=float(margin),
                                sensor_fit=sensor_fit,
                            ),
                        )
                    shared_ortho_scale = needed
                cam_data.ortho_scale = float(shared_ortho_scale)

        with _diagnostic_render_override(scene, mode_key, targets, attribute_shade) as legend:
            for idx, spec in enumerate(views):
                vname, az, el = _resolve_view_spec(spec)
                if owns_camera:
                    cam_loc, cam_euler, dist = _compute_camera_pose(
                        corners,
                        center,
                        azimuth_deg=az,
                        elevation_deg=el,
                        lens=float(cam_data.lens),
                        sensor_width=float(cam_data.sensor_width),
                        width=w,
                        height=h,
                        margin=float(margin),
                        look_at=aim,
                        distance=fixed_distance,
                    )
                    cam_obj.location = cam_loc
                    cam_obj.rotation_euler = cam_euler
                else:
                    cam_loc = Vector(cam_obj.location)
                    dist = (cam_loc - (aim if aim is not None else center)).length
                if mode_key == "wireframe":
                    wire_m_per_px = None
                    if orthographic and shared_ortho_scale is not None:
                        wire_m_per_px = _ortho_scale_m_per_px(
                            float(shared_ortho_scale),
                            w,
                            h,
                            str(getattr(cam_data, "sensor_fit", "AUTO") or "AUTO"),
                        )
                    _apply_wire_pixel_size(
                        targets, float(dist), float(cam_data.lens), w, h, m_per_px=wire_m_per_px,
                    )
                _apply_dof(cam_obj, dof_spec)
                lighting_mod.orient_cyclorama_to_camera(az)

                safe_name = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in vname)
                suffix = _STILL_FORMATS[still_format][3] if lookdev else ".png"
                filename = f"{safe_prefix}_{idx:02d}_{safe_name}{suffix}"
                out_path = os.path.abspath(os.path.join(output_dir, filename))
                pass_report = None
                if lookdev:
                    pass_report, frame_warnings = _render_lookdev_frame(
                        scene,
                        out_path,
                        still_format=still_format,
                        bloom_spec=bloom_spec,
                        post_chain=post_chain,
                        aov_names=aov_names,
                        aov_format=aov_format,
                        multilayer_exr=multilayer_exr,
                        output_dir=output_dir,
                        stem=f"{safe_prefix}_{idx:02d}_{safe_name}",
                    )
                else:
                    scene.render.filepath = out_path
                    frame_warnings = render_still(write_still=True)
                for warning in frame_warnings:
                    if warning not in shader_warnings:
                        shader_warnings.append(warning)

                if not os.path.isfile(out_path):
                    raise RuntimeError(f"Render did not write expected output file: {out_path}")
                image_paths.append(out_path)
                view_record = {
                    "name": vname,
                    "azimuth_deg": az,
                    "elevation_deg": el,
                    "filepath": out_path,
                    "camera_location": [round(float(v), 6) for v in cam_loc],
                    "target_center": bounds["center"],
                    "look_at": [round(float(v), 6) for v in aim] if aim is not None else None,
                    "framed": owns_camera and aim is None,
                    "distance": round(float(dist), 6),
                    "width": w,
                    "height": h,
                    "bytes": os.path.getsize(out_path),
                    "format": still_format,
                }
                if orthographic and owns_camera and shared_ortho_scale is not None:
                    view_record["ortho"] = True
                    view_record["scale_m_per_px"] = round(
                        _ortho_scale_m_per_px(
                            float(shared_ortho_scale),
                            w,
                            h,
                            str(getattr(cam_data, "sensor_fit", "AUTO") or "AUTO"),
                        ),
                        9,
                    )
                if pass_report is not None:
                    view_record["aovs"] = pass_report
                rendered_views.append(view_record)

        sheet_path: str | None = None
        if contact_sheet and len(image_paths) > 1:
            sheet_file = os.path.abspath(os.path.join(output_dir, f"{safe_prefix}_contact_sheet.png"))
            sheet_path = _build_contact_sheet(
                image_paths,
                sheet_file,
                cols=contact_sheet_cols,
            )

        duration_ms = round((time.monotonic() - started) * 1000.0, 3)
        res_payload: dict[str, Any] = {
            "mode": mode_key,
            "device": device_report,
            "bounds_world": bounds,
            "views": rendered_views,
            "contact_sheet": sheet_path,
            "duration_ms": duration_ms,
        }
        if legend is not None:
            res_payload["object_id_legend"] = legend
        if attribute_shade is not None:
            res_payload["attribute_missing"] = list(attribute_shade.missing)
        if obstruction_report is not None:
            res_payload["frame_obstruction"] = obstruction_report
        if shader_warnings:
            res_payload["warnings"] = list(shader_warnings)
        if cm_spec is not None:
            res_payload["color_management"] = dict(cm_spec)
        if bloom_spec is not None:
            res_payload["bloom"] = dict(bloom_spec)
        if post_chain is not None:
            res_payload["post"] = [dict(step) for step in post_chain]
        res_payload["format"] = still_format
        return res_payload
    finally:
        # Camera teardown, temporary preset removal, and render-state restore are
        # independent: a failure in one must not skip unhiding the caller's rig
        # or putting the previous world back.
        try:
            scene.camera = prev_state["camera"]
            if user_camera is not None and prev_state.get("camera_optics") is not None:
                try:
                    _restore_camera_optics(user_camera.data, prev_state["camera_optics"])
                except ReferenceError:
                    pass
            if owns_camera and cam_obj is not None:
                api.delete(cam_obj, purge_data=True)
            if temp_objs:
                api.delete(temp_objs, purge_data=True)
        finally:
            try:
                if temp_preset:
                    from . import lighting as lighting_mod

                    try:
                        lighting_mod.clear_lighting(
                            collection_name="__blinder_render_lighting",
                            reset_world=True,
                        )
                    except Exception:
                        pass
            finally:
                for name in hidden_rig:
                    hidden = blinder.data.objects.get(name)
                    if hidden is not None:
                        try:
                            hidden.hide_render = False
                        except ReferenceError:
                            pass
                try:
                    if prev_world is None or prev_world.name in blinder.data.worlds:
                        scene.world = prev_world
                except ReferenceError:
                    scene.world = None
                if temp_world is not None:
                    try:
                        if temp_world.users == 0:
                            blinder.data.worlds.remove(temp_world)
                    except ReferenceError:
                        pass

        scene.render.engine = prev_state["engine"]
        scene.render.resolution_x = prev_state["res_x"]
        scene.render.resolution_y = prev_state["res_y"]
        scene.render.resolution_percentage = prev_state["res_pct"]
        scene.render.pixel_aspect_x = prev_state["pixel_aspect_x"]
        scene.render.pixel_aspect_y = prev_state["pixel_aspect_y"]
        scene.render.use_sequencer = prev_state["use_sequencer"]
        scene.render.use_compositing = prev_state["use_compositing"]
        scene.render.filepath = prev_state["filepath"]
        scene.render.film_transparent = prev_state["film_transparent"]
        scene.render.use_motion_blur = prev_state["use_motion_blur"]
        scene.render.motion_blur_shutter = prev_state["motion_blur_shutter"]
        scene.render.image_settings.media_type = prev_state["media_type"]
        scene.render.image_settings.file_format = prev_state["file_format"]
        scene.render.image_settings.color_mode = prev_state["color_mode"]
        scene.render.image_settings.color_depth = prev_state["color_depth"]
        restore_color_management(scene, prev_state["color_management"])
        if prev_state["passes"] is not None and blinder.context.view_layer is not None:
            _restore_passes(blinder.context.view_layer, prev_state["passes"])
        for obj, pass_index in prev_state["pass_indices"]:
            try:
                obj.pass_index = pass_index
            except ReferenceError:
                pass
        if hasattr(scene, "cycles") and prev_state["samples"] is not None:
            scene.cycles.samples = prev_state["samples"]
            scene.cycles.device = prev_state["device"]
            scene.cycles.use_denoising = prev_state["use_denoising"]
            scene.cycles.use_adaptive_sampling = prev_state["use_adaptive_sampling"]
        _restore_cycles_prefs(prev_state["cycles_prefs"])


# Registered reference images, keyed by (object name, named view).
_REFERENCES: dict[tuple[str, str], dict[str, Any]] = {}


def clear_references() -> None:
    """Drop every registered reference image."""
    _REFERENCES.clear()


def _load_rgba(path: str, *, linear: bool = False) -> np.ndarray:
    """Read bottom-up RGBA. Byte image pixels are encoded, not scene-linear."""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(abs_path)
    image = blinder.data.images.load(abs_path, check_existing=False)
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1:
            raise ValueError(f"{abs_path} has no pixels")
        if len(image.pixels) != width * height * 4:
            raise ValueError(f"{abs_path} is not an RGBA image ({width}x{height})")
        # Avoid materializing a Python float for every channel of every
        # reference. RNA's native pixel buffer is single precision.
        pixels = np.empty((height, width, 4), dtype=np.float32)
        image.pixels.foreach_get(pixels.ravel())
        if linear and not image.is_float:
            if image.colorspace_settings.name != "sRGB":
                raise ValueError(f"Expected an sRGB byte image or linear float buffer: {abs_path}")
            rgb = pixels[..., :3]
            rgb[:] = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
        return pixels.astype(np.float64)
    finally:
        blinder.data.images.remove(image)


def _silhouette(rgba: np.ndarray) -> np.ndarray:
    """Foreground mask. Cutouts use alpha. Opaque images use distance from the border color."""
    from .reference_fit import _silhouette as backdrop_silhouette

    return backdrop_silhouette(rgba)


def register_reference(object_name: str, *, view: str, filepath: str) -> dict[str, Any]:
    """Remember a reference image for one object and named view."""
    if not isinstance(object_name, str) or not object_name.strip():
        raise ValueError("'object' must be a non-empty string")
    if not isinstance(view, str) or not view.strip():
        raise ValueError("'view' must be a non-empty string")
    view_name = view.strip().lower()
    if view_name not in NAMED_VIEWS:
        raise ValueError(f"Unknown view {view!r}; supported views: {sorted(NAMED_VIEWS)}")
    rgba = _load_rgba(filepath)
    height, width = int(rgba.shape[0]), int(rgba.shape[1])
    record = {
        "object": object_name,
        "view": view_name,
        "filepath": os.path.abspath(filepath),
        "width": width,
        "height": height,
    }
    _REFERENCES[(object_name, view_name)] = record
    return dict(record)


def compare_to_reference(render_path: str, *, object_name: str, view: str) -> dict[str, Any]:
    """Silhouette intersection-over-union of a render against the registered reference.

    The two masks are aligned by a uniform scale and a translation (foreground
    centroid and RMS radius) before the overlap is counted. A 2048x1536
    reference is not stretched into a 768x768 render.
    """
    from .reference_fit import _fit_moments, _warp_candidate

    view_name = view.strip().lower()
    key = (object_name, view_name)
    if key not in _REFERENCES:
        raise KeyError(f"No reference registered for object {object_name!r} view {view_name!r}")
    reference = _REFERENCES[key]
    rendered = _load_rgba(render_path)
    target = _load_rgba(reference["filepath"])
    render_mask = _silhouette(rendered)
    reference_mask = _silhouette(target)
    try:
        scale, translation = _fit_moments(reference_mask, render_mask)
    except ValueError as exc:
        raise ValueError(f"silhouette comparison could not be framed: {exc}") from exc
    if not math.isfinite(scale) or scale <= 1e-6 or scale > 1e6 or not np.isfinite(translation).all():
        raise ValueError(f"silhouette framing scale {scale} is not usable")
    _warped_rgb, warped_mask = _warp_candidate(
        rendered[:, :, :3],
        render_mask,
        float(scale),
        translation,
        reference_mask.shape[:2],
    )
    intersection = int(np.count_nonzero(reference_mask & warped_mask))
    union = int(np.count_nonzero(reference_mask | warped_mask))
    iou = 1.0 if union == 0 else intersection / union
    return {
        "object": object_name,
        "view": view_name,
        "reference": reference["filepath"],
        "silhouette_iou": iou,
        "intersection": intersection,
        "union": union,
        "render_pixels": int(np.count_nonzero(render_mask)),
        "reference_pixels": int(np.count_nonzero(reference_mask)),
        "fit": {
            "model": "scale_translation",
            "source": "mask_moments",
            "scale": float(scale),
            "translation": [float(translation[0]), float(translation[1])],
        },
    }


def render_view(
    filepath: str,
    *,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    view: str = "iso",
    azimuth_deg: float | None = None,
    elevation_deg: float | None = None,
    resolution: tuple[int, int] = (512, 512),
    samples: int = 32,
    lens: float = 50.0,
    margin: float = 1.18,
    transparent: bool = False,
    auto_light: bool = True,
    background_color: Sequence[float] = (0.08, 0.08, 0.09, 1.0),
    lighting_preset: str | None = None,
    device: str = "AUTO",
    use_denoising: bool | str = "AUTO",
    mode: str = "beauty",
    compare_to: str | None = None,
    look_at: Sequence[float] | None = None,
    distance: float | None = None,
    camera: str | None = None,
    attribute: str | None = None,
    attribute_range: Sequence[float] | None = None,
    attribute_palette: str | None = None,
    dof: dict[str, Any] | None = None,
    motion_blur: bool | None = None,
    shutter: float | None = None,
    sensor_width: float | None = None,
    shift_x: float | None = None,
    shift_y: float | None = None,
    format: str | None = None,
    color_management: dict[str, Any] | None = None,
    bloom: dict[str, Any] | bool | None = None,
    post: Sequence[dict[str, Any]] | dict[str, Any] | None = None,
    aovs: Sequence[str] | None = None,
    passes: Sequence[str] | None = None,
    multilayer_exr: bool | str | None = None,
    aov_format: str = "exr",
    projection: str = "perspective",
    ortho_scale: float | None = None,
) -> dict[str, Any]:
    """Render a single diagnostic still directly to `filepath`.

    The camera frames the targets unless ``look_at`` and ``distance`` are both
    set, or ``camera`` names an existing camera. ``format`` is ``png``,
    ``jpeg``, or ``exr``. Color management, bloom, post, and AOV passes apply to
    beauty renders and are restored afterwards. ``projection`` and
    ``ortho_scale`` match ``render_multiview``.
    """
    abs_path = os.path.abspath(filepath)
    out_dir = os.path.dirname(abs_path) or "."
    still_format = normalize_still_format(format, abs_path)
    vname, az, el = _resolve_view_spec(view, azimuth_deg=azimuth_deg, elevation_deg=elevation_deg)
    tmp_prefix = f"__blinder_single_{os.getpid()}"
    rendered_tmp: str | None = None
    moved_aovs: list[tuple[str, str]] = []
    try:
        res = render_multiview(
            out_dir,
            targets=targets,
            views=[{"name": vname, "azimuth_deg": az, "elevation_deg": el}],
            resolution=resolution,
            samples=samples,
            lens=lens,
            margin=margin,
            transparent=transparent,
            auto_light=auto_light,
            background_color=background_color,
            lighting_preset=lighting_preset,
            device=device,
            use_denoising=use_denoising,
            contact_sheet=False,
            prefix=tmp_prefix,
            mode=mode,
            look_at=look_at,
            distance=distance,
            camera=camera,
            attribute=attribute,
            attribute_range=attribute_range,
            attribute_palette=attribute_palette,
            dof=dof,
            motion_blur=motion_blur,
            shutter=shutter,
            sensor_width=sensor_width,
            shift_x=shift_x,
            shift_y=shift_y,
            format=still_format,
            color_management=color_management,
            bloom=bloom,
            post=post,
            aovs=aovs,
            passes=passes,
            multilayer_exr=multilayer_exr,
            aov_format=aov_format,
            projection=projection,
            ortho_scale=ortho_scale,
        )
        rendered = res["views"][0]
        rendered_tmp = rendered["filepath"]
        os.replace(rendered_tmp, abs_path)
        rendered_tmp = None
        aov_report = rendered.get("aovs")
        if isinstance(aov_report, dict):
            stem = os.path.splitext(abs_path)[0]
            files = dict(aov_report.get("files") or {})
            for name, src in files.items():
                suffix = os.path.splitext(src)[1] or (".exr" if aov_format == "exr" else ".png")
                dest = f"{stem}_{name}{suffix}"
                if os.path.abspath(src) != os.path.abspath(dest):
                    os.replace(src, dest)
                    moved_aovs.append((src, dest))
                files[name] = dest
                if name in aov_report.get("passes", {}):
                    aov_report["passes"][name]["filepath"] = dest
            aov_report["files"] = files
            multi = aov_report.get("multilayer_exr")
            if isinstance(multi, str) and multilayer_exr is True:
                dest = f"{stem}_multilayer.exr"
                if os.path.abspath(multi) != os.path.abspath(dest):
                    os.replace(multi, dest)
                aov_report["multilayer_exr"] = dest
            rendered["aovs"] = aov_report
    finally:
        if rendered_tmp is not None and os.path.exists(rendered_tmp):
            try:
                os.unlink(rendered_tmp)
            except OSError:
                pass
    rendered["filepath"] = abs_path
    rendered["bytes"] = os.path.getsize(abs_path)
    out: dict[str, Any] = {
        "mode": res["mode"],
        "device": res["device"],
        "bounds_world": res["bounds_world"],
        "view": rendered,
        "duration_ms": res["duration_ms"],
        "format": still_format,
    }
    if "color_management" in res:
        out["color_management"] = res["color_management"]
    if "bloom" in res:
        out["bloom"] = res["bloom"]
    if "post" in res:
        out["post"] = res["post"]
    if isinstance(rendered.get("aovs"), dict):
        out["aovs"] = rendered["aovs"]
    if "object_id_legend" in res:
        out["object_id_legend"] = res["object_id_legend"]
    if "attribute_missing" in res:
        out["attribute_missing"] = res["attribute_missing"]
    if res.get("warnings"):
        out["warnings"] = list(res["warnings"])
    if compare_to is not None:
        if not isinstance(compare_to, str) or not compare_to.strip():
            raise ValueError("'compare_to' must be the object name of a registered reference")
        out["comparison"] = compare_to_reference(abs_path, object_name=compare_to, view=vname)
    return out


def _frustum_half_tan(
    lens: float,
    sensor_width: float,
    sensor_height: float,
    sensor_fit: str,
    width: int,
    height: int,
) -> tuple[float, float]:
    aspect = float(width) / float(height)
    fit = str(sensor_fit or "AUTO").upper()
    if fit == "VERTICAL" or (fit == "AUTO" and aspect < 1.0):
        tan_hy = (float(sensor_height) * 0.5) / float(lens)
        tan_hx = tan_hy * aspect
    else:
        tan_hx = (float(sensor_width) * 0.5) / float(lens)
        tan_hy = tan_hx / aspect
    if tan_hx <= 1e-8 or tan_hy <= 1e-8:
        raise ValueError("camera frustum is degenerate; check lens and sensor size")
    return tan_hx, tan_hy


def _as_vec3(value: Sequence[float], label: str) -> Vector:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 3:
        raise ValueError(f"{label} must be [x, y, z]")
    vec = Vector((float(value[0]), float(value[1]), float(value[2])))
    if not all(math.isfinite(float(component)) for component in vec):
        raise ValueError(f"{label} must be finite")
    return vec


def _round_vec(vec: Vector) -> list[float]:
    return [round(float(vec.x), 6), round(float(vec.y), 6), round(float(vec.z), 6)]


def _canonical_view_name(name: str) -> str:
    key = str(name).strip().lower()
    return _VIEW_ALIASES.get(key, key)


def _obstruction_target_trees(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None,
    *,
    evaluated: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    from .spatial import _build_world_mesh_bvh

    if targets is None:
        roots = [
            obj
            for obj in api.list_objects()
            if obj.type == "MESH" and obj.data is not None and not obj.hide_render
        ]
    else:
        roots = api._resolve_objects(targets)
        if not roots:
            raise ValueError("targets must not be empty; pass targets=None to check every visible mesh")
    target_names: set[str] = set()
    stack = list(roots)
    while stack:
        obj = stack.pop()
        if obj.name in target_names:
            continue
        target_names.add(obj.name)
        stack.extend(list(obj.children))

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    target_infos: list[dict[str, Any]] = []
    other_infos: list[dict[str, Any]] = []
    for obj in api.list_objects():
        if obj.type != "MESH" or obj.data is None:
            continue
        is_target = obj.name in target_names
        if not is_target and obj.hide_render:
            continue
        info = _build_world_mesh_bvh(obj, depsgraph, evaluated=evaluated)
        if info is None or info["bvh"] is None:
            continue
        if is_target:
            target_infos.append(info)
        else:
            other_infos.append(info)
    if not target_infos:
        raise ValueError("No target meshes with faces to check for frame obstruction")
    target_infos.sort(key=lambda item: item["name"])
    other_infos.sort(key=lambda item: item["name"])
    return target_infos, other_infos, [item["name"] for item in target_infos]


def _world_aabb_corners(infos: Sequence[dict[str, Any]]) -> tuple[list[Vector], Vector, float]:
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    for info in infos:
        min_v.x = min(min_v.x, float(info["min"].x))
        min_v.y = min(min_v.y, float(info["min"].y))
        min_v.z = min(min_v.z, float(info["min"].z))
        max_v.x = max(max_v.x, float(info["max"].x))
        max_v.y = max(max_v.y, float(info["max"].y))
        max_v.z = max(max_v.z, float(info["max"].z))
    corners = [
        Vector((x, y, z))
        for x in (min_v.x, max_v.x)
        for y in (min_v.y, max_v.y)
        for z in (min_v.z, max_v.z)
    ]
    center = (min_v + max_v) * 0.5
    radius = max(float((max_v - min_v).length) * 0.5, 0.5)
    return corners, center, radius


def _closest_bvh_hit(
    infos: Sequence[dict[str, Any]],
    origin: Vector,
    direction: Vector,
    clip_start: float,
    clip_end: float,
) -> tuple[float, str] | None:
    best_dist: float | None = None
    best_name = ""
    for info in infos:
        loc, _normal, _index, dist = info["bvh"].ray_cast(origin, direction, clip_end)
        if loc is None:
            continue
        hit_dist = float(dist)
        if hit_dist < clip_start or hit_dist > clip_end:
            continue
        if best_dist is None or hit_dist < best_dist:
            best_dist = hit_dist
            best_name = info["name"]
    if best_dist is None:
        return None
    return best_dist, best_name


def check_frame_obstruction(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    *,
    views: Sequence[str | dict[str, Any]] | None = None,
    camera: str | None = None,
    look_at: Sequence[float] | None = None,
    distance: float | None = None,
    grid: int = 8,
    max_obstructed_fraction: float = 0.05,
    resolution: tuple[int, int] = (256, 256),
    lens: float = 50.0,
    margin: float = 1.18,
    evaluated: bool = True,
) -> dict[str, Any]:
    """Raycast diagnostic views for foreground blockers and out-of-frame corners.

    No pixels are rendered. Each view casts a grid of rays from the camera through
    the target's projected bounds. A ray counts as obstructed when a non-target
    mesh is hit closer than the target. The target's eight world-AABB corners are
    tested against the camera frustum and near/far clip. ``ok`` is true when
    ``obstructed_fraction`` is at most ``max_obstructed_fraction`` and every corner
    is inside the frustum.

    Named views default to front, side (``right``), and three-quarter (``iso``).
    ``side`` and ``three-quarter`` are accepted aliases. A view dict may set
    ``azimuth_deg`` / ``elevation_deg``, ``location`` + ``rotation_euler``, or
    ``camera`` (an existing camera object, used as-is).
    """
    if isinstance(grid, bool) or not isinstance(grid, int) or grid < 1 or grid > 64:
        raise ValueError("'grid' must be an integer in [1, 64]")
    if (
        isinstance(max_obstructed_fraction, bool)
        or not isinstance(max_obstructed_fraction, (int, float))
        or not math.isfinite(float(max_obstructed_fraction))
        or not 0.0 <= float(max_obstructed_fraction) <= 1.0
    ):
        raise ValueError("'max_obstructed_fraction' must be a finite number in [0, 1]")
    if not isinstance(evaluated, bool):
        raise ValueError("'evaluated' must be a boolean")
    if not isinstance(resolution, (list, tuple)) or len(resolution) != 2:
        raise ValueError("'resolution' must be (width, height)")
    width, height = int(resolution[0]), int(resolution[1])
    if width < 4 or height < 4 or width > 65536 or height > 65536:
        raise ValueError(f"resolution must be within [4..65536], got {resolution!r}")
    lens_value = float(lens)
    if isinstance(lens, bool) or not math.isfinite(lens_value) or lens_value <= 0.0:
        raise ValueError("'lens' must be a positive finite number")
    margin_value = float(margin)
    if isinstance(margin, bool) or not math.isfinite(margin_value) or margin_value <= 0.0:
        raise ValueError("'margin' must be a positive finite number")

    shared_aim, shared_distance = _fixed_camera_pose(look_at, distance)
    if camera is not None and not isinstance(camera, str):
        raise ValueError("'camera' must be a camera object name")
    if views is None:
        view_specs: Sequence[str | dict[str, Any]] = () if camera else _OBSTRUCTION_VIEWS
    else:
        if isinstance(views, (str, bytes)) or not isinstance(views, Sequence):
            raise ValueError("'views' must be a sequence of view names or dicts")
        view_specs = views
    if camera is None and len(view_specs) == 0:
        raise ValueError("views must contain at least one viewpoint")

    target_infos, other_infos, target_names = _obstruction_target_trees(targets, evaluated=evaluated)
    corners, center, radius = _world_aabb_corners(target_infos)
    clip_start_default = max(radius * 0.002, 0.01)
    clip_end_default = max(radius * 200.0, 1000.0)
    if shared_distance is not None:
        clip_end_default = max(clip_end_default, float(shared_distance) * 4.0)

    poses = _obstruction_poses(
        view_specs,
        camera=camera,
        corners=corners,
        center=center,
        lens=lens_value,
        width=width,
        height=height,
        margin=margin_value,
        shared_aim=shared_aim,
        shared_distance=shared_distance,
        clip_start_default=clip_start_default,
        clip_end_default=clip_end_default,
    )

    max_fraction = float(max_obstructed_fraction)
    view_reports: list[dict[str, Any]] = []
    for pose in poses:
        view_reports.append(
            _obstruction_one_view(
                pose,
                corners=corners,
                target_infos=target_infos,
                other_infos=other_infos,
                grid=grid,
                max_fraction=max_fraction,
                width=width,
                height=height,
            )
        )

    return {
        "ok": all(item["ok"] for item in view_reports),
        "targets": target_names,
        "max_obstructed_fraction": max_fraction,
        "grid": int(grid),
        "resolution": [width, height],
        "views": view_reports,
    }


def _obstruction_poses(
    view_specs: Sequence[str | dict[str, Any]],
    *,
    camera: str | None,
    corners: Sequence[Vector],
    center: Vector,
    lens: float,
    width: int,
    height: int,
    margin: float,
    shared_aim: Vector | None,
    shared_distance: float | None,
    clip_start_default: float,
    clip_end_default: float,
) -> list[dict[str, Any]]:
    poses: list[dict[str, Any]] = []
    if camera is not None:
        poses.append(
            _pose_from_camera_object(
                camera,
                center=center,
                width=width,
                height=height,
                lens_override=None,
            )
        )
    for spec in view_specs:
        poses.append(
            _pose_from_spec(
                spec,
                corners=corners,
                center=center,
                lens=lens,
                width=width,
                height=height,
                margin=margin,
                shared_aim=shared_aim,
                shared_distance=shared_distance,
                clip_start_default=clip_start_default,
                clip_end_default=clip_end_default,
            )
        )
    return poses


def _pose_from_camera_object(
    camera_name: str,
    *,
    center: Vector,
    width: int,
    height: int,
    lens_override: float | None,
) -> dict[str, Any]:
    obj = api.get_object(camera_name)
    if obj.type != "CAMERA" or obj.data is None:
        raise TypeError(f"{obj.name!r} is {obj.type}, expected CAMERA")
    data = obj.data
    matrix = obj.matrix_world
    right = Vector(matrix.col[0].xyz).normalized()
    up = Vector(matrix.col[1].xyz).normalized()
    cam_dir = Vector(matrix.col[2].xyz).normalized()
    forward = (-cam_dir).normalized()
    location = Vector(matrix.translation)
    lens_value = float(lens_override if lens_override is not None else data.lens)
    return {
        "name": obj.name,
        "location": location,
        "right": right,
        "up": up,
        "forward": forward,
        "lens": lens_value,
        "sensor_width": float(data.sensor_width),
        "sensor_height": float(data.sensor_height),
        "sensor_fit": str(data.sensor_fit),
        "clip_start": float(data.clip_start),
        "clip_end": float(data.clip_end),
        "azimuth_deg": None,
        "elevation_deg": None,
        "distance": round(float((location - center).length), 6),
        "look_at": _round_vec(center),
        "framed": False,
        "width": width,
        "height": height,
    }


def _pose_from_spec(
    spec: str | dict[str, Any],
    *,
    corners: Sequence[Vector],
    center: Vector,
    lens: float,
    width: int,
    height: int,
    margin: float,
    shared_aim: Vector | None,
    shared_distance: float | None,
    clip_start_default: float,
    clip_end_default: float,
) -> dict[str, Any]:
    if isinstance(spec, str):
        spec_dict: dict[str, Any] = {"name": spec}
    elif isinstance(spec, dict):
        spec_dict = spec
    else:
        raise ValueError(f"view must be a name or dict, got {spec!r}")

    if spec_dict.get("camera"):
        return _pose_from_camera_object(
            str(spec_dict["camera"]),
            center=center,
            width=width,
            height=height,
            lens_override=float(spec_dict["lens"]) if "lens" in spec_dict else None,
        )

    lens_value = float(spec_dict.get("lens", lens))
    if not math.isfinite(lens_value) or lens_value <= 0.0:
        raise ValueError("'lens' must be a positive finite number")

    if "location" in spec_dict or "rotation_euler" in spec_dict:
        if "location" not in spec_dict or "rotation_euler" not in spec_dict:
            raise ValueError("location and rotation_euler must be set together")
        from mathutils import Euler

        location = _as_vec3(spec_dict["location"], "location")
        euler_vals = _as_vec3(spec_dict["rotation_euler"], "rotation_euler")
        rot = Euler((float(euler_vals.x), float(euler_vals.y), float(euler_vals.z)), "XYZ").to_matrix()
        right = Vector((rot[0][0], rot[1][0], rot[2][0])).normalized()
        up = Vector((rot[0][1], rot[1][1], rot[2][1])).normalized()
        cam_dir = Vector((rot[0][2], rot[1][2], rot[2][2])).normalized()
        name = str(spec_dict.get("name") or "camera")
        return {
            "name": name,
            "location": location,
            "right": right,
            "up": up,
            "forward": (-cam_dir).normalized(),
            "lens": lens_value,
            "sensor_width": 36.0,
            "sensor_height": 24.0,
            "sensor_fit": "AUTO",
            "clip_start": clip_start_default,
            "clip_end": clip_end_default,
            "azimuth_deg": None,
            "elevation_deg": None,
            "distance": round(float((location - center).length), 6),
            "look_at": _round_vec(center),
            "framed": False,
            "width": width,
            "height": height,
        }

    raw_name = spec_dict.get("view") or spec_dict.get("name") or "custom"
    key = _canonical_view_name(str(raw_name))
    if key in NAMED_VIEWS and "azimuth_deg" not in spec_dict and "elevation_deg" not in spec_dict:
        azimuth, elevation = NAMED_VIEWS[key]
        name = key
    else:
        name, azimuth, elevation = _resolve_view_spec(
            key if key in NAMED_VIEWS else str(raw_name),
            azimuth_deg=spec_dict.get("azimuth_deg"),
            elevation_deg=spec_dict.get("elevation_deg"),
        )
        if key in NAMED_VIEWS:
            base_az, base_el = NAMED_VIEWS[key]
            if "azimuth_deg" not in spec_dict:
                azimuth = base_az
            if "elevation_deg" not in spec_dict:
                elevation = base_el
            name = key

    aim = shared_aim
    dist = shared_distance
    if "look_at" in spec_dict or "distance" in spec_dict:
        aim, dist = _fixed_camera_pose(spec_dict.get("look_at", shared_aim), spec_dict.get("distance", shared_distance))
        if aim is None or dist is None:
            raise ValueError("look_at and distance must be set together")

    _cam_dir, right, up, forward = _camera_basis(azimuth, elevation)
    cam_loc, _euler, req_dist = _compute_camera_pose(
        corners,
        center,
        azimuth_deg=azimuth,
        elevation_deg=elevation,
        lens=lens_value,
        sensor_width=36.0,
        width=width,
        height=height,
        margin=margin,
        look_at=aim,
        distance=dist,
    )
    clip_end = clip_end_default
    if dist is not None:
        clip_end = max(clip_end, float(dist) * 4.0)
    aim_point = aim if aim is not None else center
    return {
        "name": name,
        "location": cam_loc,
        "right": right,
        "up": up,
        "forward": forward,
        "lens": lens_value,
        "sensor_width": 36.0,
        "sensor_height": 24.0,
        "sensor_fit": "AUTO",
        "clip_start": clip_start_default,
        "clip_end": clip_end,
        "azimuth_deg": float(azimuth),
        "elevation_deg": float(elevation),
        "distance": round(float(req_dist), 6),
        "look_at": _round_vec(aim_point),
        "framed": aim is None,
        "width": width,
        "height": height,
    }


def _obstruction_one_view(
    pose: dict[str, Any],
    *,
    corners: Sequence[Vector],
    target_infos: Sequence[dict[str, Any]],
    other_infos: Sequence[dict[str, Any]],
    grid: int,
    max_fraction: float,
    width: int,
    height: int,
) -> dict[str, Any]:
    tan_hx, tan_hy = _frustum_half_tan(
        pose["lens"],
        pose["sensor_width"],
        pose["sensor_height"],
        pose["sensor_fit"],
        width,
        height,
    )
    origin: Vector = pose["location"]
    right: Vector = pose["right"]
    up: Vector = pose["up"]
    forward: Vector = pose["forward"]
    clip_start = float(pose["clip_start"])
    clip_end = float(pose["clip_end"])

    projected: list[tuple[float, float]] = []
    out_of_frame: list[dict[str, Any]] = []
    clipped: list[dict[str, Any]] = []
    for index, corner in enumerate(corners):
        rel = corner - origin
        depth = float(rel.dot(forward))
        reasons: list[str] = []
        sx: float | None = None
        sy: float | None = None
        if depth <= 1e-8:
            reasons.append("behind_camera")
            reasons.append("outside_frustum")
        elif depth <= clip_start:
            reasons.append("near_clip")
        elif depth >= clip_end:
            reasons.append("far_clip")
        if depth > 1e-8:
            sx = (float(rel.dot(right)) / depth) / tan_hx
            sy = (float(rel.dot(up)) / depth) / tan_hy
            if abs(sx) > 1.0 + 1e-4 or abs(sy) > 1.0 + 1e-4:
                reasons.append("outside_frustum")
            if depth > clip_start:
                projected.append((sx, sy))
        record = {"index": index, "world": _round_vec(corner), "reasons": reasons}
        if reasons:
            out_of_frame.append(record)
        if any(reason in ("behind_camera", "near_clip", "far_clip") for reason in reasons):
            clipped.append(record)

    rays = 0
    target_hits = 0
    obstructed_rays = 0
    blocker_counts: dict[str, int] = {}
    if projected:
        sx0 = max(min(item[0] for item in projected), -1.0)
        sx1 = min(max(item[0] for item in projected), 1.0)
        sy0 = max(min(item[1] for item in projected), -1.0)
        sy1 = min(max(item[1] for item in projected), 1.0)
        if sx1 > sx0 and sy1 > sy0:
            for i in range(grid):
                for j in range(grid):
                    u = sx0 + (sx1 - sx0) * ((i + 0.5) / float(grid))
                    v = sy0 + (sy1 - sy0) * ((j + 0.5) / float(grid))
                    direction = (right * (u * tan_hx) + up * (v * tan_hy) + forward).normalized()
                    rays += 1
                    target_hit = _closest_bvh_hit(target_infos, origin, direction, clip_start, clip_end)
                    if target_hit is None:
                        continue
                    target_hits += 1
                    other_hit = _closest_bvh_hit(other_infos, origin, direction, clip_start, clip_end)
                    if other_hit is not None and other_hit[0] < target_hit[0] - 1e-4:
                        obstructed_rays += 1
                        blocker_counts[other_hit[1]] = blocker_counts.get(other_hit[1], 0) + 1

    fraction = (obstructed_rays / float(target_hits)) if target_hits else 0.0
    fraction = round(fraction, 6)
    blocking = [
        {"name": name, "hit_count": count}
        for name, count in sorted(blocker_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    in_frame = not out_of_frame and not clipped
    ok = fraction <= max_fraction + 1e-9 and in_frame
    return {
        "name": pose["name"],
        "azimuth_deg": None if pose["azimuth_deg"] is None else round(float(pose["azimuth_deg"]), 6),
        "elevation_deg": None if pose["elevation_deg"] is None else round(float(pose["elevation_deg"]), 6),
        "camera_location": _round_vec(origin),
        "distance": pose["distance"],
        "look_at": pose["look_at"],
        "framed": bool(pose["framed"]),
        "rays": rays,
        "target_hits": target_hits,
        "obstructed_rays": obstructed_rays,
        "obstructed_fraction": fraction,
        "blocking_objects": blocking,
        "clipped_corners": clipped,
        "out_of_frame_corners": out_of_frame,
        "corner_count": len(corners),
        "ok": ok,
    }


def _hide_non_targets(targets: api.ObjectRef | Iterable[api.ObjectRef] | None, saved: list[tuple[str, bool]]) -> list[str]:
    """Set hide_render on renderable non-targets. Append prior state to ``saved`` first."""
    if targets is None:
        roots = [
            obj
            for obj in api.list_objects()
            if obj.type in _RENDERABLE_TYPES and not obj.hide_render
        ]
    else:
        roots = api._resolve_objects(targets)
        if not roots:
            raise ValueError("targets must not be empty when isolate=True")
    keep: set[str] = set()
    stack = list(roots)
    while stack:
        obj = stack.pop()
        if obj.name in keep:
            continue
        keep.add(obj.name)
        stack.extend(list(obj.children))
    hidden: list[str] = []
    for obj in list(blinder.data.objects):
        if obj.name in keep or obj.type not in _RENDERABLE_TYPES:
            continue
        saved.append((obj.name, bool(obj.hide_render)))
        obj.hide_render = True
        hidden.append(obj.name)
    hidden.sort()
    return hidden


def _restore_hide_render(saved: Sequence[tuple[str, bool]]) -> None:
    for name, previous in saved:
        obj = blinder.data.objects.get(name)
        if obj is None:
            continue
        try:
            obj.hide_render = previous
        except ReferenceError:
            continue


def render_preview_arc(
    output_dir: str,
    *,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    start_deg: float = 0.0,
    end_deg: float = 90.0,
    steps: int = 8,
    elevation_deg: float = 15.0,
    distance: float | None = None,
    look_at: Sequence[float] | None = None,
    resolution: tuple[int, int] = (128, 128),
    samples: int = 4,
    lens: float = 50.0,
    margin: float = 1.1,
    isolate: bool = False,
    contact_sheet: bool = True,
    prefix: str = "arc",
    mode: str = "beauty",
    transparent: bool = False,
    auto_light: bool = True,
    device: str = "AUTO",
    use_denoising: bool | str = False,
    attribute: str | None = None,
    attribute_range: Sequence[float] | None = None,
    attribute_palette: str | None = None,
) -> dict[str, Any]:
    """Orbit a temporary camera through an azimuth arc and write preview PNGs.

    Scene objects and their keyframes are not moved. The camera exists only for
    each ``render_view`` call. With ``isolate=True``, renderable objects that are
    not ``targets`` (and not their descendants) get ``hide_render`` for the arc
    and the previous value is restored in a ``finally`` block, including when a
    frame fails. Lights and cameras stay visible so the preview stays lit.
    """
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("'output_dir' must be a non-empty directory path")
    if isinstance(steps, bool) or not isinstance(steps, int) or steps < 1:
        raise ValueError("'steps' must be an integer >= 1")
    start = float(start_deg)
    end = float(end_deg)
    elevation = float(elevation_deg)
    if not all(math.isfinite(value) for value in (start, end, elevation)):
        raise ValueError("start_deg, end_deg, and elevation_deg must be finite")
    if not isinstance(isolate, bool):
        raise ValueError("'isolate' must be a boolean")
    if not isinstance(contact_sheet, bool):
        raise ValueError("'contact_sheet' must be a boolean")
    if not isinstance(resolution, (list, tuple)) or len(resolution) != 2:
        raise ValueError("'resolution' must be (width, height)")
    width, height = int(resolution[0]), int(resolution[1])
    if width < 4 or height < 4:
        raise ValueError(f"resolution must be at least 4 pixels, got {resolution!r}")
    sample_count = int(samples)
    if isinstance(samples, bool) or sample_count < 1:
        raise ValueError("'samples' must be an integer >= 1")
    mode_key = str(mode).strip().lower()
    if mode_key not in RENDER_MODES:
        raise ValueError(f"Unknown render mode {mode!r}; supported modes: {list(RENDER_MODES)}")

    if steps == 1:
        angles = [start]
    else:
        span = end - start
        angles = [start + span * (index / float(steps - 1)) for index in range(steps)]

    aim_vec, dist_val = (None, None)
    if distance is not None or look_at is not None:
        aim_source = look_at
        if aim_source is None:
            _corners, bounds = _collect_target_corners(targets)
            aim_source = bounds["center"]
        aim_vec, dist_val = _fixed_camera_pose(aim_source, distance)

    os.makedirs(output_dir, exist_ok=True)
    abs_dir = os.path.abspath(output_dir)
    safe_prefix = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(prefix)) or "arc"
    saved: list[tuple[str, bool]] = []
    hidden: list[str] = []
    frames: list[dict[str, Any]] = []
    image_paths: list[str] = []
    attribute_missing: list[str] | None = None
    try:
        if isolate:
            hidden = _hide_non_targets(targets, saved)
            api.sync()
        for index, azimuth in enumerate(angles):
            filepath = os.path.join(abs_dir, f"{safe_prefix}_{index:03d}.png")
            rendered = render_view(
                filepath,
                targets=targets,
                view="preview_arc",
                azimuth_deg=azimuth,
                elevation_deg=elevation,
                resolution=(width, height),
                samples=sample_count,
                lens=lens,
                margin=margin,
                transparent=transparent,
                auto_light=auto_light,
                device=device,
                use_denoising=use_denoising,
                mode=mode_key,
                look_at=None if aim_vec is None else (float(aim_vec.x), float(aim_vec.y), float(aim_vec.z)),
                distance=dist_val,
                attribute=attribute,
                attribute_range=attribute_range,
                attribute_palette=attribute_palette,
            )
            view_info = rendered["view"]
            if attribute_missing is None and "attribute_missing" in rendered:
                attribute_missing = list(rendered["attribute_missing"])
            image_paths.append(view_info["filepath"])
            frames.append(
                {
                    "index": index,
                    "azimuth_deg": round(float(azimuth), 6),
                    "elevation_deg": round(elevation, 6),
                    "filepath": view_info["filepath"],
                    "camera_location": view_info["camera_location"],
                    "distance": view_info["distance"],
                    "look_at": view_info["look_at"],
                    "width": int(view_info["width"]),
                    "height": int(view_info["height"]),
                    "bytes": int(view_info["bytes"]),
                }
            )
        sheet_path: str | None = None
        if contact_sheet and image_paths:
            sheet_path = os.path.join(abs_dir, f"{safe_prefix}_contact_sheet.png")
            _build_contact_sheet(image_paths, sheet_path, cols=min(4, len(image_paths)))
    finally:
        _restore_hide_render(saved)
        if saved:
            api.sync()

    target_names: list[str]
    if targets is None:
        target_names = []
    else:
        target_names = [obj.name for obj in api._resolve_objects(targets)]
    arc_result = {
        "output_dir": abs_dir,
        "frame_count": len(frames),
        "frames": frames,
        "contact_sheet": sheet_path,
        "isolate": isolate,
        "isolated_objects": hidden,
        "targets": target_names,
        "start_deg": start,
        "end_deg": end,
        "steps": steps,
        "elevation_deg": elevation,
        "mode": mode_key,
        "resolution": [width, height],
    }
    if attribute_missing is not None:
        arc_result["attribute_missing"] = attribute_missing
    return arc_result


_check_frame_obstruction = check_frame_obstruction

VIDEO_MOVES: tuple[str, ...] = ("turntable", "arc", "scene", "path")
_VIDEO_FORMATS = frozenset({"mp4", "mov", "apng"})
_VIDEO_FRAME_LIMIT = 512
_VIDEO_ANIMATION_FRAME_LIMIT = 2400
_DOF_KEYS = frozenset({"enabled", "fstop", "focus_target", "focus_distance", "blades", "ratio"})
_PATH_KEYS = frozenset(
    {"frame", "t", "location", "look_at", "lens", "fstop", "focus_distance", "roll_deg"}
)


def _finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _optional_finite(value: object, label: str) -> float | None:
    if value is None:
        return None
    return _finite_number(value, label)


def _optional_positive(value: object, label: str) -> float | None:
    number = _optional_finite(value, label)
    if number is None:
        return None
    if number <= 0.0:
        raise ValueError(f"{label} must be > 0")
    return number


def _normalize_dof(dof: object) -> dict[str, Any] | None:
    if dof is None:
        return None
    if not isinstance(dof, dict):
        raise ValueError("'dof' must be a dict")
    unknown = set(dof) - _DOF_KEYS
    if unknown:
        raise ValueError(f"Unknown dof fields: {sorted(unknown)}")
    enabled = dof.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("'dof.enabled' must be a boolean")
    fstop = _finite_number(dof.get("fstop", 2.8), "dof.fstop")
    if fstop <= 0.0:
        raise ValueError("dof.fstop must be > 0")
    blades = dof.get("blades", 0)
    if isinstance(blades, bool) or not isinstance(blades, int) or blades < 0:
        raise ValueError("dof.blades must be an integer >= 0")
    ratio = _finite_number(dof.get("ratio", 1.0), "dof.ratio")
    if ratio <= 0.0:
        raise ValueError("dof.ratio must be > 0")
    focus_distance = dof.get("focus_distance")
    if focus_distance is not None:
        focus_distance = _finite_number(focus_distance, "dof.focus_distance")
        if focus_distance <= 0.0:
            raise ValueError("dof.focus_distance must be > 0")
    focus_object = None
    focus_point = None
    focus_target = dof.get("focus_target")
    if focus_target is not None:
        if isinstance(focus_target, str):
            name = focus_target.strip()
            if not name:
                raise ValueError("dof.focus_target must be an object name or [x, y, z]")
            if blinder.data.objects.get(name) is None:
                raise ValueError(f"focus_target object {name!r} was not found")
            focus_object = name
        else:
            focus_point = _as_vec3(focus_target, "dof.focus_target")
    return {
        "enabled": enabled,
        "fstop": fstop,
        "blades": blades,
        "ratio": ratio,
        "focus_distance": focus_distance,
        "focus_object": focus_object,
        "focus_point": focus_point,
    }


def _normalize_motion_blur(
    motion_blur: object, shutter: object
) -> tuple[bool, float] | None:
    if motion_blur is None and shutter is None:
        return None
    if motion_blur is None:
        motion_blur = False
    if not isinstance(motion_blur, bool):
        raise ValueError("'motion_blur' must be a boolean")
    shutter_value = 0.5 if shutter is None else _finite_number(shutter, "shutter")
    if shutter_value <= 0.0:
        raise ValueError("shutter must be > 0")
    return motion_blur, shutter_value


def _snapshot_camera_optics(cam_data: Any) -> dict[str, Any]:
    dof = cam_data.dof
    focus = dof.focus_object
    return {
        "lens": float(cam_data.lens),
        "sensor_width": float(cam_data.sensor_width),
        "shift_x": float(cam_data.shift_x),
        "shift_y": float(cam_data.shift_y),
        "use_dof": bool(dof.use_dof),
        "focus_distance": float(dof.focus_distance),
        "focus_object": None if focus is None else focus.name,
        "aperture_fstop": float(dof.aperture_fstop),
        "aperture_blades": int(dof.aperture_blades),
        "aperture_ratio": float(dof.aperture_ratio),
    }


def _restore_camera_optics(cam_data: Any, snap: dict[str, Any]) -> None:
    cam_data.lens = snap["lens"]
    cam_data.sensor_width = snap["sensor_width"]
    cam_data.shift_x = snap["shift_x"]
    cam_data.shift_y = snap["shift_y"]
    dof = cam_data.dof
    dof.use_dof = snap["use_dof"]
    dof.focus_distance = snap["focus_distance"]
    focus_name = snap["focus_object"]
    dof.focus_object = None if focus_name is None else blinder.data.objects.get(focus_name)
    dof.aperture_fstop = snap["aperture_fstop"]
    dof.aperture_blades = snap["aperture_blades"]
    dof.aperture_ratio = snap["aperture_ratio"]


def _object_world_center(obj: Any) -> Vector:
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    corners = [evaluated.matrix_world @ Vector(corner) for corner in evaluated.bound_box]
    if not corners:
        return Vector(evaluated.matrix_world.translation)
    center = Vector((0.0, 0.0, 0.0))
    for corner in corners:
        center += corner
    return center / float(len(corners))


def _apply_dof(cam_obj: Any, dof_spec: dict[str, Any] | None) -> None:
    if dof_spec is None:
        return
    blinder.context.view_layer.update()
    dof = cam_obj.data.dof
    dof.use_dof = bool(dof_spec["enabled"])
    if not dof_spec["enabled"]:
        return
    dof.aperture_fstop = float(dof_spec["fstop"])
    dof.aperture_blades = int(dof_spec["blades"])
    dof.aperture_ratio = float(dof_spec["ratio"])
    focus_name = dof_spec["focus_object"]
    if focus_name is not None:
        target = blinder.data.objects.get(focus_name)
        if target is None:
            raise ValueError(f"focus_target object {focus_name!r} was not found")
        dof.focus_object = None
        center = _object_world_center(target)
        dof.focus_distance = max((Vector(cam_obj.matrix_world.translation) - center).length, 1e-4)
        return
    dof.focus_object = None
    if dof_spec["focus_point"] is not None:
        point = dof_spec["focus_point"]
        dof.focus_distance = max((Vector(cam_obj.matrix_world.translation) - point).length, 1e-4)
    elif dof_spec["focus_distance"] is not None:
        dof.focus_distance = float(dof_spec["focus_distance"])


def _as_frame_bound(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{label}' must be an integer")
    return int(value)


def _video_scene_frames(
    *,
    animation: bool,
    frames: int,
    frame_start: int | None,
    frame_end: int | None,
    frame_step: int,
) -> list[int] | None:
    if isinstance(frame_step, bool) or not isinstance(frame_step, int) or frame_step < 1:
        raise ValueError("'frame_step' must be an integer >= 1")
    if frame_start is not None:
        frame_start = _as_frame_bound(frame_start, "frame_start")
    if frame_end is not None:
        frame_end = _as_frame_bound(frame_end, "frame_end")
    if not animation:
        if frame_start is not None or frame_end is not None:
            raise ValueError("frame_start and frame_end need use_scene_animation=True or move='scene'")
        return None
    scene = blinder.context.scene
    start = int(scene.frame_start) if frame_start is None else frame_start
    if frame_end is not None:
        if frame_end < start:
            raise ValueError("frame_end must be >= frame_start")
        planned = list(range(start, frame_end + 1, frame_step))
    else:
        planned = [start + index * frame_step for index in range(frames)]
    if not planned:
        raise ValueError("frame range produced no frames")
    if len(planned) > _VIDEO_ANIMATION_FRAME_LIMIT:
        raise ValueError(f"animation frame count must be <= {_VIDEO_ANIMATION_FRAME_LIMIT}")
    return planned


def _normalize_camera_path(camera_path: object) -> list[dict[str, Any]]:
    if not isinstance(camera_path, (list, tuple)) or not camera_path:
        raise ValueError("'camera_path' must be a non-empty list of keyframes")
    keys: list[dict[str, Any]] = []
    saw_frame = False
    saw_t = False
    for index, raw in enumerate(camera_path):
        if not isinstance(raw, dict):
            raise ValueError(f"camera_path[{index}] must be a dict")
        unknown = set(raw) - _PATH_KEYS
        if unknown:
            raise ValueError(f"Unknown camera_path[{index}] fields: {sorted(unknown)}")
        if "location" not in raw or "look_at" not in raw:
            raise ValueError(f"camera_path[{index}] needs location and look_at")
        location = _as_vec3(raw["location"], f"camera_path[{index}].location")
        look_at = _as_vec3(raw["look_at"], f"camera_path[{index}].look_at")
        if (look_at - location).length <= 1e-8:
            raise ValueError(f"camera_path[{index}] location and look_at must differ")
        key: dict[str, Any] = {"location": location, "look_at": look_at}
        if "frame" in raw:
            saw_frame = True
            key["time"] = _finite_number(raw["frame"], f"camera_path[{index}].frame")
            key["time_is_t"] = False
        if "t" in raw:
            saw_t = True
            key["time"] = _finite_number(raw["t"], f"camera_path[{index}].t")
            key["time_is_t"] = True
        if "frame" in raw and "t" in raw:
            raise ValueError(f"camera_path[{index}] cannot set both frame and t")
        for field, positive in (("lens", True), ("fstop", True), ("focus_distance", True), ("roll_deg", False)):
            if field not in raw:
                continue
            number = _finite_number(raw[field], f"camera_path[{index}].{field}")
            if positive and number <= 0.0:
                raise ValueError(f"camera_path[{index}].{field} must be > 0")
            key[field] = number
        keys.append(key)
    if saw_frame and saw_t:
        raise ValueError("camera_path must use either frame or t on every keyframe")
    if saw_frame or saw_t:
        if any("time" not in key for key in keys):
            raise ValueError("camera_path must set frame or t on every keyframe")
    else:
        span = max(len(keys) - 1, 1)
        for index, key in enumerate(keys):
            key["time"] = 0.0 if len(keys) == 1 else index / float(span)
            key["time_is_t"] = True
        saw_t = True
    keys.sort(key=lambda item: item["time"])
    for field in ("lens", "fstop", "focus_distance", "roll_deg"):
        present = [field in key for key in keys]
        if any(present) and not all(present):
            raise ValueError(f"camera_path must set {field} on every keyframe or on none")
    return keys


def _catmull(p0: float, p1: float, p2: float, p3: float, t: float) -> float:
    t2 = t * t
    t3 = t2 * t
    return 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )


def _sample_camera_path(keys: list[dict[str, Any]], time_value: float) -> dict[str, Any]:
    if time_value <= keys[0]["time"] or len(keys) == 1:
        chosen = keys[0]
        return {
            "location": chosen["location"].copy(),
            "look_at": chosen["look_at"].copy(),
            "lens": chosen.get("lens"),
            "fstop": chosen.get("fstop"),
            "focus_distance": chosen.get("focus_distance"),
            "roll_deg": chosen.get("roll_deg", 0.0),
        }
    if time_value >= keys[-1]["time"]:
        chosen = keys[-1]
        return {
            "location": chosen["location"].copy(),
            "look_at": chosen["look_at"].copy(),
            "lens": chosen.get("lens"),
            "fstop": chosen.get("fstop"),
            "focus_distance": chosen.get("focus_distance"),
            "roll_deg": chosen.get("roll_deg", 0.0),
        }
    index = 0
    while index + 1 < len(keys) and keys[index + 1]["time"] < time_value:
        index += 1
    left = keys[index]
    right = keys[index + 1]
    span = right["time"] - left["time"]
    local = 0.0 if span <= 1e-12 else (time_value - left["time"]) / span
    before = keys[index - 1] if index > 0 else left
    after = keys[index + 2] if index + 2 < len(keys) else right

    def blend_vec(field: str) -> Vector:
        if len(keys) == 2:
            return left[field].lerp(right[field], local)
        return Vector(
            tuple(
                _catmull(
                    float(before[field][axis]),
                    float(left[field][axis]),
                    float(right[field][axis]),
                    float(after[field][axis]),
                    local,
                )
                for axis in range(3)
            )
        )

    def blend_scalar(field: str, default: float | None) -> float | None:
        if field not in left:
            return default
        if len(keys) == 2:
            return float(left[field]) + (float(right[field]) - float(left[field])) * local
        return _catmull(
            float(before[field]),
            float(left[field]),
            float(right[field]),
            float(after[field]),
            local,
        )

    return {
        "location": blend_vec("location"),
        "look_at": blend_vec("look_at"),
        "lens": blend_scalar("lens", None),
        "fstop": blend_scalar("fstop", None),
        "focus_distance": blend_scalar("focus_distance", None),
        "roll_deg": blend_scalar("roll_deg", 0.0),
    }


def _aim_camera(cam_obj: Any, location: Vector, look_at: Vector, roll_deg: float) -> None:
    direction = look_at - location
    if direction.length <= 1e-8:
        raise ValueError("camera location and look_at must differ")
    quat = direction.to_track_quat("-Z", "Y")
    if abs(float(roll_deg)) > 1e-8:
        from mathutils import Quaternion

        quat = quat @ Quaternion((0.0, 0.0, 1.0), math.radians(float(roll_deg)))
    cam_obj.rotation_mode = "XYZ"
    cam_obj.location = location
    cam_obj.rotation_euler = quat.to_euler("XYZ")
    blinder.context.view_layer.update()


def _path_time(
    keys: list[dict[str, Any]],
    *,
    index: int,
    count: int,
    scene_frame: int | None,
) -> float:
    """Sample frame-based keys on the scene frame, and t-based keys across the clip."""
    if scene_frame is not None and not keys[0].get("time_is_t", False):
        return float(scene_frame)
    if count <= 1:
        return float(keys[0]["time"])
    alpha = index / float(count - 1)
    return float(keys[0]["time"]) + (float(keys[-1]["time"]) - float(keys[0]["time"])) * alpha


def _video_resolution(resolution: tuple[int, int] | list[int]) -> tuple[int, int]:
    if not isinstance(resolution, (list, tuple)) or len(resolution) != 2:
        raise ValueError("'resolution' must be (width, height)")
    if any(isinstance(value, bool) or not isinstance(value, int) for value in resolution):
        raise ValueError("'resolution' must be (width, height) of integers")
    width, height = int(resolution[0]), int(resolution[1])
    if width < 4 or height < 4 or width > 4096 or height > 4096:
        raise ValueError(f"'resolution' must be within [4..4096], got {resolution!r}")
    return width, height


def _video_poses(
    move: str,
    frames: int,
    azimuth_deg: float,
    elevation_deg: float,
    azimuth_end_deg: float | None,
    elevation_end_deg: float | None,
) -> list[tuple[float, float]]:
    if move == "turntable":
        if azimuth_end_deg is not None or elevation_end_deg is not None:
            raise ValueError("azimuth_end_deg and elevation_end_deg apply to move='arc'")
        step = 360.0 / float(frames)
        return [(azimuth_deg + index * step, elevation_deg) for index in range(frames)]
    if azimuth_end_deg is None:
        azimuth_end_deg = azimuth_deg + 90.0
    else:
        azimuth_end_deg = _finite_number(azimuth_end_deg, "azimuth_end_deg")
    if elevation_end_deg is None:
        elevation_end_deg = elevation_deg + 25.0
    else:
        elevation_end_deg = _finite_number(elevation_end_deg, "elevation_end_deg")
    if frames == 1:
        return [(azimuth_deg, elevation_deg)]
    poses: list[tuple[float, float]] = []
    span = frames - 1
    for index in range(frames):
        t = index / float(span)
        poses.append(
            (
                azimuth_deg + (azimuth_end_deg - azimuth_deg) * t,
                elevation_deg + (elevation_end_deg - elevation_deg) * t,
            )
        )
    return poses


def _movie_frame_bytes(path: str, width: int, height: int, *, channels: int) -> bytes:
    """Pack a render PNG into the top-down 8-bit frame MovieWriter expects."""
    pixels = _load_rgba(path)
    if int(pixels.shape[0]) != height or int(pixels.shape[1]) != width:
        raise RuntimeError(
            f"{path} is {int(pixels.shape[1])}x{int(pixels.shape[0])}, expected {width}x{height}"
        )
    # ``_load_rgba`` is bottom-up. Movie frames are top-down.
    top = np.ascontiguousarray(pixels[::-1, :, :channels])
    encoded = np.rint(np.clip(top, 0.0, 1.0) * 255.0).astype(np.uint8)
    raw = encoded.tobytes()
    expected = width * height * channels
    if len(raw) != expected:
        raise RuntimeError(f"frame is {len(raw)} bytes, expected {expected}")
    return raw


def render_video(
    filepath: str,
    *,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    move: str = "turntable",
    frames: int = 8,
    fps: float = 24.0,
    format: str = "mp4",
    colorspace: str | None = None,
    view: str = "iso",
    azimuth_deg: float | None = None,
    elevation_deg: float | None = None,
    azimuth_end_deg: float | None = None,
    elevation_end_deg: float | None = None,
    resolution: tuple[int, int] = (512, 512),
    samples: int = 32,
    lens: float = 50.0,
    margin: float = 1.18,
    auto_light: bool = True,
    background_color: Sequence[float] = (0.08, 0.08, 0.09, 1.0),
    device: str = "AUTO",
    use_denoising: bool | str = False,
    mode: str = "beauty",
    transparent: bool = False,
    attribute: str | None = None,
    attribute_range: Sequence[float] | None = None,
    attribute_palette: str | None = None,
    audio=None,
    use_scene_animation: bool = False,
    frame_start: int | None = None,
    frame_end: int | None = None,
    frame_step: int = 1,
    camera: str | None = None,
    camera_path: Sequence[dict[str, Any]] | None = None,
    dof: dict[str, Any] | None = None,
    motion_blur: bool | None = None,
    shutter: float | None = None,
    sensor_width: float | None = None,
    shift_x: float | None = None,
    shift_y: float | None = None,
    color_management: dict[str, Any] | None = None,
    bloom: dict[str, Any] | bool | None = None,
) -> dict[str, Any]:
    """Render a camera move to one movie file.

    ``move='turntable'`` orbits azimuth across ``frames`` and holds elevation.
    ``move='arc'`` interpolates azimuth and elevation from the start pose to
    ``azimuth_end_deg`` and ``elevation_end_deg`` (defaults: plus 90 degrees
    and plus 25 degrees). ``move='scene'`` renders through an existing camera,
    or a static auto-framed view when the scene has no camera, and advances
    the timeline. ``move='path'`` follows ``camera_path`` keyframes.
    ``use_scene_animation`` evaluates the scene on each output frame.
    Each frame uses the camera framing in ``render_view`` unless a scene
    camera or path pose replaces it. Frames are written with ``MovieWriter``.
    The default format is mp4. The result includes ``probe`` of the finished file.
    """
    from .movie import MovieWriter, ffmpeg_available, mux_audio, normalize_audio_tracks, probe

    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty path")
    if not isinstance(move, str):
        raise ValueError(f"move must be one of {list(VIDEO_MOVES)}, got {move!r}")
    move_key = move.strip().lower()
    if move_key not in VIDEO_MOVES:
        raise ValueError(f"move must be one of {list(VIDEO_MOVES)}, got {move!r}")
    if not isinstance(use_scene_animation, bool):
        raise ValueError("'use_scene_animation' must be a boolean")
    animation = use_scene_animation or move_key == "scene"
    frame_limit = _VIDEO_ANIMATION_FRAME_LIMIT if animation or move_key == "path" else _VIDEO_FRAME_LIMIT
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 1 or frames > frame_limit:
        raise ValueError(f"'frames' must be an integer in [1, {frame_limit}]")
    rate = _finite_number(fps, "fps")
    if rate <= 0.0 or rate > 240.0:
        raise ValueError(f"fps must be in (0, 240], got {fps!r}")
    if not isinstance(format, str):
        raise ValueError(f"format must be 'mp4', 'mov', or 'apng', got {format!r}")
    format_key = format.strip().lower()
    if format_key not in _VIDEO_FORMATS:
        raise ValueError(f"format must be 'mp4', 'mov', or 'apng', got {format!r}")
    tracks = []
    if audio is not None:
        if format_key == "apng":
            raise ValueError("audio is not supported for format='apng'")
        if not ffmpeg_available():
            raise ValueError("audio needs FFmpeg, which this build does not include")
        tracks = normalize_audio_tracks(audio)
    if colorspace is not None:
        if not isinstance(colorspace, str) or not colorspace.strip():
            raise ValueError("'colorspace' must be a non-empty string or omitted")
        colorspace = colorspace.strip()
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1 or samples > 4096:
        raise ValueError("'samples' must be an integer in [1, 4096]")
    if not isinstance(auto_light, bool):
        raise ValueError("'auto_light' must be a boolean")
    if not isinstance(transparent, bool):
        raise ValueError("'transparent' must be a boolean")
    if camera is not None and move_key != "scene":
        raise ValueError("'camera' applies to move='scene'")
    if camera_path is not None and move_key != "path":
        raise ValueError("'camera_path' applies to move='path'")
    if move_key == "path" and camera_path is None:
        raise ValueError("move='path' needs camera_path")
    path_keys = _normalize_camera_path(camera_path) if move_key == "path" else None
    dof_spec = _normalize_dof(dof)
    _normalize_motion_blur(motion_blur, shutter)
    _optional_positive(sensor_width, "sensor_width")
    _optional_finite(shift_x, "shift_x")
    _optional_finite(shift_y, "shift_y")
    normalize_color_management(color_management)
    normalize_bloom(bloom)
    width, height = _video_resolution(resolution)
    resolved = _resolve_view_spec(view, azimuth_deg=azimuth_deg, elevation_deg=elevation_deg)
    azimuth_start, elevation_start = resolved[1], resolved[2]
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    scene_frames = _video_scene_frames(
        animation=animation,
        frames=frames,
        frame_start=frame_start,
        frame_end=frame_end,
        frame_step=frame_step,
    )
    frame_count = len(scene_frames) if scene_frames is not None else frames
    poses: list[tuple[float, float]] | None = None
    if move_key in ("turntable", "arc"):
        poses = _video_poses(
            move_key,
            frame_count,
            azimuth_start,
            elevation_start,
            azimuth_end_deg,
            elevation_end_deg,
        )
    abs_path = os.path.abspath(filepath)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    channels = 4 if transparent else 3
    optics = {
        "dof": dof,
        "motion_blur": motion_blur,
        "shutter": shutter,
        "sensor_width": sensor_width,
        "shift_x": shift_x,
        "shift_y": shift_y,
    }

    previous_frame = int(scene.frame_current)
    previous_camera = scene.camera
    previous_blur = bool(scene.render.use_motion_blur)
    previous_shutter = float(scene.render.motion_blur_shutter)
    path_camera = None
    path_camera_data = None
    rendered_views: list[dict[str, Any]] = []
    device_report: Any = None
    attribute_missing = None
    render_started = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="blinder_render_video_") as tmp:
            if move_key == "path":
                path_camera_data = blinder.data.cameras.new("__blinder_path_cam_data")
                path_camera_data.lens = float(lens)
                path_camera = blinder.data.objects.new("__blinder_path_cam", path_camera_data)
                scene.collection.objects.link(path_camera)
            use_legacy = move_key in ("turntable", "arc") and scene_frames is None
            if use_legacy:
                views = [
                    {"name": move_key, "azimuth_deg": azimuth, "elevation_deg": elevation}
                    for azimuth, elevation in poses or []
                ]
                rendered = render_multiview(
                    tmp,
                    targets=targets,
                    views=views,
                    resolution=(width, height),
                    samples=samples,
                    lens=lens,
                    margin=margin,
                    transparent=transparent,
                    auto_light=auto_light,
                    background_color=background_color,
                    device=device,
                    use_denoising=use_denoising,
                    contact_sheet=False,
                    prefix="frame",
                    mode=mode,
                    attribute=attribute,
                    attribute_range=attribute_range,
                    attribute_palette=attribute_palette,
                    color_management=color_management,
                    bloom=bloom,
                    **optics,
                )
                rendered_views = list(rendered["views"])
                device_report = rendered.get("device")
                attribute_missing = rendered.get("attribute_missing")
            else:
                for index in range(frame_count):
                    scene_frame = None if scene_frames is None else scene_frames[index]
                    if scene_frame is not None:
                        scene.frame_set(scene_frame)
                    frame_path = os.path.join(tmp, f"frame_{index:02d}.png")
                    view_camera = None
                    view_lens = lens
                    frame_dof = dof
                    azimuth = azimuth_start
                    elevation = elevation_start
                    path_sample = None
                    if move_key in ("turntable", "arc"):
                        azimuth, elevation = poses[index]
                    elif move_key == "scene":
                        if camera is not None:
                            view_camera = camera
                        elif scene.camera is not None and scene.camera.type == "CAMERA":
                            view_camera = scene.camera.name
                    elif move_key == "path":
                        path_sample = _sample_camera_path(
                            path_keys or [],
                            _path_time(
                                path_keys or [],
                                index=index,
                                count=frame_count,
                                scene_frame=scene_frame,
                            ),
                        )
                        if path_sample["lens"] is not None:
                            view_lens = float(path_sample["lens"])
                            path_camera_data.lens = view_lens
                        _aim_camera(
                            path_camera,
                            path_sample["location"],
                            path_sample["look_at"],
                            float(path_sample["roll_deg"] or 0.0),
                        )
                        if path_sample["fstop"] is not None or path_sample["focus_distance"] is not None:
                            frame_dof = dict(dof or {})
                            frame_dof.setdefault("enabled", True)
                            if path_sample["fstop"] is not None:
                                frame_dof["fstop"] = path_sample["fstop"]
                            if path_sample["focus_distance"] is not None and "focus_target" not in frame_dof:
                                frame_dof["focus_distance"] = path_sample["focus_distance"]
                        view_camera = path_camera.name
                    view = render_view(
                        frame_path,
                        targets=targets,
                        view=resolved[0],
                        azimuth_deg=azimuth,
                        elevation_deg=elevation,
                        resolution=(width, height),
                        samples=samples,
                        lens=view_lens,
                        margin=margin,
                        transparent=transparent,
                        auto_light=auto_light,
                        background_color=background_color,
                        device=device,
                        use_denoising=use_denoising,
                        mode=mode,
                        camera=view_camera,
                        attribute=attribute,
                        attribute_range=attribute_range,
                        attribute_palette=attribute_palette,
                        dof=frame_dof,
                        motion_blur=motion_blur,
                        shutter=shutter,
                        sensor_width=sensor_width,
                        shift_x=shift_x,
                        shift_y=shift_y,
                        color_management=color_management,
                        bloom=bloom,
                    )
                    view_info = dict(view["view"])
                    view_info["scene_frame"] = scene_frame
                    if path_sample is not None:
                        view_info["lens"] = round(float(view_lens), 6)
                        view_info["look_at"] = _round_vec(path_sample["look_at"])
                        if path_sample["fstop"] is not None:
                            view_info["fstop"] = round(float(path_sample["fstop"]), 6)
                    rendered_views.append(view_info)
                    device_report = view.get("device")
                    if attribute_missing is None and "attribute_missing" in view:
                        attribute_missing = view["attribute_missing"]
            if len(rendered_views) != frame_count:
                raise RuntimeError(f"rendered {len(rendered_views)} frames, expected {frame_count}")
            render_seconds = time.perf_counter() - render_started
            encode_started = time.perf_counter()
            writer = MovieWriter(
                abs_path,
                width,
                height,
                rate,
                format=format_key,
                colorspace=colorspace,
            )
            try:
                for view_info in rendered_views:
                    writer.write_frame(
                        _movie_frame_bytes(view_info["filepath"], width, height, channels=channels)
                    )
                written_format = writer.format
            finally:
                writer.close()
            if tracks:
                if written_format == "apng":
                    raise ValueError("audio is not supported for format='apng'")
                mux_audio(abs_path, abs_path, tracks)
            encode_seconds = time.perf_counter() - encode_started
    finally:
        try:
            if int(scene.frame_current) != previous_frame:
                scene.frame_set(previous_frame)
        except ReferenceError:
            pass
        try:
            scene.camera = previous_camera
        except ReferenceError:
            pass
        scene.render.use_motion_blur = previous_blur
        scene.render.motion_blur_shutter = previous_shutter
        if path_camera is not None:
            try:
                api.delete(path_camera, purge_data=True)
            except Exception:
                pass
        elif path_camera_data is not None:
            try:
                if path_camera_data.users == 0:
                    blinder.data.cameras.remove(path_camera_data)
            except ReferenceError:
                pass

    info = probe(abs_path)
    if int(info.get("frame_count") or 0) != frame_count:
        raise RuntimeError(f"probed {info.get('frame_count')} frames, wrote {frame_count}")
    if int(info.get("width") or 0) != width or int(info.get("height") or 0) != height:
        raise RuntimeError(
            f"probed {info.get('width')}x{info.get('height')}, rendered {width}x{height}"
        )
    if targets is None:
        target_names: list[str] = []
    else:
        target_names = [obj.name for obj in api._resolve_objects(targets)]
    selected_device = None
    if isinstance(device_report, dict):
        selected = device_report.get("selected_device")
        if isinstance(selected, str):
            selected_device = selected
    elif isinstance(device_report, str):
        selected_device = device_report
    frame_records = []
    for index, view_info in enumerate(rendered_views):
        record = {
            "index": index,
            "camera_location": view_info["camera_location"],
            "distance": view_info["distance"],
        }
        if poses is not None:
            record["azimuth_deg"] = round(float(poses[index][0]), 6)
            record["elevation_deg"] = round(float(poses[index][1]), 6)
        if view_info.get("scene_frame") is not None:
            record["frame"] = int(view_info["scene_frame"])
        elif scene_frames is not None:
            record["frame"] = int(scene_frames[index])
        if "lens" in view_info:
            record["lens"] = view_info["lens"]
        if "fstop" in view_info:
            record["fstop"] = view_info["fstop"]
        if view_info.get("look_at") is not None and move_key == "path":
            record["look_at"] = view_info["look_at"]
        frame_records.append(record)
    video_result = {
        "filepath": abs_path,
        "format": written_format,
        "move": move_key,
        "frames": frame_count,
        "fps": rate,
        "resolution": [width, height],
        "samples": samples,
        "device": selected_device,
        "colorspace": colorspace,
        "targets": target_names,
        "frame_records": frame_records,
        "render_seconds": round(render_seconds, 6),
        "encode_seconds": round(encode_seconds, 6),
        "bytes": os.path.getsize(abs_path),
        "codec": info.get("codec"),
        "color_primaries": info.get("color_primaries"),
        "color_transfer": info.get("color_transfer"),
        "color_matrix": info.get("color_matrix"),
        "probe": info,
    }
    if attribute_missing is not None:
        video_result["attribute_missing"] = attribute_missing
    if dof_spec is not None:
        video_result["dof"] = {
            "enabled": dof_spec["enabled"],
            "fstop": dof_spec["fstop"],
            "focus_object": dof_spec["focus_object"],
            "focus_distance": dof_spec["focus_distance"],
        }
    return video_result


# --- Labeled contact sheet ---------------------------------------------------
# New code. _build_contact_sheet above is unchanged and still serves
# render_multiview, render_preview_arc, and animation.

_SHEET_SENSOR_MM = 36.0  # sensor_width of the camera render_multiview creates
_SHEET_VIEW_PRESETS = {
    "front": (0.0, 0.0),
    "side": (90.0, 0.0),
    "back": (180.0, 0.0),
    "three_quarter": (38.0, 20.0),
}
_SHEET_VIEW_GROUPS = {
    "front_side_back": ("front", "side", "back"),
}
_SHEET_DEFAULT_VIEWS = (
    {"preset": "front"},
    {"preset": "three_quarter"},
    {"preset": "side"},
)
_SHEET_MAX_PIXELS = 64_000_000
_SHEET_LATER_ITEM_KEYS = ("group", "material", "transform", "variant")
_SHEET_BAR_H = 6
_SHEET_LABEL_FG = (0.92, 0.92, 0.92)
_SHEET_HEATMAP_ATTR = ".blinder_contact_heatmap"
_SHEET_HEATMAP_MODES = ("displacement", "curvature", "attribute")
_SHEET_HEATMAP_KEYS = ("attribute", "mode", "min", "max", "palette", "field")
_SHEET_TURNTABLE_KEYS = ("frames", "elevation_deg", "start_azimuth_deg")
_SHEET_MAX_TURNTABLE_FRAMES = 128


class _SheetError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}


def _sheet_fail(exc: "_SheetError", request: str) -> dict[str, Any]:
    return {
        "ok": False,
        "request_id": request,
        "committed": False,
        "error": {"code": exc.code, "message": exc.message, "path": exc.path, "details": exc.details},
    }


def _sheet_int(value: Any, path: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise _SheetError("INVALID_PARAM", f"{path} must be an integer >= {minimum}.", path)
    return int(value)


def _sheet_color(value: Any, path: str) -> tuple[float, float, float]:
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) == 6:
            try:
                return tuple(int(text[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
            except ValueError:
                pass
        raise _SheetError("INVALID_PARAM", f"{path} must be '#rrggbb' or [r, g, b].", path)
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 3
        or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0 for v in value)
    ):
        raise _SheetError("INVALID_PARAM", f"{path} must be '#rrggbb' or [r, g, b] in 0..1.", path)
    return (float(value[0]), float(value[1]), float(value[2]))


def _sheet_finite(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise _SheetError("INVALID_PARAM", f"{path} must be a finite number.", path)
    return float(value)


def _sheet_parse_turntable(spec: Any, path: str) -> list[dict[str, Any]]:
    if spec is True:
        spec = {}
    if not isinstance(spec, dict):
        raise _SheetError("INVALID_PARAM", f"{path} must be an object {{frames, elevation_deg, start_azimuth_deg}}.", path)
    extra = sorted(set(spec) - set(_SHEET_TURNTABLE_KEYS))
    if extra:
        raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"{path}.{extra[0]}")
    frames = _sheet_int(spec.get("frames", 8), f"{path}.frames", 1)
    if frames > _SHEET_MAX_TURNTABLE_FRAMES:
        raise _SheetError(
            "INVALID_PARAM",
            f"{path}.frames must be an integer in [1..{_SHEET_MAX_TURNTABLE_FRAMES}].",
            f"{path}.frames",
        )
    elevation = _sheet_finite(spec.get("elevation_deg", 15.0), f"{path}.elevation_deg")
    start = _sheet_finite(spec.get("start_azimuth_deg", 0.0), f"{path}.start_azimuth_deg")
    views = []
    for index in range(frames):
        azimuth = start + (360.0 * index / float(frames))
        views.append(
            {
                "name": _sheet_angle_token(azimuth, elevation),
                "azimuth_deg": azimuth,
                "elevation_deg": elevation,
            }
        )
    return views


def _sheet_parse_heatmap(spec: Any, path: str) -> dict[str, Any]:
    if spec is True:
        spec = {}
    if spec is None:
        spec = {}
    if not isinstance(spec, dict):
        raise _SheetError("INVALID_PARAM", f"{path} must be an object {{attribute, mode, min, max, palette}}.", path)
    extra = sorted(set(spec) - set(_SHEET_HEATMAP_KEYS))
    if extra:
        raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"{path}.{extra[0]}")
    attribute = spec.get("attribute")
    field = spec.get("field")
    if attribute is None and isinstance(field, str) and field:
        attribute = field
    mode = spec.get("mode")
    if mode is None:
        mode = "attribute" if isinstance(attribute, str) and attribute else "displacement"
    if not isinstance(mode, str) or mode not in _SHEET_HEATMAP_MODES:
        raise _SheetError(
            "INVALID_PARAM",
            f"{path}.mode must be one of {list(_SHEET_HEATMAP_MODES)}.",
            f"{path}.mode",
        )
    if mode == "attribute":
        if not isinstance(attribute, str) or not attribute:
            raise _SheetError("INVALID_PARAM", f"{path}.attribute must be a non-empty string.", f"{path}.attribute")
    elif attribute is not None and (not isinstance(attribute, str) or not attribute):
        raise _SheetError("INVALID_PARAM", f"{path}.attribute must be a non-empty string.", f"{path}.attribute")
    low = spec.get("min")
    high = spec.get("max")
    value_range = None
    if low is not None or high is not None:
        if low is None or high is None:
            raise _SheetError("INVALID_PARAM", f"{path} min and max must be set together.", path)
        low_f = _sheet_finite(low, f"{path}.min")
        high_f = _sheet_finite(high, f"{path}.max")
        if not low_f < high_f:
            raise _SheetError("INVALID_PARAM", f"{path} needs min < max.", path)
        value_range = (low_f, high_f)
    palette = spec.get("palette", "turbo")
    if not isinstance(palette, str) or palette.strip().lower() not in _ATTRIBUTE_PALETTES:
        raise _SheetError(
            "INVALID_PARAM",
            f"{path}.palette must be one of {list(_ATTRIBUTE_PALETTES)}.",
            f"{path}.palette",
        )
    return {
        "mode": mode,
        "attribute": attribute if isinstance(attribute, str) else None,
        "range": value_range,
        "palette": palette.strip().lower(),
    }


def _sheet_expand_views(views, turntable) -> list[Any]:
    if turntable is not None and views is not None:
        raise _SheetError("INVALID_PARAM", "Pass turntable or views, not both.", "turntable")
    if turntable is not None:
        return _sheet_parse_turntable(turntable, "turntable")
    source = list(views if views is not None else _SHEET_DEFAULT_VIEWS)
    expanded: list[Any] = []
    for index, view in enumerate(source):
        path = f"views[{index}]"
        if isinstance(view, dict) and "turntable" in view:
            extra = sorted(set(view) - {"turntable"})
            if extra:
                raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"{path}.{extra[0]}")
            expanded.extend(_sheet_parse_turntable(view["turntable"], f"{path}.turntable"))
            continue
        expanded.append(view)
    return expanded


def _sheet_parse(
    items, views, layout, framing, shading, labels, annotate, output, scale_bar_m, samples, engine,
    turntable=None, heatmap=None,
) -> dict[str, Any]:
    if not isinstance(items, list) or not items:
        raise _SheetError("INVALID_PARAM", "items must be a non-empty list.", "items")
    parsed_items: list[tuple[str, str]] = []
    for index, entry in enumerate(items):
        path = f"items[{index}]"
        if isinstance(entry, str):
            name, label = entry, entry
        elif isinstance(entry, dict):
            for key in _SHEET_LATER_ITEM_KEYS:
                if key in entry:
                    raise _SheetError("INVALID_PARAM", f"{path}.{key} is later and is not part of blinder_contact_sheet yet.", f"{path}.{key}")
            extra = sorted(set(entry) - {"object", "label"})
            if extra:
                raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"{path}.{extra[0]}")
            name = entry.get("object")
            label = entry.get("label", name)
            if not isinstance(label, str):
                raise _SheetError("INVALID_PARAM", f"{path}.label must be a string.", f"{path}.label")
        else:
            raise _SheetError("INVALID_PARAM", f"{path} must be an object name or {{object, label}}.", path)
        if not isinstance(name, str) or not name:
            raise _SheetError("INVALID_PARAM", f"{path}.object must be a non-empty string.", path)
        parsed_items.append((name, label))

    parsed_views: list[dict[str, Any]] = []
    for index, view in enumerate(_sheet_expand_views(views, turntable)):
        path = f"views[{index}]"
        if isinstance(view, str):
            view = {"preset": view}
        if not isinstance(view, dict):
            raise _SheetError("INVALID_PARAM", f"{path} must be a view object.", path)
        if "name" in view and "azimuth_deg" in view and "elevation_deg" in view and "preset" not in view:
            parsed_views.append(
                {
                    "name": str(view["name"]),
                    "azimuth_deg": float(view["azimuth_deg"]),
                    "elevation_deg": float(view["elevation_deg"]),
                }
            )
            continue
        if "preset" in view:
            preset = view["preset"]
            if preset in _SHEET_VIEW_GROUPS:
                extra = sorted(set(view) - {"preset"})
                if extra:
                    raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"{path}.{extra[0]}")
                for group_name in _SHEET_VIEW_GROUPS[preset]:
                    az, el = _SHEET_VIEW_PRESETS[group_name]
                    parsed_views.append({"name": group_name, "azimuth_deg": az, "elevation_deg": el})
                continue
            if preset not in _SHEET_VIEW_PRESETS:
                supported = sorted(set(_SHEET_VIEW_PRESETS) | set(_SHEET_VIEW_GROUPS))
                raise _SheetError("INVALID_PARAM", f"Unknown preset {preset!r}; supported: {supported}.", f"{path}.preset")
            az, el = _SHEET_VIEW_PRESETS[preset]
            name = preset
        elif "azimuth_deg" in view or "elevation_deg" in view:
            az, el = float(view.get("azimuth_deg", 0.0)), float(view.get("elevation_deg", 0.0))
            # "custom" became the caption "CUSTOM |" and the bitmap font clipped
            # the object name off the end of the strip.
            name = _sheet_angle_token(az, el)
        else:
            raise _SheetError(
                "INVALID_PARAM",
                f"{path} needs preset, azimuth_deg/elevation_deg, or turntable; camera and look_at views are later.",
                path,
            )
        parsed_views.append({"name": name, "azimuth_deg": az, "elevation_deg": el})
    if not parsed_views:
        raise _SheetError("INVALID_PARAM", "views must not be empty.", "views")

    layout = layout if layout is not None else {}
    if not isinstance(layout, dict):
        raise _SheetError("INVALID_PARAM", "layout must be an object.", "layout")
    extra = sorted(set(layout) - {"mode", "columns", "cell_px", "gap_px", "margin_px", "background"})
    if extra:
        raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"layout.{extra[0]}")
    if layout.get("mode", "grid") != "grid":
        raise _SheetError("INVALID_PARAM", "layout.mode other than grid is later.", "layout.mode")
    n_cells = len(parsed_items) * len(parsed_views)
    default_cols = len(parsed_views) if len(parsed_views) > 1 else min(n_cells, 4)
    columns = _sheet_int(layout["columns"], "layout.columns", 1) if "columns" in layout else default_cols
    columns = min(columns, n_cells)
    cell_px = layout.get("cell_px", [768, 768])
    if not isinstance(cell_px, (list, tuple)) or len(cell_px) != 2:
        raise _SheetError("INVALID_PARAM", "layout.cell_px must be [width, height].", "layout.cell_px")
    cell_w = _sheet_int(cell_px[0], "layout.cell_px[0]", 4)
    cell_h = _sheet_int(cell_px[1], "layout.cell_px[1]", 4)
    gap = _sheet_int(layout.get("gap_px", 8), "layout.gap_px", 0)
    margin = _sheet_int(layout.get("margin_px", 8), "layout.margin_px", 0)
    background = _sheet_color(layout.get("background", [0.06, 0.06, 0.07]), "layout.background")

    framing = framing if framing is not None else {}
    if not isinstance(framing, dict):
        raise _SheetError("INVALID_PARAM", "framing must be an object.", "framing")
    extra = sorted(set(framing) - {"scale", "margin", "projection", "ortho_scale", "ortho"})
    if extra:
        raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}; fixed_m, pivot, and fov_deg are later.", f"framing.{extra[0]}")
    scale_mode = framing.get("scale", "common")
    if scale_mode not in ("common", "fit_each"):
        raise _SheetError("INVALID_PARAM", "framing.scale must be common or fit_each; fixed_m is later.", "framing.scale")
    frame_margin = framing.get("margin", 0.08)
    if isinstance(frame_margin, bool) or not isinstance(frame_margin, (int, float)) or not 0.0 <= frame_margin < 1.0:
        raise _SheetError("INVALID_PARAM", "framing.margin must be in [0, 1).", "framing.margin")
    projection = framing.get("projection", "perspective")
    if projection is None:
        projection = "perspective"
    if not isinstance(projection, str) or projection.strip().lower() not in _PROJECTION_MODES:
        raise _SheetError(
            "INVALID_PARAM",
            'framing.projection must be "perspective" or "orthographic".',
            "framing.projection",
        )
    projection = projection.strip().lower()
    ortho_flag = framing.get("ortho")
    if ortho_flag is not None:
        if not isinstance(ortho_flag, bool):
            raise _SheetError("INVALID_PARAM", "framing.ortho must be a boolean.", "framing.ortho")
        if ortho_flag and projection == "perspective" and "projection" in framing:
            raise _SheetError(
                "INVALID_PARAM",
                "framing.ortho true conflicts with framing.projection perspective.",
                "framing.ortho",
            )
        if (not ortho_flag) and projection == "orthographic":
            raise _SheetError(
                "INVALID_PARAM",
                "framing.ortho false conflicts with framing.projection orthographic.",
                "framing.ortho",
            )
        projection = "orthographic" if ortho_flag else "perspective"
    ortho_scale = framing.get("ortho_scale")
    if ortho_scale is not None:
        if isinstance(ortho_scale, bool) or not isinstance(ortho_scale, (int, float)) or not math.isfinite(float(ortho_scale)) or float(ortho_scale) <= 0.0:
            raise _SheetError("INVALID_PARAM", "framing.ortho_scale must be a positive finite number.", "framing.ortho_scale")
        ortho_scale = float(ortho_scale)
        if projection == "perspective" and "projection" not in framing and ortho_flag is None:
            projection = "orthographic"

    shading = shading if shading is not None else {}
    if not isinstance(shading, dict):
        raise _SheetError("INVALID_PARAM", "shading must be an object.", "shading")
    heatmap_spec = None
    if heatmap is not None or "heatmap" in shading or shading.get("mode") == "heatmap":
        merged = {}
        if isinstance(shading.get("heatmap"), dict):
            merged.update(shading["heatmap"])
        for key in _SHEET_HEATMAP_KEYS:
            if key in shading and key != "mode":
                merged[key] = shading[key]
        if shading.get("mode") in _SHEET_HEATMAP_MODES:
            merged.setdefault("mode", shading["mode"])
        if isinstance(heatmap, dict):
            merged.update(heatmap)
        elif heatmap is True:
            pass
        elif heatmap is not None:
            raise _SheetError("INVALID_PARAM", "heatmap must be an object {attribute, mode, min, max, palette}.", "heatmap")
        heatmap_spec = _sheet_parse_heatmap(merged, "heatmap")
        extra = sorted(set(shading) - {"mode", "heatmap", "attribute", "min", "max", "palette", "field"})
        if extra:
            raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"shading.{extra[0]}")
        mode = "heatmap"
    else:
        extra = sorted(set(shading) - {"mode"})
        if extra:
            raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"shading.{extra[0]}")
        mode = shading.get("mode", "clay")
        if mode not in RENDER_MODES or mode == "attribute":
            raise _SheetError("INVALID_PARAM", f"shading.mode {mode!r} is not supported; use one of {[m for m in RENDER_MODES if m != 'attribute']}.", "shading.mode")

    labels = labels if labels is not None else {}
    if not isinstance(labels, dict):
        raise _SheetError("INVALID_PARAM", "labels must be an object.", "labels")
    extra = sorted(set(labels) - {"show", "font_px"})
    if extra:
        raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}; template and per_cell are later.", f"labels.{extra[0]}")
    show = labels.get("show", True)
    if not isinstance(show, bool):
        raise _SheetError("INVALID_PARAM", "labels.show must be a boolean.", "labels.show")
    font_px = _sheet_int(labels.get("font_px", 16), "labels.font_px", 7)

    annotate = annotate if annotate is not None else []
    if not isinstance(annotate, list):
        raise _SheetError("INVALID_PARAM", "annotate must be a list.", "annotate")
    for entry in annotate:
        if entry != "scale_bar":
            raise _SheetError("INVALID_PARAM", f"annotate {entry!r} is later; only scale_bar is supported.", "annotate")
    want_bar = "scale_bar" in annotate
    if want_bar and scale_mode != "common":
        raise _SheetError("INVALID_PARAM", "scale_bar needs framing.scale common; fit_each cells have different scales.", "annotate")
    if scale_bar_m is not None:
        if isinstance(scale_bar_m, bool) or not isinstance(scale_bar_m, (int, float)) or not scale_bar_m > 0:
            raise _SheetError("INVALID_PARAM", "scale_bar_m must be a positive number.", "scale_bar_m")
        scale_bar_m = float(scale_bar_m)

    output = output if output is not None else {}
    if not isinstance(output, dict):
        raise _SheetError("INVALID_PARAM", "output must be an object.", "output")
    extra = sorted(set(output) - {"path", "format"})
    if extra:
        raise _SheetError("INVALID_PARAM", f"Unknown key {extra[0]!r}.", f"output.{extra[0]}")
    fmt = output.get("format", "png")
    if fmt in ("gif", "webm", "mp4", "mov", "apng"):
        raise _SheetError("INVALID_PARAM", f"output.format {fmt!r} is later; a sheet is a png.", "output.format")
    if fmt != "png":
        raise _SheetError("INVALID_PARAM", "output.format must be png.", "output.format")
    out_path = output.get("path")
    if out_path is not None and (not isinstance(out_path, str) or not out_path):
        raise _SheetError("INVALID_PARAM", "output.path must be a non-empty string.", "output.path")

    samples = 16 if samples is None else _sheet_int(samples, "samples", 1)
    if engine not in (None, "default", "cycles"):
        raise _SheetError("INVALID_PARAM", f"engine {engine!r} is later; blinder_render_view renders with Cycles.", "engine")

    return {
        "items": parsed_items, "views": parsed_views, "columns": columns, "cell_w": cell_w, "cell_h": cell_h,
        "gap": gap, "margin": margin, "background": background, "scale_mode": scale_mode,
        "frame_margin": float(frame_margin), "mode": mode, "show_labels": show, "font_px": font_px,
        "want_bar": want_bar, "scale_bar_m": scale_bar_m, "output_path": out_path, "samples": samples,
        "heatmap": heatmap_spec, "projection": projection, "ortho_scale": ortho_scale,
    }


def _sheet_layout(spec: dict[str, Any]) -> dict[str, Any]:
    """Pixel rectangles, [x, y, w, h] with the origin at the top left.

    Label strips are always reserved, shown or not, so the same request with
    labels off has the same cell and strip rectangles.

    width  = 2*margin + columns*cell_w + (columns-1)*gap
    height = 2*margin + rows*(cell_h + label_h) + (rows-1)*gap + footer_h
    label_h = 11 * glyph_scale, glyph_scale = max(1, font_px // 8)
    footer_h = 0, or with scale_bar 4 + bar_h(6) + 4 + 7*glyph_scale + 4
    """
    n_cells = len(spec["items"]) * len(spec["views"])
    cols = spec["columns"]
    rows = math.ceil(n_cells / cols)
    cw, ch, gap, margin = spec["cell_w"], spec["cell_h"], spec["gap"], spec["margin"]
    glyph_scale = max(1, spec["font_px"] // 8)
    label_h = 11 * glyph_scale
    footer_h = (4 + _SHEET_BAR_H + 4 + 7 * glyph_scale + 4) if spec["want_bar"] else 0
    width = 2 * margin + cols * cw + (cols - 1) * gap
    height = 2 * margin + rows * (ch + label_h) + (rows - 1) * gap + footer_h
    if width * height > _SHEET_MAX_PIXELS:
        raise _SheetError(
            "CELL_TOO_LARGE",
            f"The sheet would be {width}x{height} px, over {_SHEET_MAX_PIXELS} px. Use fewer cells or a smaller cell_px.",
            "layout.cell_px",
            {"size_px": [width, height], "limit_px": _SHEET_MAX_PIXELS},
        )
    cells = []
    n_views = len(spec["views"])
    for index in range(n_cells):
        r, c = divmod(index, cols)
        x = margin + c * (cw + gap)
        y = margin + r * (ch + label_h + gap)
        cells.append(
            {
                "item": index // n_views,
                "view": index % n_views,
                "rect": [x, y, cw, ch],
                "label_rect": [x, y + ch, cw, label_h],
            }
        )
    footer_y = margin + rows * (ch + label_h) + (rows - 1) * gap
    return {
        "size_px": [width, height],
        "columns": cols,
        "rows": rows,
        "label_h": label_h,
        "glyph_scale": glyph_scale,
        "footer_rect": [0, footer_y, width, footer_h],
        "cells": cells,
    }


def _sheet_view_distance(corners: Sequence[Vector], center: Vector, view: dict[str, Any], lens: float, w: int, h: int, factor: float) -> float:
    cam_dir, right, up, _forward = _camera_basis(view["azimuth_deg"], view["elevation_deg"])
    aspect = float(w) / float(h)
    half = _SHEET_SENSOR_MM * 0.5 / lens
    tan_hx, tan_hy = (half, half / aspect) if aspect >= 1.0 else (half * aspect, half)
    need = 0.0
    for corner in corners:
        rel = corner - center
        need = max(need, rel.dot(cam_dir) + max(abs(rel.dot(right)) / tan_hx, abs(rel.dot(up)) / tan_hy) * factor)
    return max(need, 1e-6)


def _sheet_m_per_px(distance: float, lens: float, w: int, h: int) -> float:
    """World metres per pixel on the plane through the look-at point.

    m_per_px = 2 * distance * (sensor/2 / lens) / max(w, h)
    """
    return 2.0 * distance * (_SHEET_SENSOR_MM * 0.5 / lens) / float(max(w, h))


def _sheet_angle_token(azimuth_deg: float, elevation_deg: float) -> str:
    """Compact azimuth/elevation label. Digits, slash, and minus are in the bitmap font."""

    def fmt(value: float) -> str:
        if abs(value - round(value)) < 1e-6:
            return str(int(round(value)))
        text = f"{value:.1f}".rstrip("0").rstrip(".")
        return text

    return f"{fmt(azimuth_deg)}/{fmt(elevation_deg)}"


def _sheet_caption(label: str, view_token: str, scale: int, max_width: int) -> str:
    """Cell caption. A view prefix is kept only when the object name still fits."""
    from .meshtools.font import text_width

    if not view_token:
        return label
    prefixed = f"{view_token} | {label}"
    if text_width(prefixed, scale) <= max_width:
        return prefixed
    return label


def _sheet_stamp_text(canvas: np.ndarray, text: str, x: int, y: int, scale: int, max_width: int, color) -> None:
    from .meshtools import font as _font

    mask = _font.render_text(text, scale, max_width)
    if mask.size == 0:
        return
    canvas[y : y + mask.shape[0], x : x + mask.shape[1]][mask] = color


def _sheet_read_top_down(path: str) -> np.ndarray:
    return np.flipud(_load_rgba(path)).astype(np.float32)


def _sheet_capture_attr(mesh, name: str):
    attr = mesh.attributes.get(name)
    if attr is None:
        return None
    data_type = str(attr.data_type)
    domain = str(attr.domain)
    count = len(attr.data)
    if data_type == "FLOAT":
        values = np.empty(count, dtype=np.float32)
        if count:
            attr.data.foreach_get("value", values)
        return (data_type, domain, values, "value")
    if data_type in ("FLOAT_VECTOR", "FLOAT_COLOR", "BYTE_COLOR"):
        width = 3 if data_type == "FLOAT_VECTOR" else 4
        values = np.empty(count * width, dtype=np.float32)
        prop = "vector" if data_type == "FLOAT_VECTOR" else "color"
        if count:
            attr.data.foreach_get(prop, values)
        return (data_type, domain, values, prop)
    raise _SheetError("INVALID_PARAM", f"Cannot replace attribute {name!r} of type {data_type!r} for the heatmap.", "heatmap")


def _sheet_restore_attr(mesh, name: str, saved) -> None:
    attr = mesh.attributes.get(name)
    if attr is not None:
        mesh.attributes.remove(attr)
    if saved is None:
        return
    data_type, domain, values, prop = saved
    restored = mesh.attributes.new(name=name, type=data_type, domain=domain)
    if len(values):
        restored.data.foreach_set(prop, np.ascontiguousarray(values))


def _sheet_write_float(mesh, name: str, values: np.ndarray) -> None:
    attr = mesh.attributes.get(name)
    if attr is not None:
        mesh.attributes.remove(attr)
    attr = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
    if len(values):
        attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.float32).ravel())


def _sheet_read_named_scalar(obj, name: str) -> np.ndarray:
    attr = obj.data.attributes.get(name)
    if attr is None:
        available = sorted(str(item.name) for item in obj.data.attributes)
        raise _SheetError(
            "INVALID_PARAM",
            f"Attribute {name!r} was not found on {obj.name!r}. Available attributes: {available}",
            "heatmap.attribute",
            {"object": obj.name, "attribute": name, "available": available},
        )
    data_type = str(attr.data_type)
    domain = str(attr.domain)
    if domain != "POINT":
        raise _SheetError(
            "INVALID_PARAM",
            f"Attribute {name!r} on {obj.name!r} uses domain {domain!r}; heatmap reads POINT attributes.",
            "heatmap.attribute",
        )
    count = len(obj.data.vertices)
    if data_type == "FLOAT":
        values = np.empty(count, dtype=np.float32)
        if count:
            attr.data.foreach_get("value", values)
        return values.astype(np.float64)
    if data_type in ("INT", "INT8", "BOOLEAN"):
        dtype = {"INT": np.int32, "INT8": np.int8, "BOOLEAN": np.bool_}[data_type]
        values = np.empty(count, dtype=dtype)
        if count:
            attr.data.foreach_get("value", values)
        return values.astype(np.float64)
    raise _SheetError(
        "INVALID_PARAM",
        f"Attribute {name!r} on {obj.name!r} has type {data_type!r}; heatmap needs a scalar POINT attribute.",
        "heatmap.attribute",
    )


def _sheet_heatmap_values(obj, heatmap: dict[str, Any]) -> np.ndarray:
    mode = heatmap["mode"]
    if mode == "attribute":
        return _sheet_read_named_scalar(obj, heatmap["attribute"])
    if mode == "curvature":
        from .sculpt.fields import _surface_signals
        from .sculpt.mesh import from_object

        arrays = from_object(obj)
        signed, _normals = _surface_signals(arrays.positions, arrays.triangles)
        return np.abs(signed)
    from .sculpt.renders import displacement_lengths

    if heatmap.get("attribute"):
        return _sheet_read_named_scalar(obj, heatmap["attribute"])
    return displacement_lengths(obj.data).astype(np.float64)


def _sheet_install_heatmaps(item_info: list[dict[str, Any]], heatmap: dict[str, Any]) -> list[tuple[Any, Any]]:
    saved: list[tuple[Any, Any]] = []
    try:
        for info in item_info:
            obj = blinder.data.objects.get(info["object"])
            if obj is None or getattr(obj, "type", None) != "MESH":
                raise _SheetError("INVALID_PARAM", f"{info['object']!r} is not a mesh.", "items")
            mesh = obj.data
            saved.append((mesh, _sheet_capture_attr(mesh, _SHEET_HEATMAP_ATTR)))
            values = _sheet_heatmap_values(obj, heatmap)
            _sheet_write_float(mesh, _SHEET_HEATMAP_ATTR, values)
            mesh.update()
        return saved
    except Exception:
        for mesh, previous in saved:
            _sheet_restore_attr(mesh, _SHEET_HEATMAP_ATTR, previous)
            mesh.update()
        raise


def _sheet_restore_heatmaps(saved: list[tuple[Any, Any]]) -> None:
    for mesh, previous in saved:
        try:
            _sheet_restore_attr(mesh, _SHEET_HEATMAP_ATTR, previous)
            mesh.update()
        except ReferenceError:
            pass


def contact_sheet(
    items=None,
    views=None,
    layout=None,
    framing=None,
    shading=None,
    labels=None,
    annotate=None,
    output=None,
    dry_run=None,
    request_id=None,
    seed=None,
    scale_bar_m=None,
    samples=None,
    engine=None,
    turntable=None,
    heatmap=None,
) -> dict[str, Any]:
    """Render every item under one setup and compose a labeled grid PNG.

    Each cell is a ``render_view`` call with one lens, one resolution, one
    background and one mode. With framing.scale ``common`` every cell uses the
    largest camera distance any item needs, so equal objects have equal pixels
    and size differences stay visible. The scene is not edited: other objects
    are hidden from the render and restored, and no object moves.
    """
    request = request_id if isinstance(request_id, str) else ""
    if request_id is not None and not isinstance(request_id, str):
        return _sheet_fail(_SheetError("INVALID_PARAM", "request_id must be a string.", "request_id"), "")
    started = time.perf_counter()
    try:
        if dry_run is not None and not isinstance(dry_run, bool):
            raise _SheetError("INVALID_PARAM", "dry_run must be a boolean.", "dry_run")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise _SheetError("INVALID_PARAM", "seed must be an integer.", "seed")
        spec = _sheet_parse(
            items, views, layout, framing, shading, labels, annotate, output, scale_bar_m, samples, engine,
            turntable=turntable, heatmap=heatmap,
        )
        geometry = _sheet_layout(spec)
        lens = 50.0
        factor = 1.0 + spec["frame_margin"]
        cw, ch = spec["cell_w"], spec["cell_h"]

        item_info: list[dict[str, Any]] = []
        for name, label in spec["items"]:
            obj = blinder.data.objects.get(name)
            if obj is None:
                names = sorted(o.name for o in blinder.data.objects)
                raise _SheetError(
                    "ITEM_NOT_FOUND",
                    f"No object named {name!r}.",
                    "items",
                    {"object": name, "closest": difflib.get_close_matches(name, names, n=5)},
                )
            try:
                corners, bounds = _collect_target_corners([name])
            except ValueError as exc:
                raise _SheetError("INVALID_PARAM", str(exc), "items", {"object": name}) from exc
            item_info.append({"object": name, "label": label, "corners": corners, "bounds": bounds})

        cell_plan = []
        view_scales: list[float] = []
        orthographic = spec["projection"] == "orthographic"
        for v_index, view in enumerate(spec["views"]):
            each = [
                _sheet_view_distance(i["corners"], Vector(i["bounds"]["center"]), view, lens, cw, ch, factor)
                for i in item_info
            ]
            common = max(each)
            if orthographic:
                if spec["ortho_scale"] is not None:
                    each_scale = [float(spec["ortho_scale"])] * len(item_info)
                else:
                    each_scale = [
                        _compute_ortho_scale(
                            i["corners"],
                            Vector(i["bounds"]["center"]),
                            azimuth_deg=view["azimuth_deg"],
                            elevation_deg=view["elevation_deg"],
                            width=cw,
                            height=ch,
                            margin=factor,
                        )
                        for i in item_info
                    ]
                common_scale = max(each_scale)
                for i_index in range(len(item_info)):
                    d = common if spec["scale_mode"] == "common" else each[i_index]
                    scale = common_scale if spec["scale_mode"] == "common" else each_scale[i_index]
                    cell_plan.append((i_index, v_index, d, scale))
                view_scales.append(_ortho_scale_m_per_px(common_scale, cw, ch))
            else:
                for i_index in range(len(item_info)):
                    d = common if spec["scale_mode"] == "common" else each[i_index]
                    cell_plan.append((i_index, v_index, d, None))
                view_scales.append(_sheet_m_per_px(common, lens, cw, ch))
        cell_plan.sort(key=lambda t: (t[0], t[1]))

        bar: dict[str, Any] | None = None
        if spec["want_bar"]:
            scale0 = view_scales[0]
            width_m = spec["scale_bar_m"]
            if width_m is None:
                limit = geometry["size_px"][0] // 4
                width_m = 10.0 ** math.floor(math.log10(max(scale0 * limit, 1e-9)))
                for mult in (5.0, 2.0):
                    if width_m * mult / scale0 <= limit:
                        width_m *= mult
                        break
            length_px = max(1, int(round(width_m / scale0)))
            if length_px > geometry["size_px"][0] - 2 * spec["margin"]:
                raise _SheetError(
                    "INVALID_PARAM",
                    f"scale_bar_m {width_m} is {length_px} px, wider than the sheet.",
                    "scale_bar_m",
                    {"length_px": length_px},
                )
            fx, fy, _fw, _fh = geometry["footer_rect"]
            bar = {
                "width_m": width_m,
                "length_px": length_px,
                "scale_m_per_px": scale0,
                "view": 0,
                "rect": [spec["margin"], fy + 4, length_px, _SHEET_BAR_H],
                "caption": f"{width_m:g} M",
            }

        setup = {
            "engine": "cycles",
            "mode": spec["mode"],
            "samples": spec["samples"],
            "lens_mm": lens,
            "sensor_mm": _SHEET_SENSOR_MM,
            "framing": {"scale": spec["scale_mode"], "margin": spec["frame_margin"]},
            "cameras": [
                {
                    "view": i,
                    "azimuth_deg": v["azimuth_deg"],
                    "elevation_deg": v["elevation_deg"],
                    "name": v["name"],
                    "ortho": orthographic,
                    "fov_deg": round(2 * math.degrees(math.atan(_SHEET_SENSOR_MM * 0.5 / lens)), 6),
                    **(
                        {"scale_m_per_px": round(view_scales[i], 9)}
                        if orthographic
                        else {}
                    ),
                }
                for i, v in enumerate(spec["views"])
            ],
            "distance_m": [round(d, 6) for (_i, _v, d, _s) in cell_plan],
            "scale_m_per_px": [round(s, 9) for s in view_scales],
            "background": list(spec["background"]),
            "light": "studio rig of blinder_render_view",
        }
        if spec["heatmap"] is not None:
            heat = spec["heatmap"]
            setup["heatmap"] = {
                "mode": heat["mode"],
                "attribute": heat["attribute"],
                "palette": heat["palette"],
                "range": list(heat["range"]) if heat["range"] is not None else None,
            }
        setup["setup_hash"] = hashlib.sha256(json.dumps(setup, sort_keys=True).encode()).hexdigest()

        sheet_path = spec["output_path"] or os.path.join(tempfile.gettempdir(), f"blinder_contact_sheet_{os.getpid()}.png")
        sheet_path = os.path.abspath(sheet_path)
        payload: dict[str, Any] = {
            "ok": True,
            "request_id": request,
            "committed": False,
            "dry_run": bool(dry_run),
            "device": {"engine": "cycles"},
            "size_px": geometry["size_px"],
            "layout": {
                "columns": geometry["columns"],
                "rows": geometry["rows"],
                "cell_px": [cw, ch],
                "gap_px": spec["gap"],
                "margin_px": spec["margin"],
                "label_h": geometry["label_h"],
                "origin": "top_left",
                "cells": geometry["cells"],
                "footer_rect": geometry["footer_rect"],
            },
            "setup": setup,
            "scale_m_per_px": view_scales,
            "items": [{"object": i["object"], "label": i["label"], "bbox": i["bounds"]} for i in item_info],
            "paths": {},
            "warnings": [],
        }
        if orthographic:
            payload["ortho"] = True
            payload["views"] = [
                {
                    "name": v["name"],
                    "ortho": True,
                    "scale_m_per_px": view_scales[i],
                }
                for i, v in enumerate(spec["views"])
            ]
        if bar is not None:
            payload["scale_bar"] = bar
        if dry_run:
            payload["stats"] = {"cells": len(cell_plan), "render_ms": 0.0}
            payload["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
            return payload

        scene_bg = (*spec["background"], 1.0)
        tmp_dir = tempfile.mkdtemp(prefix="blinder_contact_sheet_")
        width, height = geometry["size_px"]
        canvas = np.empty((height, width, 4), dtype=np.float32)
        canvas[:, :, :3] = np.asarray(spec["background"], dtype=np.float32)
        canvas[:, :, 3] = 1.0
        render_started = time.perf_counter()
        heatmap_saved: list[tuple[Any, Any]] = []
        render_mode = "attribute" if spec["heatmap"] is not None else spec["mode"]
        try:
            if spec["heatmap"] is not None:
                heatmap_saved = _sheet_install_heatmaps(item_info, spec["heatmap"])
            for slot, (i_index, v_index, dist, cell_ortho_scale) in enumerate(cell_plan):
                info = item_info[i_index]
                view = spec["views"][v_index]
                cell_path = os.path.join(tmp_dir, f"cell_{slot:03d}.png")
                saved: list[tuple[str, bool]] = []
                try:
                    _hide_non_targets([info["object"]], saved)
                    view_kwargs: dict[str, Any] = {
                        "targets": [info["object"]],
                        "view": view["name"],
                        "azimuth_deg": view["azimuth_deg"],
                        "elevation_deg": view["elevation_deg"],
                        "resolution": (cw, ch),
                        "samples": spec["samples"],
                        "lens": lens,
                        "margin": factor,
                        "background_color": scene_bg,
                        "use_denoising": False,
                        "mode": render_mode,
                        "look_at": info["bounds"]["center"],
                        "distance": dist,
                    }
                    if orthographic:
                        view_kwargs["projection"] = "orthographic"
                        view_kwargs["ortho_scale"] = cell_ortho_scale
                    if spec["heatmap"] is not None:
                        heat = spec["heatmap"]
                        view_kwargs["attribute"] = _SHEET_HEATMAP_ATTR
                        view_kwargs["attribute_palette"] = heat["palette"]
                        view_kwargs["auto_light"] = False
                        if heat["range"] is not None:
                            view_kwargs["attribute_range"] = list(heat["range"])
                    render_view(cell_path, **view_kwargs)
                finally:
                    _restore_hide_render(saved)
                tile = _sheet_read_top_down(cell_path)
                rect = geometry["cells"][slot]["rect"]
                x, y, w, h = rect
                canvas[y : y + h, x : x + w, :] = tile[:h, :w, :]
                if spec["show_labels"]:
                    lx, ly, lw, lh = geometry["cells"][slot]["label_rect"]
                    s = geometry["glyph_scale"]
                    caption = _sheet_caption(
                        info["label"],
                        view["name"] if len(spec["views"]) > 1 else "",
                        s,
                        lw - 4,
                    )
                    _sheet_stamp_text(canvas, caption, lx + 2, ly + (lh - 7 * s) // 2, s, lw - 4, _SHEET_LABEL_FG + (1.0,))
        finally:
            if heatmap_saved:
                _sheet_restore_heatmaps(heatmap_saved)
            shutil.rmtree(tmp_dir, ignore_errors=True)
        render_ms = (time.perf_counter() - render_started) * 1000.0

        if bar is not None:
            bx, by, bw, bh = bar["rect"]
            canvas[by : by + bh, bx : bx + bw, :3] = 1.0
            s = geometry["glyph_scale"]
            _sheet_stamp_text(canvas, bar["caption"], bx, by + bh + 4, s, width - bx, (1.0, 1.0, 1.0, 1.0))

        os.makedirs(os.path.dirname(sheet_path) or ".", exist_ok=True)
        out_img = blinder.data.images.new("__blinder_contact_sheet_labeled", width=width, height=height, alpha=True)
        try:
            out_img.pixels.foreach_set(np.flipud(canvas).ravel())
            out_img.filepath_raw = sheet_path
            out_img.file_format = "PNG"
            out_img.save()
        finally:
            blinder.data.images.remove(out_img)
        payload["paths"] = {"sheet": sheet_path}
        payload["stats"] = {"cells": len(cell_plan), "render_ms": round(render_ms, 3)}
        payload["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return payload
    except _SheetError as exc:
        return _sheet_fail(exc, request)


__all__ = [
    "NAMED_VIEWS",
    "RENDER_MODES",
    "mode_names",
    "no_denoise_modes",
    "report_modes",
    "VIDEO_MOVES",
    "check_frame_obstruction",
    "configure_render",
    "probe_render_devices",
    "compare_to_reference",
    "contact_sheet",
    "register_reference",
    "render_multiview",
    "render_preview_arc",
    "render_video",
    "render_view",
    "set_color_management",
    "available_view_transforms",
]
