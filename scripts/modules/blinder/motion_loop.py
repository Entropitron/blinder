# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Turn a baked armature action into a seamless loop.

The pass searches for a phase-matched cut, crossfades the chosen window with
shortest-path quaternion slerp, matches root velocity across the seam, and
bakes ``<armature>_loop``.
"""

from __future__ import annotations

import math

_MIN_WINDOW = 8
_SEAM_TOLERANCE = 1e-3


def loop(
    armature: str,
    *,
    frames: dict | None = None,
    blend_frames: int = 6,
    fps: float | None = None,
) -> dict:
    """Bake a looping action from the armature's current clip."""
    import blinder

    arm = _armature(armature)
    if isinstance(blend_frames, bool) or not isinstance(blend_frames, int) or blend_frames < 1:
        raise ValueError("blend_frames must be an integer >= 1")
    rate = float(fps if fps is not None else (blinder.context.scene.render.fps or 24.0))
    if not math.isfinite(rate) or rate <= 0.0:
        raise ValueError("fps must be a positive number")
    start, end = _frame_range(arm, frames)
    poses = _sample(arm, start, end)
    needed = blend_frames * 2 + 2
    if len(poses) < needed:
        raise ValueError(f"clip must contain at least {needed} frames")

    cut_start, cut_end, _distance = _phase_cut(poses)
    window = [dict(pose) for pose in poses[cut_start:cut_end + 1]]
    if len(window) < needed:
        window = [dict(pose) for pose in poses]
        cut_start, cut_end = 0, len(poses) - 1
    _crossfade(window, blend_frames)
    _match_root_velocity(window, blend_frames)
    window[-1] = _copy_pose(window[0])

    if arm.animation_data is None:
        arm.animation_data_create()
    action = blinder.data.actions.new(f"{arm.name}_loop")
    arm.animation_data.action = action
    scene = blinder.context.scene
    scene.render.fps = int(round(rate))
    scene.frame_start = 1
    scene.frame_end = len(window)
    for index, pose in enumerate(window):
        _apply(arm, pose)
        blinder.context.view_layer.update()
        for bone in arm.pose.bones:
            bone.rotation_mode = "QUATERNION"
            bone.keyframe_insert("rotation_quaternion", frame=index + 1)
            bone.keyframe_insert("location", frame=index + 1)

    baked = _sample(arm, 1, len(window))
    seam_error = _pose_distance(baked[0], baked[-1])
    return {
        "ok": seam_error <= _SEAM_TOLERANCE,
        "armature": arm.name,
        "frames": [1, len(window)],
        "fps": rate,
        "cut": [start + cut_start, start + cut_end],
        "seam_error": float(seam_error),
        "blend_frames": blend_frames,
    }


def _armature(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("armature must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"armature {name!r} was not found")
    return obj


def _frame_range(arm, frames) -> tuple[int, int]:
    import blinder

    if arm.animation_data is None or arm.animation_data.action is None:
        raise ValueError(f"{arm.name!r} has no animation to loop")
    action = arm.animation_data.action
    if frames is None:
        start = int(math.floor(action.frame_range[0]))
        end = int(math.ceil(action.frame_range[1]))
    else:
        if not isinstance(frames, dict):
            raise ValueError("frames must be an object with start and end")
        start = int(frames.get("start", action.frame_range[0]))
        end = int(frames.get("end", action.frame_range[1]))
    if end <= start:
        raise ValueError("frames end must be after start")
    return start, end


def _sample(arm, start: int, end: int) -> list[dict]:
    import blinder

    poses = []
    for frame in range(start, end + 1):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        pose = {}
        for bone in arm.pose.bones:
            world = arm.matrix_world @ bone.head
            pose[bone.name] = {
                "quat": _quat_tuple(bone.rotation_quaternion),
                "loc": (float(bone.location.x), float(bone.location.y), float(bone.location.z)),
                "scale": (float(bone.scale.x), float(bone.scale.y), float(bone.scale.z)),
                "root_xy": (float(world.x), float(world.y)),
            }
        poses.append(pose)
    return poses


def _apply(arm, pose: dict) -> None:
    from mathutils import Quaternion, Vector

    for name, channels in pose.items():
        bone = arm.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = Quaternion(channels["quat"])
        bone.location = Vector(channels["loc"])
        bone.scale = Vector(channels["scale"])


def _phase_cut(poses: list[dict]) -> tuple[int, int, float]:
    count = len(poses)
    best = None
    preferred = None
    for start in range(count):
        for end in range(start + 1, count):
            window = end - start + 1
            distance = _pose_distance(poses[start], poses[end])
            candidate = (distance, -window, start, end)
            if best is None or candidate < best:
                best = candidate
            if window >= _MIN_WINDOW and (preferred is None or candidate < preferred):
                preferred = candidate
    chosen = preferred if preferred is not None else best
    if chosen is None:
        raise ValueError("clip is too short to find a loop cut")
    return chosen[2], chosen[3], chosen[0]


def _crossfade(window: list[dict], blend_frames: int) -> None:
    count = len(window)
    blend = min(blend_frames, count - 1)
    for offset in range(blend):
        weight = (offset + 1) / blend
        index = count - blend + offset
        window[index] = _blend_pose(window[index], window[offset], weight)


def _match_root_velocity(window: list[dict], blend_frames: int) -> None:
    if len(window) < 3:
        return
    root = _root_name(window[0])
    start_vel = (
        window[1][root]["loc"][0] - window[0][root]["loc"][0],
        window[1][root]["loc"][1] - window[0][root]["loc"][1],
        window[1][root]["loc"][2] - window[0][root]["loc"][2],
    )
    blend = min(blend_frames, len(window) - 2)
    # After the last pose is snapped to the first, the incoming step should
    # match the outgoing start velocity so the seam does not hitch.
    target_prev = (
        window[0][root]["loc"][0] - start_vel[0],
        window[0][root]["loc"][1] - start_vel[1],
        window[0][root]["loc"][2] - start_vel[2],
    )
    prev_index = len(window) - 2
    current_prev = window[prev_index][root]["loc"]
    delta = (
        target_prev[0] - current_prev[0],
        target_prev[1] - current_prev[1],
        target_prev[2] - current_prev[2],
    )
    for offset in range(blend):
        weight = (offset + 1) / blend
        index = len(window) - 1 - blend + offset
        if index <= 0 or index >= len(window) - 1:
            continue
        loc = window[index][root]["loc"]
        window[index][root]["loc"] = (
            loc[0] + delta[0] * weight,
            loc[1] + delta[1] * weight,
            loc[2] + delta[2] * weight,
        )


def _blend_pose(current: dict, target: dict, weight: float) -> dict:
    blended = {}
    for name, channels in current.items():
        other = target[name]
        blended[name] = {
            "quat": _slerp(channels["quat"], other["quat"], weight),
            "loc": tuple(
                channels["loc"][axis] + (other["loc"][axis] - channels["loc"][axis]) * weight
                for axis in range(3)
            ),
            "scale": tuple(
                channels["scale"][axis] + (other["scale"][axis] - channels["scale"][axis]) * weight
                for axis in range(3)
            ),
            "root_xy": other["root_xy"],
        }
    return blended


def _copy_pose(pose: dict) -> dict:
    return {
        name: {
            "quat": tuple(channels["quat"]),
            "loc": tuple(channels["loc"]),
            "scale": tuple(channels["scale"]),
            "root_xy": tuple(channels["root_xy"]),
        }
        for name, channels in pose.items()
    }


def _pose_distance(left: dict, right: dict) -> float:
    total = 0.0
    count = 0
    root = _root_name(left)
    for name, channels in left.items():
        total += _quat_geodesic(channels["quat"], right[name]["quat"])
        count += 1
    dx = left[root]["root_xy"][0] - right[root]["root_xy"][0]
    dy = left[root]["root_xy"][1] - right[root]["root_xy"][1]
    return total / max(count, 1) + math.hypot(dx, dy)


def _root_name(pose: dict) -> str:
    for name in ("root", "pelvis", "hips", "Hips"):
        if name in pose:
            return name
    return next(iter(pose))


def _quat_tuple(quat) -> tuple[float, float, float, float]:
    return (float(quat.w), float(quat.x), float(quat.y), float(quat.z))


def _quat_geodesic(left, right) -> float:
    dot = abs(sum(a * b for a, b in zip(left, right)))
    dot = max(-1.0, min(1.0, dot))
    return 2.0 * math.acos(dot)


def _slerp(left, right, weight: float) -> tuple[float, float, float, float]:
    ax, ay, az, aw = left[1], left[2], left[3], left[0]
    bx, by, bz, bw = right[1], right[2], right[3], right[0]
    dot = ax * bx + ay * by + az * bz + aw * bw
    if dot < 0.0:
        bx, by, bz, bw = -bx, -by, -bz, -bw
        dot = -dot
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
