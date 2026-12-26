# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Ground and clean a generated or noisy motion clip.

The pass repairs quaternion sign flips, clamps velocity and acceleration
spikes, enforces joint rotation limits, and snaps feet or paws onto a floor,
terrain mesh, or stairs with IK on the distal limb chain present on the
armature. ``motion_qa.inspect_motion`` scores the result so an agent can iterate.
"""

from __future__ import annotations

import math

import numpy as np

_FEET = ("foot_l", "foot_r", "paw_l", "paw_r", "hind_paw_l", "hind_paw_r", "toe_l", "toe_r")
# Longer chains win when both a 3-bone paw chain and a carpus/hock chain exist.
# Snap IK then uses the distal three bones (elbow-carpus-paw, stifle-hock-hind_paw).
_LEGS = (
    ("thigh_l", "shin_l", "foot_l"),
    ("thigh_r", "shin_r", "foot_r"),
    ("shoulder_l", "elbow_l", "carpus_l", "paw_l"),
    ("shoulder_r", "elbow_r", "carpus_r", "paw_r"),
    ("hip_l", "stifle_l", "hock_l", "hind_paw_l"),
    ("hip_r", "stifle_r", "hock_r", "hind_paw_r"),
    ("shoulder_l", "elbow_l", "paw_l"),
    ("shoulder_r", "elbow_r", "paw_r"),
    ("hip_l", "stifle_l", "hind_paw_l"),
    ("hip_r", "stifle_r", "hind_paw_r"),
    ("hip_l", "knee_l", "foot_l"),
    ("hip_r", "knee_r", "foot_r"),
)


def polish(
    armature: str,
    *,
    terrain: str | None = None,
    ground: float = 0.0,
    fps: float | None = None,
    max_speed: float = 8.0,
    max_accel: float = 80.0,
    joint_limit: float = 2.2,
    frames: dict | None = None,
) -> dict:
    """Repair flips, clamp spikes, enforce limits, and snap contacts."""
    import blinder
    from .motion_qa import inspect_motion

    arm = _armature(armature)
    ground = float(ground)
    if not math.isfinite(ground):
        raise ValueError("ground must be a finite height")
    max_speed = _positive(max_speed, "max_speed")
    max_accel = _positive(max_accel, "max_accel")
    joint_limit = _positive(joint_limit, "joint_limit")
    rate = float(fps if fps is not None else (blinder.context.scene.render.fps or 24.0))
    if not math.isfinite(rate) or rate <= 0.0:
        raise ValueError("fps must be a positive number")
    start, end = _frame_range(arm, frames)
    poses = _sample(arm, start, end)
    if len(poses) < 2:
        raise ValueError("clip must contain at least two frames")

    flips = _repair_flips(poses)
    spikes = _clamp_spikes(poses, rate, max_speed, max_accel)
    limited = _enforce_limits(poses, joint_limit)

    if arm.animation_data is None:
        arm.animation_data_create()
    action = blinder.data.actions.new(f"{arm.name}_ground")
    # Drop the source action while solving so frame updates cannot undo IK.
    arm.animation_data.action = None
    scene = blinder.context.scene
    scene.render.fps = int(round(rate))
    scene.frame_start = start
    scene.frame_end = end

    snap_errors = []
    feet = [name for name in _FEET if name in arm.pose.bones]
    legs = _leg_chains(arm)
    clearance = _rest_clearance(arm, feet, ground)
    muted = _mute_limits(arm)
    try:
        for offset, pose in enumerate(poses):
            frame = start + offset
            _apply(arm, pose)
            blinder.context.view_layer.update()
            for chain in legs:
                foot = chain[-1]
                head = arm.matrix_world @ arm.pose.bones[foot].head
                height = _contact_height(terrain, head, ground) + clearance.get(foot, 0.0)
                gap = float(head.z) - height
                if gap > 0.12:
                    continue
                target = head.copy()
                target.z = height
                _solve_leg(arm, chain, target)
                blinder.context.view_layer.update()
                planted = arm.matrix_world @ arm.pose.bones[foot].head
                snap_errors.append(abs(float(planted.z) - height))
            _clamp_pose_limits(arm, joint_limit)
            blinder.context.view_layer.update()
            arm.animation_data.action = action
            for bone in arm.pose.bones:
                bone.rotation_mode = "QUATERNION"
                bone.keyframe_insert("rotation_quaternion", frame=frame)
                bone.keyframe_insert("location", frame=frame)
            arm.animation_data.action = None
    finally:
        _unmute_limits(muted)
    arm.animation_data.action = action

    qa = inspect_motion(armature=arm.name, frames={"start": start, "end": end})
    max_snap = max(snap_errors) if snap_errors else 0.0
    passed = bool(qa.get("passed", False))
    return {
        "ok": passed and max_snap < 0.05,
        "armature": arm.name,
        "frames": [start, end],
        "fps": rate,
        "flips_repaired": flips,
        "spikes_clamped": spikes,
        "limits_enforced": limited,
        "feet": feet,
        "max_snap_error_m": float(max_snap),
        "mean_snap_error_m": float(sum(snap_errors) / max(len(snap_errors), 1)),
        "qa_ok": passed,
        "qa": {
            "ok": passed,
            "findings": len(qa.get("findings") or []),
            "errors": int((qa.get("summary") or {}).get("error_count") or 0),
            "warnings": int((qa.get("summary") or {}).get("warning_count") or 0),
        },
        "actions": _actions(flips, spikes, limited, max_snap, qa),
    }


def _actions(flips, spikes, limited, max_snap, qa) -> list[str]:
    notes = []
    if flips:
        notes.append(f"repaired {flips} quaternion sign flips")
    if spikes:
        notes.append(f"clamped {spikes} velocity or acceleration spikes")
    if limited:
        notes.append(f"clamped {limited} joint rotations to the anatomical limit")
    if max_snap >= 0.05:
        notes.append("re-run foot snap or lower the terrain clearance")
    if not qa.get("passed", False):
        notes.append("inspect_motion reported findings; review qa before export")
    if not notes:
        notes.append("clip is grounded and within limits")
    return notes


def _armature(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("armature must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"armature {name!r} was not found")
    return obj


def _positive(value, label: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{label} must be a positive number")
    return number


def _frame_range(arm, frames) -> tuple[int, int]:
    import blinder

    if frames is None:
        start = int(blinder.context.scene.frame_start)
        end = int(blinder.context.scene.frame_end)
    else:
        if not isinstance(frames, dict):
            raise ValueError("frames must be an object with start and end")
        start = int(frames.get("start", blinder.context.scene.frame_start))
        end = int(frames.get("end", blinder.context.scene.frame_end))
    if end <= start:
        raise ValueError("frames end must be after start")
    if arm.animation_data is None or arm.animation_data.action is None:
        raise ValueError(f"{arm.name!r} has no animation to polish")
    return start, end


def _sample(arm, start: int, end: int) -> list[dict]:
    import blinder

    poses = []
    for frame in range(start, end + 1):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        poses.append({
            bone.name: {
                "quat": np.array(bone.rotation_quaternion, dtype=np.float64),
                "loc": np.array(bone.location, dtype=np.float64),
            }
            for bone in arm.pose.bones
        })
    return poses


def _apply(arm, pose: dict) -> None:
    for name, channels in pose.items():
        bone = arm.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = tuple(float(v) for v in channels["quat"])
        bone.location = tuple(float(v) for v in channels["loc"])


def _repair_flips(poses: list[dict]) -> int:
    repaired = 0
    names = poses[0].keys()
    for name in names:
        previous = poses[0][name]["quat"]
        for pose in poses[1:]:
            current = pose[name]["quat"]
            if float(np.dot(previous, current)) < 0.0:
                pose[name]["quat"] = -current
                current = pose[name]["quat"]
                repaired += 1
            previous = current
    return repaired


def _clamp_spikes(poses: list[dict], fps: float, max_speed: float, max_accel: float) -> int:
    clamped = 0
    dt = 1.0 / fps
    names = list(poses[0].keys())
    for name in names:
        locations = [pose[name]["loc"].copy() for pose in poses]
        for index in range(1, len(locations)):
            delta = locations[index] - locations[index - 1]
            speed = float(np.linalg.norm(delta) / dt)
            if speed > max_speed:
                locations[index] = locations[index - 1] + delta * (max_speed / speed)
                clamped += 1
        for index in range(2, len(locations)):
            velocity = (locations[index] - locations[index - 1]) / dt
            previous = (locations[index - 1] - locations[index - 2]) / dt
            accel = (velocity - previous) / dt
            magnitude = float(np.linalg.norm(accel))
            if magnitude > max_accel:
                limited = previous + (accel * (max_accel / magnitude)) * dt
                locations[index] = locations[index - 1] + limited * dt
                clamped += 1
        for index, pose in enumerate(poses):
            pose[name]["loc"] = locations[index]
    return clamped


def _enforce_limits(poses: list[dict], joint_limit: float) -> int:
    limited = 0
    for pose in poses:
        for channels in pose.values():
            quat = channels["quat"]
            norm = float(np.linalg.norm(quat))
            if norm < 1e-8:
                channels["quat"] = np.array([1.0, 0.0, 0.0, 0.0])
                limited += 1
                continue
            quat = quat / norm
            if quat[0] < 0.0:
                quat = -quat
            angle = 2.0 * math.acos(max(-1.0, min(1.0, float(quat[0]))))
            if angle > joint_limit:
                axis = quat[1:]
                axis_norm = float(np.linalg.norm(axis))
                if axis_norm < 1e-8:
                    quat = np.array([1.0, 0.0, 0.0, 0.0])
                else:
                    axis = axis / axis_norm
                    half = joint_limit * 0.5
                    quat = np.array([math.cos(half), *(axis * math.sin(half))])
                limited += 1
            channels["quat"] = quat
    return limited


def _clamp_pose_limits(arm, joint_limit: float) -> None:
    for bone in arm.pose.bones:
        quat = bone.rotation_quaternion
        angle = 2.0 * math.acos(max(-1.0, min(1.0, abs(float(quat.w)))))
        if angle <= joint_limit:
            continue
        from mathutils import Quaternion

        axis = quat.axis
        sign = 1.0 if quat.w >= 0.0 else -1.0
        bone.rotation_quaternion = Quaternion(axis, sign * joint_limit)
        bone.rotation_mode = "QUATERNION"


def _contact_height(terrain: str | None, head, ground: float) -> float:
    if not terrain:
        return float(ground)
    import blinder
    from mathutils import Vector

    obj = blinder.data.objects.get(terrain)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"terrain {terrain!r} was not found")
    origin = Vector((float(head.x), float(head.y), float(head.z) + 4.0))
    direction = Vector((0.0, 0.0, -1.0))
    inverse = obj.matrix_world.inverted()
    hit, location, _normal, _index = obj.ray_cast(inverse @ origin, inverse.to_3x3() @ direction)
    if hit:
        return float((obj.matrix_world @ location).z)
    return float(ground)


def _rest_clearance(arm, feet, ground: float) -> dict:
    import blinder

    action = arm.animation_data.action if arm.animation_data else None
    if arm.animation_data:
        arm.animation_data.action = None
    for bone in arm.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        bone.location = (0.0, 0.0, 0.0)
    blinder.context.view_layer.update()
    clearance = {}
    for name in feet:
        clearance[name] = float((arm.matrix_world @ arm.pose.bones[name].head).z) - float(ground)
    if arm.animation_data:
        arm.animation_data.action = action
    return clearance


def _mute_limits(arm) -> list:
    muted = []
    for bone in arm.pose.bones:
        for constraint in bone.constraints:
            if constraint.type == "LIMIT_ROTATION" and not constraint.mute:
                constraint.mute = True
                muted.append(constraint)
    return muted


def _unmute_limits(muted) -> None:
    for constraint in muted:
        constraint.mute = False


def _leg_chains(arm) -> list[tuple[str, ...]]:
    chosen: dict[str, tuple[str, ...]] = {}
    for chain in _LEGS:
        if not all(name in arm.pose.bones for name in chain):
            continue
        foot = chain[-1]
        previous = chosen.get(foot)
        if previous is None or len(chain) > len(previous):
            chosen[foot] = chain
    return list(chosen.values())


def _solve_leg(arm, chain, target) -> None:
    import blinder
    from mathutils import Vector

    bones = tuple(chain)
    if len(bones) < 3:
        raise ValueError("leg chain must contain at least three bones")
    # Distal 3-bone IK: carpus/hock chains snap elbow-carpus-paw or stifle-hock-hind_paw.
    distal = bones[-3:]
    upper, lower, foot = distal
    goal = Vector(target)
    for _ in range(24):
        blinder.context.view_layer.update()
        effector = arm.matrix_world @ arm.pose.bones[foot].head
        if (effector - goal).length < 1e-4:
            break
        for name in (lower, upper):
            bone = arm.pose.bones[name]
            bone.rotation_mode = "QUATERNION"
            head = arm.matrix_world @ bone.head
            effector = arm.matrix_world @ arm.pose.bones[foot].head
            current = effector - head
            desired = goal - head
            if current.length < 1e-8 or desired.length < 1e-8:
                continue
            world_delta = current.rotation_difference(desired)
            bone_world = (arm.matrix_world @ bone.matrix).to_quaternion()
            local_delta = bone_world.inverted() @ world_delta @ bone_world
            bone.rotation_quaternion = local_delta @ bone.rotation_quaternion
            blinder.context.view_layer.update()
