# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Damped spring bones for tails, ears, capes, collars, and hair chains.

Each secondary bone tip is a particle pulled toward its animated rest pose,
with gravity, drag, and inertia. Ground and capsule colliders push the tip
out, then the bone is rotated to follow the tip. ``loop=True`` runs a
pre-roll so a cyclic clip meets itself at the first and last frame.
"""

from __future__ import annotations

import math

import numpy as np

_PREFIXES = ("tail", "ear", "cape", "collar", "hair", "ponytail")


def solve(
    armature: str,
    chains: list | None = None,
    *,
    stiffness: float = 18.0,
    damping: float = 0.28,
    gravity: float = 9.81,
    drag: float = 0.2,
    inertia: float = 1.0,
    loop: bool = False,
    ground: float | None = None,
    capsules: list | None = None,
    frames: dict | None = None,
    radius: float = 0.02,
    warmup_cycles: int = 2,
) -> dict:
    """Simulate secondary chains and bake their rotations onto ``armature``."""
    import blinder

    arm = _armature(armature)
    stiffness = _positive(stiffness, "stiffness")
    damping = _unit(damping, "damping")
    gravity = _nonnegative(gravity, "gravity")
    drag = _nonnegative(drag, "drag")
    inertia = _positive(inertia, "inertia")
    radius = _positive(radius, "radius")
    if not isinstance(loop, bool):
        raise TypeError("loop must be a boolean")
    if isinstance(warmup_cycles, bool) or not isinstance(warmup_cycles, int) or warmup_cycles < 1:
        raise ValueError("warmup_cycles must be an integer >= 1")
    if ground is not None:
        ground = float(ground)
        if not math.isfinite(ground):
            raise ValueError("ground must be a finite height")
    colliders = _capsules(capsules)
    ordered = _chains(arm, chains)
    start, end = _frame_range(arm, frames)
    fps = float(blinder.context.scene.render.fps) or 24.0
    dt = 1.0 / fps

    if arm.animation_data is None:
        arm.animation_data_create()
    if arm.animation_data.action is None:
        arm.animation_data.action = blinder.data.actions.new(f"{arm.name}_spring")

    state = _rest_state(arm, ordered)
    span = max(end - start, 1)
    if loop:
        for tick in range(warmup_cycles * span):
            frame = start + (tick % span)
            _simulate_frame(arm, ordered, state, frame, dt, stiffness, damping, gravity, drag, inertia, ground, colliders, radius)
    clearance = []
    for frame in range(start, end + 1):
        tips = _simulate_frame(
            arm, ordered, state, frame, dt, stiffness, damping, gravity, drag, inertia, ground, colliders, radius
        )
        clearance.append(tips)
        for name in _chain_bones(ordered):
            bone = arm.pose.bones[name]
            bone.rotation_mode = "QUATERNION"
            bone.keyframe_insert("rotation_quaternion", frame=frame)
            bone.keyframe_insert("location", frame=frame)

    min_ground = None
    if ground is not None and clearance:
        min_ground = min(tip[2] for frame_tips in clearance for tip in frame_tips)
    return {
        "ok": True,
        "armature": arm.name,
        "chains": ordered,
        "frames": [start, end],
        "loop": loop,
        "bones": _chain_bones(ordered),
        "min_tip_height": None if min_ground is None else float(min_ground),
        "ground": ground,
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


def _nonnegative(value, label: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{label} must be a nonnegative number")
    return number


def _unit(value, label: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        raise ValueError(f"{label} must be between 0 and 1")
    return number


def _capsules(capsules) -> list[tuple[np.ndarray, np.ndarray, float]]:
    if capsules is None:
        return []
    if not isinstance(capsules, list):
        raise TypeError("capsules must be a list")
    parsed = []
    for index, item in enumerate(capsules):
        if not isinstance(item, dict):
            raise TypeError(f"capsules[{index}] must be an object")
        start = _point(item.get("start"), f"capsules[{index}].start")
        end = _point(item.get("end"), f"capsules[{index}].end")
        radius = _positive(item.get("radius"), f"capsules[{index}].radius")
        parsed.append((start, end, radius))
    return parsed


def _point(value, label: str) -> np.ndarray:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be three numbers")
    point = np.array([float(value[0]), float(value[1]), float(value[2])], dtype=np.float64)
    if not np.isfinite(point).all():
        raise ValueError(f"{label} must be finite")
    return point


def _chains(arm, chains) -> list[list[str]]:
    if chains is None:
        return _detect_chains(arm)
    if not isinstance(chains, list) or not chains:
        raise ValueError("chains must be a nonempty list of bone-name lists")
    ordered = []
    known = set(arm.pose.bones.keys())
    for index, chain in enumerate(chains):
        if not isinstance(chain, list) or not chain:
            raise ValueError(f"chains[{index}] must be a nonempty list of bone names")
        names = []
        for name in chain:
            if not isinstance(name, str) or name not in known:
                raise ValueError(f"bone {name!r} is not on {arm.name}")
            names.append(name)
        ordered.append(names)
    return ordered


def _detect_chains(arm) -> list[list[str]]:
    names = [bone.name for bone in arm.data.bones if bone.name.lower().startswith(_PREFIXES)]
    if not names:
        raise ValueError(f"{arm.name!r} has no tail, ear, cape, collar, or hair chain")
    remaining = set(names)
    chains = []
    for bone in arm.data.bones:
        if bone.name not in remaining:
            continue
        parent = bone.parent.name if bone.parent is not None else None
        if parent in remaining:
            continue
        chain = [bone.name]
        remaining.remove(bone.name)
        current = bone
        while True:
            kids = [child for child in current.children if child.name in remaining]
            if len(kids) != 1:
                break
            current = kids[0]
            chain.append(current.name)
            remaining.remove(current.name)
        chains.append(chain)
    for name in sorted(remaining):
        chains.append([name])
    return chains


def _frame_range(arm, frames) -> tuple[int, int]:
    import blinder

    if frames is None:
        action = arm.animation_data.action if arm.animation_data else None
        if action is not None:
            start, end = action.frame_range
            return int(start), int(math.ceil(end))
        scene = blinder.context.scene
        return int(scene.frame_start), int(scene.frame_end)
    if not isinstance(frames, dict) or "start" not in frames or "end" not in frames:
        raise ValueError("frames must contain start and end")
    start = int(frames["start"])
    end = int(frames["end"])
    if end < start:
        raise ValueError("frames.end must be >= frames.start")
    return start, end


def _chain_bones(chains) -> list[str]:
    names = []
    for chain in chains:
        names.extend(chain)
    return names


def _rest_state(arm, chains) -> dict:
    import blinder

    blinder.context.view_layer.update()
    state = {}
    for name in _chain_bones(chains):
        tip = _world_tail(arm, name)
        state[name] = {"pos": tip.copy(), "vel": np.zeros(3, dtype=np.float64)}
    return state


def _simulate_frame(arm, chains, state, frame, dt, stiffness, damping, gravity, drag, inertia, ground, colliders, radius):
    import blinder

    scene = blinder.context.scene
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    for name in _chain_bones(chains):
        bone = arm.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        bone.location = (0.0, 0.0, 0.0)
    blinder.context.view_layer.update()
    tips = []
    gravity_vec = np.array([0.0, 0.0, -gravity], dtype=np.float64)
    for chain in chains:
        for name in chain:
            head = _world_head(arm, name)
            target = _world_tail(arm, name)
            length = float(np.linalg.norm(target - head))
            if length < 1e-8:
                continue
            particle = state[name]
            pos = particle["pos"]
            vel = particle["vel"]
            accel = (stiffness * (target - pos) + gravity_vec - drag * vel) / inertia
            vel = vel + accel * dt
            vel *= max(0.0, 1.0 - damping)
            pos = pos + vel * dt
            pos, vel = _collide(pos, vel, ground, colliders, radius)
            offset = pos - head
            dist = float(np.linalg.norm(offset))
            if dist < 1e-8:
                offset = target - head
                dist = length
            pos = head + offset * (length / dist)
            pos, vel = _collide(pos, vel, ground, colliders, radius)
            offset = pos - head
            dist = float(np.linalg.norm(offset))
            if dist > 1e-8:
                pos = head + offset * (length / dist)
            particle["pos"] = pos
            particle["vel"] = vel
            _aim(arm, name, head, pos)
            blinder.context.view_layer.update()
            pos, vel = _clear_bone(arm, name, length, vel, ground, colliders, radius)
            particle["pos"] = pos
            particle["vel"] = vel
            tips.append(pos.copy())
    return tips


def _collide(pos, vel, ground, colliders, radius):
    if ground is not None and pos[2] < ground + radius:
        pos = pos.copy()
        pos[2] = ground + radius
        if vel[2] < 0.0:
            vel = vel.copy()
            vel[2] = 0.0
    for start, end, capsule_radius in colliders:
        closest = _closest_on_segment(pos, start, end)
        delta = pos - closest
        dist = float(np.linalg.norm(delta))
        limit = capsule_radius + radius
        if dist < limit:
            if dist < 1e-8:
                direction = np.array([0.0, 0.0, 1.0], dtype=np.float64)
            else:
                direction = delta / dist
            pos = closest + direction * limit
            closing = float(np.dot(vel, direction))
            if closing < 0.0:
                vel = vel - direction * closing
    return pos, vel


def _clear_bone(arm, name, length, vel, ground, colliders, radius):
    """Keep the posed bone tail outside the ground and capsules."""
    head = _world_head(arm, name)
    pos = _world_tail(arm, name)
    for _ in range(6):
        cleared, vel = _collide(pos, vel, ground, colliders, radius)
        if ground is not None and head[2] < ground + radius + length:
            cleared = _lift_tail(head, cleared, length, ground + radius)
        offset = cleared - head
        dist = float(np.linalg.norm(offset))
        if dist < 1e-8:
            offset = np.array([0.0, 0.0, 1.0], dtype=np.float64)
            dist = 1.0
        pos = head + offset * (length / dist)
        _aim(arm, name, head, pos)
        import blinder
        blinder.context.view_layer.update()
        pos = _world_tail(arm, name)
        outside, _vel = _collide(pos, vel, ground, colliders, radius)
        if float(np.linalg.norm(outside - pos)) < 1e-5:
            break
    return pos, vel


def _lift_tail(head, tail, length, limit):
    """Place a fixed-length tail on or above ``limit``."""
    if tail[2] >= limit - 1e-8:
        return tail
    rise = limit - head[2]
    if rise >= length - 1e-8:
        return head + np.array([0.0, 0.0, length], dtype=np.float64)
    horizontal = tail - head
    horizontal[2] = 0.0
    span = float(np.linalg.norm(horizontal))
    reach = math.sqrt(max(length * length - rise * rise, 0.0))
    if span < 1e-8:
        horizontal = np.array([0.0, -1.0, 0.0], dtype=np.float64)
        span = 1.0
    placed = head + horizontal * (reach / span)
    placed[2] = limit
    return placed


def _closest_on_segment(point, start, end):
    span = end - start
    length_sq = float(np.dot(span, span))
    if length_sq < 1e-12:
        return start
    t = float(np.dot(point - start, span) / length_sq)
    t = min(1.0, max(0.0, t))
    return start + span * t


def _aim(arm, name, head, tip) -> None:
    import blinder
    from mathutils import Matrix, Vector

    bone = arm.pose.bones[name]
    current_head = arm.matrix_world @ bone.head
    current_tail = arm.matrix_world @ bone.tail
    current = current_tail - current_head
    desired = Vector((float(tip[0] - head[0]), float(tip[1] - head[1]), float(tip[2] - head[2])))
    if current.length < 1e-8 or desired.length < 1e-8:
        return
    rotation = current.rotation_difference(desired)
    world = arm.matrix_world @ bone.matrix
    pivot = Matrix.Translation(current_head)
    posed = pivot @ rotation.to_matrix().to_4x4() @ pivot.inverted() @ world
    bone.matrix = arm.matrix_world.inverted() @ posed
    bone.rotation_mode = "QUATERNION"
    blinder.context.view_layer.update()


def _world_head(arm, name) -> np.ndarray:
    head = arm.matrix_world @ arm.pose.bones[name].head
    return np.array([head.x, head.y, head.z], dtype=np.float64)


def _world_tail(arm, name) -> np.ndarray:
    tail = arm.matrix_world @ arm.pose.bones[name].tail
    return np.array([tail.x, tail.y, tail.z], dtype=np.float64)
