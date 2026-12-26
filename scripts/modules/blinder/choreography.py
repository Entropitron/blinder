# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compile action beats into full-body motion on a Blinder rig.

Beats such as approach, anticipate, leap, land, turn, reach, look_at,
idle_hold, and recoil become center-of-mass paths, two-bone IK targets,
squash and overshoot curves, and optional spring-bone follow-through.
The compiler is offline and works on biped, quadruped, bird, and custom rigs.
"""

from __future__ import annotations

import math

_BEATS = (
    "approach",
    "anticipate",
    "leap",
    "land",
    "turn",
    "reach",
    "look_at",
    "idle_hold",
    "recoil",
)
_DEFAULT_DURATION = {
    "approach": 0.6,
    "anticipate": 0.28,
    "leap": 0.45,
    "land": 0.32,
    "turn": 0.4,
    "reach": 0.4,
    "look_at": 0.3,
    "idle_hold": 0.4,
    "recoil": 0.3,
}


def choreograph(
    armature: str,
    beats: list,
    *,
    fps: float = 24.0,
    spring: bool = False,
    ground: float = 0.0,
) -> dict:
    """Bake a beat sequence onto ``armature`` and return the compiled timeline."""
    import blinder

    arm = _armature(armature)
    fps = _positive(fps, "fps")
    if not isinstance(spring, bool):
        raise TypeError("spring must be a boolean")
    ground = float(ground)
    if not math.isfinite(ground):
        raise ValueError("ground must be a finite height")
    timeline = _timeline(beats, fps)
    morphology = _morphology(arm)
    limbs = _limbs(arm, morphology)
    root = _root_name(arm)

    _reset_pose(arm)
    blinder.context.view_layer.update()
    rest_com = _world_head(arm, root)
    rest_feet = {name: _world_head(arm, name) for name in limbs["feet"] if name in arm.pose.bones}
    facing = _facing(arm, root)

    if arm.animation_data is None:
        arm.animation_data_create()
    action = blinder.data.actions.new(f"{arm.name}_choreography")
    arm.animation_data.action = action
    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = timeline[0]["start"]
    scene.frame_end = timeline[-1]["end"]

    com = rest_com.copy()
    yaw = 0.0
    peak = float(com[2])
    samples = []
    for beat in timeline:
        start_com = com.copy()
        start_yaw = yaw
        goal = _beat_goal(beat, start_com, start_yaw, facing, rest_com, ground)
        span = max(beat["end"] - beat["start"], 1)
        for frame in range(beat["start"], beat["end"] + 1):
            t = (frame - beat["start"]) / span
            pose = _sample_beat(beat["action"], t, start_com, start_yaw, goal, ground)
            com = pose["com"]
            yaw = pose["yaw"]
            peak = max(peak, float(com[2]))
            _reset_pose(arm)
            _place_root(arm, root, com, rest_com, yaw)
            _shape_body(arm, morphology, beat["action"], t, pose)
            blinder.context.view_layer.update()
            _plant_feet(arm, limbs, rest_feet, com, rest_com, pose, ground)
            _aim_head(arm, beat, pose)
            _reach(arm, limbs, beat, pose)
            blinder.context.view_layer.update()
            for bone in arm.pose.bones:
                bone.rotation_mode = "QUATERNION"
                bone.keyframe_insert("rotation_quaternion", frame=frame)
                bone.keyframe_insert("location", frame=frame)
            samples.append({"frame": frame, "action": beat["action"], "com": [float(v) for v in com]})

    spring_report = None
    if spring:
        spring_report = _follow_through(arm.name)

    return {
        "ok": True,
        "armature": arm.name,
        "morphology": morphology,
        "frames": [timeline[0]["start"], timeline[-1]["end"]],
        "fps": fps,
        "beats": [{"action": beat["action"], "start": beat["start"], "end": beat["end"]} for beat in timeline],
        "peak_com_z": peak,
        "spring": spring_report,
        "samples": len(samples),
    }


def choreograph_actors(
    actors: dict,
    *,
    fps: float = 24.0,
    spring: bool = False,
    ground: float = 0.0,
) -> dict:
    """Stage two or more named actors on one shared frame range.

    ``actors`` maps an armature name to that actor's beat list. Each actor is
    compiled with ``choreograph``. Shorter timelines hold the last pose so the
    scene frame range covers every actor.
    """
    import blinder

    if not isinstance(actors, dict) or len(actors) < 2:
        raise ValueError("actors must map at least two armature names to beat lists")
    compiled = {}
    start = None
    end = None
    for name, beats in actors.items():
        if not isinstance(name, str) or not name:
            raise ValueError("actor names must be nonempty strings")
        if not isinstance(beats, list) or not beats:
            raise ValueError(f"actor {name!r} needs a nonempty beat list")
        report = choreograph(name, beats, fps=fps, spring=spring, ground=ground)
        compiled[name] = report
        frames = report["frames"]
        start = frames[0] if start is None else min(start, frames[0])
        end = frames[1] if end is None else max(end, frames[1])
    scene = blinder.context.scene
    scene.frame_start = int(start)
    scene.frame_end = int(end)
    scene.render.fps = int(round(float(fps)))
    return {
        "ok": True,
        "actors": compiled,
        "names": list(actors),
        "frames": [int(start), int(end)],
        "fps": float(fps),
        "shared_timing": True,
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


def _timeline(beats, fps: float) -> list[dict]:
    if not isinstance(beats, list) or not beats:
        raise ValueError("beats must be a nonempty list")
    frame = 1
    timeline = []
    for index, raw in enumerate(beats):
        beat = {"action": raw} if isinstance(raw, str) else raw
        if not isinstance(beat, dict):
            raise ValueError(f"beats[{index}] must be an action name or object")
        action = beat.get("action")
        if action not in _BEATS:
            raise ValueError(f"beats[{index}] action must be one of {list(_BEATS)}")
        duration = beat.get("duration", _DEFAULT_DURATION[action])
        duration = _positive(duration, f"beats[{index}].duration")
        count = max(2, int(round(duration * fps)))
        item = dict(beat)
        item["action"] = action
        item["start"] = frame
        item["end"] = frame + count
        timeline.append(item)
        frame = item["end"]
    return timeline


def _morphology(arm) -> str:
    names = set(arm.data.bones.keys())
    if "wingtip_l" in names or "wingtip_r" in names:
        return "bird"
    if "paw_l" in names or "hind_paw_l" in names:
        return "quadruped"
    if "foot_l" in names or "thigh_l" in names:
        return "biped"
    return "custom"


def _root_name(arm) -> str:
    for name in ("root", "pelvis", "hips", "Hips"):
        if name in arm.pose.bones:
            return name
    return arm.pose.bones[0].name


def _limbs(arm, morphology: str) -> dict:
    names = set(arm.pose.bones.keys())
    if morphology == "biped":
        legs = [("thigh_l", "shin_l", "foot_l"), ("thigh_r", "shin_r", "foot_r")]
        arms = [("upper_arm_l", "forearm_l", "hand_l"), ("upper_arm_r", "forearm_r", "hand_r")]
    elif morphology == "quadruped":
        legs = [
            ("shoulder_l", "elbow_l", "paw_l"),
            ("shoulder_r", "elbow_r", "paw_r"),
            ("hip_l", "stifle_l", "hind_paw_l"),
            ("hip_r", "stifle_r", "hind_paw_r"),
        ]
        arms = []
    elif morphology == "bird":
        legs = [("hip_l", "knee_l", "foot_l"), ("hip_r", "knee_r", "foot_r")]
        arms = [("shoulder_l", "elbow_l", "wingtip_l"), ("shoulder_r", "elbow_r", "wingtip_r")]
    else:
        legs = []
        arms = []
        children = {}
        for bone in arm.data.bones:
            if bone.parent is not None:
                children.setdefault(bone.parent.name, []).append(bone.name)
        for bone in arm.data.bones:
            chain = [bone.name]
            current = bone
            while len(children.get(current.name, [])) == 1 and len(chain) < 3:
                current = arm.data.bones[children[current.name][0]]
                chain.append(current.name)
            if len(chain) == 3:
                legs.append(tuple(chain))
    legs = [chain for chain in legs if all(name in names for name in chain)]
    arms = [chain for chain in arms if all(name in names for name in chain)]
    feet = [chain[2] for chain in legs]
    return {"legs": legs, "arms": arms, "feet": feet}


def _facing(arm, root: str):
    from mathutils import Vector

    if "head" in arm.pose.bones:
        delta = _world_head(arm, "head") - _world_head(arm, root)
        flat = Vector((delta.x, delta.y, 0.0))
        if flat.length > 1e-5:
            return flat.normalized()
    return Vector((0.0, 1.0, 0.0))


def _beat_goal(beat, start_com, start_yaw, facing, rest_com, ground: float) -> dict:
    from mathutils import Vector

    action = beat["action"]
    target = _point(beat.get("target"), start_com + facing * 0.4)
    height = float(beat.get("height", 0.22))
    if not math.isfinite(height) or height < 0.0:
        raise ValueError("height must be a nonnegative number")
    yaw = start_yaw
    if action == "turn":
        if "yaw" in beat:
            yaw = start_yaw + float(beat["yaw"])
        else:
            delta = target - start_com
            yaw = math.atan2(delta.x, delta.y)
    land = Vector((target.x, target.y, rest_com.z))
    if action == "approach":
        land = Vector((target.x, target.y, rest_com.z))
    elif action == "leap":
        land = Vector((target.x, target.y, rest_com.z))
    elif action == "land":
        land = Vector((start_com.x, start_com.y, rest_com.z))
    elif action == "recoil":
        back = facing * -float(beat.get("amount", 0.12))
        land = Vector((start_com.x + back.x, start_com.y + back.y, rest_com.z))
    elif action in ("anticipate", "idle_hold", "look_at", "reach"):
        land = Vector((start_com.x, start_com.y, rest_com.z))
    return {
        "target": target,
        "land": land,
        "height": height,
        "yaw": yaw,
        "amount": float(beat.get("amount", 0.1)),
        "hand": beat.get("hand", "l"),
    }


def _point(value, fallback):
    from mathutils import Vector

    if value is None:
        return Vector(fallback)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("target must be three numbers")
    point = Vector((float(value[0]), float(value[1]), float(value[2])))
    if not all(math.isfinite(v) for v in point):
        raise ValueError("target must be finite")
    return point


def _sample_beat(action, t, start_com, start_yaw, goal, ground: float) -> dict:
    from mathutils import Vector

    ease = _smooth(t)
    com = Vector(start_com)
    yaw = start_yaw
    squash = 0.0
    airborne = False
    if action == "approach":
        com = start_com.lerp(goal["land"], ease)
        com.z = start_com.z + 0.02 * math.sin(t * math.tau)
    elif action == "anticipate":
        squash = 0.08 * math.sin(min(t, 1.0) * math.pi)
        com.z = start_com.z - squash
        com = com + (goal["land"] - start_com) * 0.0
    elif action == "leap":
        airborne = 0.08 < t < 0.92
        com = start_com.lerp(goal["land"], ease)
        # Ballistic arc: takeoff, peak at mid-beat, land on the goal height.
        com.z = start_com.z + 4.0 * goal["height"] * t * (1.0 - t)
    elif action == "land":
        overshoot = math.sin(t * math.pi) * 0.05 * (1.0 - t)
        squash = 0.06 * math.sin(t * math.pi)
        com.z = start_com.z * (1.0 - ease) + goal["land"].z * ease - squash + overshoot
        com.x = start_com.x
        com.y = start_com.y
    elif action == "turn":
        yaw = start_yaw + (goal["yaw"] - start_yaw) * ease
        com.z = start_com.z + 0.01 * math.sin(t * math.pi)
    elif action == "recoil":
        com = start_com.lerp(goal["land"], _smooth(min(1.0, t * 1.4)))
        if t > 0.7:
            com = com.lerp(start_com, (t - 0.7) / 0.3 * 0.35)
        com.z = start_com.z - 0.03 * math.sin(t * math.pi)
    elif action == "idle_hold":
        com.z = start_com.z + 0.008 * math.sin(t * math.tau)
    elif action in ("reach", "look_at"):
        com.z = start_com.z
    com.z = max(com.z, ground + 0.05)
    return {"com": com, "yaw": yaw, "squash": squash, "airborne": airborne, "t": t, "goal": goal}


def _smooth(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def _reset_pose(arm) -> None:
    for bone in arm.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        bone.location = (0.0, 0.0, 0.0)
        bone.scale = (1.0, 1.0, 1.0)


def _place_root(arm, root: str, com, rest_com, yaw: float) -> None:
    _move_world(arm, root, (com.x - rest_com.x, com.y - rest_com.y, com.z - rest_com.z))
    if abs(yaw) > 1e-6:
        _rotate(arm, root, (0.0, 0.0, 1.0), yaw)


def _shape_body(arm, morphology: str, action: str, t: float, pose: dict) -> None:
    squash = pose["squash"]
    if action == "anticipate":
        _rotate(arm, "spine", (1.0, 0.0, 0.0), 0.25 * math.sin(t * math.pi))
        _rotate(arm, "chest", (1.0, 0.0, 0.0), 0.15 * math.sin(t * math.pi))
    elif action == "leap":
        stretch = math.sin(t * math.pi)
        _rotate(arm, "spine", (1.0, 0.0, 0.0), -0.2 * stretch)
        if morphology == "biped":
            _rotate(arm, "upper_arm_l", (1.0, 0.0, 0.0), -0.6 * stretch)
            _rotate(arm, "upper_arm_r", (1.0, 0.0, 0.0), -0.6 * stretch)
        elif morphology == "bird":
            _rotate(arm, "shoulder_l", (0.0, 1.0, 0.0), -0.7 * stretch)
            _rotate(arm, "shoulder_r", (0.0, 1.0, 0.0), 0.7 * stretch)
    elif action == "land":
        _rotate(arm, "spine", (1.0, 0.0, 0.0), 0.3 * squash / 0.06 if squash else 0.0)
    elif action == "recoil":
        lean = math.sin(t * math.pi)
        _rotate(arm, "spine", (1.0, 0.0, 0.0), -0.35 * lean)
        _rotate(arm, "chest", (1.0, 0.0, 0.0), -0.2 * lean)
    elif action == "idle_hold":
        _rotate(arm, "spine", (1.0, 0.0, 0.0), 0.03 * math.sin(t * math.tau))
    elif action == "approach":
        swing = math.sin(t * math.tau) * 0.35
        if morphology == "biped":
            _rotate(arm, "thigh_l", (1.0, 0.0, 0.0), swing)
            _rotate(arm, "thigh_r", (1.0, 0.0, 0.0), -swing)
            _rotate(arm, "upper_arm_l", (1.0, 0.0, 0.0), -swing * 0.6)
            _rotate(arm, "upper_arm_r", (1.0, 0.0, 0.0), swing * 0.6)
        elif morphology == "quadruped":
            _rotate(arm, "shoulder_l", (1.0, 0.0, 0.0), swing)
            _rotate(arm, "hip_r", (1.0, 0.0, 0.0), swing)
            _rotate(arm, "shoulder_r", (1.0, 0.0, 0.0), -swing)
            _rotate(arm, "hip_l", (1.0, 0.0, 0.0), -swing)


def _plant_feet(arm, limbs, rest_feet, com, rest_com, pose, ground: float) -> None:
    from mathutils import Vector

    travel = Vector((com.x - rest_com.x, com.y - rest_com.y, 0.0))
    for upper, lower, foot in limbs["legs"]:
        if foot not in rest_feet:
            continue
        planted = rest_feet[foot] + travel
        if pose["airborne"]:
            target = Vector((planted.x, planted.y, max(planted.z, ground) + 0.08 + 0.12 * math.sin(pose["t"] * math.pi)))
        else:
            target = Vector((planted.x, planted.y, max(ground, rest_feet[foot].z)))
            if pose["squash"]:
                target.z = max(ground, rest_feet[foot].z)
        _solve_leg(arm, upper, lower, foot, target)


def _aim_head(arm, beat, pose) -> None:
    if "head" not in arm.pose.bones:
        return
    if beat["action"] != "look_at" and "target" not in beat:
        return
    target = pose["goal"]["target"]
    if "neck" in arm.pose.bones:
        _aim_bone(arm, "neck", target)
    _aim_bone(arm, "head", target)


def _reach(arm, limbs, beat, pose) -> None:
    if beat["action"] != "reach" or not limbs["arms"]:
        return
    side = "r" if str(beat.get("hand", "l")).endswith("r") else "l"
    chain = next((item for item in limbs["arms"] if item[2].endswith(side) or item[0].endswith(side)), limbs["arms"][0])
    _solve_leg(arm, chain[0], chain[1], chain[2], pose["goal"]["target"])


def _follow_through(armature: str):
    from .spring_bones import solve

    try:
        return solve(armature, ground=0.0)
    except ValueError as exc:
        return {"ok": False, "skipped": str(exc)}


def _world_head(arm, name: str):
    bone = arm.pose.bones[name]
    return arm.matrix_world @ bone.head


def _move_world(arm, name, delta) -> None:
    if name not in arm.pose.bones:
        return
    from mathutils import Vector

    bone = arm.pose.bones[name]
    local = arm.matrix_world.inverted().to_3x3() @ Vector(delta)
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


def _solve_leg(arm, upper: str, lower: str, foot: str, target) -> None:
    import blinder
    from mathutils import Matrix, Vector

    if any(name not in arm.pose.bones for name in (upper, lower, foot)):
        return
    goal = Vector(target)
    for _ in range(24):
        blinder.context.view_layer.update()
        effector = arm.matrix_world @ arm.pose.bones[foot].head
        if (effector - goal).length < 1e-4:
            break
        for name in (lower, upper):
            bone = arm.pose.bones[name]
            head = arm.matrix_world @ bone.head
            effector = arm.matrix_world @ arm.pose.bones[foot].head
            current = effector - head
            desired = goal - head
            if current.length < 1e-8 or desired.length < 1e-8:
                continue
            rotation = current.rotation_difference(desired)
            world = arm.matrix_world @ bone.matrix
            pivot = Matrix.Translation(head)
            posed = pivot @ rotation.to_matrix().to_4x4() @ pivot.inverted() @ world
            bone.matrix = arm.matrix_world.inverted() @ posed
            bone.rotation_mode = "QUATERNION"
            blinder.context.view_layer.update()


def _aim_bone(arm, name: str, goal) -> None:
    import blinder
    from mathutils import Matrix, Vector

    if name not in arm.pose.bones:
        return
    blinder.context.view_layer.update()
    bone = arm.pose.bones[name]
    head = arm.matrix_world @ bone.head
    current = (arm.matrix_world @ bone.tail) - head
    desired = Vector(goal) - head
    if current.length < 1e-8 or desired.length < 1e-8:
        return
    rotation = current.rotation_difference(desired)
    world = arm.matrix_world @ bone.matrix
    pivot = Matrix.Translation(head)
    posed = pivot @ rotation.to_matrix().to_4x4() @ pivot.inverted() @ world
    bone.matrix = arm.matrix_world.inverted() @ posed
    bone.rotation_mode = "QUATERNION"
    blinder.context.view_layer.update()
