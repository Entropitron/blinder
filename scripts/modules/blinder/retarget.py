# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Full-body motion retarget onto a Blinder autorig skeleton.

A source clip can be a live armature, a BVH file, a glTF/GLB file, or an NPZ
motion clip. Bone names are matched through Mixamo, BVH, Rigify, SMPL, SOMA,
and Truebones aliases, then any custom overrides. Rotations are applied as a
rest-pose delta so different rest axes still land on the target. Root travel
is scaled by the hip-height ratio. Low, slow foot and paw plants are locked
in world space with CCD IK.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np

_ALIASES = {
    "root": ("root", "reference", "origin"),
    "pelvis": (
        "pelvis", "hips", "hip", "root_hips", "pelvis_joint", "body",
        "mixamorig:hips", "mixamorighips",
    ),
    "spine": (
        "spine", "spine1", "spine_01", "spine01", "spine.001", "spine_1",
        "lowerback", "abdomen", "torso", "mixamorig:spine",
    ),
    "chest": (
        "chest", "spine2", "spine3", "spine_02", "spine_03", "spine02", "spine03",
        "spine.002", "spine.003", "upperchest", "upper_chest", "ribcage",
        "mixamorig:spine1", "mixamorig:spine2",
    ),
    "neck": (
        "neck", "neck1", "neck_01", "neck01", "neck.001", "neck_1",
        "mixamorig:neck",
    ),
    "head": ("head", "head_01", "head.001", "mixamorig:head"),
    "shoulder_l": (
        "shoulder_l", "leftshoulder", "clavicle_l", "l_clavicle",
        "shoulder.l", "l_collar", "leftcollar", "left_collar", "collar_l",
        "scapula_l", "mixamorig:leftshoulder",
    ),
    "upper_arm_l": (
        "upper_arm_l", "leftarm", "upperarm_l", "l_upperarm", "upper_arm.l",
        "l_shoulder", "humerus_l",
        "frontleftupperleg", "lf_upperleg", "mixamorig:leftarm",
    ),
    "forearm_l": (
        "forearm_l", "leftforearm", "lowerarm_l", "l_forearm", "forearm.l",
        "l_elbow", "leftelbow", "left_elbow", "radius_l",
        "mixamorig:leftforearm",
    ),
    "hand_l": (
        "hand_l", "lefthand", "l_hand", "hand.l", "l_wrist", "leftwrist",
        "left_wrist", "mixamorig:lefthand",
    ),
    "shoulder_r": (
        "shoulder_r", "rightshoulder", "clavicle_r", "r_clavicle",
        "shoulder.r", "r_collar", "rightcollar", "right_collar", "collar_r",
        "scapula_r", "mixamorig:rightshoulder",
    ),
    "upper_arm_r": (
        "upper_arm_r", "rightarm", "upperarm_r", "r_upperarm", "upper_arm.r",
        "r_shoulder", "humerus_r",
        "frontrightupperleg", "rf_upperleg", "mixamorig:rightarm",
    ),
    "forearm_r": (
        "forearm_r", "rightforearm", "lowerarm_r", "r_forearm", "forearm.r",
        "r_elbow", "rightelbow", "right_elbow", "radius_r",
        "mixamorig:rightforearm",
    ),
    "hand_r": (
        "hand_r", "righthand", "r_hand", "hand.r", "r_wrist", "rightwrist",
        "right_wrist", "mixamorig:righthand",
    ),
    "thigh_l": (
        "thigh_l", "leftupleg", "upperleg_l", "l_thigh", "hip_l", "thigh.l",
        "l_hip", "lefthip", "left_hip", "femur_l", "mixamorig:leftupleg",
    ),
    "shin_l": (
        "shin_l", "leftleg", "lowerleg_l", "l_shin", "knee_l", "shin.l",
        "l_knee", "leftknee", "left_knee", "tibia_l", "calf_l",
        "mixamorig:leftleg",
    ),
    "foot_l": (
        "foot_l", "leftfoot", "l_foot", "ankle_l", "foot.l", "l_ankle",
        "leftankle", "left_ankle", "mixamorig:leftfoot",
    ),
    "thigh_r": (
        "thigh_r", "rightupleg", "upperleg_r", "r_thigh", "hip_r", "thigh.r",
        "r_hip", "righthip", "right_hip", "femur_r", "mixamorig:rightupleg",
    ),
    "shin_r": (
        "shin_r", "rightleg", "lowerleg_r", "r_shin", "knee_r", "shin.r",
        "r_knee", "rightknee", "right_knee", "tibia_r", "calf_r",
        "mixamorig:rightleg",
    ),
    "foot_r": (
        "foot_r", "rightfoot", "r_foot", "ankle_r", "foot.r", "r_ankle",
        "rightankle", "right_ankle", "mixamorig:rightfoot",
    ),
    "elbow_l": (
        "elbow_l", "leftelbow", "l_elbow", "elbow.l", "frontleftlowerleg",
        "lf_lowerleg", "l_frontlowerleg", "leftfrontleg",
    ),
    "elbow_r": (
        "elbow_r", "rightelbow", "r_elbow", "elbow.r", "frontrightlowerleg",
        "rf_lowerleg", "r_frontlowerleg", "rightfrontleg",
    ),
    "carpus_l": (
        "carpus_l", "leftcarpus", "l_carpus", "carpus.l", "leftwrist",
        "l_wrist", "frontleftwrist", "lf_wrist", "wrist_fl",
    ),
    "carpus_r": (
        "carpus_r", "rightcarpus", "r_carpus", "carpus.r", "rightwrist",
        "r_wrist", "frontrightwrist", "rf_wrist", "wrist_fr",
    ),
    "paw_l": (
        "paw_l", "frontfoot_l", "l_frontfoot", "frontleftfoot", "lf_foot",
        "l_paw", "paw.l", "leftfrontfoot", "fl_foot", "foot_fl", "lffoot",
        "front_left_foot",
    ),
    "paw_r": (
        "paw_r", "frontfoot_r", "r_frontfoot", "frontrightfoot", "rf_foot",
        "r_paw", "paw.r", "rightfrontfoot", "fr_foot", "foot_fr", "rffoot",
        "front_right_foot",
    ),
    "hip_l": (
        "hip_l", "lefthip", "l_hip", "hip.l", "leftupleg", "thigh_l",
        "l_thigh", "backleftupperleg", "lb_upperleg", "hindleftupperleg",
    ),
    "hip_r": (
        "hip_r", "righthip", "r_hip", "hip.r", "rightupleg", "thigh_r",
        "r_thigh", "backrightupperleg", "rb_upperleg", "hindrightupperleg",
    ),
    "stifle_l": (
        "stifle_l", "leftstifle", "l_stifle", "stifle.l", "leftknee", "l_knee",
        "knee_l", "backleftlowerleg", "lb_lowerleg", "hindleftlowerleg",
    ),
    "stifle_r": (
        "stifle_r", "rightstifle", "r_stifle", "stifle.r", "rightknee", "r_knee",
        "knee_r", "backrightlowerleg", "rb_lowerleg", "hindrightlowerleg",
    ),
    "hock_l": (
        "hock_l", "lefthock", "l_hock", "hock.l", "leftankle", "l_ankle",
        "backleftankle", "lb_hock",
    ),
    "hock_r": (
        "hock_r", "righthock", "r_hock", "hock.r", "rightankle", "r_ankle",
        "backrightankle", "rb_hock",
    ),
    "hind_paw_l": (
        "hind_paw_l", "backfoot_l", "l_backfoot", "backleftfoot", "lb_foot",
        "hindleftfoot", "hl_foot", "l_hindpaw", "hindpaw_l", "foot_hl",
        "bl_foot", "back_left_foot",
    ),
    "hind_paw_r": (
        "hind_paw_r", "backfoot_r", "r_backfoot", "backrightfoot", "rb_foot",
        "hindrightfoot", "hr_foot", "r_hindpaw", "hindpaw_r", "foot_hr",
        "br_foot", "back_right_foot",
    ),
    "tail": ("tail", "tail_base", "tail01", "tail_01", "tail.001", "tail1"),
    "thumb_l": (
        "thumb_l", "leftthumb", "l_thumb", "thumb.01.l", "lefthandthumb1",
        "l_thumb1", "left_thumb1",
    ),
    "thumb_r": (
        "thumb_r", "rightthumb", "r_thumb", "thumb.01.r", "righthandthumb1",
        "r_thumb1", "right_thumb1",
    ),
    "index_l": (
        "index_l", "leftindex", "l_index", "f_index.01.l", "lefthandindex1",
        "l_index1", "left_index1",
    ),
    "index_r": (
        "index_r", "rightindex", "r_index", "f_index.01.r", "righthandindex1",
        "r_index1", "right_index1",
    ),
    "middle_l": (
        "middle_l", "leftmiddle", "l_middle", "f_middle.01.l", "lefthandmiddle1",
        "l_middle1", "left_middle1",
    ),
    "middle_r": (
        "middle_r", "rightmiddle", "r_middle", "f_middle.01.r", "righthandmiddle1",
        "r_middle1", "right_middle1",
    ),
    "ring_l": (
        "ring_l", "leftring", "l_ring", "f_ring.01.l", "lefthandring1",
        "l_ring1", "left_ring1",
    ),
    "ring_r": (
        "ring_r", "rightring", "r_ring", "f_ring.01.r", "righthandring1",
        "r_ring1", "right_ring1",
    ),
    "pinky_l": (
        "pinky_l", "leftpinky", "l_pinky", "f_pinky.01.l", "lefthandpinky1",
        "l_pinky1", "left_pinky1",
    ),
    "pinky_r": (
        "pinky_r", "rightpinky", "r_pinky", "f_pinky.01.r", "righthandpinky1",
        "r_pinky1", "right_pinky1",
    ),
}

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
)

_CONTACT_MARGIN = 0.05
_CONTACT_SPEED = 0.05
_SKATE_SPEED = 0.08
_NPZ_META = frozenset({
    "fps", "parents", "names", "positions", "rotations", "up", "frame_time",
    "trans", "root_positions",
})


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


def compose_bvh_rotation(channels: list[str], values: list[float] | tuple[float, ...]) -> tuple[float, float, float, float]:
    """Compose BVH Euler channels in listed order and convert Y-up to Z-up.

    Returns a ``(w, x, y, z)`` quaternion. Position channels are ignored.
    """
    if len(channels) != len(values):
        raise ValueError("BVH channel values must match the declared channel list")
    quat = (1.0, 0.0, 0.0, 0.0)
    for channel, raw in zip(channels, values):
        if channel not in ("Xrotation", "Yrotation", "Zrotation"):
            continue
        angle = math.radians(float(raw))
        if channel == "Xrotation":
            axis = (1.0, 0.0, 0.0)
        elif channel == "Yrotation":
            axis = (0.0, 0.0, 1.0)
        else:
            axis = (0.0, -1.0, 0.0)
        # Listed order: apply the next channel after the rotation so far.
        quat = _quat_mul(_axis_angle_quat(axis, angle), quat)
    return _quat_normalize(quat)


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
    if suffix == ".npz":
        arm, clip_fps = _armature_from_npz(path)
        return arm, [arm.name], clip_fps
    raise ValueError("filepath must be a .bvh, .gltf, .glb, or .npz clip")


def _armature_from_bvh(text: str, name: str):
    import blinder
    from mathutils import Quaternion, Vector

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
    frames = clip["frames"]
    for frame_index, row in enumerate(frames):
        frame = frame_index + 1
        cursor = 0
        for joint in clip["joints"]:
            bone = arm.pose.bones[joint["name"]]
            bone.rotation_mode = "QUATERNION"
            location = [0.0, 0.0, 0.0]
            channel_values = []
            for channel in joint["channels"]:
                value = float(row[cursor])
                cursor += 1
                channel_values.append(value)
                if channel == "Xposition":
                    location[0] = value
                elif channel == "Yposition":
                    location[2] = value
                elif channel == "Zposition":
                    location[1] = -value
            bone.location = location
            bone.rotation_quaternion = Quaternion(compose_bvh_rotation(joint["channels"], channel_values))
            bone.keyframe_insert("location", frame=frame)
            bone.keyframe_insert("rotation_quaternion", frame=frame)
    blinder.context.scene.frame_start = 1
    blinder.context.scene.frame_end = max(1, len(frames))
    return arm


def _armature_from_npz(path: Path):
    payload = np.load(path, allow_pickle=False)
    fps = 24.0
    if "fps" in payload.files:
        fps = float(np.asarray(payload["fps"]).reshape(-1)[0])
    if not math.isfinite(fps) or fps <= 0.0:
        raise ValueError("npz fps must be a positive number")
    up = "z"
    if "up" in payload.files:
        raw_up = payload["up"]
        up = str(np.asarray(raw_up).reshape(-1)[0]).lower()
    if "names" in payload.files and "positions" in payload.files:
        names = [_decode_name(item) for item in np.asarray(payload["names"]).reshape(-1)]
        positions = np.asarray(payload["positions"], dtype=np.float64)
        if positions.ndim != 3 or positions.shape[2] != 3:
            raise ValueError("npz positions must have shape [frames, joints, 3]")
        if positions.shape[1] != len(names):
            raise ValueError("npz names length must match positions joints")
        parents = _npz_parents(payload, names)
        rotations = None
        if "rotations" in payload.files:
            rotations = _npz_rotations(payload["rotations"], positions.shape[0], len(names))
        joints = {name: positions[:, index, :] for index, name in enumerate(names)}
        parent_map = {names[index]: (None if parents[index] < 0 else names[parents[index]]) for index in range(len(names))}
        if up == "y":
            joints = {name: _y_up_positions(values) for name, values in joints.items()}
            if rotations is not None:
                rotations = _y_up_rotations(rotations)
        arm = _source_armature_from_track(path.stem, joints, parent_map, fps, rotations, names)
        return arm, fps

    joints = {}
    rotations_by_name = {}
    for name in payload.files:
        if name in _NPZ_META:
            continue
        array = np.asarray(payload[name], dtype=np.float64)
        if array.ndim == 2 and array.shape[1] in (2, 3) and array.shape[0] >= 1:
            if array.shape[1] == 2:
                array = np.column_stack([array, np.zeros(len(array))])
            joints[name] = array
        elif array.ndim == 2 and array.shape[1] == 4:
            rotations_by_name[name] = array
        elif array.ndim == 3 and array.shape[1:] == (3, 3):
            rotations_by_name[name] = array
        else:
            raise ValueError(f"npz joint {name!r} must be frames by 3 positions or rotations")
    if not joints and not rotations_by_name:
        raise ValueError("npz clip has no joint arrays")
    names = list(joints) or list(rotations_by_name)
    parents = _npz_parents(payload, names)
    parent_map = {names[index]: (None if parents[index] < 0 else names[parents[index]]) for index in range(len(names))}
    if not joints:
        frame_count = next(iter(rotations_by_name.values())).shape[0]
        joints = {name: np.zeros((frame_count, 3), dtype=np.float64) for name in names}
        for index, name in enumerate(names):
            joints[name][:, 2] = 0.05 * index
    if up == "y":
        joints = {name: _y_up_positions(values) for name, values in joints.items()}
    rotations = None
    if rotations_by_name:
        frame_count = next(iter(joints.values())).shape[0]
        stacked = []
        for name in names:
            if name not in rotations_by_name:
                stacked.append(np.tile(np.array([0.0, 0.0, 0.0, 1.0]), (frame_count, 1)))
            else:
                stacked.append(_as_xyzw(rotations_by_name[name], frame_count))
        rotations = np.stack(stacked, axis=1)
        if up == "y":
            rotations = _y_up_rotations(rotations)
    arm = _source_armature_from_track(path.stem, joints, parent_map, fps, rotations, names)
    return arm, fps


def _decode_name(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _npz_parents(payload, names: list[str]) -> list[int]:
    count = len(names)
    if "parents" not in payload.files:
        raise ValueError("npz clip is missing parents")
    raw = payload["parents"]
    array = np.asarray(raw)
    if array.dtype.kind in "iu" and array.size == count:
        parents = [0] * count
        values = [int(item) for item in array.reshape(-1)]
        for index, parent in enumerate(values):
            if parent < -1 or parent >= count:
                raise ValueError("npz parents contain an out-of-range index")
            parents[index] = parent
        return parents
    if array.dtype.kind in "USO":
        decoded = [_decode_name(item) if item not in ("", None, "None") else "" for item in array.reshape(-1)]
        if len(decoded) != count:
            raise ValueError("npz parents length must match joint count")
        index_of = {name: index for index, name in enumerate(names)}
        parents = [0] * count
        for index, parent in enumerate(decoded):
            if not parent:
                parents[index] = -1
                continue
            if parent not in index_of:
                raise ValueError(f"npz parents contain unknown joint {parent!r}")
            parents[index] = index_of[parent]
        return parents
    raise ValueError("npz parents must be joint indices or parent names")


def _npz_rotations(raw, frames: int, joints: int) -> np.ndarray:
    array = np.asarray(raw, dtype=np.float64)
    if array.shape == (frames, joints, 4):
        return array
    if array.shape == (frames, joints, 3, 3):
        out = np.zeros((frames, joints, 4), dtype=np.float64)
        for frame in range(frames):
            for joint in range(joints):
                out[frame, joint] = _matrix_to_xyzw(array[frame, joint])
        return out
    raise ValueError("npz rotations must have shape [frames, joints, 4] xyzw or [frames, joints, 3, 3]")


def _as_xyzw(array: np.ndarray, frames: int) -> np.ndarray:
    if array.ndim == 2 and array.shape == (frames, 4):
        return array
    if array.ndim == 3 and array.shape == (frames, 3, 3):
        return np.stack([_matrix_to_xyzw(array[frame]) for frame in range(frames)])
    raise ValueError("joint rotations must be frames by 4 xyzw or 3x3 matrices")


def _matrix_to_xyzw(matrix: np.ndarray) -> np.ndarray:
    m = np.asarray(matrix, dtype=np.float64)
    trace = float(m[0, 0] + m[1, 1] + m[2, 2])
    if trace > 0.0:
        scale = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * scale
        x = (m[2, 1] - m[1, 2]) / scale
        y = (m[0, 2] - m[2, 0]) / scale
        z = (m[1, 0] - m[0, 1]) / scale
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        scale = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        w = (m[2, 1] - m[1, 2]) / scale
        x = 0.25 * scale
        y = (m[0, 1] + m[1, 0]) / scale
        z = (m[0, 2] + m[2, 0]) / scale
    elif m[1, 1] > m[2, 2]:
        scale = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        w = (m[0, 2] - m[2, 0]) / scale
        x = (m[0, 1] + m[1, 0]) / scale
        y = 0.25 * scale
        z = (m[1, 2] + m[2, 1]) / scale
    else:
        scale = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        w = (m[1, 0] - m[0, 1]) / scale
        x = (m[0, 2] + m[2, 0]) / scale
        y = (m[1, 2] + m[2, 1]) / scale
        z = 0.25 * scale
    quat = np.array([x, y, z, w], dtype=np.float64)
    norm = float(np.linalg.norm(quat))
    if norm < 1e-12:
        return np.array([0.0, 0.0, 0.0, 1.0])
    return quat / norm


def _y_up_positions(values: np.ndarray) -> np.ndarray:
    return np.column_stack([values[:, 0], -values[:, 2], values[:, 1]])


def _y_up_rotations(rotations: np.ndarray) -> np.ndarray:
    # Convert xyzw quaternions from Y-up to Z-up with the same axis map as BVH.
    converted = np.empty_like(rotations)
    for frame in range(rotations.shape[0]):
        for joint in range(rotations.shape[1]):
            x, y, z, w = (float(v) for v in rotations[frame, joint])
            converted[frame, joint] = (x, -z, y, w)
    return converted


def _source_armature_from_track(name, joints, parents, fps, rotations, names):
    import blinder
    from mathutils import Quaternion, Vector

    data = blinder.data.armatures.new(name)
    arm = blinder.data.objects.new(name, data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    created = {}
    try:
        for joint_name in names:
            values = joints[joint_name]
            bone = data.edit_bones.new(joint_name)
            head = values[0]
            bone.head = (float(head[0]), float(head[1]), float(head[2]))
            child = next((child_name for child_name, parent in parents.items() if parent == joint_name and child_name in joints), None)
            if child is not None:
                tail = joints[child][0]
                bone.tail = (float(tail[0]), float(tail[1]), float(tail[2]))
            else:
                bone.tail = (float(head[0]), float(head[1]), float(head[2]) + 0.05)
            if (Vector(bone.tail) - Vector(bone.head)).length < 1e-5:
                bone.tail = Vector(bone.head) + Vector((0.0, 0.0, 0.05))
            created[joint_name] = bone
        for joint_name, bone in created.items():
            parent = parents.get(joint_name)
            if parent in created:
                bone.parent = created[parent]
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")

    arm.animation_data_create()
    action = blinder.data.actions.new(name + "Action")
    arm.animation_data.action = action
    frames = next(iter(joints.values())).shape[0]
    name_index = {joint_name: index for index, joint_name in enumerate(names)}
    for frame in range(frames):
        for joint_name in names:
            bone = arm.pose.bones[joint_name]
            rest = arm.data.bones[joint_name]
            head = Vector(joints[joint_name][frame])
            if rotations is not None:
                xyzw = rotations[frame, name_index[joint_name]]
                bone.rotation_mode = "QUATERNION"
                bone.rotation_quaternion = Quaternion((float(xyzw[3]), float(xyzw[0]), float(xyzw[1]), float(xyzw[2])))
            else:
                child = next((child_name for child_name, parent in parents.items() if parent == joint_name and child_name in joints), None)
                if child is not None:
                    tail = Vector(joints[child][frame])
                else:
                    tail = head + (rest.tail_local - rest.head_local)
                direction = tail - head
                if direction.length < 1e-6:
                    direction = rest.tail_local - rest.head_local
                rest_dir = rest.tail_local - rest.head_local
                rotation = rest_dir.rotation_difference(direction)
                bone.rotation_mode = "QUATERNION"
                bone.rotation_quaternion = rotation
            local = rest.matrix_local.to_3x3().inverted() @ (head - rest.head_local)
            bone.location = local
            bone.keyframe_insert("rotation_quaternion", frame=frame + 1)
            bone.keyframe_insert("location", frame=frame + 1)
    blinder.context.scene.render.fps = int(round(fps))
    blinder.context.scene.frame_start = 1
    blinder.context.scene.frame_end = max(1, frames)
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
    thresholds = _contact_thresholds(target_arm)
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
            if head.z < thresholds.get(foot, _CONTACT_MARGIN) and speed < _CONTACT_SPEED:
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


def _foot_names(arm) -> list[str]:
    return [chain[-1] for chain in _leg_chains(arm)]


def _contact_thresholds(arm) -> dict[str, float]:
    thresholds = {}
    for foot in _foot_names(arm):
        rest_z = float((arm.matrix_world @ arm.data.bones[foot].head_local).z)
        thresholds[foot] = rest_z + _CONTACT_MARGIN
    return thresholds


def _lock_feet(arm, frames) -> None:
    import blinder

    chains = _leg_chains(arm)
    samples: dict[str, list] = {chain[-1]: [] for chain in chains}
    thresholds = _contact_thresholds(arm)
    for frame in frames:
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        for chain in chains:
            foot = chain[-1]
            samples[foot].append((arm.matrix_world @ arm.pose.bones[foot].head).copy())
    anchors: dict[str, object] = {}
    planted_at: dict[str, list] = {chain[-1]: [] for chain in chains}
    for index, frame in enumerate(frames):
        for chain in chains:
            foot = chain[-1]
            head = samples[foot][index]
            last = samples[foot][index - 1] if index else None
            speed = 0.0 if last is None else (head - last).length
            planted = head.z < thresholds.get(foot, _CONTACT_MARGIN) and speed < _CONTACT_SPEED
            if planted:
                if foot not in anchors:
                    anchors[foot] = head.copy()
                planted_at[foot].append((frame, anchors[foot].copy()))
            else:
                anchors.pop(foot, None)
    chain_for = {chain[-1]: chain for chain in chains}
    for foot, plants in planted_at.items():
        chain = chain_for[foot]
        for frame, anchor in plants:
            blinder.context.scene.frame_set(frame)
            blinder.context.view_layer.update()
            _solve_leg(arm, chain, anchor)
            for name in chain:
                bone = arm.pose.bones[name]
                bone.rotation_mode = "QUATERNION"
                bone.keyframe_insert("rotation_quaternion", frame=frame)
                bone.keyframe_insert("location", frame=frame)


def _solve_leg(arm, chain: tuple[str, ...], target) -> None:
    """CCD the limb chain until the foot or paw head reaches ``target``."""
    import blinder
    from mathutils import Matrix, Vector

    foot = chain[-1]
    joints = tuple(reversed(chain[:-1]))
    goal = Vector(target)
    for _ in range(32):
        blinder.context.view_layer.update()
        effector = arm.matrix_world @ arm.pose.bones[foot].head
        if (effector - goal).length < 1e-4:
            break
        for name in joints:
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
    thresholds = _contact_thresholds(arm)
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
            if head.z < thresholds.get(foot, _CONTACT_MARGIN) and speed < _SKATE_SPEED:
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


def _axis_angle_quat(axis, angle: float) -> tuple[float, float, float, float]:
    half = 0.5 * float(angle)
    scale = math.sin(half)
    return (math.cos(half), float(axis[0]) * scale, float(axis[1]) * scale, float(axis[2]) * scale)


def _quat_mul(left, right) -> tuple[float, float, float, float]:
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return (
        lw * rw - lx * rx - ly * ry - lz * rz,
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
    )


def _quat_normalize(quat) -> tuple[float, float, float, float]:
    norm = math.sqrt(sum(value * value for value in quat))
    if norm < 1e-12:
        return (1.0, 0.0, 0.0, 0.0)
    return tuple(value / norm for value in quat)
