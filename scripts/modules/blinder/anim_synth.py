# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural game clips for biped, quadruped, and bird autorig skeletons.

Each clip is baked as pose-bone keyframes. Cyclic clips repeat the first pose
on the last frame so the loop does not pop. Rotations are applied in world
space around each bone head, parents before children.
"""

from __future__ import annotations

import math

_CLIPS = (
    "idle",
    "walk",
    "run",
    "trot",
    "gallop",
    "jump",
    "sit",
    "wave",
    "turn_left",
    "turn_right",
)
_CYCLIC = frozenset({"idle", "walk", "run", "trot", "gallop"})
_STYLES = {"subtle": 0.65, "neutral": 1.0, "broad": 1.35}


def synthesize(
    armature: str,
    clip: str = "walk",
    *,
    speed: float = 1.0,
    stride: float = 1.0,
    weight: float = 1.0,
    bounce: float = 1.0,
    style: str | float = "neutral",
    fps: float = 24.0,
    cycles: int = 1,
    in_place: bool = True,
) -> dict:
    """Bake one procedural clip onto ``armature`` and return the frame range."""
    import blinder

    arm = _armature(armature)
    if clip not in _CLIPS:
        raise ValueError(f"clip must be one of {list(_CLIPS)}")
    speed = _positive(speed, "speed")
    stride = _positive(stride, "stride")
    weight = _positive(weight, "weight")
    bounce = _positive(bounce, "bounce")
    fps = _positive(fps, "fps")
    if isinstance(cycles, bool) or not isinstance(cycles, int) or cycles < 1:
        raise ValueError("cycles must be an integer >= 1")
    if not isinstance(in_place, bool):
        raise TypeError("in_place must be a boolean")
    gain = _style_gain(style)
    morphology = _morphology(arm)
    frames_per_cycle = max(8, int(round(fps / max(speed, 0.25))))
    frame_count = frames_per_cycle * cycles
    if clip not in _CYCLIC:
        frame_count = max(frame_count, int(round(fps)))
    start = 1
    end = start + frame_count

    _reset_pose(arm)
    if arm.animation_data is None:
        arm.animation_data_create()
    action = blinder.data.actions.new(f"{arm.name}_{clip}")
    arm.animation_data.action = action
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = start
    scene.frame_end = end

    keyed = set()
    for frame in range(start, end + 1):
        phase_frame = start if (clip in _CYCLIC and frame == end) else frame
        phase = ((phase_frame - start) / frames_per_cycle) * math.tau
        _reset_pose(arm)
        _apply_clip(arm, morphology, clip, phase, phase_frame - start, frame_count, speed, stride, weight, bounce, gain, in_place)
        blinder.context.view_layer.update()
        for bone in arm.pose.bones:
            bone.rotation_mode = "QUATERNION"
            bone.keyframe_insert("rotation_quaternion", frame=frame)
            bone.keyframe_insert("location", frame=frame)
            keyed.add(bone.name)

    from .motion_qa import inspect_motion

    qa = inspect_motion(
        armature=arm.name,
        frames={"start": start, "end": end},
    )
    return {
        "ok": True,
        "armature": arm.name,
        "clip": clip,
        "morphology": morphology,
        "frames": [start, end],
        "fps": fps,
        "cycles": cycles,
        "in_place": in_place,
        "bones": sorted(keyed),
        "qa_ok": bool(qa.get("ok", True)),
        "qa": {"ok": qa.get("ok"), "findings": len(qa.get("findings") or [])},
    }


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


def _style_gain(style) -> float:
    if isinstance(style, (int, float)) and not isinstance(style, bool):
        gain = float(style)
        if not math.isfinite(gain) or gain <= 0.0:
            raise ValueError("style must be a positive number or subtle, neutral, broad")
        return gain
    if style not in _STYLES:
        raise ValueError("style must be subtle, neutral, broad, or a positive number")
    return _STYLES[style]


def _morphology(arm) -> str:
    names = set(arm.data.bones.keys())
    if "wingtip_l" in names or "wingtip_r" in names:
        return "bird"
    if "paw_l" in names or "hind_paw_l" in names:
        return "quadruped"
    if "foot_l" in names or "thigh_l" in names:
        return "biped"
    raise ValueError(f"{arm.name!r} is not a biped, quadruped, or bird autorig")


def _reset_pose(arm) -> None:
    for bone in arm.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        bone.location = (0.0, 0.0, 0.0)
        bone.scale = (1.0, 1.0, 1.0)


def _apply_clip(arm, morphology, clip, phase, tick, frame_count, speed, stride, weight, bounce, gain, in_place) -> None:
    swing = 0.35 * gain * stride
    bob = 0.015 * bounce * weight
    if clip == "run":
        swing *= 1.35
        bob *= 1.6
    elif clip == "trot":
        swing *= 1.15
    elif clip == "gallop":
        swing *= 1.5
        bob *= 1.8
    root = "root" if "root" in arm.pose.bones else "pelvis"
    if clip == "idle":
        _bob(arm, root, math.sin(phase) * bob)
        _swing_spine(arm, math.sin(phase) * 0.04 * gain)
        _idle_limbs(arm, morphology, phase, gain)
        return
    if clip in ("walk", "run", "trot", "gallop"):
        _bob(arm, root, abs(math.sin(phase)) * bob)
        _locomote(arm, morphology, phase, swing, clip)
        if not in_place and root in arm.pose.bones:
            travel = stride * speed * (tick / 24.0) * 0.4
            _move_world(arm, root, (0.0, travel, 0.0))
        return
    if clip == "jump":
        t = tick / max(frame_count, 1)
        height = math.sin(min(max(t, 0.0), 1.0) * math.pi) * 0.18 * bounce
        crouch = 0.08 * weight if t < 0.2 or t > 0.8 else 0.0
        _bob(arm, root, height - crouch)
        _locomote(arm, morphology, math.pi, swing * 0.4, "walk")
        return
    if clip == "sit":
        t = min(1.0, tick / max(frame_count * 0.6, 1))
        _bob(arm, root, -0.12 * weight * t)
        _sit(arm, morphology, t * gain)
        return
    if clip == "wave":
        _wave(arm, morphology, phase, gain)
        return
    if clip in ("turn_left", "turn_right"):
        sign = 1.0 if clip == "turn_left" else -1.0
        yaw = sign * min(1.0, tick / max(frame_count, 1)) * (math.pi * 0.5)
        _rotate(arm, root, (0.0, 0.0, 1.0), yaw)
        _locomote(arm, morphology, phase, swing * 0.25, "walk")


def _locomote(arm, morphology, phase, swing, clip) -> None:
    if morphology == "biped":
        pairs = (("thigh_l", "shin_l", 0.0), ("thigh_r", "shin_r", math.pi))
        arms = (("upper_arm_l", math.pi), ("upper_arm_r", 0.0))
    elif morphology == "quadruped":
        offset = 0.0 if clip != "gallop" else 0.4
        pairs = (
            ("shoulder_l", "elbow_l", 0.0),
            ("shoulder_r", "elbow_r", math.pi if clip != "gallop" else offset),
            ("hip_l", "stifle_l", math.pi if clip != "trot" else 0.0),
            ("hip_r", "stifle_r", 0.0 if clip != "trot" else math.pi),
        )
        arms = ()
    else:
        pairs = (("hip_l", "knee_l", 0.0), ("hip_r", "knee_r", math.pi))
        arms = (("shoulder_l", 0.0), ("shoulder_r", math.pi))
    for upper, lower, offset in pairs:
        wave = math.sin(phase + offset)
        _rotate(arm, upper, (1.0, 0.0, 0.0), wave * swing)
        _rotate(arm, lower, (1.0, 0.0, 0.0), max(0.0, -wave) * swing * 0.8)
    for name, offset in arms:
        _rotate(arm, name, (1.0, 0.0, 0.0), math.sin(phase + offset) * swing * 0.6)


def _sit(arm, morphology, amount) -> None:
    if morphology == "biped":
        for side in ("l", "r"):
            _rotate(arm, f"thigh_{side}", (1.0, 0.0, 0.0), -0.9 * amount)
            _rotate(arm, f"shin_{side}", (1.0, 0.0, 0.0), 1.2 * amount)
    elif morphology == "quadruped":
        for side in ("l", "r"):
            _rotate(arm, f"hip_{side}", (1.0, 0.0, 0.0), -0.7 * amount)
            _rotate(arm, f"stifle_{side}", (1.0, 0.0, 0.0), 1.0 * amount)
    else:
        for side in ("l", "r"):
            _rotate(arm, f"hip_{side}", (1.0, 0.0, 0.0), -0.5 * amount)
            _rotate(arm, f"knee_{side}", (1.0, 0.0, 0.0), 0.8 * amount)


def _wave(arm, morphology, phase, gain) -> None:
    lift = 0.9 * gain
    flap = math.sin(phase) * 0.35 * gain
    if morphology == "biped" and "upper_arm_l" in arm.pose.bones:
        _rotate(arm, "upper_arm_l", (0.0, 1.0, 0.0), -lift)
        _rotate(arm, "forearm_l", (0.0, 0.0, 1.0), flap)
    elif morphology == "bird" and "shoulder_l" in arm.pose.bones:
        _rotate(arm, "shoulder_l", (0.0, 1.0, 0.0), -lift + flap)
    elif "shoulder_l" in arm.pose.bones:
        _rotate(arm, "shoulder_l", (0.0, 1.0, 0.0), -0.4 * gain + flap * 0.3)


def _idle_limbs(arm, morphology, phase, gain) -> None:
    sway = math.sin(phase) * 0.12 * gain
    if morphology == "biped":
        _rotate(arm, "upper_arm_l", (1.0, 0.0, 0.0), sway)
        _rotate(arm, "upper_arm_r", (1.0, 0.0, 0.0), -sway)
    elif morphology == "quadruped":
        _rotate(arm, "shoulder_l", (1.0, 0.0, 0.0), sway * 0.5)
        _rotate(arm, "shoulder_r", (1.0, 0.0, 0.0), -sway * 0.5)
    else:
        _rotate(arm, "shoulder_l", (0.0, 1.0, 0.0), sway)
        _rotate(arm, "shoulder_r", (0.0, 1.0, 0.0), -sway)


def _swing_spine(arm, angle) -> None:
    for name in ("spine", "chest"):
        _rotate(arm, name, (1.0, 0.0, 0.0), angle)


def _bob(arm, name, amount) -> None:
    _move_world(arm, name, (0.0, 0.0, amount))


def _move_world(arm, name, delta) -> None:
    if name not in arm.pose.bones:
        return
    from mathutils import Vector

    bone = arm.pose.bones[name]
    local = arm.matrix_world.inverted().to_3x3() @ Vector(delta)
    # Pose location is in the bone's rest local space.
    rest = arm.data.bones[name].matrix_local.to_3x3().inverted()
    bone.location = rest @ local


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
