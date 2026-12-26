# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Assemble game animation packs from procedural or existing clips.

Clips are sampled densely, cross-faded with quaternion SLERP, and optionally
stripped of root travel. Foot contacts are written beside the pack. The GLB is
curve-compressed with ``key_reduce`` and checked with ``motion_qa``.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import numpy as np

_DEFAULT_CLIPS = ("idle", "walk", "run", "idle")
_LEFT_FEET = ("foot_l", "paw_l", "hind_paw_l", "toe_l")
_RIGHT_FEET = ("foot_r", "paw_r", "hind_paw_r", "toe_r")


def build(
    armature: str,
    output_dir: str,
    *,
    clips: list | None = None,
    root_motion: bool = False,
    blend_frames: int = 4,
    fps: float = 24.0,
    selected_objects_only: bool = False,
) -> dict:
    """Stitch clips into a pack and export GLB, USDZ, and contact metadata."""
    import blinder
    from .anim_synth import synthesize
    from .key_reduce import reduce_keys
    from .motion_qa import inspect_motion
    from .usd_package import package_usdz

    arm = _armature(armature)
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if not isinstance(root_motion, bool):
        raise TypeError("root_motion must be a boolean")
    if isinstance(blend_frames, bool) or not isinstance(blend_frames, int) or blend_frames < 1:
        raise ValueError("blend_frames must be an integer >= 1")
    fps = float(fps)
    if not math.isfinite(fps) or fps <= 0.0:
        raise ValueError("fps must be a positive number")
    names = list(_DEFAULT_CLIPS if clips is None else clips)
    if not names or any(not isinstance(name, str) or not name for name in names):
        raise ValueError("clips must be a nonempty list of names")

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    sampled = []
    for index, name in enumerate(names):
        action = _action_for(arm, name)
        if action is None:
            synthesize(arm.name, name, fps=fps, cycles=1, in_place=not root_motion)
            action = arm.animation_data.action
        sampled.append(_sample(arm, action, fps))

    packed = _stitch(sampled, blend_frames)
    packed_action = _bake(arm, packed, fps, f"{arm.name}_pack")
    if not root_motion:
        _strip_root_travel(arm, len(packed))
    events = _foot_events(arm, packed, fps)
    qa = inspect_motion(armature=arm.name, frames={"start": 1, "end": len(packed)})

    glb = destination / "pack.glb"
    _export_glb(glb, selected_objects_only=selected_objects_only)
    compression = _compress(glb, reduce_keys)
    usda = destination / "pack.usda"
    blinder.ops.wm.usd_export(
        filepath=str(usda),
        export_animation=True,
        export_armatures=True,
        export_shapekeys=True,
        selected_objects_only=selected_objects_only,
    )
    usdz_dir = destination / "usdz"
    package_usdz(str(usda), str(usdz_dir))
    metadata = {
        "armature": arm.name,
        "clips": names,
        "root_motion": root_motion,
        "blend_frames": blend_frames,
        "fps": fps,
        "frames": len(packed),
        "events": events,
        "root_travel_m": _root_travel(arm, len(packed)),
    }
    meta_path = destination / "pack.json"
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "armature": arm.name,
        "action": packed_action.name,
        "clips": names,
        "frames": len(packed),
        "root_motion": root_motion,
        "root_travel_m": metadata["root_travel_m"],
        "events": events,
        "compression": compression,
        "qa_ok": bool(qa.get("ok", True)),
        "glb": str(glb),
        "usdz": str(usdz_dir / "asset.usdz"),
        "metadata": str(meta_path),
    }


def pack_actors(
    actors: list,
    output_dir: str,
    *,
    clips: list | None = None,
    fps: float = 24.0,
) -> dict:
    """Build a clip pack for two named armatures that share fps and clip names."""
    if not isinstance(actors, list) or len(actors) < 2:
        raise ValueError("actors must list at least two armature names")
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    packs = {}
    frames = []
    for name in actors:
        destination = str(Path(output_dir) / str(name))
        hidden = _isolate_actor(name)
        try:
            report = build(name, destination, clips=clips, fps=fps, selected_objects_only=True)
        finally:
            _restore_hidden(hidden)
        packs[name] = report
        frames.append(int(report["frames"]))
    shared = max(frames) if frames else 0
    return {
        "ok": True,
        "actors": packs,
        "names": list(actors),
        "fps": float(fps),
        "frames": shared,
        "shared_timing": True,
    }


def _isolate_actor(name: str) -> list:
    """Hide other armatures and their meshes so a pack export stays one SkelRoot."""
    import blinder

    arm = _armature(name)
    keep = {arm}
    for obj in blinder.data.objects:
        if obj.type != "MESH":
            continue
        if obj.parent == arm:
            keep.add(obj)
            continue
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object == arm:
                keep.add(obj)
                break
    hidden = []
    for obj in blinder.data.objects:
        selected = obj in keep
        obj.select_set(selected)
        if selected:
            continue
        hidden.append((obj, bool(obj.hide_viewport), bool(obj.hide_render), bool(obj.hide_get())))
        obj.hide_viewport = True
        obj.hide_render = True
        obj.hide_set(True)
    blinder.context.view_layer.objects.active = arm
    return hidden


def _restore_hidden(hidden: list) -> None:
    for obj, viewport, render, hidden_flag in hidden:
        obj.hide_viewport = viewport
        obj.hide_render = render
        obj.hide_set(hidden_flag)


def _armature(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("armature must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"armature {name!r} was not found")
    return obj


def _action_for(arm, name: str):
    import blinder

    for candidate in (name, f"{arm.name}_{name}"):
        action = blinder.data.actions.get(candidate)
        if action is not None:
            return action
    return None


def _sample(arm, action, fps: float) -> dict:
    import blinder

    if arm.animation_data is None:
        arm.animation_data_create()
    arm.animation_data.action = action
    start, end = action.frame_range
    start_i = int(round(start))
    end_i = int(round(end))
    frames = []
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    for frame in range(start_i, end_i + 1):
        scene.frame_set(frame)
        blinder.context.view_layer.update()
        pose = {}
        for bone in arm.pose.bones:
            bone.rotation_mode = "QUATERNION"
            pose[bone.name] = {
                "quat": np.array(bone.rotation_quaternion, dtype=np.float64),
                "loc": np.array(bone.location, dtype=np.float64),
            }
        frames.append(pose)
    return {"name": action.name, "frames": frames}


def _stitch(sampled: list[dict], blend_frames: int) -> list[dict]:
    packed = [dict(frame) for frame in sampled[0]["frames"]]
    for clip in sampled[1:]:
        frames = clip["frames"]
        if not packed or not frames:
            packed.extend(frames)
            continue
        count = min(blend_frames, len(packed), len(frames))
        start = packed[-count:]
        blended = []
        for index in range(count):
            t = (index + 1) / (count + 1)
            blended.append(_blend_pose(start[index], frames[index], t))
        packed = packed[:-count] + blended + [dict(frame) for frame in frames[count:]]
    return packed


def _blend_pose(left: dict, right: dict, t: float) -> dict:
    pose = {}
    for name in left:
        if name not in right:
            pose[name] = left[name]
            continue
        pose[name] = {
            "quat": _slerp(left[name]["quat"], right[name]["quat"], t),
            "loc": (1.0 - t) * left[name]["loc"] + t * right[name]["loc"],
        }
    return pose


def _slerp(a: np.ndarray, b: np.ndarray, t: float) -> np.ndarray:
    qa = a / max(float(np.linalg.norm(a)), 1e-12)
    qb = b / max(float(np.linalg.norm(b)), 1e-12)
    dot = float(np.dot(qa, qb))
    if dot < 0.0:
        qb = -qb
        dot = -dot
    if dot > 0.9995:
        mixed = qa + t * (qb - qa)
        return mixed / max(float(np.linalg.norm(mixed)), 1e-12)
    theta = math.acos(min(1.0, max(-1.0, dot)))
    scale = math.sin(theta)
    return (math.sin((1.0 - t) * theta) / scale) * qa + (math.sin(t * theta) / scale) * qb


def _root_name(arm) -> str | None:
    for name in ("root", "pelvis"):
        if name in arm.pose.bones:
            return name
    return None


def _strip_root_travel(arm, frame_count: int) -> None:
    import blinder
    from mathutils import Vector

    root = _root_name(arm)
    if root is None or frame_count < 1:
        return
    scene = blinder.context.scene
    scene.frame_set(1)
    blinder.context.view_layer.update()
    origin = (arm.matrix_world @ arm.pose.bones[root].head).copy()
    bone = arm.pose.bones[root]
    for frame in range(1, frame_count + 1):
        scene.frame_set(frame)
        blinder.context.view_layer.update()
        head = arm.matrix_world @ bone.head
        delta = Vector((origin.x - head.x, origin.y - head.y, 0.0))
        if delta.length < 1e-8:
            continue
        local = arm.matrix_world.inverted().to_3x3() @ delta
        rest = arm.data.bones[root].matrix_local.to_3x3().inverted()
        bone.location = Vector(bone.location) + rest @ local
        bone.keyframe_insert("location", frame=frame)
    blinder.context.view_layer.update()


def _bake(arm, packed: list[dict], fps: float, name: str):
    import blinder

    if arm.animation_data is None:
        arm.animation_data_create()
    action = blinder.data.actions.new(name)
    arm.animation_data.action = action
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = len(packed)
    for index, pose in enumerate(packed, start=1):
        for bone_name, sample in pose.items():
            bone = arm.pose.bones[bone_name]
            bone.rotation_mode = "QUATERNION"
            bone.rotation_quaternion = tuple(float(v) for v in sample["quat"])
            bone.location = tuple(float(v) for v in sample["loc"])
            bone.keyframe_insert("rotation_quaternion", frame=index)
            bone.keyframe_insert("location", frame=index)
    return action


def _foot_events(arm, packed: list[dict], fps: float) -> list[dict]:
    import blinder

    feet = []
    for label, candidates in (("left_foot_down", _LEFT_FEET), ("right_foot_down", _RIGHT_FEET)):
        bone = next((name for name in candidates if name in arm.pose.bones), None)
        if bone is not None:
            feet.append((label, bone))
    if not feet:
        return []
    heights = {label: [] for label, _bone in feet}
    scene = blinder.context.scene
    for frame in range(1, len(packed) + 1):
        scene.frame_set(frame)
        blinder.context.view_layer.update()
        for label, bone in feet:
            tail = arm.matrix_world @ arm.pose.bones[bone].tail
            heights[label].append(float(tail.z))
    events = []
    for label, _bone in feet:
        series = np.array(heights[label], dtype=np.float64)
        floor = float(series.min())
        span = max(float(series.max() - floor), 1e-4)
        contact = series <= floor + 0.25 * span
        previous = False
        for index, down in enumerate(contact):
            if down and not previous:
                events.append({
                    "name": label,
                    "frame": index + 1,
                    "time": index / fps,
                })
            previous = bool(down)
    events.sort(key=lambda item: (item["frame"], item["name"]))
    return events


def _root_travel(arm, frame_count: int) -> float:
    import blinder

    root = _root_name(arm)
    if root is None or frame_count < 2:
        return 0.0
    scene = blinder.context.scene
    scene.frame_set(1)
    blinder.context.view_layer.update()
    origin = arm.matrix_world @ arm.pose.bones[root].head
    farthest = 0.0
    for frame in range(1, frame_count + 1):
        scene.frame_set(frame)
        blinder.context.view_layer.update()
        head = arm.matrix_world @ arm.pose.bones[root].head
        farthest = max(farthest, math.hypot(head.x - origin.x, head.y - origin.y))
    return float(farthest)


def _export_glb(path: Path, *, selected_objects_only: bool = False) -> None:
    import blinder

    blinder.ops.export_scene.gltf(
        filepath=str(path),
        export_format="GLB",
        export_animations=True,
        export_animation_mode="ACTIONS",
        export_skins=True,
        export_morph=True,
        export_force_sampling=True,
        export_optimize_animation_size=False,
        use_selection=selected_objects_only,
    )


def _compress(path: Path, reduce_keys) -> dict:
    doc = _glb_json(path)
    clips = []
    for animation in doc.get("animations") or []:
        sampler = animation["samplers"][0]
        count = int(doc["accessors"][sampler["input"]]["count"])
        clips.append({"name": animation.get("name", ""), "frame_start": 1, "frame_end": count})
    if not clips:
        return {"applied": False, "reason": "no animations"}
    try:
        return reduce_keys(path, clips, rotation_degrees=1.5, translation_m=0.001)
    except ValueError as exc:
        return {"applied": False, "reason": str(exc)}


def _glb_json(path: Path) -> dict:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise ValueError(f"{path} is not a GLB")
    json_length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20:20 + json_length])
