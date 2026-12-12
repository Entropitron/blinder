# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Live armature and skinned-mesh quality checks for headless agents.

``inspect_motion`` reads the current scene, samples named frames, and returns
a JSON-serializable report. It restores the scene frame and the armature
``pose_position`` flag before returning, including when a check raises.
Selection, object mode, and animation data are left unchanged.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import blinder
from mathutils import Vector

from . import api

_REST_NAMES = frozenset({"rest", "bind"})
_TARGET_KINDS = frozenset({"joint", "joint_tail", "socket"})
_EXAMPLE_LIMIT = 8
_LENGTH_FLOOR = 1e-5
_DEGENERATE_DET = 1e-8
_ZERO_BONE = 1e-8


def _as_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{label} must be a boolean")
    return value


def _as_int(value: Any, label: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer >= {minimum}")
    if value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _as_float(value: Any, label: str, *, minimum: float | None = None, exclusive_min: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite")
    if minimum is not None and number < minimum:
        raise ValueError(f"{label} must be >= {minimum}")
    if exclusive_min is not None and number <= exclusive_min:
        raise ValueError(f"{label} must be > {exclusive_min}")
    return number


def _as_optional_float(value: Any, label: str, *, exclusive_min: float | None = None) -> float | None:
    if value is None:
        return None
    return _as_float(value, label, exclusive_min=exclusive_min)


def _as_frame(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be an integer frame")
    frame = int(value)
    if abs(float(value) - frame) > 1e-6:
        raise ValueError(f"{label} must be an integer frame, got {value!r}")
    return frame


def _as_vec3(value: Any, label: str) -> tuple[float, float, float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be a finite 3-vector")
    coords: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{label} must be a finite 3-vector")
        number = float(item)
        if not math.isfinite(number):
            raise ValueError(f"{label} must be a finite 3-vector")
        coords.append(number)
    return (coords[0], coords[1], coords[2])


def _optional_vec3(value: Any, label: str) -> tuple[float, float, float] | None:
    if value is None:
        return None
    return _as_vec3(value, label)


def _round(value: float, ndigits: int = 6) -> float:
    return round(float(value), ndigits)


def _round3(vec: Sequence[float]) -> list[float]:
    return [_round(vec[0]), _round(vec[1]), _round(vec[2])]


def _finite(vec: Sequence[float]) -> bool:
    return all(math.isfinite(float(component)) for component in vec)


def _dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.dist((float(a[0]), float(a[1]), float(a[2])), (float(b[0]), float(b[1]), float(b[2])))


def _noun(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _add(
    findings: list[dict[str, Any]],
    severity: str,
    code: str,
    message: str,
    *,
    obj_name: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    findings.append(
        {
            "code": code,
            "severity": severity,
            "object": obj_name,
            "message": message,
            "details": details if details is not None else {},
        }
    )


def _examples(items: Sequence[Any]) -> list[Any]:
    return list(items[:_EXAMPLE_LIMIT])


def _require_armature(target: api.ObjectRef) -> blinder.types.Object:
    obj = api.get_object(target)
    if obj.type != "ARMATURE" or not isinstance(obj.data, blinder.types.Armature):
        raise TypeError(f"Object {obj.name!r} is type {obj.type!r}, expected 'ARMATURE'")
    return obj


def _require_mesh(obj: blinder.types.Object) -> None:
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        raise TypeError(f"Object {obj.name!r} is type {obj.type!r}, expected 'MESH'")


def _referenced_armature(obj: blinder.types.Object) -> blinder.types.Object | None:
    for modifier in obj.modifiers:
        if modifier.type != "ARMATURE":
            continue
        target = getattr(modifier, "object", None)
        if target is not None and getattr(target, "type", None) == "ARMATURE":
            return target
    parent = obj.parent
    if parent is not None and getattr(parent, "type", None) == "ARMATURE" and obj.parent_type == "BONE":
        return parent
    return None


def _binding(obj: blinder.types.Object, arm: blinder.types.Object) -> dict[str, Any]:
    linked = False
    mismatch = False
    unassigned = False
    groups = False
    for modifier in obj.modifiers:
        if modifier.type != "ARMATURE":
            continue
        target = getattr(modifier, "object", None)
        if target is None:
            unassigned = True
        elif target == arm:
            linked = True
            if bool(getattr(modifier, "use_vertex_groups", True)):
                groups = True
        elif getattr(target, "type", None) == "ARMATURE":
            mismatch = True
    bone_parent = obj.parent == arm and obj.parent_type == "BONE"
    return {
        "linked": linked,
        "mismatch": mismatch,
        "unassigned": unassigned,
        "vertex_groups": groups,
        "bone_parent": bone_parent,
        "skinned": linked or bone_parent,
    }


def _parse_frames(frames: Mapping[str, int] | None, scene: blinder.types.Scene) -> list[tuple[str, int]]:
    if frames is None:
        return [("current", int(scene.frame_current))]
    if not isinstance(frames, Mapping):
        raise TypeError("'frames' must be a dict of sample name to integer frame")
    if not frames:
        raise ValueError("'frames' must name at least one frame")
    samples: list[tuple[str, int]] = []
    seen: set[str] = set()
    for name, frame in frames.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("'frames' keys must be non-empty sample names")
        if name in seen:
            raise ValueError(f"Duplicate sample name {name!r}")
        seen.add(name)
        samples.append((name, _as_frame(frame, f"frames[{name!r}]")))
    samples.sort(key=lambda item: (item[1], item[0]))
    return samples


def _parse_targets(
    targets: Sequence[Mapping[str, Any]] | None,
    samples: Sequence[tuple[str, int]],
    bone_names: set[str],
    default_tolerance: float,
) -> list[dict[str, Any]]:
    if targets is None:
        return []
    if isinstance(targets, (str, bytes)) or not isinstance(targets, Sequence):
        raise TypeError("'targets' must be a list of joint or socket targets")
    by_name = {name: frame for name, frame in samples}
    parsed: list[dict[str, Any]] = []
    for index, target in enumerate(targets):
        label = f"targets[{index}]"
        if not isinstance(target, Mapping):
            raise TypeError(f"{label} must be a dict")
        name = target.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{label}.name must be a bone or object name")
        if "frame" not in target:
            raise ValueError(f"{label}.frame is required")
        frame_ref = target["frame"]
        if isinstance(frame_ref, str):
            if frame_ref not in by_name:
                raise ValueError(f"{label}.frame {frame_ref!r} is not a named sample")
            sample_name = frame_ref
        else:
            frame_number = _as_frame(frame_ref, f"{label}.frame")
            matches = [sample for sample, frame in samples if frame == frame_number]
            if not matches:
                raise ValueError(f"{label}.frame {frame_number} is not one of the sampled frames")
            sample_name = matches[0]
        kind = target.get("kind")
        if kind is None:
            kind = "joint" if name in bone_names else "socket"
        if kind not in _TARGET_KINDS:
            raise ValueError(f"{label}.kind must be one of {sorted(_TARGET_KINDS)}")
        if kind in ("joint", "joint_tail") and name not in bone_names:
            raise KeyError(f"{label} bone {name!r} is not on the armature")
        if kind == "socket" and blinder.data.objects.get(name) is None:
            raise KeyError(f"{label} socket object {name!r} was not found")
        if "position" not in target:
            raise ValueError(f"{label}.position is required")
        position = _as_vec3(target["position"], f"{label}.position")
        tolerance = default_tolerance
        if "tolerance" in target and target["tolerance"] is not None:
            tolerance = _as_float(target["tolerance"], f"{label}.tolerance", minimum=0.0)
        parsed.append(
            {
                "name": name,
                "kind": str(kind),
                "frame": sample_name,
                "position": position,
                "tolerance": tolerance,
            }
        )
    return parsed


def _scene() -> blinder.types.Scene:
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    return scene


def _restore(scene: blinder.types.Scene, frame: int, arm: blinder.types.Object, pose_position: str) -> None:
    try:
        data = arm.data
        if data is not None and data.pose_position != pose_position:
            data.pose_position = pose_position
    except (ReferenceError, RuntimeError, AttributeError, TypeError):
        pass
    try:
        if int(scene.frame_current) != int(frame):
            scene.frame_set(int(frame))
    except (ReferenceError, RuntimeError, AttributeError, ValueError):
        pass
    try:
        api.sync()
    except (ReferenceError, RuntimeError):
        pass


def _world_points(obj: blinder.types.Object, depsgraph: blinder.types.Depsgraph) -> dict[str, Any]:
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        matrix = evaluated.matrix_world.copy()
        coords: list[tuple[float, float, float] | None] = []
        nonfinite = 0
        for vert in mesh.vertices:
            world = matrix @ vert.co
            point = (float(world.x), float(world.y), float(world.z))
            if not _finite(point):
                nonfinite += 1
                coords.append(None)
            else:
                coords.append(point)
        edges = [tuple(int(index) for index in edge.vertices) for edge in mesh.edges]
    finally:
        evaluated.to_mesh_clear()
    return {"coords": coords, "edges": edges, "nonfinite": nonfinite}


def _base_world(obj: blinder.types.Object) -> list[tuple[float, float, float] | None]:
    matrix = obj.matrix_world.copy()
    points: list[tuple[float, float, float] | None] = []
    for vert in obj.data.vertices:
        world = matrix @ vert.co
        point = (float(world.x), float(world.y), float(world.z))
        points.append(point if _finite(point) else None)
    return points


def _count_nonfinite_base(obj: blinder.types.Object) -> int:
    count = 0
    for vert in obj.data.vertices:
        co = vert.co
        if not (math.isfinite(co.x) and math.isfinite(co.y) and math.isfinite(co.z)):
            count += 1
    return count


def _bounds(coords: Sequence[tuple[float, float, float] | None]) -> dict[str, Any] | None:
    finite = [point for point in coords if point is not None]
    if not finite:
        return None
    mins = [min(point[axis] for point in finite) for axis in range(3)]
    maxs = [max(point[axis] for point in finite) for axis in range(3)]
    dims = [maxs[axis] - mins[axis] for axis in range(3)]
    return {
        "min": _round3(mins),
        "max": _round3(maxs),
        "dimensions": _round3(dims),
        "max_dimension": _round(max(dims)),
        "_min": tuple(mins),
        "_max": tuple(maxs),
        "_max_dimension": max(dims),
    }


def _public_bounds(box: dict[str, Any] | None) -> dict[str, Any] | None:
    if box is None:
        return None
    return {
        "min": box["min"],
        "max": box["max"],
        "dimensions": box["dimensions"],
        "max_dimension": box["max_dimension"],
    }


def _bone_records(arm: blinder.types.Object, findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    world = arm.matrix_world.copy()
    world_ok = all(_finite(row) for row in world)
    if not world_ok:
        _add(
            findings,
            "error",
            "non_finite_armature",
            f"Armature {arm.name!r} has a non-finite world matrix",
            obj_name=arm.name,
        )
    records: list[dict[str, Any]] = []
    for bone in arm.data.bones:
        head = Vector(bone.head_local)
        tail = Vector(bone.tail_local)
        matrix = bone.matrix_local
        head_ok = _finite(head)
        tail_ok = _finite(tail)
        matrix_ok = all(_finite(row) for row in matrix)
        length = float(bone.length)
        if not (head_ok and tail_ok and matrix_ok and math.isfinite(length)):
            _add(
                findings,
                "error",
                "non_finite_bone",
                f"Bone {bone.name!r} has a non-finite rest pose",
                obj_name=arm.name,
                details={"bone": bone.name},
            )
        elif length <= _ZERO_BONE:
            _add(
                findings,
                "error",
                "zero_length_bone",
                f"Bone {bone.name!r} has zero rest length",
                obj_name=arm.name,
                details={"bone": bone.name, "length": _round(length)},
            )
        else:
            determinant = float(matrix.to_3x3().determinant())
            if not math.isfinite(determinant) or abs(determinant) <= _DEGENERATE_DET:
                _add(
                    findings,
                    "error",
                    "degenerate_bone",
                    f"Bone {bone.name!r} has a degenerate rest matrix",
                    obj_name=arm.name,
                    details={"bone": bone.name, "determinant": None if not math.isfinite(determinant) else _round(determinant)},
                )
        rest_head = world @ head if world_ok and head_ok else None
        rest_tail = world @ tail if world_ok and tail_ok else None
        records.append(
            {
                "name": bone.name,
                "parent": None if bone.parent is None else bone.parent.name,
                "use_deform": bool(bone.use_deform),
                "length": _round(length) if math.isfinite(length) else None,
                "rest_head": None if rest_head is None or not _finite(rest_head) else _round3(rest_head),
                "rest_tail": None if rest_tail is None or not _finite(rest_tail) else _round3(rest_tail),
            }
        )
    records.sort(key=lambda item: item["name"])
    return records


def _weight_report(
    obj: blinder.types.Object,
    arm: blinder.types.Object,
    *,
    max_influences: int,
    weight_epsilon: float,
    weight_sum_tolerance: float,
    findings: list[dict[str, Any]],
) -> dict[str, Any]:
    deform = {bone.name for bone in arm.data.bones if bone.use_deform}
    bones = {bone.name for bone in arm.data.bones}
    group_names = {group.index: group.name for group in obj.vertex_groups}
    unweighted: list[int] = []
    unnormalized: list[dict[str, Any]] = []
    over: list[dict[str, Any]] = []
    missing_names: set[str] = set()
    missing_vertices: list[int] = []
    broken_indexes: list[int] = []
    nonfinite = 0
    sums: list[float] = []
    max_seen = 0
    for vert in obj.data.vertices:
        total = 0.0
        count = 0
        unknown = False
        negative = False
        for element in vert.groups:
            try:
                name = group_names[element.group]
            except KeyError:
                if vert.index not in broken_indexes:
                    broken_indexes.append(vert.index)
                continue
            weight = float(element.weight)
            if not math.isfinite(weight):
                nonfinite += 1
                continue
            if weight < -weight_epsilon:
                negative = True
                continue
            if weight <= weight_epsilon:
                continue
            if name not in bones:
                missing_names.add(name)
                unknown = True
                continue
            if name not in deform:
                continue
            total += weight
            count += 1
        if unknown:
            missing_vertices.append(vert.index)
        max_seen = max(max_seen, count)
        if negative:
            unnormalized.append({"vertex": vert.index, "sum": None if count == 0 else _round(total)})
            continue
        if count == 0:
            unweighted.append(vert.index)
            continue
        sums.append(total)
        if abs(total - 1.0) > weight_sum_tolerance:
            unnormalized.append({"vertex": vert.index, "sum": _round(total)})
        if count > max_influences:
            over.append({"vertex": vert.index, "influences": count})
    if unweighted:
        _add(
            findings,
            "error",
            "unweighted_vertices",
            f"Mesh {obj.name!r} has {_noun(len(unweighted), 'vertex', 'vertices')} with no deform weight",
            obj_name=obj.name,
            details={"count": len(unweighted), "vertices": _examples(unweighted)},
        )
    if unnormalized:
        _add(
            findings,
            "error",
            "unnormalized_weights",
            f"Mesh {obj.name!r} has {_noun(len(unnormalized), 'vertex', 'vertices')} whose deform weights do not sum to 1",
            obj_name=obj.name,
            details={"count": len(unnormalized), "tolerance": weight_sum_tolerance, "vertices": _examples(unnormalized)},
        )
    if over:
        _add(
            findings,
            "error",
            "max_influences",
            f"Mesh {obj.name!r} has {_noun(len(over), 'vertex', 'vertices')} with more than {max_influences} deform influences",
            obj_name=obj.name,
            details={"count": len(over), "limit": max_influences, "vertices": _examples(over)},
        )
    if missing_names or broken_indexes:
        _add(
            findings,
            "error",
            "missing_group",
            f"Mesh {obj.name!r} weighs groups that are not bones on {arm.name!r}",
            obj_name=obj.name,
            details={
                "groups": sorted(missing_names),
                "count": len(missing_vertices) + len(broken_indexes),
                "vertices": _examples(missing_vertices),
                "broken_indexes": _examples(broken_indexes),
            },
        )
    if nonfinite:
        _add(
            findings,
            "error",
            "non_finite_weight",
            f"Mesh {obj.name!r} has {_noun(nonfinite, 'non-finite weight', 'non-finite weights')}",
            obj_name=obj.name,
            details={"count": nonfinite},
        )
    return {
        "mesh": obj.name,
        "vertices": len(obj.data.vertices),
        "unweighted": len(unweighted),
        "unnormalized": len(unnormalized),
        "over_influence": len(over),
        "max_influences_seen": max_seen,
        "missing_groups": sorted(missing_names),
        "weight_sum": None
        if not sums
        else {"min": _round(min(sums)), "max": _round(max(sums))},
    }


def _bind_check(
    arm: blinder.types.Object,
    meshes: Sequence[blinder.types.Object],
    *,
    bind_tolerance: float,
    findings: list[dict[str, Any]],
) -> None:
    previous = arm.data.pose_position
    changed = False
    try:
        if previous != "REST":
            arm.data.pose_position = "REST"
            changed = True
        api.sync()
        depsgraph = blinder.context.evaluated_depsgraph_get()
        for obj in meshes:
            base = _base_world(obj)
            try:
                evaluated = _world_points(obj, depsgraph)
            except (ReferenceError, RuntimeError) as exc:
                _add(
                    findings,
                    "error",
                    "bind_mismatch",
                    f"Mesh {obj.name!r} could not be evaluated in the rest pose",
                    obj_name=obj.name,
                    details={"error": str(exc)},
                )
                continue
            coords = evaluated["coords"]
            if len(base) != len(coords):
                _add(
                    findings,
                    "warning",
                    "evaluated_topology",
                    f"Mesh {obj.name!r} rest evaluation changes the vertex count",
                    obj_name=obj.name,
                    details={"base": len(base), "evaluated": len(coords), "sample": "rest"},
                )
                continue
            worst = 0.0
            worst_index = None
            compared = 0
            for index, (before, after) in enumerate(zip(base, coords)):
                if before is None or after is None:
                    continue
                distance = _dist(before, after)
                compared += 1
                if distance > worst:
                    worst = distance
                    worst_index = index
            if compared and worst > bind_tolerance:
                _add(
                    findings,
                    "error",
                    "bind_mismatch",
                    f"Armature {arm.name!r} rest evaluation moves {obj.name!r} by {_round(worst):g}",
                    obj_name=obj.name,
                    details={"distance": _round(worst), "tolerance": bind_tolerance, "vertex": worst_index},
                )
    finally:
        if changed:
            try:
                if arm.data is not None and arm.data.pose_position != previous:
                    arm.data.pose_position = previous
                api.sync()
            except (ReferenceError, RuntimeError, AttributeError, TypeError):
                pass


def _pose_offset(arm: blinder.types.Object, tolerance: float) -> list[dict[str, Any]]:
    offsets: list[dict[str, Any]] = []
    for pose_bone in arm.pose.bones:
        basis = pose_bone.matrix_basis
        if not all(_finite(row) for row in basis):
            offsets.append({"name": pose_bone.name, "rotation": None, "location": None, "scale": None})
            continue
        location = float(basis.to_translation().length)
        rotation = float(basis.to_quaternion().angle)
        scale = basis.to_scale()
        scale_error = max(abs(float(scale.x) - 1.0), abs(float(scale.y) - 1.0), abs(float(scale.z) - 1.0))
        if (
            not math.isfinite(location)
            or not math.isfinite(rotation)
            or not math.isfinite(scale_error)
            or rotation > tolerance
            or location > tolerance
            or scale_error > tolerance
        ):
            offsets.append(
                {
                    "name": pose_bone.name,
                    "rotation": None if not math.isfinite(rotation) else _round(rotation),
                    "location": None if not math.isfinite(location) else _round(location),
                    "scale": None if not math.isfinite(scale_error) else _round(scale_error),
                }
            )
    offsets.sort(key=lambda item: item["name"])
    return offsets


def _joint_positions(arm: blinder.types.Object) -> list[dict[str, Any]]:
    world = arm.matrix_world.copy()
    joints: list[dict[str, Any]] = []
    for pose_bone in arm.pose.bones:
        head = world @ Vector(pose_bone.head)
        tail = world @ Vector(pose_bone.tail)
        head_point = (float(head.x), float(head.y), float(head.z))
        tail_point = (float(tail.x), float(tail.y), float(tail.z))
        joints.append(
            {
                "name": pose_bone.name,
                "head": _round3(head_point) if _finite(head_point) else None,
                "tail": _round3(tail_point) if _finite(tail_point) else None,
                "_head": head_point if _finite(head_point) else None,
                "_tail": tail_point if _finite(tail_point) else None,
            }
        )
    joints.sort(key=lambda item: item["name"])
    return joints


def _socket_objects(arm: blinder.types.Object, extra: set[str]) -> list[blinder.types.Object]:
    found: list[blinder.types.Object] = []
    seen: set[str] = set()
    for obj in api.list_objects():
        if obj == arm or obj.name in seen:
            continue
        bone_parent = obj.parent == arm and obj.parent_type == "BONE"
        if obj.name in extra or bone_parent:
            seen.add(obj.name)
            found.append(obj)
    found.sort(key=lambda obj: obj.name)
    return found


def _socket_position(obj: blinder.types.Object, depsgraph: blinder.types.Depsgraph) -> tuple[float, float, float] | None:
    evaluated = obj.evaluated_get(depsgraph)
    translation = evaluated.matrix_world.translation
    point = (float(translation.x), float(translation.y), float(translation.z))
    if not _finite(point):
        return None
    return point


def _sample_frames(
    arm: blinder.types.Object,
    meshes: Sequence[blinder.types.Object],
    samples: Sequence[tuple[str, int]],
    sockets: Sequence[blinder.types.Object],
    *,
    rest_tolerance: float,
    findings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    scene = _scene()
    public: list[dict[str, Any]] = []
    captured: dict[str, dict[str, Any]] = {}
    for name, frame in samples:
        scene.frame_set(frame)
        api.sync()
        depsgraph = blinder.context.evaluated_depsgraph_get()
        if name.casefold() in _REST_NAMES:
            offsets = _pose_offset(arm, rest_tolerance)
            if offsets:
                _add(
                    findings,
                    "error",
                    "rest_pose_offset",
                    f"Sample {name!r} (frame {frame}) is not at the bind pose",
                    obj_name=arm.name,
                    details={"frame": name, "frame_number": frame, "count": len(offsets), "bones": _examples(offsets)},
                )
        joints = _joint_positions(arm)
        for joint in joints:
            if joint["head"] is None or joint["tail"] is None:
                _add(
                    findings,
                    "error",
                    "non_finite_bone",
                    f"Bone {joint['name']!r} has a non-finite posed joint at sample {name!r}",
                    obj_name=arm.name,
                    details={"bone": joint["name"], "frame": name, "frame_number": frame},
                )
        socket_rows: list[dict[str, Any]] = []
        socket_points: dict[str, tuple[float, float, float] | None] = {}
        for socket in sockets:
            point = _socket_position(socket, depsgraph)
            socket_points[socket.name] = point
            if point is None:
                _add(
                    findings,
                    "error",
                    "non_finite_geometry",
                    f"Socket {socket.name!r} has a non-finite position at sample {name!r}",
                    obj_name=socket.name,
                    details={"frame": name, "frame_number": frame, "kind": "socket"},
                )
            socket_rows.append(
                {
                    "name": socket.name,
                    "bone": socket.parent_bone or None,
                    "position": None if point is None else _round3(point),
                }
            )
        mesh_rows: list[dict[str, Any]] = []
        mesh_capture: dict[str, Any] = {}
        for obj in meshes:
            try:
                evaluated = _world_points(obj, depsgraph)
            except (ReferenceError, RuntimeError) as exc:
                _add(
                    findings,
                    "error",
                    "non_finite_geometry",
                    f"Mesh {obj.name!r} could not be evaluated at sample {name!r}",
                    obj_name=obj.name,
                    details={"frame": name, "frame_number": frame, "error": str(exc)},
                )
                mesh_rows.append({"mesh": obj.name, "vertices": 0, "nonfinite": None, "bounds_world": None})
                continue
            box = _bounds(evaluated["coords"])
            mesh_rows.append(
                {
                    "mesh": obj.name,
                    "vertices": len(evaluated["coords"]),
                    "nonfinite": evaluated["nonfinite"],
                    "bounds_world": _public_bounds(box),
                }
            )
            mesh_capture[obj.name] = {
                "coords": evaluated["coords"],
                "edges": evaluated["edges"],
                "nonfinite": evaluated["nonfinite"],
                "bounds": box,
            }
        public.append(
            {
                "name": name,
                "frame": frame,
                "joints": [
                    {"name": joint["name"], "head": joint["head"], "tail": joint["tail"]}
                    for joint in joints
                ],
                "sockets": socket_rows,
                "meshes": mesh_rows,
            }
        )
        captured[name] = {
            "frame": frame,
            "joints": {joint["name"]: {"head": joint["_head"], "tail": joint["_tail"]} for joint in joints},
            "sockets": socket_points,
            "meshes": mesh_capture,
        }
    return public, captured


def _geometry_findings(
    samples: Sequence[tuple[str, int]],
    captured: Mapping[str, dict[str, Any]],
    meshes: Sequence[blinder.types.Object],
    *,
    base_nonfinite: Mapping[str, int],
    discontinuity: float,
    max_vertex_step: float | None,
    max_dimension: float | None,
    bounds_min: tuple[float, float, float] | None,
    bounds_max: tuple[float, float, float] | None,
    findings: list[dict[str, Any]],
) -> None:
    collapse = 1.0 / discontinuity
    for obj in meshes:
        sample_counts = []
        for name, frame in samples:
            mesh_cap = captured.get(name, {}).get("meshes", {}).get(obj.name)
            count = None if mesh_cap is None else int(mesh_cap["nonfinite"])
            if count:
                sample_counts.append({"name": name, "frame": frame, "count": count})
        base_count = int(base_nonfinite.get(obj.name, 0))
        if base_count or sample_counts:
            _add(
                findings,
                "error",
                "non_finite_geometry",
                f"Mesh {obj.name!r} has non-finite coordinates",
                obj_name=obj.name,
                details={"base": base_count, "samples": sample_counts},
            )
        for name, frame in samples:
            mesh_cap = captured.get(name, {}).get("meshes", {}).get(obj.name)
            if mesh_cap is None:
                continue
            box = mesh_cap["bounds"]
            if box is None:
                continue
            reasons: list[str] = []
            if max_dimension is not None and float(box["_max_dimension"]) > max_dimension:
                reasons.append("max_dimension")
            if bounds_min is not None and any(float(box["_min"][axis]) < bounds_min[axis] for axis in range(3)):
                reasons.append("below_min")
            if bounds_max is not None and any(float(box["_max"][axis]) > bounds_max[axis] for axis in range(3)):
                reasons.append("above_max")
            if reasons:
                _add(
                    findings,
                    "error",
                    "bounds_exceeded",
                    f"Mesh {obj.name!r} leaves the allowed bounds at sample {name!r}",
                    obj_name=obj.name,
                    details={
                        "frame": name,
                        "frame_number": frame,
                        "reasons": reasons,
                        "bounds_world": _public_bounds(box),
                        "max_dimension": max_dimension,
                        "bounds_min": None if bounds_min is None else _round3(bounds_min),
                        "bounds_max": None if bounds_max is None else _round3(bounds_max),
                    },
                )
    for (left_name, _left_frame), (right_name, _right_frame) in zip(samples, samples[1:]):
        left = captured.get(left_name, {}).get("meshes", {})
        right = captured.get(right_name, {}).get("meshes", {})
        for obj in meshes:
            before = left.get(obj.name)
            after = right.get(obj.name)
            if before is None or after is None:
                continue
            if len(before["coords"]) != len(after["coords"]) or list(before["edges"]) != list(after["edges"]):
                _add(
                    findings,
                    "warning",
                    "evaluated_topology",
                    f"Mesh {obj.name!r} topology changes between {left_name!r} and {right_name!r}",
                    obj_name=obj.name,
                    details={
                        "from": left_name,
                        "to": right_name,
                        "vertices": [len(before["coords"]), len(after["coords"])],
                        "edges": [len(before["edges"]), len(after["edges"])],
                    },
                )
                continue
            stretched: list[dict[str, Any]] = []
            for edge in before["edges"]:
                i, j = int(edge[0]), int(edge[1])
                a0, a1 = before["coords"][i], before["coords"][j]
                b0, b1 = after["coords"][i], after["coords"][j]
                if a0 is None or a1 is None or b0 is None or b1 is None:
                    continue
                length_before = _dist(a0, a1)
                length_after = _dist(b0, b1)
                if length_before <= _LENGTH_FLOOR:
                    continue
                ratio = length_after / length_before
                if ratio > discontinuity or ratio < collapse:
                    stretched.append(
                        {
                            "edge": [i, j],
                            "before": _round(length_before),
                            "after": _round(length_after),
                            "ratio": _round(ratio),
                        }
                    )
            if stretched:
                _add(
                    findings,
                    "error",
                    "discontinuity",
                    f"Mesh {obj.name!r} edge lengths jump by more than {discontinuity:g}x between {left_name!r} and {right_name!r}",
                    obj_name=obj.name,
                    details={
                        "kind": "edge_stretch",
                        "from": left_name,
                        "to": right_name,
                        "count": len(stretched),
                        "limit": discontinuity,
                        "examples": _examples(stretched),
                    },
                )
            if max_vertex_step is None:
                continue
            steps: list[dict[str, Any]] = []
            for index, (start, end) in enumerate(zip(before["coords"], after["coords"])):
                if start is None or end is None:
                    continue
                distance = _dist(start, end)
                if distance > max_vertex_step:
                    steps.append({"vertex": index, "distance": _round(distance)})
            if steps:
                _add(
                    findings,
                    "error",
                    "discontinuity",
                    f"Mesh {obj.name!r} has {_noun(len(steps), 'vertex', 'vertices')} moving more than {max_vertex_step:g} between {left_name!r} and {right_name!r}",
                    obj_name=obj.name,
                    details={
                        "kind": "vertex_step",
                        "from": left_name,
                        "to": right_name,
                        "count": len(steps),
                        "limit": max_vertex_step,
                        "examples": _examples(steps),
                    },
                )


def _target_results(
    parsed: Sequence[dict[str, Any]],
    captured: Mapping[str, dict[str, Any]],
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for target in parsed:
        sample = captured.get(target["frame"])
        actual: tuple[float, float, float] | None = None
        if sample is not None:
            if target["kind"] == "socket":
                actual = sample["sockets"].get(target["name"])
            else:
                joint = sample["joints"].get(target["name"])
                if joint is not None:
                    actual = joint["tail"] if target["kind"] == "joint_tail" else joint["head"]
        distance = None if actual is None else _dist(actual, target["position"])
        passed = distance is not None and distance <= float(target["tolerance"])
        if not passed:
            shown = None if distance is None else _round(distance)
            _add(
                findings,
                "error",
                "target_mismatch",
                f"Target {target['name']!r} ({target['kind']}) at {target['frame']!r} is not at the expected position",
                obj_name=target["name"],
                details={
                    "kind": target["kind"],
                    "frame": target["frame"],
                    "distance": shown,
                    "tolerance": target["tolerance"],
                },
            )
        results.append(
            {
                "name": target["name"],
                "kind": target["kind"],
                "frame": target["frame"],
                "expected": _round3(target["position"]),
                "actual": None if actual is None else _round3(actual),
                "distance": None if distance is None else _round(distance),
                "tolerance": target["tolerance"],
                "passed": passed,
            }
        )
    return results


def _resolve_armature(
    armature: api.ObjectRef | None,
    meshes: Sequence[blinder.types.Object] | None,
) -> blinder.types.Object:
    if armature is not None:
        return _require_armature(armature)
    pool = list(api.list_objects(object_type="MESH") if meshes is None else meshes)
    found: list[blinder.types.Object] = []
    seen: set[str] = set()
    for obj in pool:
        referenced = _referenced_armature(obj)
        if referenced is not None and referenced.name not in seen:
            seen.add(referenced.name)
            found.append(referenced)
    if len(found) != 1:
        raise ValueError("Pass armature= when the meshes do not reference exactly one armature")
    return found[0]


def _skinned_meshes(arm: blinder.types.Object) -> list[blinder.types.Object]:
    return [obj for obj in api.list_objects(object_type="MESH") if _binding(obj, arm)["skinned"]]


def inspect_motion(
    *,
    armature: api.ObjectRef | None = None,
    meshes: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    frames: Mapping[str, int] | None = None,
    targets: Sequence[Mapping[str, Any]] | None = None,
    max_influences: int = 4,
    weight_epsilon: float = 1e-5,
    weight_sum_tolerance: float = 1e-3,
    discontinuity: float = 3.0,
    max_vertex_step: float | None = None,
    max_dimension: float | None = None,
    bounds_min: Sequence[float] | None = None,
    bounds_max: Sequence[float] | None = None,
    bind_tolerance: float = 1e-3,
    rest_tolerance: float = 1e-3,
    target_tolerance: float = 1e-3,
    fail_on_warnings: bool = False,
) -> dict[str, Any]:
    """Inspect an armature and its skinned meshes, returning a JSON report.

    Samples are ``{name: frame}`` and are evaluated in frame order. Names
    ``rest`` and ``bind`` (any case) must be at the bind pose. ``targets``
    compare a bone head (``joint``), bone tail (``joint_tail``), or object
    world position (``socket``) at a named sample. Bone-parented objects are
    reported as sockets even when they are not targets.

    Weight checks cover deform-bone vertex groups on armature modifiers that
    use vertex groups. ``discontinuity`` is the maximum allowed ratio of an
    evaluated edge length between consecutive samples (collapse is the
    inverse). ``max_vertex_step`` additionally flags absolute vertex travel.
    ``max_dimension`` limits the sampled world AABB size, and ``bounds_min`` /
    ``bounds_max`` limit its world position.

    The scene frame and the armature pose/rest display flag are restored.
    """
    max_influences = _as_int(max_influences, "max_influences", minimum=1)
    weight_epsilon = _as_float(weight_epsilon, "weight_epsilon", minimum=0.0)
    weight_sum_tolerance = _as_float(weight_sum_tolerance, "weight_sum_tolerance", minimum=0.0)
    discontinuity = _as_float(discontinuity, "discontinuity", exclusive_min=1.0)
    max_vertex_step = _as_optional_float(max_vertex_step, "max_vertex_step", exclusive_min=0.0)
    max_dimension = _as_optional_float(max_dimension, "max_dimension", exclusive_min=0.0)
    bounds_min = _optional_vec3(bounds_min, "bounds_min")
    bounds_max = _optional_vec3(bounds_max, "bounds_max")
    bind_tolerance = _as_float(bind_tolerance, "bind_tolerance", minimum=0.0)
    rest_tolerance = _as_float(rest_tolerance, "rest_tolerance", minimum=0.0)
    target_tolerance = _as_float(target_tolerance, "target_tolerance", minimum=0.0)
    fail_on_warnings = _as_bool(fail_on_warnings, "fail_on_warnings")

    scene = _scene()
    preview = None if meshes is None else _preview_meshes(meshes)
    arm = _resolve_armature(armature, preview)
    if preview is None:
        mesh_objs = _skinned_meshes(arm)
        implicit = True
    else:
        mesh_objs = preview
        implicit = False
    samples = _parse_frames(frames, scene)
    bone_names = {bone.name for bone in arm.data.bones}
    parsed_targets = _parse_targets(targets, samples, bone_names, target_tolerance)
    socket_names = {target["name"] for target in parsed_targets if target["kind"] == "socket"}

    saved_frame = int(scene.frame_current)
    saved_pose = str(arm.data.pose_position)
    findings: list[dict[str, Any]] = []
    try:
        api.sync()
        if arm.data.pose_position != "POSE":
            arm.data.pose_position = "POSE"
            api.sync()
        bones = _bone_records(arm, findings)
        if implicit and not mesh_objs:
            _add(
                findings,
                "warning",
                "no_skinned_meshes",
                f"Armature {arm.name!r} has no skinned meshes",
                obj_name=arm.name,
            )
        weight_rows: list[dict[str, Any]] = []
        base_nonfinite: dict[str, int] = {}
        skinned: list[blinder.types.Object] = []
        for obj in mesh_objs:
            binding = _binding(obj, arm)
            base_nonfinite[obj.name] = _count_nonfinite_base(obj)
            if binding["skinned"]:
                skinned.append(obj)
            elif binding["mismatch"]:
                _add(
                    findings,
                    "error",
                    "armature_mismatch",
                    f"Mesh {obj.name!r} is skinned to a different armature than {arm.name!r}",
                    obj_name=obj.name,
                )
            else:
                _add(
                    findings,
                    "error",
                    "missing_armature",
                    f"Mesh {obj.name!r} has no armature modifier or bone parent for {arm.name!r}",
                    obj_name=obj.name,
                    details={"unassigned_modifier": binding["unassigned"]},
                )
            if binding["vertex_groups"]:
                weight_rows.append(
                    _weight_report(
                        obj,
                        arm,
                        max_influences=max_influences,
                        weight_epsilon=weight_epsilon,
                        weight_sum_tolerance=weight_sum_tolerance,
                        findings=findings,
                    )
                )
        _bind_check(arm, skinned, bind_tolerance=bind_tolerance, findings=findings)
        sockets = _socket_objects(arm, socket_names)
        public_samples, captured = _sample_frames(
            arm,
            mesh_objs,
            samples,
            sockets,
            rest_tolerance=rest_tolerance,
            findings=findings,
        )
        _geometry_findings(
            samples,
            captured,
            mesh_objs,
            base_nonfinite=base_nonfinite,
            discontinuity=discontinuity,
            max_vertex_step=max_vertex_step,
            max_dimension=max_dimension,
            bounds_min=bounds_min,
            bounds_max=bounds_max,
            findings=findings,
        )
        target_rows = _target_results(parsed_targets, captured, findings)
    finally:
        _restore(scene, saved_frame, arm, saved_pose)

    findings.sort(key=lambda item: (0 if item["severity"] == "error" else 1, item["object"] or "", item["code"], item["message"]))
    error_count = sum(1 for item in findings if item["severity"] == "error")
    warning_count = sum(1 for item in findings if item["severity"] == "warning")
    passed = error_count == 0 and (not fail_on_warnings or warning_count == 0)
    return {
        "passed": passed,
        "armature": arm.name,
        "meshes": [obj.name for obj in mesh_objs],
        "summary": {
            "bone_count": len(bones),
            "mesh_count": len(mesh_objs),
            "sample_count": len(public_samples),
            "error_count": error_count,
            "warning_count": warning_count,
        },
        "checks": {
            "max_influences": max_influences,
            "weight_epsilon": weight_epsilon,
            "weight_sum_tolerance": weight_sum_tolerance,
            "discontinuity": discontinuity,
            "max_vertex_step": max_vertex_step,
            "max_dimension": max_dimension,
            "bounds_min": None if bounds_min is None else _round3(bounds_min),
            "bounds_max": None if bounds_max is None else _round3(bounds_max),
            "bind_tolerance": bind_tolerance,
            "rest_tolerance": rest_tolerance,
            "target_tolerance": target_tolerance,
            "fail_on_warnings": fail_on_warnings,
        },
        "bones": bones,
        "weights": weight_rows,
        "samples": public_samples,
        "targets": target_rows,
        "findings": findings,
    }


def _preview_meshes(meshes: api.ObjectRef | Iterable[api.ObjectRef]) -> list[blinder.types.Object]:
    if isinstance(meshes, (str, blinder.types.Object)):
        resolved = api._resolve_objects(meshes)
    elif isinstance(meshes, Iterable):
        resolved = api._resolve_objects(meshes)
    else:
        raise TypeError("'meshes' must be a mesh name, object, or iterable of meshes")
    if not resolved:
        raise ValueError("'meshes' must not be empty; omit it to use meshes skinned to the armature")
    for obj in resolved:
        _require_mesh(obj)
    return resolved


__all__ = ["inspect_motion"]
