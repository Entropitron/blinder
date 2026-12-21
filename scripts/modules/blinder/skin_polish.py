# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Polish skin weights and add bend correctives.

Extreme joint bends are posed, then the skinned mesh is checked for volume
loss, pinching, and close self-contacts. Noisy weights near those joints are
smoothed with a localized Laplacian pass. A pose-space corrective shape is
stored for each bent joint and keyed from rest to the tested bend so glTF and
USD exports carry the morph and its curve.
"""

from __future__ import annotations

import math

import numpy as np

_JOINT_MARKERS = (
    "shoulder",
    "elbow",
    "hip",
    "knee",
    "spine",
    "neck",
    "thigh",
    "shin",
    "upper_arm",
    "forearm",
    "stifle",
)


def polish(
    mesh: str,
    armature: str,
    *,
    joints: list | None = None,
    bend_deg: float = 90.0,
    smooth_iterations: int = 6,
    smooth_factor: float = 0.55,
) -> dict:
    """Smooth noisy joint weights and bake volume-preserving bend correctives."""
    import blinder

    mesh_obj = _mesh(mesh)
    arm = _armature(armature)
    bend_deg = float(bend_deg)
    if not math.isfinite(bend_deg) or bend_deg <= 0.0 or bend_deg > 150.0:
        raise ValueError("bend_deg must be in (0, 150]")
    if isinstance(smooth_iterations, bool) or not isinstance(smooth_iterations, int) or smooth_iterations < 0:
        raise ValueError("smooth_iterations must be an integer >= 0")
    smooth_factor = float(smooth_factor)
    if not math.isfinite(smooth_factor) or smooth_factor < 0.0 or smooth_factor > 1.0:
        raise ValueError("smooth_factor must be between 0 and 1")
    _ensure_skin(mesh_obj, arm)
    chosen = _joints(arm, joints)
    if not chosen:
        raise ValueError(f"{arm.name!r} has no bend joints to polish")

    _reset_pose(arm)
    rest = _evaluated(mesh_obj)
    rest_volume = _volume(mesh_obj, rest)
    before = []
    for name in chosen:
        before.append(_stress(mesh_obj, arm, name, bend_deg, rest, rest_volume))
    _reset_pose(arm)

    bone_names = [bone.name for bone in arm.data.bones if bone.use_deform]
    weights = _read_weights(mesh_obj, bone_names)
    neighbors = _neighbors(mesh_obj)
    smoothed = 0
    for sample in before:
        if sample["pinch"] <= 0.02 and sample["volume_loss"] <= 0.02 and sample["contacts"] == 0:
            continue
        mask = _joint_mask(mesh_obj, arm, sample["joint"], rest)
        if not np.any(mask):
            continue
        weights = _laplacian(weights, neighbors, mask, smooth_iterations, smooth_factor)
        smoothed += int(mask.sum())
    _write_weights(mesh_obj, bone_names, weights)

    shapes = []
    after = []
    for name in chosen:
        shape = _corrective(mesh_obj, arm, name, bend_deg)
        shapes.append(shape)
        _reset_pose(arm)
        after.append(_stress(mesh_obj, arm, name, bend_deg, rest, rest_volume, shape=shape))
    _reset_pose(arm)
    _key_correctives(mesh_obj, arm, chosen, shapes, bend_deg)

    return {
        "ok": True,
        "mesh": mesh_obj.name,
        "armature": arm.name,
        "joints": chosen,
        "bend_deg": bend_deg,
        "smoothed_vertices": smoothed,
        "shapes": shapes,
        "before": before,
        "after": after,
        "pinch_before": float(max(item["pinch"] for item in before)),
        "pinch_after": float(max(item["pinch"] for item in after)),
        "volume_loss_before": float(max(item["volume_loss"] for item in before)),
        "volume_loss_after": float(max(item["volume_loss"] for item in after)),
    }


def _mesh(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("mesh must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")
    return obj


def _armature(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("armature must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        raise ValueError(f"armature {name!r} was not found")
    return obj


def _ensure_skin(mesh_obj, arm) -> None:
    if not any(mod.type == "ARMATURE" and mod.object == arm for mod in mesh_obj.modifiers):
        raise ValueError(f"{mesh_obj.name!r} is not skinned to {arm.name!r}")
    if not mesh_obj.vertex_groups:
        raise ValueError(f"{mesh_obj.name!r} has no skin weights")


def _joints(arm, joints) -> list[str]:
    if joints is not None:
        if not isinstance(joints, list) or not joints:
            raise ValueError("joints must be a nonempty list of bone names")
        names = []
        for name in joints:
            if not isinstance(name, str) or name not in arm.pose.bones:
                raise ValueError(f"joint {name!r} is not on {arm.name}")
            names.append(name)
        return names
    found = []
    for bone in arm.data.bones:
        lowered = bone.name.lower()
        if any(marker in lowered for marker in _JOINT_MARKERS) and bone.parent is not None:
            found.append(bone.name)
    if found:
        return found
    return [bone.name for bone in arm.data.bones if bone.parent is not None and bone.children]


def _reset_pose(arm) -> None:
    import blinder

    for bone in arm.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        bone.location = (0.0, 0.0, 0.0)
        bone.scale = (1.0, 1.0, 1.0)
    blinder.context.view_layer.update()


def _bend(arm, name: str, bend_deg: float) -> None:
    import blinder

    bone = arm.pose.bones[name]
    bone.rotation_mode = "XYZ"
    bone.rotation_euler = (math.radians(bend_deg), 0.0, 0.0)
    blinder.context.view_layer.update()


def _evaluated(mesh_obj) -> np.ndarray:
    import blinder

    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = mesh_obj.evaluated_get(depsgraph)
    data = evaluated.to_mesh()
    try:
        coords = np.empty((len(data.vertices), 3), dtype=np.float64)
        for index, vertex in enumerate(data.vertices):
            world = evaluated.matrix_world @ vertex.co
            coords[index] = (world.x, world.y, world.z)
        return coords
    finally:
        evaluated.to_mesh_clear()


def _volume(mesh_obj, coords: np.ndarray) -> float:
    volume = 0.0
    mesh_obj.data.calc_loop_triangles()
    for tri in mesh_obj.data.loop_triangles:
        a, b, c = (coords[index] for index in tri.vertices)
        volume += float(np.dot(a, np.cross(b, c)))
    return abs(volume) / 6.0


def _stress(mesh_obj, arm, joint: str, bend_deg: float, rest: np.ndarray, rest_volume: float, shape: str | None = None) -> dict:
    _reset_pose(arm)
    _set_shape(mesh_obj, shape, 0.0 if shape is None else 1.0)
    _bend(arm, joint, bend_deg)
    posed = _evaluated(mesh_obj)
    posed_volume = _volume(mesh_obj, posed)
    pinch = _pinch(mesh_obj, arm, joint, rest, posed)
    contacts = _contacts(mesh_obj, rest, posed)
    _set_shape(mesh_obj, shape, 0.0)
    _reset_pose(arm)
    loss = 0.0 if rest_volume <= 1e-12 else max(0.0, 1.0 - posed_volume / rest_volume)
    return {
        "joint": joint,
        "pinch": float(pinch),
        "volume_loss": float(loss),
        "contacts": int(contacts),
        "volume": float(posed_volume),
    }


def _pinch(mesh_obj, arm, joint: str, rest: np.ndarray, posed: np.ndarray) -> float:
    mask = _joint_mask(mesh_obj, arm, joint, rest)
    if not np.any(mask):
        return 0.0
    head, axis = _rest_axis(arm, joint)
    posed_head, posed_axis = _joint_axis(arm, joint)
    band = mask & (np.abs((rest - head) @ axis) <= max(float(arm.data.bones[joint].length) * 0.35, 0.04))
    if not np.any(band):
        band = mask
    rest_radius = _radii(rest[band], head, axis)
    posed_radius = _radii(posed[band], posed_head, posed_axis)
    rest_ref = float(np.percentile(rest_radius, 25))
    if rest_ref <= 1e-8:
        return 0.0
    return float(max(0.0, 1.0 - float(np.percentile(posed_radius, 25)) / rest_ref))


def _radii(points: np.ndarray, head: np.ndarray, axis: np.ndarray) -> np.ndarray:
    offset = points - head
    along = offset @ axis
    radial = offset - np.outer(along, axis)
    return np.linalg.norm(radial, axis=1)


def _contacts(mesh_obj, rest: np.ndarray, posed: np.ndarray) -> int:
    neighbors = _neighbors(mesh_obj)
    close = 0
    # Sample a bounded set so a dense mesh stays cheap.
    step = max(1, len(posed) // 80)
    for index in range(0, len(posed), step):
        delta = posed - posed[index]
        dist = np.linalg.norm(delta, axis=1)
        rest_dist = np.linalg.norm(rest - rest[index], axis=1)
        for other in np.where((dist < 0.01) & (rest_dist > 0.04))[0]:
            if int(other) == index or int(other) in neighbors[index]:
                continue
            close += 1
            break
    return close


def _joint_mask(mesh_obj, arm, joint: str, rest: np.ndarray) -> np.ndarray:
    head, _axis = _rest_axis(arm, joint)
    bone = arm.data.bones[joint]
    radius = max(float(bone.length) * 0.85, 0.12)
    return np.linalg.norm(rest - head, axis=1) <= radius


def _rest_axis(arm, joint: str):
    bone = arm.data.bones[joint]
    head = arm.matrix_world @ bone.head_local
    tail = arm.matrix_world @ bone.tail_local
    axis = np.array([tail.x - head.x, tail.y - head.y, tail.z - head.z], dtype=np.float64)
    length = float(np.linalg.norm(axis))
    if length < 1e-8:
        axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        axis = axis / length
    return np.array([head.x, head.y, head.z], dtype=np.float64), axis


def _joint_axis(arm, joint: str):
    bone = arm.pose.bones[joint]
    head = arm.matrix_world @ bone.head
    tail = arm.matrix_world @ bone.tail
    axis = np.array([tail.x - head.x, tail.y - head.y, tail.z - head.z], dtype=np.float64)
    length = float(np.linalg.norm(axis))
    if length < 1e-8:
        axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        axis = axis / length
    return np.array([head.x, head.y, head.z], dtype=np.float64), axis


def _neighbors(mesh_obj) -> list[set[int]]:
    neighbors = [set() for _ in mesh_obj.data.vertices]
    for edge in mesh_obj.data.edges:
        a, b = edge.vertices
        neighbors[a].add(b)
        neighbors[b].add(a)
    return neighbors


def _read_weights(mesh_obj, bone_names: list[str]) -> np.ndarray:
    columns = {name: index for index, name in enumerate(bone_names)}
    groups = {group.index: group.name for group in mesh_obj.vertex_groups}
    weights = np.zeros((len(mesh_obj.data.vertices), len(bone_names)), dtype=np.float64)
    for vertex in mesh_obj.data.vertices:
        for assignment in vertex.groups:
            name = groups.get(assignment.group)
            if name in columns:
                weights[vertex.index, columns[name]] = float(assignment.weight)
    return weights


def _write_weights(mesh_obj, bone_names: list[str], weights: np.ndarray) -> None:
    groups = []
    for name in bone_names:
        group = mesh_obj.vertex_groups.get(name)
        if group is None:
            group = mesh_obj.vertex_groups.new(name=name)
        groups.append(group)
    for vertex_index, row in enumerate(weights):
        order = np.argsort(row)[::-1]
        kept = []
        for column in order[:4]:
            if row[column] > 1e-5:
                kept.append((int(column), float(row[column])))
        total = sum(weight for _column, weight in kept) or 1.0
        kept_columns = {column for column, _weight in kept}
        for column, group in enumerate(groups):
            if column in kept_columns:
                weight = next(value for index, value in kept if index == column) / total
                group.add([vertex_index], weight, "REPLACE")
            else:
                group.add([vertex_index], 0.0, "REPLACE")


def _laplacian(weights, neighbors, mask, iterations: int, factor: float) -> np.ndarray:
    current = weights.copy()
    if iterations <= 0 or factor <= 0.0:
        return current
    for _ in range(iterations):
        updated = current.copy()
        for index, linked in enumerate(neighbors):
            if not mask[index] or not linked:
                continue
            average = np.mean(current[list(linked)], axis=0)
            updated[index] = (1.0 - factor) * current[index] + factor * average
        row_sum = updated.sum(axis=1, keepdims=True)
        row_sum[row_sum < 1e-12] = 1.0
        current = updated / row_sum
    return current


def _corrective(mesh_obj, arm, joint: str, bend_deg: float) -> str:
    import blinder

    _reset_pose(arm)
    basis = _basis_coords(mesh_obj)
    rest_world = _evaluated(mesh_obj)
    _bend(arm, joint, bend_deg)
    posed = _evaluated(mesh_obj)
    head, axis = _joint_axis(arm, joint)
    rest_head, rest_axis = _rest_axis(arm, joint)
    mask = _joint_mask(mesh_obj, arm, joint, rest_world)
    desired = posed.copy()
    rest_radius = _radii(rest_world, rest_head, rest_axis)
    posed_radius = _radii(posed, head, axis)
    for index in np.where(mask)[0]:
        if posed_radius[index] >= rest_radius[index] * 0.98:
            continue
        offset = posed[index] - head
        along = float(np.dot(offset, axis))
        radial = offset - axis * along
        length = float(np.linalg.norm(radial))
        if length < 1e-8:
            continue
        target = float(rest_radius[index])
        desired[index] = head + axis * along + radial * (target / length)
    corrected = _unskin(mesh_obj, arm, basis, posed, desired)
    name = f"correct_{joint}"
    if mesh_obj.data.shape_keys is None:
        mesh_obj.shape_key_add(name="Basis", from_mix=False)
    existing = mesh_obj.data.shape_keys.key_blocks.get(name)
    if existing is not None:
        mesh_obj.shape_key_remove(existing)
    key = mesh_obj.shape_key_add(name=name, from_mix=False)
    inverse = mesh_obj.matrix_world.inverted()
    for index, point in enumerate(corrected):
        local = inverse @ _vector(point)
        key.data[index].co = local
    key.value = 0.0
    _reset_pose(arm)
    return name


def _vector(point):
    from mathutils import Vector

    return Vector((float(point[0]), float(point[1]), float(point[2])))


def _basis_coords(mesh_obj) -> np.ndarray:
    coords = np.empty((len(mesh_obj.data.vertices), 3), dtype=np.float64)
    for index, vertex in enumerate(mesh_obj.data.vertices):
        world = mesh_obj.matrix_world @ vertex.co
        coords[index] = (world.x, world.y, world.z)
    return coords


def _unskin(mesh_obj, arm, basis: np.ndarray, posed: np.ndarray, desired: np.ndarray) -> np.ndarray:
    """Map a posed correction back to rest space through the blended bone matrices."""
    bone_names = [bone.name for bone in arm.data.bones if bone.use_deform]
    weights = _read_weights(mesh_obj, bone_names)
    matrices = []
    for name in bone_names:
        bone = arm.pose.bones[name]
        rest = arm.data.bones[name].matrix_local
        pose = bone.matrix
        deform = arm.matrix_world @ pose @ rest.inverted() @ arm.matrix_world.inverted()
        matrices.append(np.array(deform, dtype=np.float64))
    corrected = basis.copy()
    for index in range(len(basis)):
        if float(np.linalg.norm(desired[index] - posed[index])) < 1e-6:
            continue
        blend = np.zeros((4, 4), dtype=np.float64)
        for column, weight in enumerate(weights[index]):
            if weight > 1e-6:
                blend += matrices[column] * weight
        if abs(float(np.linalg.det(blend))) < 1e-10:
            continue
        target = np.ones(4, dtype=np.float64)
        target[:3] = desired[index]
        rest = np.linalg.inv(blend) @ target
        corrected[index] = rest[:3]
    return corrected


def _set_shape(mesh_obj, name: str | None, value: float) -> None:
    if not name or mesh_obj.data.shape_keys is None:
        return
    block = mesh_obj.data.shape_keys.key_blocks.get(name)
    if block is not None:
        block.value = float(value)


def _key_correctives(mesh_obj, arm, joints, shapes, bend_deg: float) -> None:
    import blinder

    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = 3
    if arm.animation_data is None:
        arm.animation_data_create()
    if arm.animation_data.action is None:
        arm.animation_data.action = blinder.data.actions.new(f"{arm.name}_skin_polish")
    if mesh_obj.data.shape_keys.animation_data is None:
        mesh_obj.data.shape_keys.animation_data_create()
    if mesh_obj.data.shape_keys.animation_data.action is None:
        mesh_obj.data.shape_keys.animation_data.action = blinder.data.actions.new(f"{mesh_obj.name}_correctives")
    for frame, amount in ((1, 0.0), (2, 1.0), (3, 0.0)):
        _reset_pose(arm)
        for joint, shape in zip(joints, shapes):
            bone = arm.pose.bones[joint]
            bone.rotation_mode = "XYZ"
            bone.rotation_euler = (math.radians(bend_deg) * amount, 0.0, 0.0)
            bone.keyframe_insert("rotation_euler", frame=frame)
            block = mesh_obj.data.shape_keys.key_blocks[shape]
            block.value = amount
            block.keyframe_insert("value", frame=frame)
    _reset_pose(arm)
    for shape in shapes:
        mesh_obj.data.shape_keys.key_blocks[shape].value = 0.0
