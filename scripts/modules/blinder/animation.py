# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stateless, headless animation and turntable utilities.

Targets are addressed by name or object. Selection, the active object, and object
mode are never changed. Transform rotation values are radians, matching
`blinder.set_transform`; `rotation_degrees` is accepted as a convenience.
"""

from __future__ import annotations

import math
import os
from typing import Any, Iterable, Sequence

import blinder
from mathutils import Euler, Vector

from . import api, render

_AXES = {"X": 0, "Y": 1, "Z": 2}
_TRANSFORM_PATHS = ("location", "rotation_euler", "scale")
_INTERPOLATIONS = {
    "CONSTANT",
    "LINEAR",
    "BEZIER",
    "SINE",
    "QUAD",
    "CUBIC",
    "QUART",
    "QUINT",
    "EXPO",
    "CIRC",
    "BACK",
    "BOUNCE",
    "ELASTIC",
}


def _scene() -> blinder.types.Scene:
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    return scene


def _as_frame(value: Any, label: str = "frame") -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be an integer, got {value!r}")
    frame = int(value)
    if abs(float(value) - frame) > 1e-6:
        raise ValueError(f"{label} must be an integer frame, got {value!r}")
    return frame


def _as_vec3(value: Any, label: str) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be a 3-vector, got {value!r}")
    return (float(value[0]), float(value[1]), float(value[2]))


def _selection_snapshot() -> tuple[list[str], str | None]:
    api.sync()
    view_layer = blinder.context.view_layer
    if view_layer is None:
        return [], None
    selected = [obj.name for obj in view_layer.objects if obj is not None and obj.select_get()]
    active_obj = view_layer.objects.active
    active = active_obj.name if active_obj is not None else None
    return selected, active


def _release_action(action: blinder.types.Action | None) -> None:
    """Drop a fake user and delete the action when nothing else still references it."""
    if action is None:
        return
    try:
        if getattr(action, "use_fake_user", False):
            action.use_fake_user = False
        if action.users == 0:
            blinder.data.actions.remove(action)
    except ReferenceError:
        return


def _reset_transform_keep_children(
    obj: blinder.types.Object,
    *,
    location: tuple[float, float, float],
    rotation: tuple[float, float, float],
    scale: tuple[float, float, float],
) -> None:
    """Reset `obj` without dragging already-parented descendants to a new world pose."""
    descendants = list(obj.children_recursive)

    def _depth(child: blinder.types.Object) -> int:
        depth = 0
        cursor = child
        while cursor.parent is not None and cursor != obj and depth < 1024:
            depth += 1
            cursor = cursor.parent
        return depth

    descendants.sort(key=_depth)
    api.sync()
    worlds = [child.matrix_world.copy() for child in descendants]
    # Drop the previous action first so the reset pose is not overwritten by fcurves.
    if obj.animation_data is not None:
        previous_action = obj.animation_data.action
        obj.animation_data_clear()
        _release_action(previous_action)
    api.set_transform(obj, location=location, rotation=rotation, scale=scale)
    api.sync()
    for child, world in zip(descendants, worlds):
        child.matrix_world = world
        api.sync()


def _datablock_names() -> dict[str, Any]:
    scene = blinder.context.scene
    view_layer = blinder.context.view_layer
    world = scene.world if scene is not None else None
    override = getattr(view_layer, "material_override", None) if view_layer is not None else None
    return {
        "objects": {obj.name for obj in blinder.data.objects},
        "cameras": set(blinder.data.cameras.keys()),
        "lights": set(blinder.data.lights.keys()),
        "worlds": set(blinder.data.worlds.keys()),
        "images": set(blinder.data.images.keys()),
        "actions": set(blinder.data.actions.keys()),
        "materials": set(blinder.data.materials.keys()),
        "scene_world": None if world is None else world.name,
        "material_override": None if override is None else override.name,
    }


def _purge_render_leaks(before: dict[str, Any]) -> None:
    """Remove temporary render datablocks created after `before`, including on error."""
    view_layer = blinder.context.view_layer
    if view_layer is not None:
        override = getattr(view_layer, "material_override", None)
        previous_override = before.get("material_override")
        if override is not None and (previous_override is None or override.name != previous_override):
            if str(override.name).startswith("__blinder"):
                restored = None
                if isinstance(previous_override, str):
                    restored = blinder.data.materials.get(previous_override)
                view_layer.material_override = restored
    scene = blinder.context.scene
    if scene is not None and scene.world is not None and scene.world.name != before.get("scene_world"):
        if str(scene.world.name).startswith("__blinder"):
            previous = before.get("scene_world")
            scene.world = blinder.data.worlds.get(previous) if isinstance(previous, str) else None

    for obj in list(blinder.data.objects):
        if obj.name not in before["objects"] and obj.name.startswith("__blinder"):
            try:
                api.delete(obj, purge_data=True)
            except (ReferenceError, RuntimeError, ValueError):
                continue

    collections = (
        ("cameras", blinder.data.cameras),
        ("lights", blinder.data.lights),
        ("worlds", blinder.data.worlds),
        ("materials", blinder.data.materials),
        ("images", blinder.data.images),
    )
    for key, collection in collections:
        for block in list(collection):
            name = block.name
            if name in before[key] or block.users != 0:
                continue
            if key == "images" or str(name).startswith("__blinder"):
                try:
                    collection.remove(block)
                except ReferenceError:
                    continue
    for action in list(blinder.data.actions):
        if action.name not in before["actions"]:
            _release_action(action)


def _restore_selection(selected: list[str], active: str | None) -> None:
    view_layer = blinder.context.view_layer
    if view_layer is None:
        return
    api.sync()
    wanted = set(selected)
    for obj in list(view_layer.objects):
        if obj is None:
            continue
        try:
            want = obj.name in wanted
            if obj.select_get() != want:
                obj.select_set(want)
        except (ReferenceError, AttributeError):
            continue
    if active is None:
        view_layer.objects.active = None
        return
    active_obj = blinder.data.objects.get(active)
    if active_obj is not None and active_obj.name in view_layer.objects:
        view_layer.objects.active = active_obj


def _action_fcurves(obj: blinder.types.Object) -> list[Any]:
    """Return transform fcurves from a Blender 5.x layered Action or a legacy Action."""
    anim = obj.animation_data
    if anim is None or anim.action is None:
        return []
    action = anim.action
    slot = getattr(anim, "action_slot", None)
    fcurves: list[Any] = []
    if getattr(action, "is_action_layered", False) and getattr(action, "layers", None):
        for layer in action.layers:
            for strip in getattr(layer, "strips", []) or []:
                bag = None
                channelbag = getattr(strip, "channelbag", None)
                if callable(channelbag) and slot is not None:
                    try:
                        bag = channelbag(slot)
                    except Exception:
                        bag = None
                if bag is None:
                    bags = list(getattr(strip, "channelbags", []) or [])
                    bag = bags[0] if bags else None
                if bag is not None:
                    fcurves.extend(list(bag.fcurves))
        return fcurves
    legacy = getattr(action, "fcurves", None)
    if legacy is not None:
        fcurves.extend(list(legacy))
    return fcurves


def _apply_interpolation(obj: blinder.types.Object, frames: set[int], paths: set[str], interpolation: str) -> int:
    count = 0
    seen: set[tuple[str, int, int]] = set()
    for fcurve in _action_fcurves(obj):
        if fcurve.data_path not in paths:
            continue
        changed = False
        for key in fcurve.keyframe_points:
            frame = int(round(float(key.co[0])))
            if frame not in frames:
                continue
            key.interpolation = interpolation
            changed = True
            marker = (str(fcurve.data_path), int(fcurve.array_index), frame)
            if marker not in seen:
                seen.add(marker)
                count += 1
        if changed and hasattr(fcurve, "update"):
            fcurve.update()
    return count


def set_keyframes(
    target: api.ObjectRef,
    keyframes: Sequence[dict[str, Any]],
    *,
    interpolation: str = "LINEAR",
    frame_start: int | None = None,
    frame_end: int | None = None,
) -> dict[str, Any]:
    """Insert location / rotation / scale keyframes without touching selection.

    `rotation` is radians (the same convention as `blinder.set_transform`).
    `rotation_degrees` is an optional per-key convenience that is converted to radians.
    """
    if not isinstance(keyframes, (list, tuple)) or not keyframes:
        raise ValueError("'keyframes' must be a non-empty list of {frame, location?, rotation?, scale?} dicts")
    interp = str(interpolation).upper()
    if interp not in _INTERPOLATIONS:
        raise ValueError(f"Unsupported interpolation {interpolation!r}. Expected one of {sorted(_INTERPOLATIONS)}")

    obj = api.get_object(target)
    scene = _scene()
    if frame_start is not None or frame_end is not None:
        start = _as_frame(frame_start, "frame_start") if frame_start is not None else int(scene.frame_start)
        end = _as_frame(frame_end, "frame_end") if frame_end is not None else int(scene.frame_end)
        if end < start:
            raise ValueError(f"frame_end ({end}) must be >= frame_start ({start})")
    else:
        start = end = None

    selected, active = _selection_snapshot()
    frames: list[int] = []
    touched_paths: set[str] = set()
    try:
        if any("rotation" in kf or "rotation_degrees" in kf for kf in keyframes):
            obj.rotation_mode = "XYZ"
        for index, key in enumerate(keyframes):
            if not isinstance(key, dict):
                raise TypeError(f"keyframes[{index}] must be a dict")
            if "frame" not in key:
                raise ValueError(f"keyframes[{index}] requires 'frame'")
            frame = _as_frame(key["frame"], f"keyframes[{index}].frame")
            if "rotation" in key and "rotation_degrees" in key:
                raise ValueError(f"keyframes[{index}] must not set both 'rotation' and 'rotation_degrees'")
            wrote = False
            if "location" in key:
                obj.location = Vector(_as_vec3(key["location"], f"keyframes[{index}].location"))
                obj.keyframe_insert(data_path="location", frame=frame)
                touched_paths.add("location")
                wrote = True
            if "rotation" in key or "rotation_degrees" in key:
                if "rotation_degrees" in key:
                    degrees = _as_vec3(key["rotation_degrees"], f"keyframes[{index}].rotation_degrees")
                    rotation = tuple(math.radians(v) for v in degrees)
                else:
                    rotation = _as_vec3(key["rotation"], f"keyframes[{index}].rotation")
                obj.rotation_euler = Euler(rotation, "XYZ")
                obj.keyframe_insert(data_path="rotation_euler", frame=frame)
                touched_paths.add("rotation_euler")
                wrote = True
            if "scale" in key:
                obj.scale = Vector(_as_vec3(key["scale"], f"keyframes[{index}].scale"))
                obj.keyframe_insert(data_path="scale", frame=frame)
                touched_paths.add("scale")
                wrote = True
            if not wrote:
                raise ValueError(
                    f"keyframes[{index}] must include at least one of 'location', 'rotation', 'rotation_degrees', or 'scale'"
                )
            frames.append(frame)

        keyframe_count = _apply_interpolation(obj, set(frames), touched_paths, interp)
        if frame_start is not None:
            scene.frame_start = start
        if frame_end is not None:
            scene.frame_end = end
    finally:
        _restore_selection(selected, active)

    unique_frames = sorted(set(frames))
    return {
        "object": obj.name,
        "frames": unique_frames,
        "keyframe_count": keyframe_count,
        "frame_range": [unique_frames[0], unique_frames[-1]],
        "interpolation": interp,
    }


def _sampled_transform(obj: blinder.types.Object) -> dict[str, Any]:
    return {
        "name": obj.name,
        "location": [round(float(v), 6) for v in obj.location],
        "rotation_euler": [round(float(v), 6) for v in obj.rotation_euler],
        "scale": [round(float(v), 6) for v in obj.scale],
    }


def set_frame(
    frame: int,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
) -> dict[str, Any]:
    """Set the scene frame and return the transforms evaluated there.

    `set_keyframes` leaves the scene on the current frame, so the live location is
    not the last key. Call this to move the playhead and sample it. Omit `targets`
    to sample every object; pass names to sample those objects only.
    """
    scene = _scene()
    scene.frame_set(_as_frame(frame, "frame"))
    api.sync()
    if targets is None:
        objs = list(blinder.data.objects)
    else:
        objs = api._resolve_objects(targets)
        if not objs:
            raise ValueError("set_frame targets did not match any object")
    return {
        "frame_current": int(scene.frame_current),
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
        "objects": [_sampled_transform(obj) for obj in objs],
    }


def _resolve_turntable_targets(targets: api.ObjectRef | Iterable[api.ObjectRef] | None) -> list[blinder.types.Object]:
    if targets is None:
        objs = [obj for obj in api.list_objects(object_type="MESH") if not obj.hide_render]
    else:
        objs = api._resolve_objects(targets)
    if not objs:
        raise ValueError("Turntable requires at least one target object (or a scene mesh when targets is None)")
    return objs


def _root_objects(objs: Sequence[blinder.types.Object]) -> list[blinder.types.Object]:
    names = {obj.name for obj in objs}
    return [obj for obj in objs if obj.parent is None or obj.parent.name not in names]


def _reuse_or_create_rig(
    rig_name: str,
    *,
    expected_type: str,
    location: tuple[float, float, float],
    display_size: float,
) -> blinder.types.Object:
    existing = blinder.data.objects.get(rig_name)
    if existing is not None:
        if existing.type != expected_type:
            raise ValueError(f"Object {rig_name!r} already exists as {existing.type}, not {expected_type}")
        _reset_transform_keep_children(
            existing,
            location=location,
            rotation=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
        )
        return existing
    if expected_type == "EMPTY":
        return api.create_empty(rig_name, location=location, display_type="PLAIN_AXES", display_size=display_size)
    raise RuntimeError(f"Unsupported rig type {expected_type!r}")


def create_turntable(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    *,
    frames: int = 36,
    start_frame: int = 1,
    axis: str = "Z",
    revolutions: float = 1.0,
    mode: str = "object",
    rig_name: str = "BlinderTurntableRig",
) -> dict[str, Any]:
    """Build a looping object turntable rig or an orbiting camera aimed at the subject center.

    Object mode parents root targets to an Empty at the combined bounding-box center and
    keyframes `360° * revolutions` from `start_frame` to `start_frame + frames`.
    `scene.frame_end` is `start_frame + frames - 1` so the loop does not repeat the
    identity pose. Camera mode keyframes an orbiting camera aimed at that center.
    """
    frame_count = _as_frame(frames, "frames")
    if frame_count < 1:
        raise ValueError("frames must be >= 1")
    start = _as_frame(start_frame, "start_frame")
    axis_key = str(axis).upper()
    if axis_key not in _AXES:
        raise ValueError(f"axis must be 'X', 'Y', or 'Z', got {axis!r}")
    turns = float(revolutions)
    if not math.isfinite(turns):
        raise ValueError("revolutions must be a finite number")
    mode_key = str(mode).lower()
    if mode_key not in ("object", "camera"):
        raise ValueError(f"mode must be 'object' or 'camera', got {mode!r}")
    if not isinstance(rig_name, str) or not rig_name.strip():
        raise ValueError("rig_name must be a non-empty string")

    selected, active = _selection_snapshot()
    try:
        objs = _resolve_turntable_targets(targets)
        corners, bounds = render._collect_target_corners(objs)
        center = Vector(bounds["center"])
        dims = Vector(bounds["dimensions"])
        radius = max(float(dims.length) * 0.5, 0.5)
        end_frame = start + frame_count - 1
        scene = _scene()

        if mode_key == "object":
            rig = _reuse_or_create_rig(
                rig_name,
                expected_type="EMPTY",
                location=(float(center.x), float(center.y), float(center.z)),
                display_size=max(radius, 0.25),
            )
            roots = [obj for obj in _root_objects(objs) if obj.name != rig.name]
            for root in roots:
                if root.parent != rig:
                    api.set_parent(root, rig, keep_transform=True)
            end_rot = [0.0, 0.0, 0.0]
            end_rot[_AXES[axis_key]] = math.radians(360.0 * turns)
            set_keyframes(
                rig,
                [
                    {"frame": start, "rotation": [0.0, 0.0, 0.0]},
                    {"frame": start + frame_count, "rotation": end_rot},
                ],
                interpolation="LINEAR",
                frame_start=start,
                frame_end=end_frame,
            )
            scene.frame_set(start)
        else:
            cam_data_name = f"{rig_name}_Data"
            existing = blinder.data.objects.get(rig_name)
            if existing is not None and existing.type != "CAMERA":
                raise ValueError(f"Object {rig_name!r} already exists as {existing.type}, not CAMERA")
            azimuths: list[tuple[int, float]] = []
            keys: list[dict[str, Any]] = []
            lens = 50.0
            sensor_width = 36.0
            if existing is not None and existing.data is not None:
                sensor_width = float(existing.data.sensor_width)
                lens = float(existing.data.lens)
            for index in range(frame_count + 1):
                azimuth = (index / frame_count) * 360.0 * turns
                cam_loc, cam_euler, _dist = render._compute_camera_pose(
                    corners,
                    center,
                    azimuth_deg=azimuth,
                    elevation_deg=25.0,
                    lens=lens,
                    sensor_width=sensor_width,
                    width=1024,
                    height=1024,
                    margin=1.2,
                )
                azimuths.append((start + index, azimuth))
                keys.append(
                    {
                        "frame": start + index,
                        "location": [float(cam_loc.x), float(cam_loc.y), float(cam_loc.z)],
                        "rotation": [float(cam_euler.x), float(cam_euler.y), float(cam_euler.z)],
                    }
                )
            if existing is None:
                rig = api.create_camera(
                    rig_name,
                    location=tuple(keys[0]["location"]),
                    rotation=tuple(keys[0]["rotation"]),
                    lens=lens,
                    clip_start=max(radius * 0.002, 0.01),
                    clip_end=max(radius * 200.0, 1000.0),
                    set_active=True,
                )
            else:
                rig = existing
                _reset_transform_keep_children(
                    rig,
                    location=tuple(keys[0]["location"]),
                    rotation=tuple(keys[0]["rotation"]),
                    scale=(1.0, 1.0, 1.0),
                )
                scene.camera = rig
            set_keyframes(
                rig,
                keys,
                interpolation="LINEAR",
                frame_start=start,
                frame_end=end_frame,
            )
            scene.frame_set(start)
    finally:
        _restore_selection(selected, active)

    return {
        "mode": mode_key,
        "rig_name": rig_name if blinder.data.objects.get(rig_name) is not None else rig.name,
        "targets": [obj.name for obj in objs if obj.name != rig_name],
        "axis": axis_key,
        "start_frame": start,
        "end_frame": end_frame,
        "frames": frame_count,
        "center": [round(float(center.x), 6), round(float(center.y), 6), round(float(center.z), 6)],
    }


def _sample_scene_frames(frame_start: int | None, frame_end: int | None, count: int) -> list[int]:
    scene = _scene()
    start = _as_frame(frame_start, "frame_start") if frame_start is not None else int(scene.frame_start)
    end = _as_frame(frame_end, "frame_end") if frame_end is not None else int(scene.frame_end)
    if end < start:
        raise ValueError(f"frame_end ({end}) must be >= frame_start ({start})")
    if count <= 1 or start == end:
        return [start]
    sampled: list[int] = []
    for index in range(count):
        t = index / (count - 1)
        sampled.append(int(round(start + (end - start) * t)))
    return sampled


def render_turntable(
    output_dir: str,
    *,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    frames: int = 8,
    elevation_deg: float = 25.0,
    resolution: tuple[int, int] = (256, 256),
    samples: int = 8,
    mode: str = "beauty",
    engine: str = "CYCLES",
    contact_sheet: bool = True,
    sheet_columns: int = 4,
    start_angle_deg: float = 0.0,
    use_scene_animation: bool = False,
    frame_start: int | None = None,
    frame_end: int | None = None,
    lighting_preset: str | None = None,
    attribute: str | None = None,
    attribute_range: tuple[float, float] | list[float] | None = None,
    attribute_palette: str | None = None,
) -> dict[str, Any]:
    """Render evenly spaced turntable frames and an optional stitched contact sheet.

    Reuses `render.render_view`, so temporary cameras, lights, and worlds are removed
    before returning. When `use_scene_animation` is true, scene frames are evaluated
    from `frame_start`..`frame_end` (defaulting to the scene range) instead of holding
    the current frame.
    """
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("'output_dir' must be a non-empty directory path")
    frame_count = _as_frame(frames, "frames")
    if frame_count < 1:
        raise ValueError("frames must be >= 1")
    if str(engine).upper() != "CYCLES":
        raise ValueError(f"engine must be 'CYCLES', got {engine!r}")
    mode_key = str(mode).strip().lower()
    if mode_key not in render.RENDER_MODES:
        raise ValueError(f"Unknown render mode {mode!r}; supported modes: {list(render.RENDER_MODES)}")
    if not isinstance(resolution, (list, tuple)) or len(resolution) != 2:
        raise ValueError("'resolution' must be (width, height)")
    width, height = int(resolution[0]), int(resolution[1])
    sample_count = int(samples)
    if sample_count < 1:
        raise ValueError("samples must be >= 1")
    columns = max(int(sheet_columns), 1)

    os.makedirs(output_dir, exist_ok=True)
    abs_dir = os.path.abspath(output_dir)
    scene = _scene()
    previous_frame = int(scene.frame_current)
    scene_frames = _sample_scene_frames(frame_start, frame_end, frame_count) if use_scene_animation else None
    selected, active = _selection_snapshot()
    datablocks_before = _datablock_names()

    rendered: list[dict[str, Any]] = []
    image_paths: list[str] = []
    attribute_missing: list[str] | None = None
    try:
        for index in range(frame_count):
            azimuth = float(start_angle_deg) + (index * (360.0 / frame_count))
            scene_frame = scene_frames[index] if scene_frames is not None else previous_frame
            if use_scene_animation:
                scene.frame_set(scene_frame)
            filepath = os.path.join(abs_dir, f"frame_{index:04d}.png")
            view = render.render_view(
                filepath,
                targets=targets,
                view="turntable",
                azimuth_deg=azimuth,
                elevation_deg=float(elevation_deg),
                resolution=(width, height),
                samples=sample_count,
                mode=mode_key,
                device="AUTO",
                use_denoising=False,
                lighting_preset=lighting_preset,
                attribute=attribute,
                attribute_range=attribute_range,
                attribute_palette=attribute_palette,
            )
            view_info = view["view"]
            if attribute_missing is None and "attribute_missing" in view:
                attribute_missing = list(view["attribute_missing"])
            image_paths.append(view_info["filepath"])
            rendered.append(
                {
                    "index": index,
                    "angle_deg": azimuth,
                    "frame": int(scene_frame),
                    "filepath": view_info["filepath"],
                    "width": int(view_info["width"]),
                    "height": int(view_info["height"]),
                }
            )
        sheet_path: str | None = None
        if contact_sheet and image_paths:
            sheet_path = os.path.join(abs_dir, "turntable_sheet.png")
            render._build_contact_sheet(image_paths, sheet_path, cols=columns)
    finally:
        _purge_render_leaks(datablocks_before)
        try:
            if int(scene.frame_current) != previous_frame:
                scene.frame_set(previous_frame)
        except ReferenceError:
            pass
        _restore_selection(selected, active)

    turntable_result = {
        "output_dir": abs_dir,
        "frame_count": len(rendered),
        "frames": rendered,
        "contact_sheet": sheet_path,
        "mode": mode_key,
        "resolution": [width, height],
    }
    if attribute_missing is not None:
        turntable_result["attribute_missing"] = attribute_missing
    return turntable_result


def clear_animation(targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None) -> dict[str, Any]:
    """Clear animation data on `targets` (or every scene object) and reset the scene to frame 1."""
    selected, active = _selection_snapshot()
    cleared: list[str] = []
    try:
        scene = _scene()
        scene.frame_set(1)
        if targets is None:
            objs = list(blinder.data.objects)
        else:
            objs = api._resolve_objects(targets)
        for obj in objs:
            if obj.animation_data is None:
                continue
            action = obj.animation_data.action
            obj.animation_data_clear()
            cleared.append(obj.name)
            _release_action(action)
        scene.frame_set(1)
    finally:
        _restore_selection(selected, active)
    return {"cleared_objects": sorted(cleared)}


def _extract_keyframe_spec(target: api.ObjectRef) -> dict[str, Any] | None:
    """Build a Scene IR `keyframes` entry from an object's transform fcurves, if any."""
    obj = api.get_object(target)
    grouped: dict[int, dict[str, Any]] = {}
    interpolations: list[str] = []
    for fcurve in _action_fcurves(obj):
        if fcurve.data_path not in _TRANSFORM_PATHS:
            continue
        key_name = "rotation" if fcurve.data_path == "rotation_euler" else str(fcurve.data_path)
        index = int(fcurve.array_index)
        if index < 0 or index > 2:
            continue
        for key in fcurve.keyframe_points:
            frame = int(round(float(key.co[0])))
            record = grouped.setdefault(frame, {"frame": frame})
            vector = record.setdefault(key_name, [None, None, None])
            vector[index] = round(float(key.co[1]), 6)
            interpolations.append(str(key.interpolation))
    if not grouped:
        return None
    keyframes: list[dict[str, Any]] = []
    for frame in sorted(grouped):
        record = grouped[frame]
        for key_name in ("location", "rotation", "scale"):
            if key_name in record:
                record[key_name] = [0.0 if value is None else float(value) for value in record[key_name]]
        keyframes.append(record)
    if interpolations and all(item == interpolations[0] for item in interpolations):
        interpolation = interpolations[0]
    else:
        interpolation = "LINEAR"
    return {
        "type": "keyframes",
        "target": obj.name,
        "keyframes": keyframes,
        "interpolation": interpolation,
    }


__all__ = [
    "clear_animation",
    "create_turntable",
    "render_turntable",
    "set_keyframes",
]
