# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Curated headless lighting rigs and lookdev backdrops for Blinder.

Presets are stateless: they never touch the global selection, they scale light
distances, sizes, and energies to the subject bounding box, and every datablock
they create is tagged ``blinder_lighting_rig`` so it can be removed without
touching user assets.

Blender 5.3 replaced the legacy ``NISHITA`` sky enum with the physical Nishita
models ``MULTIPLE_SCATTERING`` (default) and ``SINGLE_SCATTERING``. Dust is the
RNA property ``aerosol_density``; the public parameter remains ``dust_density``.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Iterable, Sequence

import bmesh
import blinder
from mathutils import Vector

from . import api

RIG_PROP = "blinder_lighting_rig"
SPEC_PROP = "blinder_lighting_spec"
COLLECTION_PROP = "blinder_lighting_collection"
PRESET_PROP = "blinder_lighting_preset"
DEFAULT_COLLECTION = "BlinderLightingRig"

# Blender 5.3 ShaderNodeTexSky.sky_type for the physical Nishita model.
_NISHITA_SKY_TYPE = "MULTIPLE_SCATTERING"

_COMMON_DEFAULTS: dict[str, Any] = {
    "intensity": 1.0,
    "rotation_deg": 0.0,
    "color_temp_shift": 0.0,
    "backdrop": False,
    "backdrop_color": [0.18, 0.18, 0.18, 1.0],
    "backdrop_roughness": 0.65,
    "hdri_path": None,
    "sun_elevation_deg": 35.0,
    "sun_rotation_deg": 45.0,
    "air_density": 1.0,
    "dust_density": 1.0,
    "strength": 1.0,
    "collection_name": DEFAULT_COLLECTION,
    "targets": None,
}

_LIGHTING_PARAM_KEYS = frozenset(_COMMON_DEFAULTS.keys()) | {"preset", "background_color"}


def _preset(
    description: str,
    *,
    background_color: list[float],
    world_strength: float,
    kind: str,
    lights: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    defaults = dict(_COMMON_DEFAULTS)
    defaults["background_color"] = list(background_color)
    return {
        "description": description,
        "defaults": defaults,
        "kind": kind,
        "world_color": list(background_color),
        "world_strength": float(world_strength),
        "lights": list(lights or []),
    }


LIGHTING_PRESETS: dict[str, dict[str, Any]] = {
    "studio_three_point": _preset(
        "Classic three-point studio: warm soft key, cool fill, crisp rim, and a subtle neutral dark-gray world.",
        background_color=[0.045, 0.045, 0.05, 1.0],
        world_strength=0.22,
        kind="solid",
        lights=[
            {
                "name": "Key",
                "type": "AREA",
                "offset": (1.55, -1.75, 1.95),
                "energy": 320.0,
                "size": 1.45,
                "color": (1.0, 0.74, 0.52),
            },
            {
                "name": "Fill",
                "type": "AREA",
                "offset": (-1.95, -1.15, 0.85),
                "energy": 95.0,
                "size": 2.15,
                "color": (0.58, 0.72, 1.0),
            },
            {
                "name": "Rim",
                "type": "AREA",
                "offset": (0.2, 2.35, 1.65),
                "energy": 150.0,
                "size": 0.42,
                "color": (0.9, 0.94, 1.0),
            },
        ],
    ),
    "softbox_product": _preset(
        "Bright overhead and dual flank softboxes with a clean high-key studio world for product hero shots.",
        background_color=[0.82, 0.83, 0.86, 1.0],
        world_strength=1.15,
        kind="solid",
        lights=[
            {
                "name": "Overhead",
                "type": "AREA",
                "offset": (0.0, -0.15, 2.35),
                "energy": 620.0,
                "size": 2.8,
                "color": (1.0, 1.0, 1.0),
            },
            {
                "name": "FlankLeft",
                "type": "AREA",
                "offset": (-2.05, -0.55, 1.05),
                "energy": 220.0,
                "size": 1.9,
                "color": (0.96, 0.97, 1.0),
            },
            {
                "name": "FlankRight",
                "type": "AREA",
                "offset": (2.05, -0.55, 1.05),
                "energy": 220.0,
                "size": 1.9,
                "color": (1.0, 0.98, 0.96),
            },
        ],
    ),
    "outdoor_sun_sky": _preset(
        "Physical Blender 5.3 Cycles Nishita sky (ShaderNodeTexSky sky_type MULTIPLE_SCATTERING) "
        "with a sun disc. Configure sun_elevation_deg, sun_rotation_deg, air_density, dust_density, and strength.",
        background_color=[0.55, 0.72, 0.95, 1.0],
        world_strength=1.0,
        kind="nishita",
        lights=[],
    ),
    "dramatic_rim": _preset(
        "Moody low-key hero lighting: a high-contrast crisp rim, a cool low fill, and a near-black backdrop.",
        background_color=[0.008, 0.008, 0.012, 1.0],
        world_strength=0.04,
        kind="solid",
        lights=[
            {
                "name": "Rim",
                "type": "AREA",
                "offset": (0.35, 2.55, 1.85),
                "energy": 520.0,
                "size": 0.28,
                "color": (0.78, 0.86, 1.0),
            },
            {
                "name": "Fill",
                "type": "AREA",
                "offset": (-1.35, -1.9, 0.28),
                "energy": 18.0,
                "size": 1.35,
                "color": (0.45, 0.58, 1.0),
            },
            {
                "name": "Key",
                "type": "AREA",
                "offset": (1.1, -2.1, 0.55),
                "energy": 12.0,
                "size": 0.9,
                "color": (0.7, 0.62, 0.55),
            },
        ],
    ),
    "gallery_top": _preset(
        "Warm museum overhead spotlight plus a soft bounce fill for interior and sculpture display.",
        background_color=[0.11, 0.085, 0.065, 1.0],
        world_strength=0.28,
        kind="solid",
        lights=[
            {
                "name": "Spot",
                "type": "SPOT",
                "offset": (0.15, -0.35, 3.15),
                "energy": 700.0,
                "size": 0.55,
                "spot_deg": 38.0,
                "spot_blend": 0.35,
                "color": (1.0, 0.78, 0.52),
            },
            {
                "name": "Bounce",
                "type": "AREA",
                "offset": (-0.15, -2.35, 0.45),
                "energy": 55.0,
                "size": 2.6,
                "color": (0.95, 0.9, 0.82),
            },
        ],
    ),
    "hdri_environment": _preset(
        "User HDRI/EXR (or any environment image) on ShaderNodeTexEnvironment feeding the world background. "
        "rotation_deg spins the map about Z and strength scales it. Raises ValueError if hdri_path is missing.",
        background_color=[0.2, 0.2, 0.2, 1.0],
        world_strength=1.0,
        kind="hdri",
        lights=[],
    ),
}


def list_lighting_presets() -> dict[str, Any]:
    """Return the lighting catalog with descriptions and default parameters."""
    presets: dict[str, Any] = {}
    for name, spec in LIGHTING_PRESETS.items():
        presets[name] = {
            "description": spec["description"],
            "defaults": {key: _copy_param(val) for key, val in spec["defaults"].items()},
        }
    return {"count": len(presets), "presets": presets}


def normalize_lighting_spec(spec: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate and fill a Scene IR ``lighting`` dict. ``None`` clears lighting."""
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise TypeError("'lighting' must be a dict or null")
    unknown = set(spec.keys()) - _LIGHTING_PARAM_KEYS
    if unknown:
        raise ValueError(f"Unknown lighting keys: {sorted(unknown)}")

    preset = spec.get("preset", "studio_three_point")
    if not isinstance(preset, str) or preset not in LIGHTING_PRESETS:
        raise ValueError(
            f"Unknown lighting preset {preset!r}. Available: {sorted(LIGHTING_PRESETS)}"
        )
    base = LIGHTING_PRESETS[preset]["defaults"]
    out: dict[str, Any] = {"preset": preset}
    for key, default in base.items():
        if key in spec and spec[key] is not None:
            out[key] = _coerce_lighting_value(key, spec[key])
        elif key in spec and spec[key] is None and key in ("hdri_path", "targets", "background_color"):
            out[key] = None if key != "background_color" else list(base["background_color"])
        else:
            out[key] = _copy_param(default)
    if "background_color" in spec and spec["background_color"] is not None:
        out["background_color"] = _coerce_lighting_value("background_color", spec["background_color"])
    else:
        out["background_color"] = list(base["background_color"])
    return out


def setup_lighting(
    preset: str = "studio_three_point",
    *,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    intensity: float = 1.0,
    rotation_deg: float = 0.0,
    color_temp_shift: float = 0.0,
    background_color: Sequence[float] | None = None,
    backdrop: bool = False,
    backdrop_color: Sequence[float] = (0.18, 0.18, 0.18, 1.0),
    backdrop_roughness: float = 0.65,
    hdri_path: str | None = None,
    sun_elevation_deg: float = 35.0,
    sun_rotation_deg: float = 45.0,
    air_density: float = 1.0,
    dust_density: float = 1.0,
    strength: float = 1.0,
    collection_name: str = DEFAULT_COLLECTION,
    replace: bool = True,
) -> dict[str, Any]:
    """Build a curated lighting rig scaled to ``targets`` (or the scene's non-rig meshes).

    An empty scene uses unit bounds centered at the origin. Created objects, the
    backdrop, and the world are tagged ``blinder_lighting_rig`` and linked under
    ``collection_name``. ``replace=True`` removes a previous Blinder rig in that
    collection before building the new one and never deletes untagged assets.
    Diagnostic renders yaw the cyclorama so its wall stays opposite the camera.
    """
    import blinder
    if not isinstance(preset, str) or preset not in LIGHTING_PRESETS:
        raise ValueError(
            f"Unknown lighting preset {preset!r}. Available: {sorted(LIGHTING_PRESETS)}"
        )
    if not isinstance(collection_name, str) or not collection_name.strip():
        raise ValueError("'collection_name' must be a non-empty string")
    collection_name = collection_name.strip()
    spec_def = LIGHTING_PRESETS[preset]
    kind = spec_def["kind"]

    intensity_v = _as_finite(intensity, "intensity")
    if intensity_v < 0.0:
        raise ValueError("'intensity' must be >= 0")
    rotation_v = _as_finite(rotation_deg, "rotation_deg")
    shift_v = _as_finite(color_temp_shift, "color_temp_shift")
    rough_v = _as_finite(backdrop_roughness, "backdrop_roughness")
    if not 0.0 <= rough_v <= 1.0:
        raise ValueError("'backdrop_roughness' must be between 0 and 1")
    sun_elev = _as_finite(sun_elevation_deg, "sun_elevation_deg")
    sun_rot = _as_finite(sun_rotation_deg, "sun_rotation_deg")
    air_v = _as_finite(air_density, "air_density")
    dust_v = _as_finite(dust_density, "dust_density")
    strength_v = _as_finite(strength, "strength")
    if air_v < 0.0 or dust_v < 0.0 or strength_v < 0.0:
        raise ValueError("'air_density', 'dust_density', and 'strength' must be >= 0")
    if not isinstance(backdrop, bool) or not isinstance(replace, bool):
        raise TypeError("'backdrop' and 'replace' must be booleans")

    hdri_probe: blinder.types.Image | None = None
    if kind == "hdri":
        if not isinstance(hdri_path, str) or not hdri_path.strip():
            raise ValueError(
                "hdri_environment requires hdri_path pointing at an existing HDRI, EXR, or image file"
            )
        hdri_abs = os.path.abspath(hdri_path)
        if not os.path.isfile(hdri_abs):
            raise ValueError(f"hdri_path does not exist or is not a file: {hdri_path!r}")
        # Load before touching the scene so a corrupt image cannot wipe an existing rig.
        hdri_probe = _load_hdri_image(hdri_abs)
    else:
        hdri_abs = os.path.abspath(hdri_path) if isinstance(hdri_path, str) and hdri_path.strip() else None

    scene = blinder.context.scene
    if scene is None:
        _drop_orphan_image(hdri_probe)
        raise RuntimeError("No active scene available")

    previous_world_name: str | None = None
    previous_was_this_rig = False
    if scene.world is not None:
        previous_world_name = scene.world.name
        previous_was_this_rig = _world_matches(scene.world, collection_name)

    if replace:
        clear_lighting(collection_name=collection_name, reset_world=True)

    try:
        bounds = _subject_bounds(targets)
        center = Vector(bounds["center"])
        radius = float(bounds["radius"])
        ground_z = float(bounds["ground_z"])

        target_names: list[str] | None
        if targets is None:
            target_names = None
        else:
            target_names = [obj.name for obj in api._resolve_objects(targets)]

        world_color = (
            list(api._rgba(background_color))
            if background_color is not None
            else list(spec_def["world_color"])
        )
        backdrop_rgba = list(api._rgba(backdrop_color))

        params: dict[str, Any] = {
            "preset": preset,
            "intensity": round(intensity_v, 6),
            "rotation_deg": round(rotation_v, 6),
            "color_temp_shift": round(shift_v, 6),
            "background_color": [round(c, 6) for c in world_color],
            "backdrop": bool(backdrop),
            "backdrop_color": [round(c, 6) for c in backdrop_rgba],
            "backdrop_roughness": round(rough_v, 6),
            "hdri_path": hdri_abs,
            "sun_elevation_deg": round(sun_elev, 6),
            "sun_rotation_deg": round(sun_rot, 6),
            "air_density": round(air_v, 6),
            "dust_density": round(dust_v, 6),
            "strength": round(strength_v, 6),
            "collection_name": collection_name,
            "targets": target_names,
        }

        collection = _ensure_collection(scene, collection_name)
        collection[RIG_PROP] = True
        collection[PRESET_PROP] = preset
        collection[SPEC_PROP] = json.dumps(params)

        world = _build_world(
            scene,
            preset=preset,
            kind=kind,
            collection_name=collection_name,
            color=world_color,
            strength=float(spec_def["world_strength"]) * strength_v * max(intensity_v, 0.0),
            hdri_path=hdri_abs,
            rotation_deg=rotation_v,
            sun_elevation_deg=sun_elev,
            sun_rotation_deg=sun_rot + (rotation_v if kind == "nishita" else 0.0),
            air_density=air_v,
            dust_density=dust_v,
            params=params,
        )

        lights: list[dict[str, Any]] = []
        for light_def in spec_def["lights"]:
            info = _create_rig_light(
                light_def,
                center=center,
                radius=radius,
                rotation_deg=rotation_v,
                intensity=intensity_v,
                color_temp_shift=shift_v,
                collection=collection,
                collection_name=collection_name,
            )
            lights.append(info)

        backdrop_name: str | None = None
        if backdrop:
            backdrop_obj = _create_cyclorama(
                center=center,
                radius=radius,
                ground_z=ground_z,
                color=backdrop_rgba,
                roughness=rough_v,
                collection=collection,
                collection_name=collection_name,
            )
            backdrop_name = backdrop_obj.name

        return {
            "preset": preset,
            "collection": collection.name,
            "lights": lights,
            "world": None if world is None else world.name,
            "backdrop_object": backdrop_name,
            "subject_center": [round(float(v), 6) for v in center],
            "subject_radius": round(radius, 6),
            "params": params,
        }
    except Exception:
        try:
            clear_lighting(collection_name=collection_name, reset_world=True)
        except Exception:
            pass
        _drop_orphan_image(hdri_probe)
        if not previous_was_this_rig and previous_world_name and scene is not None:
            restored = blinder.data.worlds.get(previous_world_name)
            if restored is not None:
                scene.world = restored
        raise


def clear_lighting(
    *,
    collection_name: str = DEFAULT_COLLECTION,
    reset_world: bool = False,
) -> dict[str, Any]:
    """Remove Blinder lighting-rig objects tagged ``blinder_lighting_rig``.

    Only objects belonging to ``collection_name`` are deleted. Untagged user
    assets stay. Orphan rig light and mesh datablocks are purged. When
    ``reset_world`` is true, a tagged world created for this collection is
    removed and the scene world is cleared if it was that world.
    """
    if not isinstance(collection_name, str) or not collection_name.strip():
        raise ValueError("'collection_name' must be a non-empty string")
    if not isinstance(reset_world, bool):
        raise TypeError("'reset_world' must be a boolean")
    collection_name = collection_name.strip()

    removed = api.delete(_rig_objects(collection_name), purge_data=True) if _rig_objects(collection_name) else []
    # delete() already unlinked objects; sweep datablocks tagged by us that are now orphaned.
    removed_data = _purge_orphan_rig_data()

    removed_collection = False
    col = blinder.data.collections.get(collection_name)
    if col is not None and len(col.objects) == 0 and len(col.children) == 0:
        _unlink_collection(col)
        if col.users == 0:
            blinder.data.collections.remove(col)
            removed_collection = True

    world_reset = False
    removed_worlds: list[str] = []
    if reset_world:
        scene = blinder.context.scene
        if scene is not None and scene.world is not None and _world_matches(scene.world, collection_name):
            scene.world = None
            world_reset = True
        for world in list(blinder.data.worlds):
            if _world_matches(world, collection_name) and world.users == 0:
                removed_worlds.append(world.name)
                _release_world_images(world)
                blinder.data.worlds.remove(world)
        removed_data.extend(_purge_orphan_rig_data())

    return {
        "removed_objects": removed,
        "removed_collection": removed_collection,
        "world_reset": world_reset,
        "removed_worlds": removed_worlds,
        "removed_datablocks": removed_data,
        "collection_name": collection_name,
    }


def current_lighting_spec() -> dict[str, Any] | None:
    """Return the live rig's stored lighting spec, or ``None`` when no rig is active."""
    scene = blinder.context.scene
    raw: Any = None
    world = scene.world if scene is not None else None
    if world is not None and bool(world.get(RIG_PROP)):
        raw = world.get(SPEC_PROP)
    if raw is None:
        for col in blinder.data.collections:
            if col.get(RIG_PROP) and col.get(SPEC_PROP):
                raw = col.get(SPEC_PROP)
                break
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            try:
                return normalize_lighting_spec(parsed)
            except (TypeError, ValueError):
                return parsed
    if world is not None and bool(world.get(RIG_PROP)):
        preset = world.get(PRESET_PROP) or "studio_three_point"
        if isinstance(preset, str) and preset in LIGHTING_PRESETS:
            return normalize_lighting_spec({"preset": preset})
    if any(bool(obj.get(RIG_PROP)) for obj in blinder.data.objects):
        return normalize_lighting_spec({"preset": "studio_three_point"})
    return None


def scene_has_lighting_rig(scene: blinder.types.Scene | None = None) -> bool:
    """True when a tagged Blinder lighting world or rig light is already in the scene."""
    scene = scene or blinder.context.scene
    if scene is not None and scene.world is not None and bool(scene.world.get(RIG_PROP)):
        return True
    for obj in blinder.data.objects:
        if obj.get(RIG_PROP) and obj.type == "LIGHT" and not obj.hide_render:
            return True
    col = blinder.data.collections.get(DEFAULT_COLLECTION)
    if col is not None and any(bool(obj.get(RIG_PROP)) for obj in col.all_objects):
        return True
    return False


def _copy_param(value: Any) -> Any:
    if isinstance(value, list):
        return list(value)
    return value


def _as_finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"'{label}' must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"'{label}' must be finite")
    return number


def _coerce_lighting_value(key: str, value: Any) -> Any:
    if key in ("intensity", "rotation_deg", "color_temp_shift", "backdrop_roughness", "sun_elevation_deg", "sun_rotation_deg", "air_density", "dust_density", "strength"):
        return round(_as_finite(value, key), 6)
    if key == "backdrop":
        if not isinstance(value, bool):
            raise TypeError("'backdrop' must be a boolean")
        return value
    if key in ("background_color", "backdrop_color"):
        rgba = api._rgba(value)
        return [round(float(c), 6) for c in rgba]
    if key == "hdri_path":
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("'hdri_path' must be a string or null")
        return value
    if key == "collection_name":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("'collection_name' must be a non-empty string")
        return value.strip()
    if key == "targets":
        if value is None:
            return None
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("'targets' names must be non-empty")
            return [value]
        if not isinstance(value, (list, tuple)):
            raise TypeError("'targets' must be a list of object names or null")
        names: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("'targets' must be object names")
            names.append(item)
        return names
    raise ValueError(f"Unsupported lighting field {key!r}")


def _subject_bounds(targets: api.ObjectRef | Iterable[api.ObjectRef] | None) -> dict[str, Any]:
    """World AABB of the subject. Empty scenes fall back to a unit cube at the origin."""
    api.sync()
    if targets is None:
        objs = [
            obj
            for obj in blinder.data.objects
            if obj.type == "MESH" and not obj.hide_render and not bool(obj.get(RIG_PROP))
        ]
    else:
        objs = api._resolve_objects(targets)
        if not objs:
            raise ValueError("targets must not be empty")

    if not objs:
        return {
            "min": (-0.5, -0.5, -0.5),
            "max": (0.5, 0.5, 0.5),
            "center": (0.0, 0.0, 0.0),
            "radius": 0.5,
            "ground_z": -0.5,
        }

    depsgraph = blinder.context.evaluated_depsgraph_get()
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    for obj in objs:
        if obj.type not in ("MESH", "CURVE", "SURFACE", "META", "FONT", "VOLUME", "EMPTY", "LIGHT", "CAMERA"):
            continue
        try:
            ev = obj.evaluated_get(depsgraph)
            mat = ev.matrix_world
            corners = ev.bound_box
        except (ReferenceError, AttributeError):
            continue
        for corner in corners:
            world = mat @ Vector(corner)
            min_v.x = min(min_v.x, world.x)
            min_v.y = min(min_v.y, world.y)
            min_v.z = min(min_v.z, world.z)
            max_v.x = max(max_v.x, world.x)
            max_v.y = max(max_v.y, world.y)
            max_v.z = max(max_v.z, world.z)

    if not math.isfinite(min_v.x):
        return {
            "min": (-0.5, -0.5, -0.5),
            "max": (0.5, 0.5, 0.5),
            "center": (0.0, 0.0, 0.0),
            "radius": 0.5,
            "ground_z": -0.5,
        }

    center = (min_v + max_v) * 0.5
    dims = max_v - min_v
    radius = max(float(dims.x), float(dims.y), float(dims.z)) * 0.5
    radius = max(radius, 1e-4)
    return {
        "min": (float(min_v.x), float(min_v.y), float(min_v.z)),
        "max": (float(max_v.x), float(max_v.y), float(max_v.z)),
        "center": (float(center.x), float(center.y), float(center.z)),
        "radius": radius,
        "ground_z": float(min_v.z),
    }


def _rotate_offset(offset: Sequence[float], rotation_deg: float) -> Vector:
    angle = math.radians(rotation_deg)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    x, y, z = float(offset[0]), float(offset[1]), float(offset[2])
    return Vector((x * cos_a - y * sin_a, x * sin_a + y * cos_a, z))


def _shift_color(color: Sequence[float], shift: float) -> tuple[float, float, float]:
    """Warm (positive) or cool (negative) an RGB triplet. ``shift`` is clamped to [-1, 1]."""
    amount = max(-1.0, min(1.0, float(shift)))
    r, g, b = (max(0.0, min(1.0, float(c))) for c in color[:3])
    if amount >= 0.0:
        r = r + (1.0 - r) * amount * 0.55
        b = b * (1.0 - 0.65 * amount)
        g = g * (1.0 - 0.12 * amount)
    elif amount < 0.0:
        cool = -amount
        b = b + (1.0 - b) * cool * 0.55
        r = r * (1.0 - 0.65 * cool)
        g = g * (1.0 - 0.05 * cool)
    return (
        max(0.0, min(1.0, r)),
        max(0.0, min(1.0, g)),
        max(0.0, min(1.0, b)),
    )


def _ensure_collection(scene: blinder.types.Scene, name: str) -> blinder.types.Collection:
    col = blinder.data.collections.get(name)
    if col is None:
        col = blinder.data.collections.new(name)
    if not _collection_in_scene(scene, col):
        scene.collection.children.link(col)
    return col


def _collection_in_scene(scene: blinder.types.Scene, col: blinder.types.Collection) -> bool:
    def _walk(parent: blinder.types.Collection) -> bool:
        for child in parent.children:
            if child == col or _walk(child):
                return True
        return False

    return _walk(scene.collection)


def _tag(datablock: Any, collection_name: str) -> None:
    datablock[RIG_PROP] = True
    try:
        datablock[COLLECTION_PROP] = collection_name
    except (TypeError, AttributeError):
        pass


def _create_rig_light(
    light_def: dict[str, Any],
    *,
    center: Vector,
    radius: float,
    rotation_deg: float,
    intensity: float,
    color_temp_shift: float,
    collection: blinder.types.Collection,
    collection_name: str,
) -> dict[str, Any]:
    offset = _rotate_offset(light_def["offset"], rotation_deg) * radius
    location = center + offset
    energy = float(light_def["energy"]) * intensity * (radius ** 2)
    size = max(float(light_def.get("size", 1.0)) * radius, 1e-4)
    color = _shift_color(light_def["color"], color_temp_shift)
    name = f"Blinder{light_def['name']}"
    obj = api.create_light(
        name,
        light_type=str(light_def["type"]),
        energy=max(energy, 0.0),
        color=color,
        location=(float(location.x), float(location.y), float(location.z)),
        look_at_point=(float(center.x), float(center.y), float(center.z)),
        size=size if light_def["type"] == "AREA" else None,
        collection=collection,
    )
    _tag(obj, collection_name)
    if obj.data is not None:
        _tag(obj.data, collection_name)
    if light_def["type"] == "SPOT":
        obj.data.spot_size = math.radians(float(light_def.get("spot_deg", 40.0)))
        obj.data.spot_blend = float(light_def.get("spot_blend", 0.3))
        if hasattr(obj.data, "shadow_soft_size"):
            obj.data.shadow_soft_size = size
    return {
        "name": obj.name,
        "type": str(obj.data.type),
        "energy": round(float(obj.data.energy), 6),
        "color": [round(float(c), 6) for c in obj.data.color],
        "size": round(size, 6),
        "location": [round(float(v), 6) for v in obj.location],
    }


def _build_world(
    scene: blinder.types.Scene,
    *,
    preset: str,
    kind: str,
    collection_name: str,
    color: Sequence[float],
    strength: float,
    hdri_path: str | None,
    rotation_deg: float,
    sun_elevation_deg: float,
    sun_rotation_deg: float,
    air_density: float,
    dust_density: float,
    params: dict[str, Any],
) -> blinder.types.World:
    world = blinder.data.worlds.new("BlinderLightingWorld")
    if hasattr(world, "use_nodes") and not world.use_nodes:
        world.use_nodes = True
    _tag(world, collection_name)
    world[PRESET_PROP] = preset
    world[SPEC_PROP] = json.dumps(params)
    tree = world.node_tree
    if tree is None:
        raise RuntimeError("Lighting world has no node tree")
    tree.nodes.clear()
    background = tree.nodes.new("ShaderNodeBackground")
    output = tree.nodes.new("ShaderNodeOutputWorld")
    background.location = (180.0, 0.0)
    output.location = (460.0, 0.0)
    tree.links.new(background.outputs["Background"], output.inputs["Surface"])
    background.inputs["Color"].default_value = tuple(api._rgba(color))
    background.inputs["Strength"].default_value = float(strength)

    if kind == "nishita":
        _build_nishita_sky(
            tree,
            background,
            sun_elevation_deg=sun_elevation_deg,
            sun_rotation_deg=sun_rotation_deg,
            air_density=air_density,
            dust_density=dust_density,
        )
    elif kind == "hdri":
        _build_hdri_world(tree, background, hdri_path=hdri_path or "", rotation_deg=rotation_deg, collection_name=collection_name)

    scene.world = world
    return world


def _build_nishita_sky(
    tree: blinder.types.NodeTree,
    background: blinder.types.Node,
    *,
    sun_elevation_deg: float,
    sun_rotation_deg: float,
    air_density: float,
    dust_density: float,
) -> None:
    sky = tree.nodes.new("ShaderNodeTexSky")
    sky.location = (-220.0, 0.0)
    enum_items = {item.identifier for item in sky.bl_rna.properties["sky_type"].enum_items}
    if _NISHITA_SKY_TYPE not in enum_items:
        raise RuntimeError(
            f"Blinder sky_type {_NISHITA_SKY_TYPE!r} is unavailable. Live enum: {sorted(enum_items)}"
        )
    sky.sky_type = _NISHITA_SKY_TYPE
    sky.sun_disc = True
    sky.sun_elevation = math.radians(float(sun_elevation_deg))
    sky.sun_rotation = math.radians(float(sun_rotation_deg))
    sky.air_density = float(air_density)
    # Blender 5.3 names Nishita dust `aerosol_density` (the old `dust_density` RNA is gone).
    sky.aerosol_density = float(dust_density)
    tree.links.new(sky.outputs["Color"], background.inputs["Color"])


def _build_hdri_world(
    tree: blinder.types.NodeTree,
    background: blinder.types.Node,
    *,
    hdri_path: str,
    rotation_deg: float,
    collection_name: str,
) -> None:
    image = blinder.data.images.load(hdri_path, check_existing=True)
    _tag(image, collection_name)
    lower = hdri_path.lower()
    if lower.endswith((".exr", ".hdr")):
        for candidate in ("Linear Rec.709", "Linear", "Non-Color"):
            try:
                image.colorspace_settings.name = candidate
                break
            except (TypeError, ValueError):
                continue
    env = tree.nodes.new("ShaderNodeTexEnvironment")
    env.location = (-40.0, 0.0)
    env.image = image
    try:
        env.projection = "EQUIRECTANGULAR"
    except (TypeError, ValueError):
        pass
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.location = (-280.0, 0.0)
    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-520.0, 0.0)
    rotation = mapping.inputs.get("Rotation")
    if rotation is not None:
        rotation.default_value = (0.0, 0.0, math.radians(float(rotation_deg)))
    generated = coord.outputs.get("Generated")
    if generated is not None:
        tree.links.new(generated, mapping.inputs["Vector"])
        tree.links.new(mapping.outputs["Vector"], env.inputs["Vector"])
    tree.links.new(env.outputs["Color"], background.inputs["Color"])


def _create_cyclorama(
    *,
    center: Vector,
    radius: float,
    ground_z: float,
    color: Sequence[float],
    roughness: float,
    collection: blinder.types.Collection,
    collection_name: str,
) -> blinder.types.Object:
    """Seamless floor-to-wall cove sitting just under the subject's ``ground_z``."""
    gap = max(radius * 0.02, 1e-4)
    floor_z = ground_z - gap
    half_w = radius * 4.2
    front_y = float(center.y) - radius * 3.2
    curve_start_y = float(center.y) + radius * 0.75
    curve_r = radius * 1.55
    wall_h = radius * 3.1
    n_x = 6
    n_floor = 3
    n_curve = 14
    n_wall = 3

    profile: list[tuple[float, float]] = []
    for index in range(n_floor):
        t = index / n_floor
        y = front_y + (curve_start_y - front_y) * t
        profile.append((y, floor_z))
    for index in range(n_curve + 1):
        theta = (index / n_curve) * (math.pi * 0.5)
        y = curve_start_y + curve_r * math.sin(theta)
        z = floor_z + curve_r * (1.0 - math.cos(theta))
        profile.append((y, z))
    top_z = floor_z + curve_r + wall_h
    base_z = floor_z + curve_r
    back_y = curve_start_y + curve_r
    for index in range(1, n_wall + 1):
        z = base_z + (top_z - base_z) * (index / n_wall)
        profile.append((back_y, z))

    cols = n_x + 1
    # Local XY around the subject so a Z rotation turns the wall to face the camera.
    # Z stays world height; the object origin sits on the subject's ground plane.
    verts: list[tuple[float, float, float]] = []
    for y, z in profile:
        for ix in range(cols):
            x = float(center.x) - half_w + (2.0 * half_w) * (ix / n_x)
            verts.append((x - float(center.x), y - float(center.y), z))
    faces: list[tuple[int, int, int, int]] = []
    rows = len(profile)
    for iz in range(rows - 1):
        for ix in range(n_x):
            a = iz * cols + ix
            faces.append((a, a + 1, a + cols + 1, a + cols))

    obj = api.create_mesh(
        "BlinderCyclorama",
        verts,
        faces,
        location=(float(center.x), float(center.y), 0.0),
        collection=collection,
    )
    obj["blinder_cyclorama"] = True
    _orient_cyclorama_normals(obj.data)
    obj.data.shade_smooth()
    _tag(obj, collection_name)
    _tag(obj.data, collection_name)

    mat_name = f"{collection_name}_Backdrop"
    mat = api.create_pbr_material(
        mat_name,
        base_color=tuple(color),
        metallic=0.0,
        roughness=roughness,
        replace=True,
    )
    principled = next((node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if principled is not None:
        spec = principled.inputs.get("Specular IOR Level")
        if spec is not None and not spec.is_linked:
            spec.default_value = 0.12
    _tag(mat, collection_name)
    api.assign_material(obj, mat)
    return obj


def orient_cyclorama_to_camera(azimuth_deg: float) -> None:
    """Point the cove opening at the camera.

    The wall is authored on local +Y, which is the far side of an azimuth-0
    (front, -Y) view. Other azimuths were looking at the back of that wall.
    """
    import blinder

    yaw = math.radians(float(azimuth_deg))
    for obj in blinder.data.objects:
        if obj.type == "MESH" and obj.get("blinder_cyclorama"):
            obj.rotation_euler = (0.0, 0.0, yaw)


def _orient_cyclorama_normals(mesh: blinder.types.Mesh) -> None:
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        floor = [face for face in bm.faces if face.normal.z > 0.35 or face.normal.z < -0.35]
        if floor and sum(face.normal.z for face in floor) < 0.0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _rig_objects(collection_name: str) -> list[blinder.types.Object]:
    import blinder
    found: list[blinder.types.Object] = []
    for obj in list(blinder.data.objects):
        if not bool(obj.get(RIG_PROP)):
            continue
        in_collection = any(col.name == collection_name for col in obj.users_collection)
        named = obj.get(COLLECTION_PROP) == collection_name
        if in_collection or named:
            found.append(obj)
    return found


def _world_matches(world: blinder.types.World, collection_name: str) -> bool:
    return bool(world.get(RIG_PROP)) and world.get(COLLECTION_PROP) == collection_name


def _load_hdri_image(path: str) -> blinder.types.Image:
    """Load an environment image, turning Blinder failures into ``ValueError``."""
    try:
        image = blinder.data.images.load(path, check_existing=True)
    except Exception as exc:
        raise ValueError(f"Could not load hdri_path {path!r}: {exc}") from exc
    if image is None:
        raise ValueError(f"Could not load hdri_path {path!r}")
    return image


def _drop_orphan_image(image: blinder.types.Image | None) -> None:
    if image is None:
        return
    try:
        if image.users == 0:
            blinder.data.images.remove(image)
    except ReferenceError:
        pass


def _release_world_images(world: blinder.types.World) -> None:
    tree = world.node_tree
    if tree is None:
        return
    for node in tree.nodes:
        image = getattr(node, "image", None)
        if image is not None and bool(image.get(RIG_PROP)):
            image.use_fake_user = False


def _unlink_collection(col: blinder.types.Collection) -> None:
    for parent in list(blinder.data.collections):
        if parent == col:
            continue
        try:
            if col.name in parent.children:
                parent.children.unlink(col)
        except (ReferenceError, RuntimeError):
            continue
    for scene in blinder.data.scenes:
        try:
            if col.name in scene.collection.children:
                scene.collection.children.unlink(col)
        except (ReferenceError, RuntimeError):
            continue


def _purge_orphan_rig_data() -> list[str]:
    removed: list[str] = []
    for mat in list(blinder.data.materials):
        if bool(mat.get(RIG_PROP)) and mat.users == 0:
            removed.append(f"material:{mat.name}")
            blinder.data.materials.remove(mat)
    for image in list(blinder.data.images):
        if bool(image.get(RIG_PROP)) and image.users == 0:
            removed.append(f"image:{image.name}")
            blinder.data.images.remove(image)
    for mesh in list(blinder.data.meshes):
        if bool(mesh.get(RIG_PROP)) and mesh.users == 0:
            removed.append(f"mesh:{mesh.name}")
            blinder.data.meshes.remove(mesh)
    for light in list(blinder.data.lights):
        if bool(light.get(RIG_PROP)) and light.users == 0:
            removed.append(f"light:{light.name}")
            blinder.data.lights.remove(light)
    return removed


__all__ = [
    "DEFAULT_COLLECTION",
    "LIGHTING_PRESETS",
    "RIG_PROP",
    "clear_lighting",
    "current_lighting_spec",
    "list_lighting_presets",
    "normalize_lighting_spec",
    "scene_has_lighting_rig",
    "setup_lighting",
]
