# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Game-ready soft-body setup for rigged characters.

Zones come from an autorig skeleton and from surface-to-bone distance.
Hinge joints stay locked. ``jiggle_bones`` adds helper bones with a
four-influence skin, and ``vertex_goal`` writes a Soft Body goal group.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

_PRESETS = (
    "muscle_firm",
    "fat_soft",
    "cartoon_squash",
    "ears_tail",
    "plush_toy",
    "water_balloon",
)
_MODES = ("jiggle_bones", "vertex_goal")
_HINGES = (
    "shin_l",
    "shin_r",
    "forearm_l",
    "forearm_r",
    "foot_l",
    "foot_r",
    "hand_l",
    "hand_r",
    "neck",
)
_SOFT_BONES = (
    "pelvis",
    "spine",
    "chest",
    "head",
    "thigh_l",
    "thigh_r",
    "upper_arm_l",
    "upper_arm_r",
)
_PRESET_GOAL = {
    "muscle_firm": 0.72,
    "fat_soft": 0.38,
    "cartoon_squash": 0.18,
    "ears_tail": 0.28,
    "plush_toy": 0.22,
    "water_balloon": 0.08,
}
_PRESET_SPRING = {
    "muscle_firm": (0.85, 0.55, 1.4),
    "fat_soft": (0.45, 0.35, 0.8),
    "cartoon_squash": (0.22, 0.18, 0.45),
    "ears_tail": (0.30, 0.22, 0.35),
    "plush_toy": (0.28, 0.25, 0.5),
    "water_balloon": (0.12, 0.08, 0.25),
}


def setup(
    output_dir: str,
    *,
    mesh: str,
    armature: str | None = None,
    preset: str = "fat_soft",
    mode: str = "jiggle_bones",
    zones: list | None = None,
    frames: int = 12,
) -> dict:
    """Detect soft zones on ``mesh`` and write a game-ready soft-body rig."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if mode not in _MODES:
        raise ValueError(f"mode must be one of {list(_MODES)}")
    frames = _int(frames, "frames", 4, 48)
    obj = _mesh(mesh)
    arm = _armature(obj, armature)
    overrides = _zones(zones)

    points = _world_points(obj)
    bones = _bone_segments(arm)
    nearest, thickness = _nearest_bones(points, bones)
    goals = _goal_weights(obj, arm, nearest, thickness, preset, overrides)
    _write_goal_group(obj, goals)

    jiggle = []
    if mode == "jiggle_bones":
        jiggle = _add_jiggle_bones(arm, bones, preset)
        _carve_jiggle_weights(obj, arm, nearest, goals, jiggle)
    _limit_and_normalize(obj, arm)

    bounce = _bounce(obj, arm, mode, jiggle, preset, frames)
    springs = _spring_metadata(arm, jiggle, preset, goals)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta_path = out / "softbody_rig.json"
    meta_path.write_text(json.dumps(springs, indent=2), encoding="utf-8")
    arm["blinder_softbody_rig"] = json.dumps(springs)
    glb = out / "softbody_rig.glb"
    _export_character(glb, obj, arm)
    locks = _joint_lock_min(obj, arm, nearest, goals)
    weights = _weight_stats(obj, arm)
    return {
        "ok": True,
        "mesh": obj.name,
        "armature": arm.name,
        "preset": preset,
        "mode": mode,
        "jiggle_bones": jiggle,
        "joint_lock_min": locks,
        "weight_sum_error": weights["sum_error"],
        "influences_max": weights["influences_max"],
        "bounce_displacement": bounce,
        "files": {"metadata": str(meta_path), "glb": str(glb)},
        "springs": springs,
    }


def _mesh(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("mesh must be a nonempty object name")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")
    return obj


def _armature(obj, name: str | None):
    import blinder

    if name:
        arm = blinder.data.objects.get(name)
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(f"armature {name!r} was not found")
        return arm
    for mod in obj.modifiers:
        if mod.type == "ARMATURE" and mod.object is not None:
            return mod.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    raise ValueError("armature is required when the mesh has no armature modifier")


def _zones(zones) -> list[dict]:
    if zones is None:
        return []
    if not isinstance(zones, list):
        raise ValueError("zones must be a list of bone or sphere overrides")
    cleaned = []
    for index, zone in enumerate(zones):
        if not isinstance(zone, dict):
            raise ValueError(f"zones[{index}] must be an object")
        goal = float(zone.get("goal", 0.2))
        if not math.isfinite(goal) or not 0.0 <= goal <= 1.0:
            raise ValueError(f"zones[{index}].goal must be between 0 and 1")
        item = {"goal": goal}
        if "bone" in zone:
            if not isinstance(zone["bone"], str) or not zone["bone"]:
                raise ValueError(f"zones[{index}].bone must be a bone name")
            item["bone"] = zone["bone"]
        elif "center" in zone and "radius" in zone:
            center = np.asarray(zone["center"], dtype=np.float64)
            radius = float(zone["radius"])
            if center.shape != (3,) or not np.isfinite(center).all() or radius <= 0.0:
                raise ValueError(f"zones[{index}] needs a finite center and a positive radius")
            item["center"] = center
            item["radius"] = radius
        else:
            raise ValueError(f"zones[{index}] needs bone or center and radius")
        cleaned.append(item)
    return cleaned


def _world_points(obj) -> np.ndarray:
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    local = np.array([vert.co[:] for vert in obj.data.vertices], dtype=np.float64)
    homo = np.concatenate([local, np.ones((len(local), 1))], axis=1)
    return (homo @ matrix.T)[:, :3]


def _bone_segments(arm) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    matrix = np.array(arm.matrix_world, dtype=np.float64)
    bones = {}
    for bone in arm.data.bones:
        head = matrix @ np.array([*bone.head_local, 1.0])
        tail = matrix @ np.array([*bone.tail_local, 1.0])
        bones[bone.name] = (head[:3], tail[:3])
    return bones


def _nearest_bones(points: np.ndarray, bones: dict) -> tuple[list[str], np.ndarray]:
    names = list(bones)
    heads = np.stack([bones[name][0] for name in names])
    tails = np.stack([bones[name][1] for name in names])
    nearest = []
    thickness = np.zeros(len(points), dtype=np.float64)
    for index, point in enumerate(points):
        dist = _segment_distance(point, heads, tails)
        slot = int(np.argmin(dist))
        nearest.append(names[slot])
        thickness[index] = float(dist[slot])
    return nearest, thickness


def _segment_distance(point, heads, tails) -> np.ndarray:
    span = tails - heads
    length2 = np.maximum(np.sum(span * span, axis=1), 1e-12)
    t = np.clip(np.sum((point - heads) * span, axis=1) / length2, 0.0, 1.0)
    closest = heads + span * t[:, None]
    return np.linalg.norm(point - closest, axis=1)


def _goal_weights(obj, arm, nearest, thickness, preset, overrides) -> np.ndarray:
    base = _PRESET_GOAL[preset]
    goals = np.full(len(nearest), base, dtype=np.float64)
    radius = max(float(np.median(thickness)), 1e-4)
    soft = np.clip(thickness / (radius * 2.5), 0.0, 1.0)
    goals = np.clip(base + (1.0 - base) * (1.0 - soft) * 0.35, 0.0, 1.0)
    bones = _bone_segments(arm)
    points = _world_points(obj)
    for index, bone_name in enumerate(nearest):
        if bone_name in _HINGES or bone_name.startswith("jiggle_"):
            goals[index] = 1.0
            continue
        if bone_name in bones:
            head, tail = bones[bone_name]
            along = np.linalg.norm(points[index] - head) / max(np.linalg.norm(tail - head), 1e-6)
            if along < 0.22 and any(bone_name == hinge or _parent_is_hinge(arm, bone_name) for hinge in _HINGES):
                goals[index] = max(goals[index], 0.99)
    for zone in overrides:
        if "bone" in zone:
            for index, bone_name in enumerate(nearest):
                if bone_name == zone["bone"] and bone_name not in _HINGES:
                    goals[index] = zone["goal"]
        else:
            delta = np.linalg.norm(points - zone["center"], axis=1)
            goals[delta <= zone["radius"]] = zone["goal"]
    if preset == "ears_tail":
        for index, bone_name in enumerate(nearest):
            if _is_appendage(bone_name):
                goals[index] = min(goals[index], 0.18)
    for index, bone_name in enumerate(nearest):
        if bone_name in _HINGES:
            goals[index] = 1.0
    return goals


def _is_appendage(bone_name: str) -> bool:
    low = bone_name.lower()
    return low.startswith(("ear", "tail")) and not low.startswith("jiggle_")


def _parent_is_hinge(arm, bone_name: str) -> bool:
    bone = arm.data.bones.get(bone_name)
    return bool(bone and bone.parent and bone.parent.name in _HINGES)


def _write_goal_group(obj, goals: np.ndarray) -> None:
    group = obj.vertex_groups.get("softbody_goal")
    if group is None:
        group = obj.vertex_groups.new(name="softbody_goal")
    for index, goal in enumerate(goals):
        group.add([index], float(goal), "REPLACE")


def _add_jiggle_bones(arm, bones, preset) -> list[str]:
    import blinder

    created = []
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        edit = arm.data.edit_bones
        soft_names = [name for name in _SOFT_BONES if name in edit]
        for bone in edit:
            if _is_appendage(bone.name) and bone.name not in soft_names:
                soft_names.append(bone.name)
        for name in soft_names:
            parent = edit[name]
            helper_name = f"jiggle_{name}"
            if helper_name in edit:
                created.append(helper_name)
                continue
            helper = edit.new(helper_name)
            direction = parent.tail - parent.head
            if direction.length < 1e-5:
                direction = parent.tail.copy()
                direction.z += 0.05
            offset = direction.normalized() * min(0.04, max(direction.length * 0.25, 0.02))
            side = direction.cross(parent.z_axis) if hasattr(parent, "z_axis") else direction
            if side.length < 1e-5:
                side = direction.orthogonal()
            helper.head = parent.head + direction * 0.55 + side.normalized() * 0.03
            helper.tail = helper.head + offset
            helper.parent = parent
            helper.use_deform = True
            created.append(helper_name)
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")
    _ = (bones, preset)
    return created


def _carve_jiggle_weights(obj, arm, nearest, goals, jiggle) -> None:
    parent_of = {name: name.removeprefix("jiggle_") for name in jiggle}
    groups = {group.name: group for group in obj.vertex_groups}
    for helper in jiggle:
        if helper not in groups:
            groups[helper] = obj.vertex_groups.new(name=helper)
    for index, bone_name in enumerate(nearest):
        helper = f"jiggle_{bone_name}"
        if helper not in parent_of or goals[index] >= 0.99:
            continue
        parent_group = groups.get(bone_name)
        if parent_group is None:
            continue
        try:
            parent_weight = parent_group.weight(index)
        except RuntimeError:
            continue
        share = float(np.clip((1.0 - goals[index]) * 0.65, 0.05, 0.55))
        moved = parent_weight * share
        if moved <= 1e-6:
            continue
        parent_group.add([index], parent_weight - moved, "REPLACE")
        groups[helper].add([index], moved, "REPLACE")
    _ = arm


def _limit_and_normalize(obj, arm) -> None:
    bone_names = {bone.name for bone in arm.data.bones if bone.use_deform}
    groups = {group.name: group for group in obj.vertex_groups}
    for vert in obj.data.vertices:
        weights = []
        for item in vert.groups:
            name = obj.vertex_groups[item.group].name
            if name in bone_names and item.weight > 0.0:
                weights.append((name, float(item.weight)))
        weights.sort(key=lambda item: item[1], reverse=True)
        kept = weights[:4]
        dropped = weights[4:]
        for name, _weight in dropped:
            groups[name].add([vert.index], 0.0, "REPLACE")
        total = sum(weight for _name, weight in kept)
        if total <= 1e-8:
            fallback = next((name for name in ("pelvis", "root", "spine") if name in groups), None)
            if fallback is None and kept:
                fallback = kept[0][0]
            if fallback is not None:
                groups[fallback].add([vert.index], 1.0, "REPLACE")
            continue
        for name, weight in kept:
            groups[name].add([vert.index], weight / total, "REPLACE")


def _bounce(obj, arm, mode, jiggle, preset, frames) -> float:
    import blinder

    pull, push, mass = _PRESET_SPRING[preset]
    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = frames
    scene.gravity = (0.0, 0.0, -9.81)
    proxies = []
    if mode == "jiggle_bones":
        for name in jiggle:
            proxies.append(_proxy_for_bone(arm, name, pull, push, mass, frames))
    else:
        proxies.append(_mesh_softbody(obj, pull, push, mass, frames))

    scene.frame_set(1)
    blinder.context.view_layer.update()
    rest = _mesh_points(obj)
    peak = 0.0
    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        blinder.context.view_layer.update()
        now = _mesh_points(obj)
        if now.size and rest.size:
            peak = max(peak, float(np.max(np.linalg.norm(now - rest, axis=1))))
    _ = proxies
    return peak


def _proxy_for_bone(arm, bone_name, pull, push, mass, frames):
    import blinder

    bone = arm.pose.bones[bone_name]
    head = arm.matrix_world @ bone.head
    tail = arm.matrix_world @ bone.tail
    mesh = blinder.data.meshes.new(f"SoftbodyProxy_{bone_name}")
    mesh.from_pydata([tuple(head), tuple(tail)], [(0, 1)], [])
    mesh.update()
    proxy = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(proxy)
    group = proxy.vertex_groups.new(name="softbody_goal")
    group.add([0], 1.0, "REPLACE")
    group.add([1], 0.15, "REPLACE")
    mod = proxy.modifiers.new("Softbody", "SOFT_BODY")
    settings = mod.settings
    settings.use_goal = True
    settings.vertex_group_goal = "softbody_goal"
    settings.goal_min = 0.0
    settings.goal_max = 1.0
    settings.goal_default = 0.2
    settings.pull = pull
    settings.push = push
    settings.mass = mass
    settings.use_edges = True
    mod.point_cache.frame_start = 1
    mod.point_cache.frame_end = frames
    proxy.hide_render = True
    proxy.hide_set(True)
    proxy["blinder_softbody_proxy"] = True
    _drive_jiggle_bone(arm, bone_name, proxy)
    return proxy


def _drive_jiggle_bone(arm, bone_name, proxy) -> None:
    import blinder

    tip = blinder.data.objects.new(f"SoftbodyTip_{bone_name}", None)
    blinder.context.scene.collection.objects.link(tip)
    tip.parent = proxy
    tip.parent_type = "VERTEX"
    tip.parent_vertices = [1, 0, 0]
    tip.hide_render = True
    tip.hide_set(True)
    tip["blinder_softbody_proxy"] = True
    pose = arm.pose.bones[bone_name]
    for constraint in list(pose.constraints):
        if constraint.name.startswith("Softbody"):
            pose.constraints.remove(constraint)
    constraint = pose.constraints.new("STRETCH_TO")
    constraint.name = "SoftbodySpring"
    constraint.target = tip
    constraint.volume = "NO_VOLUME"
    blinder.context.view_layer.update()


def _mesh_softbody(obj, pull, push, mass, frames):
    for mod in list(obj.modifiers):
        if mod.type == "SOFT_BODY":
            obj.modifiers.remove(mod)
    mod = obj.modifiers.new("Softbody", "SOFT_BODY")
    settings = mod.settings
    settings.use_goal = True
    settings.vertex_group_goal = "softbody_goal"
    settings.goal_min = 0.0
    settings.goal_max = 1.0
    settings.goal_default = 0.35
    settings.pull = pull
    settings.push = push
    settings.mass = mass
    settings.use_edges = True
    mod.point_cache.frame_start = 1
    mod.point_cache.frame_end = frames
    return obj


def _mesh_points(obj) -> np.ndarray:
    import blinder

    deps = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(deps)
    matrix = np.array(evaluated.matrix_world, dtype=np.float64)
    local = np.array([vert.co[:] for vert in evaluated.data.vertices], dtype=np.float64)
    if local.size == 0:
        return np.zeros((0, 3))
    homo = np.concatenate([local, np.ones((len(local), 1))], axis=1)
    return (homo @ matrix.T)[:, :3]


def _export_character(path: Path, mesh, arm) -> None:
    import blinder

    view = blinder.context.view_layer
    for item in view.objects:
        item.select_set(False)
    mesh.select_set(True)
    arm.select_set(True)
    view.objects.active = arm
    blinder.ops.export_scene.gltf(
        filepath=str(path),
        export_format="GLB",
        export_extras=True,
        export_skins=True,
        use_selection=True,
    )


def _spring_metadata(arm, jiggle, preset, goals) -> dict:
    pull, push, mass = _PRESET_SPRING[preset]
    springs = []
    for name in jiggle:
        bone = arm.data.bones[name]
        springs.append(
            {
                "bone": name,
                "parent": bone.parent.name if bone.parent else None,
                "stiffness": pull,
                "drag": push,
                "mass": mass,
                "hit_radius": 0.03,
            }
        )
    return {
        "version": 1,
        "preset": preset,
        "armature": arm.name,
        "goal_mean": float(np.mean(goals)) if len(goals) else 1.0,
        "springs": springs,
        "engines": {
            "vrm": "VRMC_springBone",
            "unreal": "AnimDynamics",
            "unity": "SpringBone",
            "godot": "SpringBoneSimulator3D",
        },
    }


def _joint_lock_min(obj, arm, nearest, goals) -> float:
    locked = [float(goals[index]) for index, name in enumerate(nearest) if name in _HINGES]
    if not locked:
        group = obj.vertex_groups.get("softbody_goal")
        if group is None:
            return 1.0
        values = []
        for vert in obj.data.vertices:
            try:
                values.append(group.weight(vert.index))
            except RuntimeError:
                continue
        return min(values) if values else 1.0
    _ = arm
    return min(locked)


def _weight_stats(obj, arm) -> dict:
    bone_names = {bone.name for bone in arm.data.bones}
    sum_error = 0.0
    influences_max = 0
    for vert in obj.data.vertices:
        row = []
        for item in vert.groups:
            name = obj.vertex_groups[item.group].name
            if name in bone_names and item.weight > 1e-8:
                row.append(float(item.weight))
        influences_max = max(influences_max, len(row))
        total = sum(row)
        sum_error = max(sum_error, abs(total - 1.0) if row else 1.0)
    return {"sum_error": sum_error, "influences_max": influences_max}


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value
