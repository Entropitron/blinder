# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural motion style transfer for an existing clip.

``restyle`` rewrites spine posture, stride cadence, center-of-gravity drop,
head bob, and limb swing for sneaky, heavy, exhausted, heroic, or playful.
"""

from __future__ import annotations

import math

_STYLES = {
    "sneaky": {"cadence": 0.72, "drop": 0.08, "lean": 0.22, "bob": 0.45, "swing": 0.55, "head": 0.12},
    "heavy": {"cadence": 0.78, "drop": 0.06, "lean": 0.08, "bob": 1.45, "swing": 1.15, "head": 0.04},
    "exhausted": {"cadence": 0.64, "drop": 0.1, "lean": 0.28, "bob": 0.7, "swing": 0.5, "head": 0.28},
    "heroic": {"cadence": 1.05, "drop": -0.02, "lean": -0.12, "bob": 1.2, "swing": 1.35, "head": -0.08},
    "playful": {"cadence": 1.18, "drop": -0.01, "lean": -0.04, "bob": 1.6, "swing": 1.25, "head": -0.04},
}


def restyle(
    armature: str,
    style: str = "sneaky",
    *,
    clip: str | None = None,
    fps: float = 24.0,
) -> dict:
    """Rewrite the current clip, or a synthesized clip, in ``style``."""
    import blinder
    from .anim_synth import synthesize

    arm = _armature(armature)
    if style not in _STYLES:
        raise ValueError(f"style must be one of {list(_STYLES)}")
    fps = float(fps)
    if not math.isfinite(fps) or fps <= 0.0:
        raise ValueError("fps must be a positive number")
    params = _STYLES[style]
    if clip is not None or arm.animation_data is None or arm.animation_data.action is None:
        synthesize(arm.name, clip or "walk", fps=fps, cycles=1, in_place=True)

    start = int(blinder.context.scene.frame_start)
    end = int(blinder.context.scene.frame_end)
    poses = _sample(arm, start, end)
    source_count = max(len(poses) - 1, 1)
    out_count = max(2, int(round(source_count / params["cadence"])))

    if arm.animation_data is None:
        arm.animation_data_create()
    action = blinder.data.actions.new(f"{arm.name}_{style}")
    arm.animation_data.action = action
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = out_count + 1

    root = _root_name(arm)
    spine_before = []
    com_before = []
    swing_before = []
    for index in range(out_count + 1):
        src = poses[min(source_count, int(round(index * source_count / out_count)))]
        _apply(arm, src)
        blinder.context.view_layer.update()
        spine_before.append(_spine_angle(arm))
        com_before.append(float((arm.matrix_world @ arm.pose.bones[root].head).z))
        swing_before.append(_swing(arm))
        _apply_style(arm, root, params, index / max(out_count, 1))
        blinder.context.view_layer.update()
        for bone in arm.pose.bones:
            bone.rotation_mode = "QUATERNION"
            bone.keyframe_insert("rotation_quaternion", frame=index + 1)
            bone.keyframe_insert("location", frame=index + 1)

    styled = _sample(arm, 1, out_count + 1)
    spine_after = []
    com_after = []
    swing_after = []
    for pose in styled:
        _apply(arm, pose)
        blinder.context.view_layer.update()
        spine_after.append(_spine_angle(arm))
        com_after.append(float((arm.matrix_world @ arm.pose.bones[root].head).z))
        swing_after.append(_swing(arm))

    return {
        "ok": True,
        "armature": arm.name,
        "style": style,
        "frames": [1, out_count + 1],
        "fps": fps,
        "cadence": params["cadence"],
        "com_drop_m": float(sum(com_before) / len(com_before) - sum(com_after) / len(com_after)),
        "spine_delta_rad": float(sum(spine_after) / len(spine_after) - sum(spine_before) / len(spine_before)),
        "swing_ratio": float((sum(swing_after) / len(swing_after)) / max(sum(swing_before) / len(swing_before), 1e-6)),
    }


def _armature(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("armature must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"armature {name!r} was not found")
    return obj


def _sample(arm, start: int, end: int) -> list[dict]:
    import blinder

    poses = []
    for frame in range(start, end + 1):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        poses.append({
            bone.name: (bone.rotation_quaternion.copy(), bone.location.copy(), bone.scale.copy())
            for bone in arm.pose.bones
        })
    return poses


def _apply(arm, pose: dict) -> None:
    for name, (quat, location, scale) in pose.items():
        bone = arm.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = quat
        bone.location = location
        bone.scale = scale


def _root_name(arm) -> str:
    for name in ("root", "pelvis", "hips"):
        if name in arm.pose.bones:
            return name
    return arm.pose.bones[0].name


def _apply_style(arm, root: str, params: dict, t: float) -> None:
    _drop(arm, root, params["drop"])
    _rotate(arm, "spine", (1.0, 0.0, 0.0), params["lean"])
    _rotate(arm, "chest", (1.0, 0.0, 0.0), params["lean"] * 0.5)
    bob = math.sin(t * math.tau) * 0.02 * params["bob"]
    _drop(arm, root, -bob)
    if "head" in arm.pose.bones:
        _rotate(arm, "head", (1.0, 0.0, 0.0), params["head"] + math.sin(t * math.tau) * 0.04 * params["bob"])
    gain = params["swing"]
    for name in (
        "thigh_l", "thigh_r", "shin_l", "shin_r",
        "upper_arm_l", "upper_arm_r", "forearm_l", "forearm_r",
        "shoulder_l", "shoulder_r", "hip_l", "hip_r",
    ):
        _scale_swing(arm, name, gain)


def _drop(arm, name: str, amount: float) -> None:
    if name not in arm.pose.bones or abs(amount) < 1e-8:
        return
    from mathutils import Vector

    bone = arm.pose.bones[name]
    local = arm.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, -amount))
    rest = arm.data.bones[name].matrix_local.to_3x3().inverted()
    bone.location = bone.location + rest @ local


def _scale_swing(arm, name: str, gain: float) -> None:
    if name not in arm.pose.bones or abs(gain - 1.0) < 1e-6:
        return
    bone = arm.pose.bones[name]
    quat = bone.rotation_quaternion
    # Scale the rotation away from identity so swing grows or shrinks.
    angle = 2.0 * math.acos(max(-1.0, min(1.0, float(quat.w))))
    if angle < 1e-5:
        return
    axis = quat.axis
    from mathutils import Quaternion

    bone.rotation_quaternion = Quaternion(axis, angle * gain)


def _spine_angle(arm) -> float:
    if "spine" not in arm.pose.bones:
        return 0.0
    quat = arm.pose.bones["spine"].rotation_quaternion
    return 2.0 * math.acos(max(-1.0, min(1.0, abs(float(quat.w)))))


def _swing(arm) -> float:
    total = 0.0
    count = 0
    for name in ("thigh_l", "thigh_r", "shoulder_l", "shoulder_r", "upper_arm_l"):
        if name not in arm.pose.bones:
            continue
        quat = arm.pose.bones[name].rotation_quaternion
        total += 2.0 * math.acos(max(-1.0, min(1.0, abs(float(quat.w)))))
        count += 1
    return total / max(count, 1)


def _rotate(arm, name, axis, angle) -> None:
    if name not in arm.pose.bones or abs(angle) < 1e-8:
        return
    import blinder
    from mathutils import Matrix, Quaternion, Vector

    blinder.context.view_layer.update()
    bone = arm.pose.bones[name]
    head = arm.matrix_world @ bone.head
    rotation = Quaternion(Vector(axis), float(angle))
    world = arm.matrix_world @ bone.matrix
    pivot = Matrix.Translation(head)
    posed = pivot @ rotation.to_matrix().to_4x4() @ pivot.inverted() @ world
    bone.matrix = arm.matrix_world.inverted() @ posed
    bone.rotation_mode = "QUATERNION"
    blinder.context.view_layer.update()
