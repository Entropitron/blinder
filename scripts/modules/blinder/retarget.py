# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Full-body motion retarget onto a Blinder autorig skeleton.

A source clip can be a live armature, a BVH file, or a glTF/GLB file. Bone
names are matched through Mixamo, BVH, and Rigify aliases, then any custom
overrides. Rotations are applied as a rest-pose delta so different rest axes
still land on the target. Root travel is scaled by the hip-height ratio.
Low, slow foot plants are locked in world space with a two-bone IK solve.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np

_ALIASES = {
    "root": ("root",),
    "pelvis": ("pelvis", "hips", "hip"),
    "spine": ("spine", "spine1", "spine_01"),
    "chest": ("chest", "spine2", "spine_02", "upperchest"),
    "neck": ("neck", "neck1"),
    "head": ("head",),
    "shoulder_l": ("shoulder_l", "leftshoulder", "clavicle_l", "l_clavicle"),
    "upper_arm_l": ("upper_arm_l", "leftarm", "upperarm_l", "l_upperarm"),
    "forearm_l": ("forearm_l", "leftforearm", "lowerarm_l", "l_forearm"),
    "hand_l": ("hand_l", "lefthand", "l_hand"),
    "shoulder_r": ("shoulder_r", "rightshoulder", "clavicle_r", "r_clavicle"),
    "upper_arm_r": ("upper_arm_r", "rightarm", "upperarm_r", "r_upperarm"),
    "forearm_r": ("forearm_r", "rightforearm", "lowerarm_r", "r_forearm"),
    "hand_r": ("hand_r", "righthand", "r_hand"),
    "thigh_l": ("thigh_l", "leftupleg", "upperleg_l", "l_thigh", "hip_l"),
    "shin_l": ("shin_l", "leftleg", "lowerleg_l", "l_shin", "knee_l"),
    "foot_l": ("foot_l", "leftfoot", "l_foot", "ankle_l"),
    "thigh_r": ("thigh_r", "rightupleg", "upperleg_r", "r_thigh", "hip_r"),
    "shin_r": ("shin_r", "rightleg", "lowerleg_r", "r_shin", "knee_r"),
    "foot_r": ("foot_r", "rightfoot", "r_foot", "ankle_r"),
    "paw_l": ("paw_l", "frontfoot_l", "l_frontfoot"),
    "paw_r": ("paw_r", "frontfoot_r", "r_frontfoot"),
    "hind_paw_l": ("hind_paw_l", "backfoot_l", "l_backfoot"),
    "hind_paw_r": ("hind_paw_r", "backfoot_r", "r_backfoot"),
}

_LEGS = (
    ("thigh_l", "shin_l", "foot_l"),
    ("thigh_r", "shin_r", "foot_r"),
    ("shoulder_l", "elbow_l", "paw_l"),
    ("shoulder_r", "elbow_r", "paw_r"),
    ("hip_l", "stifle_l", "hind_paw_l"),
    ("hip_r", "stifle_r", "hind_paw_r"),
)


def retarget(
    target: str,
    source: str | None = None,
    filepath: str | None = None,
    mapping: dict | None = None,
    foot_lock: bool = True,
    root_scale: float | None = None,
    fps: float | None = None,
) -> dict:
    """Retarget a source clip onto ``target`` and bake the result."""
    import blinder

    arm = _armature(target, "target")
    if not isinstance(foot_lock, bool):
        raise TypeError("foot_lock must be a boolean")
    if mapping is not None and not isinstance(mapping, dict):
        raise TypeError("mapping must be an object of target bone to source bone")
    if root_scale is not None:
        root_scale = float(root_scale)
        if not math.isfinite(root_scale) or root_scale <= 0.0:
            raise ValueError("root_scale must be a positive number")

    imported = []
    temporary = None
    try:
        if filepath:
            source_arm, imported, clip_fps = _load_clip(filepath)
            temporary = source_arm
        elif source:
            source_arm = _armature(source, "source")
            clip_fps = float(blinder.context.scene.render.fps)
        else:
            raise ValueError("pass source or filepath")
        if fps is not None:
            clip_fps = float(fps)
        bone_map = map_bones(source_arm, arm, mapping)
        if not bone_map:
            raise ValueError("no bones matched between the source clip and the target rig")
        scale = root_scale if root_scale is not None else _hip_scale(source_arm, arm, bone_map)
        frames = _frame_range(source_arm)
        skate_before = None
        baked = _bake(source_arm, arm, bone_map, frames, scale, foot_lock=False)
        if foot_lock:
            skate_before = _skate(arm, frames)
            _lock_feet(arm, frames)
        skate_after = _skate(arm, frames)
        return {
            "ok": True,
            "target": arm.name,
            "source": source_arm.name,
            "mapping": bone_map,
            "root_scale": scale,
            "frames": [frames[0], frames[-1]],
            "fps": clip_fps,
            "foot_lock": bool(foot_lock),
            "contacts": baked["contacts"],
            "foot_skate_before_m": skate_before,
            "foot_skate_m": skate_after,
            "root_travel_m": baked["root_travel_m"],
        }
    finally:
        _cleanup(imported, temporary, keep=source)


def map_bones(source_arm, target_arm, overrides: dict | None = None) -> dict[str, str]:
    """Return ``{target_bone: source_bone}``."""
    source_names = {bone.name: bone.name for bone in source_arm.data.bones}
    folded = {_fold(name): name for name in source_names}
    mapped = {}
    overrides = overrides or {}
    for bone in target_arm.data.bones:
        if bone.name in overrides:
            source_name = overrides[bone.name]
            if source_name not in source_names:
                raise ValueError(f"mapping override {bone.name!r} names missing source bone {source_name!r}")
            mapped[bone.name] = source_name
            continue
        if bone.name in source_names:
            mapped[bone.name] = bone.name
            continue
        aliases = _ALIASES.get(bone.name, (bone.name,))
        for alias in aliases:
            hit = folded.get(_fold(alias))
            if hit is not None:
                mapped[bone.name] = hit
                break
    return mapped


def parse_bvh(text: str) -> dict:
    """Parse a BVH clip into joints, parents, offsets, channels, and frames."""
    tokens = text.replace("\r", "\n").split()
    if not tokens or tokens[0] != "HIERARCHY":
        raise ValueError("BVH must start with HIERARCHY")
    joints = []
    index = 1
    stack: list[int] = []
    current = -1
    while index < len(tokens) and tokens[index] != "MOTION":
        token = tokens[index]
        if token in ("ROOT", "JOINT"):
            name = tokens[index + 1]
            parent = stack[-1] if stack else -1
            joints.append({"name": name, "parent": parent, "offset": (0.0, 0.0, 0.0), "channels": []})
            current = len(joints) - 1
            index += 2
        elif token == "{":
            stack.append(current)
            index += 1
        elif token == "}":
            stack.pop()
            index += 1
        elif token == "OFFSET":
            joints[current]["offset"] = tuple(float(tokens[index + i]) for i in (1, 2, 3))
            index += 4
        elif token == "CHANNELS":
            count = int(tokens[index + 1])
            joints[current]["channels"] = tokens[index + 2:index + 2 + count]
            index += 2 + count
        elif token == "End":
            index += 1
            if tokens[index] == "Site":
                index += 1
            if tokens[index] == "{":
                index += 1
            if tokens[index] == "OFFSET":
                index += 4
            if tokens[index] == "}":
                index += 1
        else:
            raise ValueError(f"unexpected BVH token {token}")
    if index >= len(tokens) or tokens[index] != "MOTION":
        raise ValueError("BVH is missing MOTION")
    index += 1
    if tokens[index] != "Frames:":
        raise ValueError("BVH is missing Frames")
    frame_count = int(tokens[index + 1])
    index += 2
    if tokens[index] != "Frame" or tokens[index + 1] != "Time:":
        raise ValueError("BVH is missing Frame Time")
    frame_time = float(tokens[index + 2])
    index += 3
    width = sum(len(joint["channels"]) for joint in frames_channels(joints))
    values = [float(item) for item in tokens[index:]]
    if len(values) != frame_count * width:
        raise ValueError("BVH frame data length does not match the channel count")
    frames = np.asarray(values, dtype=np.float64).reshape(frame_count, width)
    return {"joints": joints, "frames": frames, "frame_time": frame_time, "fps": 1.0 / frame_time if frame_time else 24.0}


def frames_channels(joints: list[dict]) -> list[dict]:
    return joints


def _fold(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _armature(name: str, label: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError(f"{label} must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"{label} armature {name!r} was not found")
    return obj


def _load_clip(filepath: str):
    import blinder

    path = Path(filepath)
    if not path.is_file():
        raise ValueError(f"clip {filepath!r} was not found")
    suffix = path.suffix.lower()
    before = set(blinder.data.objects.keys())
    if suffix == ".bvh":
        arm = _armature_from_bvh(path.read_text(encoding="utf-8", errors="replace"), path.stem)
        return arm, [arm.name], 24.0
    if suffix in (".glb", ".gltf"):
        blinder.ops.import_scene.gltf(filepath=str(path))
        created = [name for name in blinder.data.objects.keys() if name not in before]
        arms = [blinder.data.objects[name] for name in created if blinder.data.objects[name].type == "ARMATURE"]
        if not arms:
            raise ValueError(f"{filepath!r} has no armature")
        return arms[0], created, float(blinder.context.scene.render.fps)
    raise ValueError("filepath must be a .bvh, .gltf, or .glb clip")


def _armature_from_bvh(text: str, name: str):
    import blinder
    from mathutils import Euler, Vector

    clip = parse_bvh(text)
    data = blinder.data.armatures.new(name)
    arm = blinder.data.objects.new(name, data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        created = []
        for joint in clip["joints"]:
            bone = data.edit_bones.new(joint["name"])
            parent = joint["parent"]
            head = Vector((0.0, 0.0, 0.0))
            if parent >= 0:
                head = Vector(created[parent].tail)
                bone.parent = created[parent]
            # BVH is Y-up. Blinder scenes are Z-up.
            ox, oy, oz = joint["offset"]
            offset = Vector((ox, -oz, oy))
            bone.head = head
            bone.tail = head + (offset if offset.length > 1e-5 else Vector((0.0, 0.0, 0.05)))
            created.append(bone)
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")

    action = blinder.data.actions.new(name + "Action")
    arm.animation_data_create()
    arm.animation_data.action = action
    cursor = 0
    frames = clip["frames"]
    for frame_index, row in enumerate(frames):
        frame = frame_index + 1
        cursor = 0
        for joint in clip["joints"]:
            bone = arm.pose.bones[joint["name"]]
            bone.rotation_mode = "XYZ"
            location = [0.0, 0.0, 0.0]
            rotation = [0.0, 0.0, 0.0]
            for channel in joint["channels"]:
                value = float(row[cursor])
                cursor += 1
                if channel == "Xposition":
                    location[0] = value
                elif channel == "Yposition":
                    location[2] = value
                elif channel == "Zposition":
                    location[1] = -value
                elif channel == "Xrotation":
                    rotation[0] = math.radians(value)
                elif channel == "Yrotation":
                    rotation[2] = math.radians(value)
                elif channel == "Zrotation":
                    rotation[1] = math.radians(-value)
            bone.location = location
            bone.rotation_euler = Euler(rotation)
            bone.keyframe_insert("location", frame=frame)
            bone.keyframe_insert("rotation_euler", frame=frame)
    blinder.context.scene.frame_start = 1
    blinder.context.scene.frame_end = max(1, len(frames))
    return arm


def _frame_range(arm) -> list[int]:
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


def _hip_scale(source_arm, target_arm, bone_map: dict[str, str]) -> float:
    source_name = bone_map.get("pelvis") or bone_map.get("root") or next(iter(bone_map.values()))
    target_name = "pelvis" if "pelvis" in bone_map else ("root" if "root" in bone_map else next(iter(bone_map)))
    source_z = abs(float(source_arm.data.bones[source_name].head_local.z))
    target_z = abs(float(target_arm.data.bones[target_name].head_local.z))
    if source_z < 1e-4:
        source_z = max(float(source_arm.data.bones[source_name].length), 1e-3)
    if target_z < 1e-4:
        target_z = max(float(target_arm.data.bones[target_name].length), 1e-3)
    return target_z / source_z


def _bake(source_arm, target_arm, bone_map, frames, scale, foot_lock: bool) -> dict:
    import blinder

    if target_arm.animation_data is None:
        target_arm.animation_data_create()
    action = blinder.data.actions.new(target_arm.name + "Retarget")
    target_arm.animation_data.action = action
    source_rest = {name: source_arm.data.bones[name].matrix_local.copy() for name in bone_map.values()}
    target_rest = {name: target_arm.data.bones[name].matrix_local.copy() for name in bone_map}
    root_name = "root" if "root" in bone_map else ("pelvis" if "pelvis" in bone_map else next(iter(bone_map)))
    root_start = None
    root_end = None
    contacts = {name: [] for name in _foot_names(target_arm)}
    previous_feet = {}
    for frame in frames:
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        ordered = sorted(bone_map, key=lambda name: _depth(target_arm, name))
        for target_name in ordered:
            source_name = bone_map[target_name]
            source_pose = source_arm.pose.bones[source_name].matrix.copy()
            delta = source_pose @ source_rest[source_name].inverted()
            posed = delta @ target_rest[target_name]
            if target_name == root_name:
                offset = posed.translation - target_rest[target_name].translation
                posed.translation = target_rest[target_name].translation + offset * scale
            _set_pose_matrix(target_arm, target_name, posed)
        root = target_arm.pose.bones[root_name]
        world = target_arm.matrix_world @ root.head
        if root_start is None:
            root_start = world.copy()
        root_end = world.copy()
        for foot in contacts:
            head = (target_arm.matrix_world @ target_arm.pose.bones[foot].head).copy()
            previous = previous_feet.get(foot)
            speed = 0.0 if previous is None else (head - previous).length
            if head.z < 0.15 and speed < 0.05:
                contacts[foot].append(frame)
            previous_feet[foot] = head
        for target_name in bone_map:
            bone = target_arm.pose.bones[target_name]
            bone.rotation_mode = "QUATERNION"
            bone.keyframe_insert("rotation_quaternion", frame=frame)
            bone.keyframe_insert("location", frame=frame)
    travel = 0.0 if root_start is None or root_end is None else float((root_end - root_start).length)
    _ = foot_lock
    return {"contacts": contacts, "root_travel_m": travel}


def _set_pose_matrix(arm, name: str, matrix) -> None:
    bone = arm.pose.bones[name]
    bone.matrix = matrix
    # matrix assignment is in armature space. Refresh so children see it.
    import blinder

    blinder.context.view_layer.update()


def _depth(arm, name: str) -> int:
    depth = 0
    bone = arm.data.bones[name]
    while bone.parent is not None:
        depth += 1
        bone = bone.parent
    return depth


def _foot_names(arm) -> list[str]:
    names = []
    for chain in _LEGS:
        if chain[2] in arm.pose.bones:
            names.append(chain[2])
    return names


def _lock_feet(arm, frames) -> None:
    import blinder

    chains = [chain for chain in _LEGS if all(name in arm.pose.bones for name in chain)]
    samples: dict[str, list] = {chain[2]: [] for chain in chains}
    for frame in frames:
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        for _upper, _lower, foot in chains:
            samples[foot].append((arm.matrix_world @ arm.pose.bones[foot].head).copy())
    anchors: dict[str, object] = {}
    planted_at: dict[str, list] = {chain[2]: [] for chain in chains}
    for index, frame in enumerate(frames):
        for _upper, _lower, foot in chains:
            head = samples[foot][index]
            last = samples[foot][index - 1] if index else None
            speed = 0.0 if last is None else (head - last).length
            planted = head.z < 0.15 and speed < 0.05
            if planted:
                if foot not in anchors:
                    anchors[foot] = head.copy()
                planted_at[foot].append((frame, anchors[foot].copy()))
            else:
                anchors.pop(foot, None)
    chain_for = {chain[2]: chain for chain in chains}
    for foot, plants in planted_at.items():
        upper, lower, _foot = chain_for[foot]
        for frame, anchor in plants:
            blinder.context.scene.frame_set(frame)
            blinder.context.view_layer.update()
            _solve_leg(arm, upper, lower, foot, anchor)
            for name in (upper, lower, foot):
                bone = arm.pose.bones[name]
                bone.rotation_mode = "QUATERNION"
                bone.keyframe_insert("rotation_quaternion", frame=frame)
                bone.keyframe_insert("location", frame=frame)


def _solve_leg(arm, upper: str, lower: str, foot: str, target) -> None:
    """CCD the two-bone chain until the foot head reaches ``target``."""
    import blinder
    from mathutils import Matrix, Vector

    goal = Vector(target)
    for _ in range(32):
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


def _axis_angle(axis, angle):
    from mathutils import Quaternion

    return Quaternion(axis, angle)


def _aim_bone(arm, name: str, goal) -> None:
    from mathutils import Vector

    bone = arm.pose.bones[name]
    head = arm.matrix_world @ bone.head
    current = (arm.matrix_world @ bone.tail) - head
    desired = Vector(goal) - head
    if current.length < 1e-8 or desired.length < 1e-8:
        return
    rotation = current.rotation_difference(desired)
    world = arm.matrix_world @ bone.matrix
    from mathutils import Matrix

    pivot = Matrix.Translation(head)
    posed = pivot @ rotation.to_matrix().to_4x4() @ pivot.inverted() @ world
    bone.matrix = arm.matrix_world.inverted() @ posed
    bone.rotation_mode = "QUATERNION"


def _skate(arm, frames) -> float:
    import blinder

    feet = _foot_names(arm)
    previous = {}
    anchors = {}
    total = 0.0
    for frame in frames:
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        for foot in feet:
            head = arm.matrix_world @ arm.pose.bones[foot].head
            last = previous.get(foot)
            speed = 0.0 if last is None else (head - last).length
            if head.z < 0.15 and speed < 0.08:
                anchor = anchors.get(foot)
                if anchor is None:
                    anchors[foot] = head.copy()
                else:
                    delta = head - anchor
                    total += math.hypot(float(delta.x), float(delta.y))
            else:
                anchors.pop(foot, None)
            previous[foot] = head.copy()
    return float(total)


def _cleanup(imported: list[str], temporary, keep: str | None) -> None:
    import blinder

    names = list(imported)
    if temporary is not None and temporary.name not in names and (keep is None or temporary.name != keep):
        names.append(temporary.name)
    for name in names:
        obj = blinder.data.objects.get(name)
        if obj is None:
            continue
        kind = obj.type
        data = obj.data
        blinder.data.objects.remove(obj, do_unlink=True)
        if kind == "ARMATURE" and data is not None and data.users == 0:
            blinder.data.armatures.remove(data)
    _ = os
