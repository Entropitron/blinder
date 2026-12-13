# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless Cycles GPU/CPU probe, configuration, and auto-framed multi-view diagnostic renders."""

from __future__ import annotations

import colorsys
import contextlib
import math
import os
import time
from typing import Any, Iterable, Iterator, Sequence

import blinder
import numpy as np
from mathutils import Vector

from . import api

_GPU_BACKEND_PRIORITY = ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI")

# Set BLINDER_DISABLE_GPU=1 to make the probe treat the host as CPU-only. CI
# uses it on hosted macOS runners, where AUTO would otherwise pick the
# paravirtual Metal device and every process recompiles Cycles Metal kernels.
_DISABLE_GPU_ENV = "BLINDER_DISABLE_GPU"


def _gpu_disabled_by_env() -> bool:
    return os.environ.get(_DISABLE_GPU_ENV, "").strip().lower() not in ("", "0", "false", "no", "off")

RENDER_MODES: tuple[str, ...] = (
    "beauty",
    "clay",
    "face_orientation",
    "uv_checker",
    "wireframe",
    "object_id",
)

# Emission color diagnostics encode the answer in exact pixels. OIDN (AUTO when
# compiled in) softens those patterns at low sample counts — the UV checker std
# drops from ~0.259 to ~0.248 — so they stay undenoised, like object_id.
_NO_DENOISE_MODES = frozenset({"face_orientation", "uv_checker", "object_id"})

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
            compiled_backends.append(backend)
            if gpu_disabled:
                continue
            try:
                cprefs.get_devices()
            except Exception:
                continue
            gpu_devices = [d for d in cprefs.devices if d.type == backend]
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
            if prefer_gpu and gpu_devices and chosen_backend == "NONE":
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
) -> dict[str, Any]:
    """Configure headless Cycles rendering with automatic GPU -> CPU fallback."""
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")

    dev_mode = str(device).upper()
    if dev_mode not in ("AUTO", "GPU", "CPU"):
        raise ValueError(f"device must be 'AUTO', 'GPU', or 'CPU', got {device!r}")

    probe = probe_render_devices(prefer_gpu=(dev_mode != "CPU"), apply=True)
    if not probe["cycles_available"]:
        raise RuntimeError("Cycles is not compiled or enabled in this Blinder build")

    scene.render.engine = "CYCLES"
    scene.cycles.device = probe["selected_device"]
    scene.cycles.samples = max(int(samples), 1)
    scene.cycles.use_adaptive_sampling = False

    oidn_available = probe["capabilities"]["openimagedenoise"]
    if use_denoising == "AUTO":
        scene.cycles.use_denoising = bool(oidn_available)
    elif bool(use_denoising):
        scene.cycles.use_denoising = bool(oidn_available)
    else:
        scene.cycles.use_denoising = False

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
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)

    # Direction from center toward camera (az=0 -> -Y front, az=90 -> +X right).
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
        if not temp_world.use_nodes:
            temp_world.use_nodes = True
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


def _build_diagnostic_material(mode: str) -> blinder.types.Material:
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
        wf.inputs["Size"].default_value = 1.5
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

    raise ValueError(f"Unsupported diagnostic render mode: {mode!r}")


@contextlib.contextmanager
def _diagnostic_render_override(
    scene: blinder.types.Scene,
    mode: str,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None,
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
    diag_mat = _build_diagnostic_material(mode)

    neutralize_cm = mode in ("face_orientation", "uv_checker", "object_id")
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
) -> dict[str, Any]:
    """Render one or more Cycles diagnostic views cleanly without mutating scene state.

    The camera frames the target bounds unless ``look_at`` and ``distance`` are
    both set, or ``camera`` names an existing camera. ``look_at`` is the point
    the view aims at. ``distance`` is how far the camera sits from that point
    along the view direction. An existing camera is used as-is and is not deleted.

    An existing ``BlinderLightingRig`` (or any light tagged ``blinder_lighting_rig``) is left
    in place instead of adding the flat fallback studio rig. ``lighting_preset`` temporarily
    builds that preset for the render and removes it before returning.
    """
    import blinder
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    if not views:
        raise ValueError("views must contain at least one viewpoint")
    mode_key = str(mode).strip().lower()
    if mode_key not in RENDER_MODES:
        raise ValueError(f"Unknown render mode {mode!r}; supported modes: {list(RENDER_MODES)}")

    os.makedirs(output_dir, exist_ok=True)
    started = time.monotonic()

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
        "color_mode": scene.render.image_settings.color_mode,
        "color_depth": scene.render.image_settings.color_depth,
        "samples": scene.cycles.samples if hasattr(scene, "cycles") else None,
        "device": scene.cycles.device if hasattr(scene, "cycles") else None,
        "use_denoising": scene.cycles.use_denoising if hasattr(scene, "cycles") else None,
        "use_adaptive_sampling": scene.cycles.use_adaptive_sampling if hasattr(scene, "cycles") else None,
        "cycles_prefs": _snapshot_cycles_prefs(),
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

        from . import lighting as lighting_mod

        if lighting_preset and mode_key != "object_id":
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
        elif auto_light and mode_key != "object_id" and not lighting_mod.scene_has_lighting_rig(scene):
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

        w, h = int(resolution[0]), int(resolution[1])
        rendered_views: list[dict[str, Any]] = []
        image_paths: list[str] = []

        with _diagnostic_render_override(scene, mode_key, targets) as legend:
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
                lighting_mod.orient_cyclorama_to_camera(az)

                safe_name = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in vname)
                filename = f"{safe_prefix}_{idx:02d}_{safe_name}.png"
                out_path = os.path.abspath(os.path.join(output_dir, filename))
                scene.render.filepath = out_path
                blinder.ops.render.render(write_still=True)

                if not os.path.isfile(out_path):
                    raise RuntimeError(f"Render did not write expected output file: {out_path}")
                image_paths.append(out_path)
                rendered_views.append(
                    {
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
                    }
                )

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
        return res_payload
    finally:
        # Camera teardown, temporary preset removal, and render-state restore are
        # independent: a failure in one must not skip unhiding the caller's rig
        # or putting the previous world back.
        try:
            scene.camera = prev_state["camera"]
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
        scene.render.image_settings.file_format = prev_state["file_format"]
        scene.render.image_settings.color_mode = prev_state["color_mode"]
        scene.render.image_settings.color_depth = prev_state["color_depth"]
        if hasattr(scene, "cycles") and prev_state["samples"] is not None:
            scene.cycles.samples = prev_state["samples"]
            scene.cycles.device = prev_state["device"]
            scene.cycles.use_denoising = prev_state["use_denoising"]
            scene.cycles.use_adaptive_sampling = prev_state["use_adaptive_sampling"]
        _restore_cycles_prefs(prev_state["cycles_prefs"])


# Registered reference images, keyed by (object name, named view).
_REFERENCES: dict[tuple[str, str], dict[str, Any]] = {}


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
    """Foreground mask. Transparent pixels use alpha; opaque renders use luminance against a dark background."""
    alpha = rgba[:, :, 3]
    if float(alpha.min()) < 0.99:
        return alpha >= 0.5
    luma = rgba[:, :, 0] * 0.2126 + rgba[:, :, 1] * 0.7152 + rgba[:, :, 2] * 0.0722
    return luma >= 0.02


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
    """Silhouette intersection-over-union of a render against the registered reference."""
    view_name = view.strip().lower()
    key = (object_name, view_name)
    if key not in _REFERENCES:
        raise KeyError(f"No reference registered for object {object_name!r} view {view_name!r}")
    reference = _REFERENCES[key]
    rendered = _load_rgba(render_path)
    target = _load_rgba(reference["filepath"])
    if rendered.shape != target.shape:
        raise ValueError(
            f"Render is {rendered.shape[1]}x{rendered.shape[0]} and reference "
            f"{reference['filepath']!r} is {target.shape[1]}x{target.shape[0]}"
        )
    render_mask = _silhouette(rendered)
    reference_mask = _silhouette(target)
    intersection = int(np.logical_and(render_mask, reference_mask).sum())
    union = int(np.logical_or(render_mask, reference_mask).sum())
    iou = 1.0 if union == 0 else intersection / union
    return {
        "object": object_name,
        "view": view_name,
        "reference": reference["filepath"],
        "silhouette_iou": iou,
        "intersection": intersection,
        "union": union,
        "render_pixels": int(render_mask.sum()),
        "reference_pixels": int(reference_mask.sum()),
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
) -> dict[str, Any]:
    """Render a single diagnostic PNG directly to `filepath`.

    The camera frames the targets unless ``look_at`` and ``distance`` are both
    set, or ``camera`` names an existing camera.
    """
    abs_path = os.path.abspath(filepath)
    out_dir = os.path.dirname(abs_path) or "."
    vname, az, el = _resolve_view_spec(view, azimuth_deg=azimuth_deg, elevation_deg=elevation_deg)
    tmp_prefix = f"__blinder_single_{os.getpid()}"
    rendered_tmp: str | None = None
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
        )
        rendered = res["views"][0]
        rendered_tmp = rendered["filepath"]
        os.replace(rendered_tmp, abs_path)
        rendered_tmp = None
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
    }
    if "object_id_legend" in res:
        out["object_id_legend"] = res["object_id_legend"]
    if compare_to is not None:
        if not isinstance(compare_to, str) or not compare_to.strip():
            raise ValueError("'compare_to' must be the object name of a registered reference")
        out["comparison"] = compare_to_reference(abs_path, object_name=compare_to, view=vname)
    return out


__all__ = [
    "NAMED_VIEWS",
    "RENDER_MODES",
    "configure_render",
    "probe_render_devices",
    "compare_to_reference",
    "register_reference",
    "render_multiview",
    "render_view",
]
