# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Layer an overlay clip onto an existing armature action.

``overlay`` may be another armature or a BVH, glTF, or NPZ filepath. Override
mode slerps listed bones toward the overlay. Additive mode applies the overlay
delta from its first frame on top of the base pose.
"""

from __future__ import annotations

import math
from pathlib import Path

_TRAVEL = frozenset({"root", "pelvis", "hips", "Hips"})
_MODES = frozenset({"override", "additive"})


def layer(
    armature: str,
    *,
    overlay: str,
    bones: list[str] | None = None,
    mode: str = "override",
    weight: float = 1.0,
    frames: dict | None = None,
) -> dict:
    """Bake ``<armature>_layer`` from the base action and an overlay clip."""
    import blinder
    from .retarget import _cleanup, _load_clip, map_bones

    arm = _armature(armature, "armature")
    if not isinstance(overlay, str) or not overlay:
        raise ValueError("overlay must be a nonempty armature name or filepath")
    if mode not in _MODES:
        raise ValueError("mode must be override or additive")
    weight = float(weight)
    if not math.isfinite(weight) or weight < 0.0 or weight > 1.0:
        raise ValueError("weight must be a number between 0 and 1")
    if bones is not None and (not isinstance(bones, list) or not all(isinstance(name, str) and name for name in bones)):
        raise TypeError("bones must be a list of bone names")
    if arm.animation_data is None or arm.animation_data.action is None:
        raise ValueError(f"{arm.name!r} has no animation to layer onto")

    imported: list[str] = []
    temporary = None
    overlay_is_file = _looks_like_clip(overlay)
    try:
        if overlay_is_file:
            overlay_arm, imported, _clip_fps = _load_clip(overlay)
            temporary = overlay_arm
        else:
            overlay_arm = _armature(overlay, "overlay")
        bone_map = map_bones(overlay_arm, arm)
        if not bone_map:
            raise ValueError("no bones matched between the overlay and the target rig")
        selected = _selected_bones(arm, bone_map, bones)
        if not selected:
            raise ValueError("no overlay bones were selected")
        start, end = _frame_range(arm, frames)
        overlay_frames = _overlay_frames(overlay_arm)
        base = _sample(arm, start, end)
        overlay_poses = _sample_overlay(overlay_arm, arm, bone_map, selected, overlay_frames, len(base))
        layered = _combine(base, overlay_poses, selected, mode, weight)

        if arm.animation_data is None:
            arm.animation_data_create()
        action = blinder.data.actions.new(f"{arm.name}_layer")
        arm.animation_data.action = action
        blinder.context.scene.frame_start = start
        blinder.context.scene.frame_end = end
        for offset, pose in enumerate(layered):
            frame = start + offset
            _apply(arm, pose)
            blinder.context.view_layer.update()
            for bone in arm.pose.bones:
                bone.rotation_mode = "QUATERNION"
                bone.keyframe_insert("rotation_quaternion", frame=frame)
                bone.keyframe_insert("location", frame=frame)
        return {
            "ok": True,
            "armature": arm.name,
            "overlay": overlay,
            "mode": mode,
            "bones": selected,
            "frames": [start, end],
        }
    finally:
        if overlay_is_file:
            _cleanup(imported, temporary, keep=None)


def _armature(name: str, label: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError(f"{label} must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"{label} armature {name!r} was not found")
    return obj


def _looks_like_clip(overlay: str) -> bool:
    suffix = Path(overlay).suffix.lower()
    return suffix in {".bvh", ".glb", ".gltf", ".npz"} or Path(overlay).is_file()


def _selected_bones(arm, bone_map: dict[str, str], bones: list[str] | None) -> list[str]:
    if bones is None:
        return [name for name in bone_map if name in arm.pose.bones and name not in _TRAVEL]
    missing = [name for name in bones if name not in arm.pose.bones]
    if missing:
        raise ValueError(f"bones {missing!r} are not on {arm.name!r}")
    unmapped = [name for name in bones if name not in bone_map]
    if unmapped:
        raise ValueError(f"bones {unmapped!r} did not match the overlay")
    return list(bones)


def _frame_range(arm, frames) -> tuple[int, int]:
    import blinder

    action = arm.animation_data.action
    if frames is None:
        start = int(math.floor(action.frame_range[0]))
        end = int(math.ceil(action.frame_range[1]))
    else:
        if not isinstance(frames, dict):
            raise ValueError("frames must be an object with start and end")
        start = int(frames.get("start", action.frame_range[0]))
        end = int(frames.get("end", action.frame_range[1]))
    if end < start:
        raise ValueError("frames end must be after start")
    _ = blinder
    return start, end


def _overlay_frames(arm) -> list[int]:
    import blinder

    action = arm.animation_data.action if arm.animation_data else None
    if action is None:
        start = int(blinder.context.scene.frame_start)
        end = int(blinder.context.scene.frame_end)
    else:
        start = int(math.floor(action.frame_range[0]))
        end = int(math.ceil(action.frame_range[1]))
    if end < start:
        end = start
    return list(range(start, end + 1))


def _sample(arm, start: int, end: int) -> list[dict]:
    import blinder

    poses = []
    for frame in range(start, end + 1):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        poses.append({
            bone.name: {
                "quat": _quat_tuple(bone.rotation_quaternion),
                "loc": (float(bone.location.x), float(bone.location.y), float(bone.location.z)),
                "scale": (float(bone.scale.x), float(bone.scale.y), float(bone.scale.z)),
            }
            for bone in arm.pose.bones
        })
    return poses


def _sample_overlay(overlay_arm, target_arm, bone_map, selected, overlay_frames, count: int) -> list[dict]:
    import blinder

    source_rest = {name: overlay_arm.data.bones[name].matrix_local.copy() for name in bone_map.values()}
    target_rest = {name: target_arm.data.bones[name].matrix_local.copy() for name in bone_map}
    poses = []
    last = max(len(overlay_frames) - 1, 0)
    for index in range(count):
        source_index = 0 if count == 1 else int(round(index * last / max(count - 1, 1)))
        frame = overlay_frames[min(source_index, last)]
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        pose = {}
        for target_name in selected:
            source_name = bone_map[target_name]
            source_pose = overlay_arm.pose.bones[source_name].matrix.copy()
            delta = source_pose @ source_rest[source_name].inverted()
            posed = delta @ target_rest[target_name]
            quat = posed.to_quaternion()
            loc = posed.translation - target_rest[target_name].translation
            pose[target_name] = {
                "quat": _quat_tuple(quat),
                "loc": (float(loc.x), float(loc.y), float(loc.z)),
            }
        poses.append(pose)
    return poses


def _combine(base: list[dict], overlay: list[dict], selected: list[str], mode: str, weight: float) -> list[dict]:
    first = overlay[0]
    layered = []
    for pose, extra in zip(base, overlay):
        out = {
            name: {
                "quat": tuple(channels["quat"]),
                "loc": tuple(channels["loc"]),
                "scale": tuple(channels["scale"]),
            }
            for name, channels in pose.items()
        }
        for name in selected:
            if mode == "override":
                target_quat = extra[name]["quat"]
                target_loc = extra[name]["loc"]
            else:
                delta = _quat_mul(extra[name]["quat"], _quat_conjugate(first[name]["quat"]))
                target_quat = _quat_mul(delta, pose[name]["quat"])
                target_loc = tuple(
                    pose[name]["loc"][axis] + (extra[name]["loc"][axis] - first[name]["loc"][axis])
                    for axis in range(3)
                )
            out[name]["quat"] = _slerp(pose[name]["quat"], target_quat, weight)
            if name in _TRAVEL:
                out[name]["loc"] = tuple(
                    pose[name]["loc"][axis] + (target_loc[axis] - pose[name]["loc"][axis]) * weight
                    for axis in range(3)
                )
        layered.append(out)
    return layered


def _apply(arm, pose: dict) -> None:
    from mathutils import Quaternion, Vector

    for name, channels in pose.items():
        bone = arm.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = Quaternion(channels["quat"])
        bone.location = Vector(channels["loc"])
        bone.scale = Vector(channels["scale"])


def _quat_tuple(quat) -> tuple[float, float, float, float]:
    return (float(quat.w), float(quat.x), float(quat.y), float(quat.z))


def _quat_mul(left, right) -> tuple[float, float, float, float]:
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return _normalize((
        lw * rw - lx * rx - ly * ry - lz * rz,
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
    ))


def _quat_conjugate(quat) -> tuple[float, float, float, float]:
    return (quat[0], -quat[1], -quat[2], -quat[3])


def _slerp(left, right, weight: float) -> tuple[float, float, float, float]:
    ax, ay, az, aw = left[1], left[2], left[3], left[0]
    bx, by, bz, bw = right[1], right[2], right[3], right[0]
    dot = ax * bx + ay * by + az * bz + aw * bw
    if dot < 0.0:
        bx, by, bz, bw = -bx, -by, -bz, -bw
        dot = -dot
    if weight <= 0.0:
        return left
    if weight >= 1.0:
        return _normalize((bw, bx, by, bz))
    if dot > 0.9995:
        mixed = (
            aw + (bw - aw) * weight,
            ax + (bx - ax) * weight,
            ay + (by - ay) * weight,
            az + (bz - az) * weight,
        )
        return _normalize(mixed)
    theta = math.acos(max(-1.0, min(1.0, dot)))
    sine = math.sin(theta)
    left_w = math.sin((1.0 - weight) * theta) / sine
    right_w = math.sin(weight * theta) / sine
    return _normalize((
        aw * left_w + bw * right_w,
        ax * left_w + bx * right_w,
        ay * left_w + by * right_w,
        az * left_w + bz * right_w,
    ))


def _normalize(quat) -> tuple[float, float, float, float]:
    norm = math.sqrt(sum(value * value for value in quat))
    if norm < 1e-12:
        return (1.0, 0.0, 0.0, 0.0)
    return tuple(value / norm for value in quat)
