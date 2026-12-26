# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Live control rigs: IK chains, aim constraints, copy constraints, and pose baking.

Constraints evaluate through the depsgraph. ``bake_pose`` samples that evaluated
pose on an inclusive frame range and writes it back as pose-bone keyframes on
the armature action. With ``clear_constraints`` (the default) those keyframes
are the runtime pose: playback no longer depends on the solver.

Rotations and ``pole_angle`` are radians, matching ``set_pose``.
``pole_angle_degrees`` is the degree convenience. A pole target only bends a
chain whose rest pose is already off a straight line; a colinear rest chain
stays extended and the IK result includes a warning.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import blinder
from mathutils import Euler, Matrix, Vector

from . import animation, api

_IK_TYPE = "IK"
_AIM_TYPES = {
    "damped_track": "DAMPED_TRACK",
    "track_to": "TRACK_TO",
    "locked_track": "LOCKED_TRACK",
}
_COPY_TYPES = {
    "location": "COPY_LOCATION",
    "rotation": "COPY_ROTATION",
    "scale": "COPY_SCALE",
    "transforms": "COPY_TRANSFORMS",
}
_TRACK_AXES = frozenset(
    {
        "TRACK_X",
        "TRACK_Y",
        "TRACK_Z",
        "TRACK_NEGATIVE_X",
        "TRACK_NEGATIVE_Y",
        "TRACK_NEGATIVE_Z",
    }
)
_UP_AXES = frozenset({"UP_X", "UP_Y", "UP_Z"})
_LOCK_AXES = frozenset({"LOCK_X", "LOCK_Y", "LOCK_Z"})
_OBJECT_SPACES = frozenset({"WORLD", "LOCAL"})
_BONE_OWNER_SPACES = frozenset({"WORLD", "POSE", "LOCAL", "LOCAL_WITH_PARENT"})
_BONE_TARGET_SPACES = _BONE_OWNER_SPACES | {"LOCAL_OWNER_ORIENT"}
_ROTATION_MIX = frozenset({"REPLACE", "ADD", "BEFORE", "AFTER", "OFFSET"})
_TRANSFORM_MIX = frozenset(
    {"REPLACE", "BEFORE_FULL", "BEFORE", "BEFORE_SPLIT", "AFTER_FULL", "AFTER", "AFTER_SPLIT"}
)
_BAKE_CHANNELS = frozenset({"location", "rotation", "scale"})
_AXIS_COLUMN = {
    "TRACK_X": (0, 1.0),
    "TRACK_Y": (1, 1.0),
    "TRACK_Z": (2, 1.0),
    "TRACK_NEGATIVE_X": (0, -1.0),
    "TRACK_NEGATIVE_Y": (1, -1.0),
    "TRACK_NEGATIVE_Z": (2, -1.0),
}
_STRAIGHT_DOT = 0.999


def _as_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{label} must be a boolean")
    return value


def _as_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite")
    return number


def _as_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be an integer")
    number = float(value)
    if not math.isfinite(number) or abs(number - round(number)) > 1e-6:
        raise ValueError(f"{label} must be an integer, got {value!r}")
    return int(round(number))


def _as_unit_interval(value: Any, label: str) -> float:
    number = _as_float(value, label)
    if number < 0.0 or number > 1.0:
        raise ValueError(f"{label} must be between 0 and 1")
    return number


def _as_name(value: str | None, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise ValueError("'name' must be a non-empty string")
    return value


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _round3(vec: Vector | Sequence[float], ndigits: int = 6) -> list[float]:
    return [round(float(vec[0]), ndigits), round(float(vec[1]), ndigits), round(float(vec[2]), ndigits)]


def _scene() -> blinder.types.Scene:
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    return scene


def _view_layer() -> blinder.types.ViewLayer:
    view_layer = blinder.context.view_layer
    if view_layer is None:
        raise RuntimeError("No active view layer available")
    return view_layer


def _armature(target: api.ObjectRef) -> blinder.types.Object:
    obj = api.get_object(target)
    if obj.type != "ARMATURE" or obj.pose is None:
        raise TypeError(f"Object {obj.name!r} is type {obj.type!r}, expected 'ARMATURE'")
    return obj


def _pose_bone(arm: blinder.types.Object, bone: str) -> blinder.types.PoseBone:
    name = _require_text(bone, "'bone'")
    pose_bone = arm.pose.bones.get(name)
    if pose_bone is None:
        raise KeyError(f"Armature {arm.name!r} has no pose bone {name!r}")
    return pose_bone


def _constraint_host(
    owner: api.ObjectRef,
    bone: str | None,
) -> tuple[blinder.types.Object, blinder.types.PoseBone | None, Any]:
    obj = api.get_object(owner)
    if bone is None:
        return obj, None, obj.constraints
    arm = _armature(obj)
    pose_bone = _pose_bone(arm, bone)
    return arm, pose_bone, pose_bone.constraints


def _replace_named(constraints: Any, name: str) -> None:
    existing = constraints.get(name)
    if existing is not None:
        constraints.remove(existing)


def _set_subtarget(constraint: blinder.types.Constraint, subtarget: str | None, label: str) -> str:
    if subtarget is None:
        text = ""
    else:
        text = _require_text(subtarget, label)
    if hasattr(constraint, "subtarget"):
        constraint.subtarget = text
    elif text:
        raise ValueError(f"{label} is not supported on this constraint")
    return text


def _chain_bones(arm: blinder.types.Object, tip: str, chain_count: int, *, use_tail: bool) -> list[str]:
    bone = arm.data.bones.get(tip)
    if bone is None:
        raise KeyError(f"Armature {arm.name!r} has no bone {tip!r}")
    if not use_tail:
        if bone.parent is None:
            raise ValueError(f"Bone {tip!r} has no parent, so use_tail False has no chain")
        bone = bone.parent
    names: list[str] = []
    limit = chain_count if chain_count else 10**6
    while bone is not None and len(names) < limit:
        names.append(bone.name)
        bone = bone.parent
    if chain_count and len(names) < chain_count:
        raise ValueError(
            f"Bone {tip!r} chain has {len(names)} bone(s), shorter than chain_count {chain_count}"
        )
    names.reverse()
    return names


def _rest_is_straight(arm: blinder.types.Object, names: list[str]) -> bool:
    directions: list[Vector] = []
    for name in names:
        bone = arm.data.bones[name]
        direction = Vector(bone.tail_local) - Vector(bone.head_local)
        if direction.length <= 1e-8:
            continue
        directions.append(direction.normalized())
    if len(directions) < 2:
        return True
    base = directions[0]
    return all(abs(float(base.dot(direction))) >= _STRAIGHT_DOT for direction in directions[1:])


def _reject_cycle(arm: blinder.types.Object, chain: list[str], target: blinder.types.Object, subtarget: str, label: str) -> None:
    if target != arm:
        return
    if not subtarget:
        raise ValueError(f"{label} cannot be {arm.name!r} without a subtarget outside the IK chain")
    if subtarget in chain:
        raise ValueError(f"{label} subtarget {subtarget!r} is inside the IK chain")


def _axis_letter(token: str) -> str:
    return token.rsplit("_", 1)[-1]


def _enum_attr(value: Any, allowed: frozenset[str], label: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{label} must be one of {sorted(allowed)}, got {value!r}")
    return value


def _optional_enum(value: Any, allowed: frozenset[str], label: str, kind: str, applies_to: str) -> str | None:
    if value is None:
        return None
    if kind != applies_to:
        raise ValueError(f"{label} applies to kind {applies_to!r}, not {kind!r}")
    return _enum_attr(value, allowed, label)


def _world_matrix(obj: blinder.types.Object, pose_bone: blinder.types.PoseBone | None) -> Matrix:
    if pose_bone is None:
        return obj.matrix_world.copy()
    return obj.matrix_world @ pose_bone.matrix


def _evaluated_transform(obj: blinder.types.Object, pose_bone: blinder.types.PoseBone | None) -> dict[str, Any]:
    api.sync()
    matrix = _world_matrix(obj, pose_bone)
    euler = matrix.to_euler("XYZ")
    payload: dict[str, Any] = {
        "world_location": _round3(matrix.to_translation()),
        "world_euler": _round3(euler),
        "world_scale": _round3(matrix.to_scale()),
    }
    if pose_bone is not None:
        world = obj.matrix_world
        payload["world_head"] = _round3(world @ Vector(pose_bone.head))
        payload["world_tail"] = _round3(world @ Vector(pose_bone.tail))
    return payload


def _aim_axis(obj: blinder.types.Object, pose_bone: blinder.types.PoseBone | None, track_axis: str) -> list[float]:
    column, sign = _AXIS_COLUMN[track_axis]
    matrix = _world_matrix(obj, pose_bone).to_3x3()
    axis = Vector(matrix.col[column]) * sign
    if axis.length <= 1e-8:
        return [0.0, 0.0, 0.0]
    return _round3(axis.normalized())


def _target_name(constraint: blinder.types.Constraint) -> str | None:
    target = getattr(constraint, "target", None)
    if target is None:
        return None
    return str(target.name)


def _describe_constraint(constraint: blinder.types.Constraint) -> dict[str, Any]:
    record: dict[str, Any] = {
        "name": str(constraint.name),
        "type": str(constraint.type),
        "influence": round(float(constraint.influence), 6),
        "mute": bool(constraint.mute),
    }
    target_name = _target_name(constraint)
    if target_name is not None or hasattr(constraint, "target"):
        record["target"] = target_name
    subtarget = getattr(constraint, "subtarget", None)
    if isinstance(subtarget, str):
        record["subtarget"] = subtarget
    if constraint.type == "IK":
        pole = getattr(constraint, "pole_target", None)
        record.update(
            {
                "chain_count": int(constraint.chain_count),
                "pole_target": None if pole is None else str(pole.name),
                "pole_subtarget": str(getattr(constraint, "pole_subtarget", "") or ""),
                "pole_angle": round(float(constraint.pole_angle), 6),
                "pole_angle_degrees": round(math.degrees(float(constraint.pole_angle)), 6),
                "use_tail": bool(constraint.use_tail),
                "use_stretch": bool(constraint.use_stretch),
                "use_location": bool(constraint.use_location),
                "use_rotation": bool(constraint.use_rotation),
                "iterations": int(constraint.iterations),
            }
        )
    elif constraint.type in {"DAMPED_TRACK", "TRACK_TO", "LOCKED_TRACK"}:
        record["track_axis"] = str(constraint.track_axis)
        if constraint.type == "TRACK_TO":
            record["up_axis"] = str(constraint.up_axis)
            record["use_target_z"] = bool(constraint.use_target_z)
        elif constraint.type == "LOCKED_TRACK":
            record["lock_axis"] = str(constraint.lock_axis)
    elif constraint.type in {"COPY_LOCATION", "COPY_ROTATION", "COPY_SCALE"}:
        record["axes"] = [axis for axis in ("x", "y", "z") if getattr(constraint, f"use_{axis}")]
        if constraint.type != "COPY_SCALE":
            record["invert"] = [axis for axis in ("x", "y", "z") if getattr(constraint, f"invert_{axis}")]
        record["use_offset"] = bool(getattr(constraint, "use_offset", False))
        if hasattr(constraint, "mix_mode"):
            record["mix_mode"] = str(constraint.mix_mode)
        record["owner_space"] = str(constraint.owner_space)
        record["target_space"] = str(constraint.target_space)
    elif constraint.type == "COPY_TRANSFORMS":
        record["mix_mode"] = str(constraint.mix_mode)
        record["owner_space"] = str(constraint.owner_space)
        record["target_space"] = str(constraint.target_space)
        record["remove_target_shear"] = bool(constraint.remove_target_shear)
    return record


def _describe_owner(
    obj: blinder.types.Object,
    pose_bone: blinder.types.PoseBone | None,
    constraint: blinder.types.Constraint,
    *,
    warnings: list[str] | None = None,
    chain: list[str] | None = None,
    track_axis: str | None = None,
) -> dict[str, Any]:
    record = _describe_constraint(constraint)
    record["owner"] = obj.name
    record["bone"] = None if pose_bone is None else pose_bone.name
    # Sync inside the evaluated read so aim_axis sees the solved matrix.
    record["evaluated"] = _evaluated_transform(obj, pose_bone)
    if track_axis is not None:
        record["evaluated"]["aim_axis"] = _aim_axis(obj, pose_bone, track_axis)
    if chain is not None:
        record["chain"] = list(chain)
    record["warnings"] = list(warnings or [])
    return record


def _space_for(owner_is_bone: bool, target_is_bone: bool, owner_space: str, target_space: str) -> tuple[str, str]:
    owner_allowed = _BONE_OWNER_SPACES if owner_is_bone else _OBJECT_SPACES
    target_allowed = _BONE_TARGET_SPACES if target_is_bone else _OBJECT_SPACES
    return (
        _enum_attr(owner_space, owner_allowed, "'owner_space'"),
        _enum_attr(target_space, target_allowed, "'target_space'"),
    )


def _validate_copy_axes(kind: str, axes: Sequence[str] | None, invert: Sequence[str] | None) -> tuple[set[str], set[str]]:
    if kind == "transforms":
        if axes is not None or invert is not None:
            raise ValueError("kind 'transforms' does not take 'axes' or 'invert'")
        return set(), set()
    if invert is not None and kind == "scale":
        raise ValueError("kind 'scale' does not take 'invert'")
    selected = {"x", "y", "z"} if axes is None else _axis_set(axes, "'axes'")
    inverted = set() if invert is None else _axis_set(invert, "'invert'")
    if not selected:
        raise ValueError("'axes' must include at least one of 'x', 'y', or 'z'")
    return selected, inverted


def _apply_copy_axes(
    constraint: blinder.types.Constraint,
    kind: str,
    selected: set[str],
    inverted: set[str],
) -> None:
    if kind == "transforms":
        return
    for axis in ("x", "y", "z"):
        setattr(constraint, f"use_{axis}", axis in selected)
        if kind != "scale":
            setattr(constraint, f"invert_{axis}", axis in inverted)


def _axis_set(values: Sequence[str], label: str) -> set[str]:
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)):
        raise TypeError(f"{label} must be a list of axes")
    axes: set[str] = set()
    for item in values:
        if not isinstance(item, str) or item.lower() not in {"x", "y", "z"}:
            raise ValueError(f"{label} entries must be 'x', 'y', or 'z', got {item!r}")
        axes.add(item.lower())
    return axes


def list_controls(owner: api.ObjectRef, *, bone: str | None = None) -> dict[str, Any]:
    """Return object and pose-bone constraints for one owner.

    Omit ``bone`` to list every pose bone on an armature plus the object
    constraints. Pass ``bone`` to list that pose bone only.
    """
    if bone is None:
        obj = api.get_object(owner)
        pose_bones: list[blinder.types.PoseBone] = []
        if obj.type == "ARMATURE" and obj.pose is not None:
            pose_bones = list(obj.pose.bones)
        hosts = [(None, obj.constraints)] + [(pose_bone, pose_bone.constraints) for pose_bone in pose_bones]
    else:
        obj, pose_bone, constraints = _constraint_host(owner, bone)
        hosts = [(pose_bone, constraints)]
    api.sync()
    bones: list[dict[str, Any]] = []
    object_constraints: list[dict[str, Any]] = []
    for pose_bone, constraints in hosts:
        described = [_describe_constraint(constraint) for constraint in constraints]
        if pose_bone is None:
            object_constraints = described
        else:
            bones.append({"name": pose_bone.name, "constraints": described})
    bones.sort(key=lambda item: item["name"])
    return {"owner": obj.name, "object_constraints": object_constraints, "bones": bones}


def add_ik(
    armature: api.ObjectRef,
    bone: str,
    target: api.ObjectRef,
    *,
    chain_count: int = 2,
    pole_target: api.ObjectRef | None = None,
    pole_angle: float | None = None,
    pole_angle_degrees: float | None = None,
    subtarget: str | None = None,
    pole_subtarget: str | None = None,
    use_tail: bool = True,
    use_stretch: bool = False,
    use_location: bool = True,
    use_rotation: bool = False,
    influence: float = 1.0,
    iterations: int = 500,
    name: str | None = None,
) -> dict[str, Any]:
    """Add an IK constraint on ``bone`` and evaluate the chain.

    ``chain_count`` is the number of bones in the chain, including the tip when
    ``use_tail`` is true. ``0`` uses every parent up to the root. ``pole_angle``
    is radians. A pole target on a straight rest chain does not create a bend.
    """
    arm = _armature(armature)
    pose_bone = _pose_bone(arm, bone)
    target_obj = api.get_object(target)
    if pole_angle is not None and pole_angle_degrees is not None:
        raise ValueError("pass 'pole_angle' or 'pole_angle_degrees', not both")
    if pole_angle_degrees is not None:
        angle = math.radians(_as_float(pole_angle_degrees, "'pole_angle_degrees'"))
    elif pole_angle is not None:
        angle = _as_float(pole_angle, "'pole_angle'")
    else:
        angle = 0.0
    if angle < -math.pi or angle > math.pi:
        raise ValueError("'pole_angle' must be between -pi and pi radians")
    count = _as_int(chain_count, "'chain_count'")
    if count < 0 or count > 255:
        raise ValueError("'chain_count' must be from 0 to 255")
    tail = _as_bool(use_tail, "'use_tail'")
    stretch = _as_bool(use_stretch, "'use_stretch'")
    location = _as_bool(use_location, "'use_location'")
    rotation = _as_bool(use_rotation, "'use_rotation'")
    if not location and not rotation:
        raise ValueError("IK requires 'use_location' or 'use_rotation'")
    weight = _as_unit_interval(influence, "'influence'")
    solver_iterations = _as_int(iterations, "'iterations'")
    if solver_iterations < 0 or solver_iterations > 10000:
        raise ValueError("'iterations' must be from 0 to 10000")
    constraint_name = _as_name(name, "BlinderIK")
    chain = _chain_bones(arm, pose_bone.name, count, use_tail=tail)
    subtarget_name = "" if subtarget is None else _require_text(subtarget, "'subtarget'")
    _reject_cycle(arm, chain, target_obj, subtarget_name, "IK target")
    pole_obj = None if pole_target is None else api.get_object(pole_target)
    pole_sub = "" if pole_subtarget is None else _require_text(pole_subtarget, "'pole_subtarget'")
    if pole_sub and pole_obj is None:
        raise ValueError("'pole_subtarget' requires 'pole_target'")
    if pole_obj is not None:
        _reject_cycle(arm, chain, pole_obj, pole_sub, "IK pole target")

    warnings: list[str] = []
    if pole_obj is not None and _rest_is_straight(arm, chain):
        warnings.append(
            "rest chain is straight; a pole target keeps the chain extended until the rest pose has a bend"
        )

    _replace_named(pose_bone.constraints, constraint_name)
    constraint = pose_bone.constraints.new(_IK_TYPE)
    constraint.name = constraint_name
    constraint.target = target_obj
    constraint.subtarget = subtarget_name
    constraint.chain_count = count
    constraint.use_tail = tail
    constraint.use_stretch = stretch
    constraint.use_location = location
    constraint.use_rotation = rotation
    constraint.influence = weight
    constraint.iterations = solver_iterations
    if pole_obj is not None:
        constraint.pole_target = pole_obj
        constraint.pole_subtarget = pole_sub
        constraint.pole_angle = angle
    elif angle != 0.0:
        constraint.pole_angle = angle
    return _describe_owner(arm, pose_bone, constraint, warnings=warnings, chain=chain)


def add_aim(
    owner: api.ObjectRef,
    target: api.ObjectRef,
    *,
    bone: str | None = None,
    kind: str = "damped_track",
    track_axis: str = "TRACK_Y",
    up_axis: str | None = None,
    lock_axis: str | None = None,
    use_target_z: bool | None = None,
    subtarget: str | None = None,
    head_tail: float = 0.0,
    influence: float = 1.0,
    name: str | None = None,
) -> dict[str, Any]:
    """Aim a bone or object at ``target``.

    ``kind`` is ``damped_track`` (shortest rotation), ``track_to`` (track axis
    plus an up axis), or ``locked_track``. ``track_axis`` uses Blender names
    such as ``TRACK_Y`` and ``TRACK_NEGATIVE_Z``. Bone length follows local Y,
    so ``TRACK_Y`` aims the tail at the target.
    """
    if kind not in _AIM_TYPES:
        raise ValueError(f"'kind' must be one of {sorted(_AIM_TYPES)}, got {kind!r}")
    axis = _enum_attr(track_axis, _TRACK_AXES, "'track_axis'")
    up = _optional_enum(up_axis, _UP_AXES, "'up_axis'", kind, "track_to")
    lock = _optional_enum(lock_axis, _LOCK_AXES, "'lock_axis'", kind, "locked_track")
    if use_target_z is not None and kind != "track_to":
        raise ValueError(f"'use_target_z' applies to kind 'track_to', not {kind!r}")
    if kind == "track_to":
        chosen_up = "UP_Z" if up is None else up
        if _axis_letter(axis) == _axis_letter(chosen_up):
            raise ValueError("'track_axis' and 'up_axis' must use different axes")
    else:
        chosen_up = None
    head = _as_unit_interval(head_tail, "'head_tail'")
    weight = _as_unit_interval(influence, "'influence'")
    obj, pose_bone, constraints = _constraint_host(owner, bone)
    target_obj = api.get_object(target)
    constraint_name = _as_name(name, "BlinderAim")
    _replace_named(constraints, constraint_name)
    constraint = constraints.new(_AIM_TYPES[kind])
    constraint.name = constraint_name
    constraint.target = target_obj
    _set_subtarget(constraint, subtarget, "'subtarget'")
    constraint.track_axis = axis
    constraint.influence = weight
    if hasattr(constraint, "head_tail"):
        constraint.head_tail = head
    elif head != 0.0:
        raise ValueError("'head_tail' is not supported on this aim constraint")
    if kind == "track_to":
        constraint.up_axis = chosen_up
        if use_target_z is not None:
            constraint.use_target_z = _as_bool(use_target_z, "'use_target_z'")
    elif kind == "locked_track":
        constraint.lock_axis = "LOCK_Z" if lock is None else lock
    return _describe_owner(obj, pose_bone, constraint, track_axis=axis)


def add_copy(
    owner: api.ObjectRef,
    target: api.ObjectRef,
    *,
    kind: str = "transforms",
    bone: str | None = None,
    subtarget: str | None = None,
    axes: Sequence[str] | None = None,
    invert: Sequence[str] | None = None,
    use_offset: bool = False,
    mix_mode: str | None = None,
    owner_space: str = "WORLD",
    target_space: str = "WORLD",
    head_tail: float = 0.0,
    influence: float = 1.0,
    remove_target_shear: bool = False,
    name: str | None = None,
) -> dict[str, Any]:
    """Copy location, rotation, scale, or the full transform from ``target``.

    ``axes`` and ``invert`` are subsets of ``x``, ``y``, and ``z``. Omit
    ``axes`` to copy every axis. ``owner_space`` and ``target_space`` are
    ``WORLD`` or ``LOCAL`` on objects, and also ``POSE`` or ``LOCAL_WITH_PARENT``
    on bones. A bone target (``subtarget`` set) accepts ``LOCAL_OWNER_ORIENT``.
    """
    if kind not in _COPY_TYPES:
        raise ValueError(f"'kind' must be one of {sorted(_COPY_TYPES)}, got {kind!r}")
    offset = _as_bool(use_offset, "'use_offset'")
    shear = _as_bool(remove_target_shear, "'remove_target_shear'")
    head = _as_unit_interval(head_tail, "'head_tail'")
    weight = _as_unit_interval(influence, "'influence'")
    if kind == "location" and mix_mode is not None:
        raise ValueError("kind 'location' does not take 'mix_mode'; use 'use_offset'")
    if kind == "scale" and mix_mode is not None:
        raise ValueError("kind 'scale' does not take 'mix_mode'; use 'use_offset'")
    if kind == "transforms" and offset:
        raise ValueError("kind 'transforms' does not take 'use_offset'; use 'mix_mode'")
    if kind != "transforms" and shear:
        raise ValueError("'remove_target_shear' applies to kind 'transforms'")
    if head != 0.0 and kind in {"rotation", "scale"}:
        raise ValueError(f"'head_tail' is not supported on a {kind} copy constraint")
    if kind == "rotation" and mix_mode is not None:
        _enum_attr(mix_mode, _ROTATION_MIX, "'mix_mode'")
    if kind == "transforms" and mix_mode is not None:
        _enum_attr(mix_mode, _TRANSFORM_MIX, "'mix_mode'")
    obj, pose_bone, constraints = _constraint_host(owner, bone)
    target_obj = api.get_object(target)
    subtarget_name = "" if subtarget is None else _require_text(subtarget, "'subtarget'")
    owner_space_name, target_space_name = _space_for(
        pose_bone is not None,
        bool(subtarget_name),
        owner_space,
        target_space,
    )
    selected_axes, inverted_axes = _validate_copy_axes(kind, axes, invert)
    constraint_name = _as_name(name, f"BlinderCopy{kind.capitalize()}")
    _replace_named(constraints, constraint_name)
    constraint = constraints.new(_COPY_TYPES[kind])
    constraint.name = constraint_name
    constraint.target = target_obj
    _set_subtarget(constraint, subtarget_name or None, "'subtarget'")
    constraint.influence = weight
    constraint.owner_space = owner_space_name
    constraint.target_space = target_space_name
    if hasattr(constraint, "head_tail"):
        constraint.head_tail = head
    elif head != 0.0:
        constraints.remove(constraint)
        raise ValueError("'head_tail' is not supported on this copy constraint")
    _apply_copy_axes(constraint, kind, selected_axes, inverted_axes)
    if kind in {"location", "rotation", "scale"}:
        constraint.use_offset = offset
    if kind == "rotation" and mix_mode is not None:
        constraint.mix_mode = mix_mode
    if kind == "transforms":
        if mix_mode is not None:
            constraint.mix_mode = mix_mode
        constraint.remove_target_shear = shear
    return _describe_owner(obj, pose_bone, constraint)


def _selection_snapshot() -> tuple[list[str], str | None, str]:
    view_layer = _view_layer()
    active = view_layer.objects.active
    mode = active.mode if active is not None else "OBJECT"
    selected = [obj.name for obj in view_layer.objects if obj.select_get()]
    return selected, None if active is None else active.name, mode


def _mode_set(mode: str) -> None:
    if not blinder.ops.object.mode_set.poll():
        active = _view_layer().objects.active
        active_name = active.name if active is not None else None
        raise RuntimeError(f"object.mode_set({mode!r}) is unavailable (active={active_name!r})")
    result = blinder.ops.object.mode_set(mode=mode)
    if "FINISHED" not in result:
        raise RuntimeError(f"object.mode_set({mode!r}) failed: {sorted(result)}")


def _restore_selection(selected: list[str], active: str | None, mode: str) -> None:
    view_layer = _view_layer()
    api.sync()
    current = view_layer.objects.active
    if current is not None and getattr(current, "mode", "OBJECT") != "OBJECT":
        try:
            _mode_set("OBJECT")
        except Exception:
            pass
    for obj in list(view_layer.objects):
        try:
            if obj.select_get():
                obj.select_set(False)
        except (ReferenceError, RuntimeError):
            continue
    for name in selected:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.name not in view_layer.objects:
            continue
        try:
            obj.select_set(True)
        except (ReferenceError, RuntimeError):
            continue
    if active is None:
        view_layer.objects.active = None
        return
    active_obj = blinder.data.objects.get(active)
    if active_obj is None or active_obj.name not in view_layer.objects:
        return
    view_layer.objects.active = active_obj
    if mode != "OBJECT":
        try:
            _mode_set(mode)
        except Exception:
            pass


def _bake_frames(frame_start: int, frame_end: int, step: int) -> list[int]:
    start = _as_int(frame_start, "'frame_start'")
    end = _as_int(frame_end, "'frame_end'")
    stride = _as_int(step, "'step'")
    if stride < 1:
        raise ValueError("'step' must be a positive integer")
    if end < start:
        raise ValueError(f"'frame_end' ({end}) must be >= 'frame_start' ({start})")
    count = 1 + (end - start + stride - 1) // stride
    if count > 100000:
        raise ValueError(f"bake range has {count} frames; the limit is 100000")
    frames = list(range(start, end + 1, stride))
    if not frames or frames[-1] != end:
        frames.append(end)
    return frames


def _bake_bone_names(arm: blinder.types.Object, bones: Sequence[str] | None) -> list[str]:
    if bones is None:
        names = [pose_bone.name for pose_bone in arm.pose.bones]
    else:
        if isinstance(bones, (str, bytes)) or not isinstance(bones, (list, tuple)) or not bones:
            raise ValueError("'bones' must be a non-empty list of bone names")
        names = []
        seen: set[str] = set()
        for bone in bones:
            name = _require_text(bone, "'bones' entries")
            _pose_bone(arm, name)
            if name not in seen:
                names.append(name)
                seen.add(name)
    if not names:
        raise ValueError(f"Armature {arm.name!r} has no pose bones to bake")
    return names


def _channel_set(channels: Sequence[str]) -> set[str]:
    if isinstance(channels, (str, bytes)) or not isinstance(channels, (list, tuple)) or not channels:
        raise ValueError("'channels' must be a non-empty list")
    chosen: set[str] = set()
    for channel in channels:
        if not isinstance(channel, str) or channel not in _BAKE_CHANNELS:
            raise ValueError(f"'channels' entries must be {sorted(_BAKE_CHANNELS)}, got {channel!r}")
        chosen.add(channel)
    return chosen


def _rotation_path(pose_bone: blinder.types.PoseBone) -> str:
    mode = str(pose_bone.rotation_mode)
    if mode == "QUATERNION":
        return "rotation_quaternion"
    if mode == "AXIS_ANGLE":
        return "rotation_axis_angle"
    return "rotation_euler"


def _assign_sampled_basis(
    pose_bone: blinder.types.PoseBone,
    matrix: Matrix,
    *,
    channels: set[str],
    euler_prev: Euler | None,
    quat_prev: Any,
) -> tuple[Euler | None, Any]:
    pose_bone.matrix_basis = matrix.copy()
    next_euler = euler_prev
    next_quat = quat_prev
    if "rotation" in channels:
        mode = str(pose_bone.rotation_mode)
        if mode == "QUATERNION":
            quat = pose_bone.rotation_quaternion.copy()
            if quat_prev is not None:
                quat.make_compatible(quat_prev)
                pose_bone.rotation_quaternion = quat
            next_quat = pose_bone.rotation_quaternion.copy()
        elif mode != "AXIS_ANGLE":
            if euler_prev is not None:
                pose_bone.rotation_euler = pose_bone.matrix_basis.to_euler(mode, euler_prev)
            next_euler = pose_bone.rotation_euler.copy()
    return next_euler, next_quat


def _path_bone(data_path: str) -> tuple[str, str] | None:
    prefix = 'pose.bones["'
    if not data_path.startswith(prefix):
        return None
    end = data_path.find('"]')
    if end < 0:
        return None
    bone = data_path[len(prefix) : end]
    suffix = data_path[end + 2 :]
    if suffix.startswith("."):
        suffix = suffix[1:]
    return bone, suffix


def _apply_bake_interpolation(
    arm: blinder.types.Object,
    frames: set[int],
    suffixes: dict[str, set[str]],
    interpolation: str,
) -> int:
    count = 0
    for fcurve in animation._action_fcurves(arm):
        parsed = _path_bone(str(fcurve.data_path))
        if parsed is None:
            continue
        bone, suffix = parsed
        if suffix not in suffixes.get(bone, set()):
            continue
        changed = False
        for key in fcurve.keyframe_points:
            frame = int(round(float(key.co[0])))
            if frame not in frames:
                continue
            key.interpolation = interpolation
            changed = True
            count += 1
        if changed and hasattr(fcurve, "update"):
            fcurve.update()
    return count


def _sample_world(
    arm: blinder.types.Object,
    names: list[str],
    frames: list[int],
) -> list[dict[str, Any]]:
    scene = _scene()
    poses: list[dict[str, Any]] = []
    for frame in frames:
        scene.frame_set(frame)
        api.sync()
        world = arm.matrix_world
        bones: dict[str, Any] = {}
        for name in names:
            pose_bone = arm.pose.bones[name]
            bones[name] = {
                "world_head": _round3(world @ Vector(pose_bone.head)),
                "world_tail": _round3(world @ Vector(pose_bone.tail)),
            }
        poses.append({"frame": frame, "bones": bones})
    return poses


def bake_pose(
    armature: api.ObjectRef,
    frame_start: int,
    frame_end: int,
    *,
    bones: Sequence[str] | None = None,
    step: int = 1,
    interpolation: str = "LINEAR",
    clear_constraints: bool = True,
    channels: Sequence[str] = ("location", "rotation", "scale"),
) -> dict[str, Any]:
    """Bake the evaluated pose to explicit pose-bone keyframes.

    Every frame from ``frame_start`` through ``frame_end`` is sampled, stepping
    by ``step``. The last frame is always included. Sampling uses the
    constraint-solved pose. The visual matrix is converted into each bone's
    local basis and inserted with ``keyframe_insert`` on the armature action.

    ``clear_constraints`` removes constraints on the baked bones after the
    sample, so the keyframes play back as the runtime pose. When it is false
    the constraints stay enabled and the keyed basis is combined with them
    again during later evaluation.

    The scene frame, selection, and mode are restored.
    """
    interp = str(interpolation).upper()
    if interp not in animation._INTERPOLATIONS:
        raise ValueError(
            f"Unsupported interpolation {interpolation!r}. Expected one of {sorted(animation._INTERPOLATIONS)}"
        )
    clear = _as_bool(clear_constraints, "'clear_constraints'")
    chosen = _channel_set(channels)
    frames = _bake_frames(frame_start, frame_end, step)
    arm = _armature(armature)
    names = _bake_bone_names(arm, bones)
    scene = _scene()
    selected, active, mode = _selection_snapshot()
    previous_frame = int(scene.frame_current)
    try:
        if arm.name in _view_layer().objects:
            _view_layer().objects.active = arm
        samples: dict[int, dict[str, Matrix]] = {}
        for frame in frames:
            scene.frame_set(frame)
            api.sync()
            samples[frame] = {}
            for name in names:
                pose_bone = arm.pose.bones[name]
                samples[frame][name] = arm.convert_space(
                    pose_bone=pose_bone,
                    matrix=pose_bone.matrix.copy(),
                    from_space="POSE",
                    to_space="LOCAL",
                )
        cleared: list[dict[str, str]] = []
        muted: list[tuple[blinder.types.Constraint, bool]] = []
        for name in names:
            for constraint in arm.pose.bones[name].constraints:
                if clear:
                    cleared.append(
                        {"bone": name, "name": str(constraint.name), "type": str(constraint.type)}
                    )
                muted.append((constraint, bool(constraint.mute)))
                constraint.mute = True
        api.sync()
        suffixes: dict[str, set[str]] = {}
        euler_prev: dict[str, Euler | None] = {name: None for name in names}
        quat_prev: dict[str, Any] = {name: None for name in names}
        wrote = False
        try:
            for frame in frames:
                for name in names:
                    pose_bone = arm.pose.bones[name]
                    euler_prev[name], quat_prev[name] = _assign_sampled_basis(
                        pose_bone,
                        samples[frame][name],
                        channels=chosen,
                        euler_prev=euler_prev[name],
                        quat_prev=quat_prev[name],
                    )
                    written: set[str] = suffixes.setdefault(name, set())
                    if "location" in chosen:
                        pose_bone.keyframe_insert(data_path="location", frame=frame)
                        written.add("location")
                    if "rotation" in chosen:
                        path = _rotation_path(pose_bone)
                        pose_bone.keyframe_insert(data_path=path, frame=frame)
                        written.add(path)
                    if "scale" in chosen:
                        pose_bone.keyframe_insert(data_path="scale", frame=frame)
                        written.add("scale")
            wrote = True
        finally:
            if clear and wrote:
                for name in names:
                    pose_bone = arm.pose.bones[name]
                    for constraint in list(pose_bone.constraints):
                        pose_bone.constraints.remove(constraint)
            else:
                for constraint, was_muted in muted:
                    try:
                        constraint.mute = was_muted
                    except (ReferenceError, RuntimeError):
                        continue
        api.sync()
        keyframe_count = _apply_bake_interpolation(arm, set(frames), suffixes, interp)
        poses = _sample_world(arm, names, frames)
    finally:
        if int(scene.frame_current) != previous_frame:
            scene.frame_set(previous_frame)
        _restore_selection(selected, active, mode)
    return {
        "armature": arm.name,
        "frames": frames,
        "frame_start": frames[0],
        "frame_end": frames[-1],
        "step": _as_int(step, "'step'"),
        "bones": names,
        "channels": sorted(chosen),
        "interpolation": interp,
        "keyframe_count": keyframe_count,
        "clear_constraints": clear,
        "cleared_constraints": cleared,
        "frame_current": int(scene.frame_current),
        "poses": poses,
    }


_FOOT_BONES = {
    "l": ("foot_l", "toe_l", "foot.l", "toe.l"),
    "r": ("foot_r", "toe_r", "foot.r", "toe.r"),
}


def add_foot_roll(
    armature: api.ObjectRef,
    side: str = "l",
    *,
    roll: float = 0.0,
    toe: float = 0.0,
) -> dict[str, Any]:
    """Create foot-roll and toe-pivot controls on one side.

    ``roll`` pitches the foot around the ankle: negative is heel strike,
    positive is toe-off. ``toe`` pitches the toe bone when that bone exists.
    Angles are radians. The rest pose stays put until ``set_foot_roll``.
    """
    arm = _armature(armature)
    side_key = _side_key(side)
    foot_name, toe_name = _foot_bones(arm, side_key)
    roll_v = _as_float(roll, "'roll'")
    toe_v = _as_float(toe, "'toe'")
    arm[f"foot_roll_{side_key}"] = 0.0
    arm[f"toe_pivot_{side_key}"] = 0.0
    applied = set_foot_roll(arm, side_key, roll=roll_v, toe=toe_v)
    return {
        "armature": arm.name,
        "side": side_key,
        "foot": foot_name,
        "toe": toe_name,
        "roll": applied["roll"],
        "toe_angle": applied["toe"],
        "controls": [f"foot_roll_{side_key}", f"toe_pivot_{side_key}"],
    }


def set_foot_roll(
    armature: api.ObjectRef,
    side: str = "l",
    *,
    roll: float = 0.0,
    toe: float = 0.0,
) -> dict[str, Any]:
    """Apply foot-roll and toe-pivot angles in radians."""
    arm = _armature(armature)
    side_key = _side_key(side)
    foot_name, toe_name = _foot_bones(arm, side_key)
    roll_v = _as_float(roll, "'roll'")
    toe_v = _as_float(toe, "'toe'")
    foot = _pose_bone(arm, foot_name)
    foot.rotation_mode = "XYZ"
    foot.rotation_euler[0] = roll_v
    toe_applied = 0.0
    if toe_name is not None:
        toe_bone = _pose_bone(arm, toe_name)
        toe_bone.rotation_mode = "XYZ"
        toe_bone.rotation_euler[0] = toe_v
        toe_applied = toe_v
    arm[f"foot_roll_{side_key}"] = roll_v
    arm[f"toe_pivot_{side_key}"] = toe_applied
    api.sync()
    world = arm.matrix_world
    payload = {
        "armature": arm.name,
        "side": side_key,
        "foot": foot_name,
        "toe": toe_name,
        "roll": round(roll_v, 6),
        "toe_angle": round(toe_applied, 6),
        "foot_tail": _round3(world @ Vector(foot.tail)),
    }
    if toe_name is not None:
        payload["toe_tail"] = _round3(world @ Vector(arm.pose.bones[toe_name].tail))
    return payload


def _side_key(side: str) -> str:
    text = _require_text(side, "'side'").lower()
    if text in {"l", "left", "foot_l"}:
        return "l"
    if text in {"r", "right", "foot_r"}:
        return "r"
    raise ValueError("'side' must be l or r")


def _foot_bones(arm: blinder.types.Object, side: str) -> tuple[str, str | None]:
    foot_aliases = (f"foot_{side}", f"foot.{side}", f"ankle_{side}")
    toe_aliases = (f"toe_{side}", f"toe.{side}")
    foot_name = next((name for name in foot_aliases if name in arm.pose.bones), None)
    if foot_name is None:
        raise KeyError(f"Armature {arm.name!r} has no foot bone for side {side!r}")
    toe_name = next((name for name in toe_aliases if name in arm.pose.bones), None)
    return foot_name, toe_name
