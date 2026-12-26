# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Ingest a pose track from video and retarget it onto a Blinder rig.

JSON and NPZ tracks from WHAM, GVHMR, ViTPose, MediaPipe, MoCapAnything, or
SAM-3D-Body are denoised with a One-Euro filter and a Savitzky-Golay
smoother, dropped onto the ground plane, then retargeted with foot locking.
A ``.bvh`` filepath is converted to a joint track. Backends ``mocap_anything``
and ``sam3d`` accept the same JSON, NPZ, or BVH files as the earlier names.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

_BACKENDS = ("json", "npz", "wham", "gvhmr", "vitpose", "mediapipe", "mocap_anything", "sam3d")
_FEET = ("LeftFoot", "RightFoot", "foot_l", "foot_r", "left_ankle", "right_ankle", "LEFT_ANKLE", "RIGHT_ANKLE")
_ALIASES = {
    "left_hip": "LeftUpLeg",
    "right_hip": "RightUpLeg",
    "left_knee": "LeftLeg",
    "right_knee": "RightLeg",
    "left_ankle": "LeftFoot",
    "right_ankle": "RightFoot",
    "left_shoulder": "LeftArm",
    "right_shoulder": "RightArm",
    "left_elbow": "LeftForeArm",
    "right_elbow": "RightForeArm",
    "left_wrist": "LeftHand",
    "right_wrist": "RightHand",
    "hips": "Hips",
    "pelvis": "Hips",
    "LEFT_HIP": "LeftUpLeg",
    "RIGHT_HIP": "RightUpLeg",
    "LEFT_KNEE": "LeftLeg",
    "RIGHT_KNEE": "RightLeg",
    "LEFT_ANKLE": "LeftFoot",
    "RIGHT_ANKLE": "RightFoot",
    "LEFT_SHOULDER": "LeftArm",
    "RIGHT_SHOULDER": "RightArm",
}


def ingest(
    target: str,
    filepath: str,
    *,
    backend: str = "json",
    denoise: str = "both",
    fps: float | None = None,
    foot_lock: bool = True,
) -> dict:
    """Denoise a pose track, align it to the ground, and retarget it.

    ``filepath`` may be JSON, NPZ, or BVH. JSON and NPZ keep the existing
    pre-extracted joint layout for every backend, including ``wham``,
    ``gvhmr``, ``vitpose``, ``mediapipe``, ``mocap_anything``, and ``sam3d``.
    """
    from .retarget import retarget

    if backend not in _BACKENDS:
        raise ValueError(f"backend must be one of {list(_BACKENDS)}")
    if denoise not in ("none", "one_euro", "savgol", "both"):
        raise ValueError("denoise must be none, one_euro, savgol, or both")
    if not isinstance(foot_lock, bool):
        raise TypeError("foot_lock must be a boolean")
    track = _load(filepath, backend)
    rate = float(fps if fps is not None else track["fps"])
    if not math.isfinite(rate) or rate <= 0.0:
        raise ValueError("fps must be a positive number")
    raw = {name: values.copy() for name, values in track["joints"].items()}
    jitter_before = _jitter(raw)
    cleaned = _denoise(raw, rate, denoise)
    jitter_after = _jitter(cleaned)
    aligned, ground_shift = _ground(cleaned)
    source = _source_armature(aligned, track["parents"], rate)
    try:
        baked = retarget(target, source=source.name, foot_lock=foot_lock, fps=rate)
    finally:
        _remove(source)
    return {
        "ok": True,
        "target": target,
        "backend": backend,
        "frames": baked["frames"],
        "fps": rate,
        "denoise": denoise,
        "jitter_before": jitter_before,
        "jitter_after": jitter_after,
        "ground_shift_m": ground_shift,
        "foot_lock": baked["foot_lock"],
        "foot_skate_m": baked["foot_skate_m"],
        "mapping": baked["mapping"],
    }


def _load(filepath: str, backend: str) -> dict:
    path = Path(filepath)
    if not path.is_file():
        raise ValueError(f"pose track {filepath!r} was not found")
    suffix = path.suffix.lower()
    if suffix == ".bvh":
        return bvh_to_track(path)
    if suffix == ".npz" or backend == "npz":
        return _load_npz(path)
    return _load_json(path)


def bvh_to_track(path: str | Path) -> dict:
    """Convert a BVH clip into the joint-track layout ``ingest`` consumes.

    World joint positions are reconstructed from offsets and channel values.
    BVH Y-up coordinates are converted to Blinder Z-up. This helper does not
    import blinder.
    """
    source = Path(path)
    text = source.read_text(encoding="utf-8", errors="replace")
    clip = _parse_bvh(text)
    joints_meta = clip["joints"]
    frames = clip["frames"]
    fps = float(clip["fps"])
    names = [_canonical(joint["name"]) for joint in joints_meta]
    parents = {}
    for index, joint in enumerate(joints_meta):
        parent = joint["parent"]
        parents[names[index]] = None if parent < 0 else names[parent]
    tracks = {name: [] for name in names}
    for row in frames:
        positions = _bvh_frame_positions(joints_meta, row)
        for index, name in enumerate(names):
            x, y, z = positions[index]
            tracks[name].append([x, -z, y])
    joints = {}
    for name, samples in tracks.items():
        if len(samples) == 1:
            samples = [samples[0], samples[0]]
        joints[name] = _samples(samples, name)
    if not joints:
        raise ValueError("BVH has no joints")
    return {"joints": joints, "parents": parents, "fps": fps}


def _parse_bvh(text: str) -> dict:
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
            if index + 1 >= len(tokens):
                raise ValueError("BVH joint is missing a name")
            name = tokens[index + 1]
            parent = stack[-1] if stack else -1
            joints.append({"name": name, "parent": parent, "offset": (0.0, 0.0, 0.0), "channels": []})
            current = len(joints) - 1
            index += 2
        elif token == "{":
            stack.append(current)
            index += 1
        elif token == "}":
            if stack:
                stack.pop()
            index += 1
        elif token == "OFFSET":
            if current < 0 or index + 3 >= len(tokens):
                raise ValueError("BVH OFFSET is incomplete")
            joints[current]["offset"] = tuple(float(tokens[index + i]) for i in (1, 2, 3))
            index += 4
        elif token == "CHANNELS":
            count = int(tokens[index + 1])
            joints[current]["channels"] = tokens[index + 2:index + 2 + count]
            index += 2 + count
        elif token == "End":
            index += 1
            if index < len(tokens) and tokens[index] == "Site":
                index += 1
            if index < len(tokens) and tokens[index] == "{":
                index += 1
            if index < len(tokens) and tokens[index] == "OFFSET":
                index += 4
            if index < len(tokens) and tokens[index] == "}":
                index += 1
        else:
            raise ValueError(f"unexpected BVH token {token}")
    if index >= len(tokens) or tokens[index] != "MOTION":
        raise ValueError("BVH is missing MOTION")
    index += 1
    if index >= len(tokens) or tokens[index] != "Frames:":
        raise ValueError("BVH is missing Frames")
    frame_count = int(tokens[index + 1])
    index += 2
    if index + 2 >= len(tokens) or tokens[index] != "Frame" or tokens[index + 1] != "Time:":
        raise ValueError("BVH is missing Frame Time")
    frame_time = float(tokens[index + 2])
    index += 3
    width = sum(len(joint["channels"]) for joint in joints)
    values = [float(item) for item in tokens[index:]]
    if frame_count < 1 or width < 1:
        raise ValueError("BVH has no frames")
    if len(values) != frame_count * width:
        raise ValueError("BVH frame data length does not match the channel count")
    frames = np.asarray(values, dtype=np.float64).reshape(frame_count, width)
    fps = 1.0 / frame_time if frame_time else 24.0
    return {"joints": joints, "frames": frames, "frame_time": frame_time, "fps": fps}


def _bvh_frame_positions(joints: list[dict], row) -> list[tuple[float, float, float]]:
    cursor = 0
    world: list[np.ndarray] = []
    rotations: list[np.ndarray] = []
    for joint in joints:
        location = np.zeros(3, dtype=np.float64)
        rotation = np.eye(3, dtype=np.float64)
        order = []
        angles = []
        for channel in joint["channels"]:
            value = float(row[cursor])
            cursor += 1
            if channel == "Xposition":
                location[0] = value
            elif channel == "Yposition":
                location[1] = value
            elif channel == "Zposition":
                location[2] = value
            elif channel == "Xrotation":
                order.append("X")
                angles.append(value)
            elif channel == "Yrotation":
                order.append("Y")
                angles.append(value)
            elif channel == "Zrotation":
                order.append("Z")
                angles.append(value)
        for axis, angle in zip(order, angles):
            rotation = rotation @ _axis_rotation(axis, math.radians(angle))
        offset = np.asarray(joint["offset"], dtype=np.float64)
        parent = joint["parent"]
        if parent < 0:
            # Root CHANNELS usually carry the animated position. Keep the
            # OFFSET as the rest translation when the clip leaves position at 0.
            world.append(location if np.any(location) else offset)
        else:
            local = offset + location
            world.append(world[parent] + rotations[parent] @ local)
        rotations.append((rotations[parent] @ rotation) if parent >= 0 else rotation)
    return [(float(item[0]), float(item[1]), float(item[2])) for item in world]


def _axis_rotation(axis: str, angle: float) -> np.ndarray:
    cosine = math.cos(angle)
    sine = math.sin(angle)
    if axis == "X":
        return np.array([[1.0, 0.0, 0.0], [0.0, cosine, -sine], [0.0, sine, cosine]], dtype=np.float64)
    if axis == "Y":
        return np.array([[cosine, 0.0, sine], [0.0, 1.0, 0.0], [-sine, 0.0, cosine]], dtype=np.float64)
    return np.array([[cosine, -sine, 0.0], [sine, cosine, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def _load_json(path: Path) -> dict:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("joints"), dict):
        raise ValueError("pose JSON needs a joints object")
    joints = {}
    for name, samples in document["joints"].items():
        joints[_canonical(name)] = _samples(samples, name)
    parents = {}
    for child, parent in (document.get("parents") or {}).items():
        parents[_canonical(child)] = _canonical(parent) if parent else None
    if not parents:
        parents = _default_parents(joints)
    fps = float(document.get("fps", 24.0))
    up = document.get("up", "z")
    if up == "y":
        joints = {name: _y_up_to_z(values) for name, values in joints.items()}
    return {"joints": joints, "parents": parents, "fps": fps}


def _load_npz(path: Path) -> dict:
    payload = np.load(path, allow_pickle=False)
    joints = {}
    names = []
    fps = 24.0
    for name in payload.files:
        if name == "fps":
            fps = float(np.asarray(payload[name]).reshape(-1)[0])
            continue
        if name == "parents":
            continue
        canonical = _canonical(name)
        joints[canonical] = _samples(payload[name], name)
        names.append(canonical)
    parents = _npz_parents(payload, names)
    return {"joints": joints, "parents": parents, "fps": fps}


def _npz_parents(payload, names: list[str]) -> dict:
    count = len(names)
    if "parents" not in payload.files:
        raise ValueError("npz clip is missing parents")
    raw = payload["parents"]
    array = np.asarray(raw)
    if array.dtype.kind in "iu" and array.size == count:
        values = [int(item) for item in array.reshape(-1)]
        parents = {}
        for index, parent in enumerate(values):
            if parent < -1 or parent >= count:
                raise ValueError("npz parents contain an out-of-range index")
            parents[names[index]] = None if parent < 0 else names[parent]
        return parents
    if array.dtype.kind in "USO":
        decoded = []
        for item in array.reshape(-1):
            if item in ("", None, "None"):
                decoded.append("")
            elif isinstance(item, bytes):
                decoded.append(item.decode("utf-8"))
            else:
                decoded.append(str(item))
        if len(decoded) != count:
            raise ValueError("npz parents length must match joint count")
        known = set(names)
        parents = {}
        for index, parent in enumerate(decoded):
            if not parent:
                parents[names[index]] = None
                continue
            canonical = _canonical(parent)
            if canonical not in known:
                raise ValueError(f"npz parents contain unknown joint {parent!r}")
            parents[names[index]] = canonical
        return parents
    raise ValueError("npz parents must be joint indices or parent names")


def _canonical(name: str) -> str:
    return _ALIASES.get(name, _ALIASES.get(name.lower(), name))


def _samples(samples, name: str) -> np.ndarray:
    array = np.asarray(samples, dtype=np.float64)
    if array.ndim != 2 or array.shape[1] not in (2, 3) or array.shape[0] < 2:
        raise ValueError(f"joint {name!r} must be frames by 2 or 3")
    if array.shape[1] == 2:
        array = np.column_stack([array, np.zeros(len(array))])
    if not np.isfinite(array).all():
        raise ValueError(f"joint {name!r} must be finite")
    return array


def _y_up_to_z(values: np.ndarray) -> np.ndarray:
    return np.column_stack([values[:, 0], -values[:, 2], values[:, 1]])


def _default_parents(joints: dict) -> dict:
    order = [
        ("Hips", None),
        ("LeftUpLeg", "Hips"),
        ("LeftLeg", "LeftUpLeg"),
        ("LeftFoot", "LeftLeg"),
        ("RightUpLeg", "Hips"),
        ("RightLeg", "RightUpLeg"),
        ("RightFoot", "RightLeg"),
        ("Spine", "Hips"),
        ("LeftArm", "Spine"),
        ("RightArm", "Spine"),
    ]
    parents = {}
    for name, parent in order:
        if name in joints and (parent is None or parent in joints):
            parents[name] = parent
    for name in joints:
        parents.setdefault(name, None if name == "Hips" else "Hips" if "Hips" in joints else None)
    return parents


def _denoise(joints: dict, fps: float, mode: str) -> dict:
    cleaned = {}
    for name, values in joints.items():
        current = values
        if mode in ("one_euro", "both"):
            current = np.column_stack([_one_euro(current[:, axis], fps) for axis in range(3)])
        if mode in ("savgol", "both"):
            current = np.column_stack([_savgol(current[:, axis]) for axis in range(3)])
        cleaned[name] = current
    return cleaned


def _one_euro(values: np.ndarray, fps: float, min_cutoff: float = 1.2, beta: float = 0.02, d_cutoff: float = 1.0) -> np.ndarray:
    out = np.empty_like(values)
    hat = float(values[0])
    dx_hat = 0.0
    out[0] = hat
    for index in range(1, len(values)):
        dt = 1.0 / fps
        dx = (float(values[index]) - hat) / dt
        alpha_d = _alpha(d_cutoff, dt)
        dx_hat = alpha_d * dx + (1.0 - alpha_d) * dx_hat
        cutoff = min_cutoff + beta * abs(dx_hat)
        alpha = _alpha(cutoff, dt)
        hat = alpha * float(values[index]) + (1.0 - alpha) * hat
        out[index] = hat
    return out


def _alpha(cutoff: float, dt: float) -> float:
    tau = 1.0 / (2.0 * math.pi * cutoff)
    return 1.0 / (1.0 + tau / dt)


def _savgol(values: np.ndarray) -> np.ndarray:
    if len(values) < 5:
        return values.copy()
    kernel = np.array([-3.0, 12.0, 17.0, 12.0, -3.0], dtype=np.float64) / 35.0
    padded = np.pad(values, 2, mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def _jitter(joints: dict) -> float:
    total = 0.0
    count = 0
    for values in joints.values():
        if len(values) < 3:
            continue
        second = values[2:] - 2.0 * values[1:-1] + values[:-2]
        total += float(np.mean(np.linalg.norm(second, axis=1)))
        count += 1
    return total / max(count, 1)


def _ground(joints: dict) -> tuple[dict, float]:
    feet = [joints[name][:, 2] for name in _FEET if name in joints]
    if not feet:
        lowest = min(float(values[:, 2].min()) for values in joints.values())
    else:
        lowest = min(float(series.min()) for series in feet)
    shift = -lowest
    aligned = {name: values + np.array([0.0, 0.0, shift]) for name, values in joints.items()}
    return aligned, float(shift)


def _source_armature(joints: dict, parents: dict, fps: float):
    import blinder
    from mathutils import Vector

    data = blinder.data.armatures.new("VideoSource")
    arm = blinder.data.objects.new("VideoSource", data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    created = {}
    try:
        for name, values in joints.items():
            bone = data.edit_bones.new(name)
            head = values[0]
            bone.head = (float(head[0]), float(head[1]), float(head[2]))
            child = next((child_name for child_name, parent in parents.items() if parent == name and child_name in joints), None)
            if child is not None:
                tail = joints[child][0]
                bone.tail = (float(tail[0]), float(tail[1]), float(tail[2]))
            else:
                bone.tail = (float(head[0]), float(head[1]), float(head[2]) + 0.05)
            created[name] = bone
        for name, bone in created.items():
            parent = parents.get(name)
            if parent in created:
                bone.parent = created[parent]
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")

    arm.animation_data_create()
    action = blinder.data.actions.new("VideoSourceAction")
    arm.animation_data.action = action
    frames = next(iter(joints.values())).shape[0]
    for frame in range(frames):
        for name, values in joints.items():
            bone = arm.pose.bones[name]
            rest = arm.data.bones[name]
            head = Vector(values[frame])
            child = next((child_name for child_name, parent in parents.items() if parent == name and child_name in joints), None)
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
            # Pose location is the offset from the rest head, in bone local space.
            local = rest.matrix_local.to_3x3().inverted() @ (head - rest.head_local)
            bone.location = local
            bone.keyframe_insert("rotation_quaternion", frame=frame + 1)
            bone.keyframe_insert("location", frame=frame + 1)
    blinder.context.scene.render.fps = int(round(fps))
    blinder.context.scene.frame_start = 1
    blinder.context.scene.frame_end = frames
    return arm


def _remove(arm) -> None:
    import blinder

    data = arm.data
    blinder.data.objects.remove(arm, do_unlink=True)
    if data.users == 0:
        blinder.data.armatures.remove(data)
