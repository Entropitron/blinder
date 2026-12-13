# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless armature and mechanical articulation toolkit.

Armatures are built with edit bones, posed in object mode, and skinned with
explicit vertex weights. Edit mode is entered only to author ``edit_bones`` and
is always left again. Active object, mode, and selection are restored in
``finally`` blocks so callers never inherit a leftover EDIT or POSE context.

Rigid binds default to a 100% vertex group plus an Armature modifier because
that pairing exports as a glTF 2.0 skin and a USD Skel. ``bone_parent`` remains
available for mechanical parts that should follow a bone directly.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

import blinder
from mathutils import Euler, Matrix, Quaternion, Vector

from . import animation, api

RIG_PROP = "blinder_rig"
_ROLLS_PROP = "blinder_bone_rolls"
_BIND_ARMATURE = "blinder_rig_armature"
_BIND_BONE = "blinder_rig_bone"
_BIND_METHOD = "blinder_rig_method"
_BIND_SETTINGS = "blinder_skin_settings"
_BIND_WORLD = "blinder_bind_world"

_ROTATION_MODES = frozenset({"XYZ", "QUATERNION"})
_RIGID_METHODS = frozenset({"weights", "bone_parent"})
_SKIN_METHODS = frozenset({"envelope", "nearest_bone", "diffusion", "harmonic"})
_LIMIT_AXES = ("x", "y", "z")
_POSE_CHANNELS = frozenset({"location", "rotation", "rotation_degrees", "scale"})
_BONE_KEYS = frozenset({"name", "head", "tail", "parent", "connected", "roll", "rotation_mode", "limits"})
_LIMIT_KEYS = frozenset(
    {
        "use_limit_x",
        "min_x_deg",
        "max_x_deg",
        "use_limit_y",
        "min_y_deg",
        "max_y_deg",
        "use_limit_z",
        "min_z_deg",
        "max_z_deg",
    }
)
_POSE_PATH = re.compile(r'^pose\.bones\["([^"]+)"\]\.(location|rotation_euler|rotation_quaternion|scale)$')


def _as_vec3(value: Any, label: str) -> tuple[float, float, float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be a 3-vector, got {value!r}")
    coords: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{label} must be a 3-vector of numbers, got {value!r}")
        coords.append(float(item))
    return (coords[0], coords[1], coords[2])


def _as_frame(value: Any, label: str = "frame") -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be an integer, got {value!r}")
    frame = int(value)
    if abs(float(value) - frame) > 1e-6:
        raise ValueError(f"{label} must be an integer frame, got {value!r}")
    return frame


def _round3(vec: Vector | tuple[float, float, float] | list[float], ndigits: int = 6) -> list[float]:
    return [round(float(vec[0]), ndigits), round(float(vec[1]), ndigits), round(float(vec[2]), ndigits)]


def _require_armature(target: api.ObjectRef) -> blinder.types.Object:
    import blinder
    obj = api.get_object(target)
    if obj.type != "ARMATURE" or not isinstance(obj.data, blinder.types.Armature):
        raise TypeError(f"Object {obj.name!r} is type {obj.type!r}, expected 'ARMATURE'")
    return obj


def _require_mesh(target: api.ObjectRef) -> blinder.types.Object:
    obj = api.get_object(target)
    api._require_mesh(obj)
    return obj


def _view_layer() -> blinder.types.ViewLayer:
    view_layer = blinder.context.view_layer
    if view_layer is None:
        raise RuntimeError("No active view layer available")
    return view_layer


def _mode_set(mode: str) -> None:
    import blinder
    if not blinder.ops.object.mode_set.poll():
        active = _view_layer().objects.active
        active_name = active.name if active is not None else None
        raise RuntimeError(f"object.mode_set({mode!r}) is unavailable (active={active_name!r})")
    result = blinder.ops.object.mode_set(mode=mode)
    if "FINISHED" not in result:
        raise RuntimeError(f"object.mode_set({mode!r}) failed: {sorted(result)}")


def _force_object_mode() -> None:
    view_layer = blinder.context.view_layer
    if view_layer is None:
        return
    active = view_layer.objects.active
    if active is None or not api._object_alive_in_view_layer(active, view_layer):
        return
    if getattr(active, "mode", "OBJECT") == "OBJECT":
        return
    try:
        _mode_set("OBJECT")
    except Exception:
        return


class _preserve_mode_and_selection:
    """Snapshot active object, mode, and selection, and restore them on exit.

    The body runs in Object mode. Enter EDIT only through ``_enter_edit_mode``
    and return to Object mode before the body ends; this context finishes the
    restore in ``__exit__``.
    """

    def __enter__(self) -> blinder.types.ViewLayer:
        self.view_layer = _view_layer()
        api.sync()
        active = self.view_layer.objects.active
        self.prev_active = active if api._object_alive_in_view_layer(active, self.view_layer) else None
        self.prev_mode = self.prev_active.mode if self.prev_active is not None else "OBJECT"
        self.prev_selected = [obj.name for obj in self.view_layer.objects if obj.select_get()]
        if self.prev_mode != "OBJECT":
            _mode_set("OBJECT")
        return self.view_layer

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        view_layer = self.view_layer
        try:
            _force_object_mode()
        except Exception:
            pass
        for obj in list(view_layer.objects):
            try:
                if obj.select_get():
                    obj.select_set(False)
            except (ReferenceError, RuntimeError):
                continue
        for name in self.prev_selected:
            obj = blinder.data.objects.get(name)
            if obj is None or obj.name not in view_layer.objects:
                continue
            try:
                obj.select_set(True)
            except (ReferenceError, RuntimeError):
                continue
        if self.prev_active is not None and api._object_alive_in_view_layer(self.prev_active, view_layer):
            view_layer.objects.active = self.prev_active
            if self.prev_mode != "OBJECT":
                try:
                    _mode_set(self.prev_mode)
                except Exception:
                    pass
        else:
            view_layer.objects.active = None
        return False


def _enter_edit_mode(arm_obj: blinder.types.Object) -> None:
    """Select only ``arm_obj`` and switch it to Edit mode. Caller must restore."""
    view_layer = _view_layer()
    api.sync()
    if arm_obj.name not in view_layer.objects:
        raise ValueError(f"Armature {arm_obj.name!r} is not in the active view layer")
    _force_object_mode()
    for obj in view_layer.objects:
        if obj.select_get():
            obj.select_set(False)
    if arm_obj.hide_select:
        arm_obj.hide_select = False
    arm_obj.select_set(True)
    if not arm_obj.select_get():
        raise ValueError(f"Armature {arm_obj.name!r} could not be selected")
    view_layer.objects.active = arm_obj
    if arm_obj.mode != "EDIT":
        _mode_set("EDIT")
    if arm_obj.mode != "EDIT":
        raise RuntimeError(f"Armature {arm_obj.name!r} did not enter EDIT mode")


def _delete_armature_object(obj: blinder.types.Object) -> None:
    _force_object_mode()
    for child in list(obj.children):
        try:
            api.clear_parent(child, keep_transform=True)
        except (ReferenceError, RuntimeError, ValueError):
            continue
    api.delete(obj, purge_data=True)


def _topo_bones(bones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_name = {bone["name"]: bone for bone in bones}
    ordered: list[dict[str, Any]] = []
    pending = list(bones)
    seen: set[str] = set()
    while pending:
        next_pending: list[dict[str, Any]] = []
        progressed = False
        for bone in pending:
            parent = bone.get("parent")
            if parent and parent not in seen:
                if parent not in by_name:
                    raise ValueError(f"Bone {bone['name']!r} parent {parent!r} is not in the bone list")
                next_pending.append(bone)
                continue
            ordered.append(bone)
            seen.add(bone["name"])
            progressed = True
        if not progressed:
            names = [bone["name"] for bone in pending]
            raise ValueError(f"Bone parent cycle involving {names}")
        pending = next_pending
    return ordered


def _normalize_limits(limits: Any, label: str) -> dict[str, Any] | None:
    if limits is None:
        return None
    if not isinstance(limits, dict):
        raise TypeError(f"{label} must be a dict")
    unknown = set(limits.keys()) - _LIMIT_KEYS
    if unknown:
        raise ValueError(f"{label} has unknown keys {sorted(unknown)}")
    out: dict[str, Any] = {}
    for axis in _LIMIT_AXES:
        use_key = f"use_limit_{axis}"
        min_key = f"min_{axis}_deg"
        max_key = f"max_{axis}_deg"
        has_min = min_key in limits
        has_max = max_key in limits
        has_use = use_key in limits
        if not (has_min or has_max or has_use):
            continue
        if has_use and not isinstance(limits[use_key], bool):
            raise TypeError(f"{label}.{use_key} must be a boolean")
        enabled = bool(limits[use_key]) if has_use else True
        out[use_key] = enabled
        if has_min:
            if isinstance(limits[min_key], bool) or not isinstance(limits[min_key], (int, float)):
                raise TypeError(f"{label}.{min_key} must be a number of degrees")
            out[min_key] = float(limits[min_key])
        if has_max:
            if isinstance(limits[max_key], bool) or not isinstance(limits[max_key], (int, float)):
                raise TypeError(f"{label}.{max_key} must be a number of degrees")
            out[max_key] = float(limits[max_key])
        if has_min and has_max and out[min_key] > out[max_key]:
            raise ValueError(f"{label}.{min_key} ({out[min_key]}) must be <= {max_key} ({out[max_key]})")
    return out or None


def _normalize_bone(bone: Any, index: int) -> dict[str, Any]:
    label = f"bones[{index}]"
    if not isinstance(bone, dict):
        raise TypeError(f"{label} must be a dict")
    unknown = set(bone.keys()) - _BONE_KEYS
    if unknown:
        raise ValueError(f"{label} has unknown keys {sorted(unknown)}")
    name = bone.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{label} requires a non-empty 'name'")
    head = _as_vec3(bone.get("head"), f"{label}.head")
    tail = _as_vec3(bone.get("tail"), f"{label}.tail")
    if (Vector(tail) - Vector(head)).length <= 1e-8:
        raise ValueError(f"{label} tail must differ from head")
    parent = bone.get("parent")
    if parent is not None and (not isinstance(parent, str) or not parent.strip()):
        raise ValueError(f"{label}.parent must be a bone name or omitted")
    if parent == name:
        raise ValueError(f"{label} cannot parent {name!r} to itself")
    connected = bool(bone.get("connected", False))
    if "connected" in bone and not isinstance(bone["connected"], bool):
        raise TypeError(f"{label}.connected must be a boolean")
    if connected and not parent:
        raise ValueError(f"{label} 'connected' requires 'parent'")
    if "roll" in bone and (isinstance(bone["roll"], bool) or not isinstance(bone["roll"], (int, float))):
        raise TypeError(f"{label}.roll must be a float (radians)")
    rotation_mode = str(bone.get("rotation_mode", "XYZ")).upper()
    if rotation_mode not in _ROTATION_MODES:
        raise ValueError(f"{label}.rotation_mode must be one of {sorted(_ROTATION_MODES)}, got {bone.get('rotation_mode')!r}")
    item: dict[str, Any] = {
        "name": name,
        "head": [head[0], head[1], head[2]],
        "tail": [tail[0], tail[1], tail[2]],
        "parent": parent,
        "connected": connected,
        "roll": float(bone.get("roll", 0.0)),
        "rotation_mode": rotation_mode,
    }
    limits = _normalize_limits(bone.get("limits"), f"{label}.limits")
    if limits is not None:
        item["limits"] = limits
    return item


def _normalize_pose_channels(channels: Any, label: str) -> dict[str, Any]:
    if not isinstance(channels, dict) or not channels:
        raise ValueError(f"{label} must be a non-empty pose dict")
    unknown = set(channels.keys()) - _POSE_CHANNELS
    if unknown:
        raise ValueError(f"{label} has unknown keys {sorted(unknown)}")
    if "rotation" in channels and "rotation_degrees" in channels:
        raise ValueError(f"{label} must not set both 'rotation' and 'rotation_degrees'")
    out: dict[str, Any] = {}
    if "location" in channels:
        out["location"] = list(_as_vec3(channels["location"], f"{label}.location"))
    if "rotation" in channels:
        out["rotation"] = list(_as_vec3(channels["rotation"], f"{label}.rotation"))
    if "rotation_degrees" in channels:
        out["rotation_degrees"] = list(_as_vec3(channels["rotation_degrees"], f"{label}.rotation_degrees"))
    if "scale" in channels:
        out["scale"] = list(_as_vec3(channels["scale"], f"{label}.scale"))
    if not out:
        raise ValueError(f"{label} must include location, rotation, rotation_degrees, or scale")
    return out


def normalize_rigs(rigs: Any) -> list[dict[str, Any]]:
    """Validate and normalize a Scene IR ``rigs`` list. Does not touch the scene."""
    if rigs is None:
        return []
    if not isinstance(rigs, list):
        raise TypeError("'rigs' must be a list")
    normalized: list[dict[str, Any]] = []
    seen_rigs: set[str] = set()
    seen_meshes: set[str] = set()
    for index, rig in enumerate(rigs):
        label = f"rigs[{index}]"
        if not isinstance(rig, dict):
            raise TypeError(f"{label} must be a dict")
        allowed = {"name", "bones", "bindings", "poses", "location", "rotation", "collection", "interpolation"}
        unknown = set(rig.keys()) - allowed
        if unknown:
            raise ValueError(f"{label} has unknown keys {sorted(unknown)}")
        name = rig.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{label} requires a non-empty 'name'")
        if name in seen_rigs:
            raise ValueError(f"Duplicate rig name {name!r}")
        seen_rigs.add(name)
        raw_bones = rig.get("bones")
        if not isinstance(raw_bones, list) or not raw_bones:
            raise ValueError(f"{label}.bones must be a non-empty list")
        bones = [_normalize_bone(bone, bone_index) for bone_index, bone in enumerate(raw_bones)]
        bone_names = [bone["name"] for bone in bones]
        if len(bone_names) != len(set(bone_names)):
            raise ValueError(f"{label} has duplicate bone names")
        _topo_bones(bones)
        bone_set = set(bone_names)

        bindings_out: list[dict[str, Any]] = []
        raw_bindings = rig.get("bindings", [])
        if raw_bindings is None:
            raw_bindings = []
        if not isinstance(raw_bindings, list):
            raise TypeError(f"{label}.bindings must be a list")
        for bind_index, binding in enumerate(raw_bindings):
            bind_label = f"{label}.bindings[{bind_index}]"
            if not isinstance(binding, dict):
                raise TypeError(f"{bind_label} must be a dict")
            bind_unknown = set(binding) - {"mesh", "bone", "method", "falloff", "keep_transform",
                                           "max_influences", "weight_locks"}
            if bind_unknown:
                raise ValueError(f"{bind_label} has unknown keys {sorted(bind_unknown)}")
            mesh_name = binding.get("mesh")
            if not isinstance(mesh_name, str) or not mesh_name.strip():
                raise ValueError(f"{bind_label}.mesh must be an object name")
            if mesh_name in seen_meshes:
                raise ValueError(f"Mesh {mesh_name!r} is bound by more than one rig")
            seen_meshes.add(mesh_name)
            method = binding.get("method")
            bone_name = binding.get("bone")
            if bone_name is not None and (not isinstance(bone_name, str) or not bone_name.strip()):
                raise ValueError(f"{bind_label}.bone must be a bone name or omitted")
            if method is None:
                method = "weights" if bone_name else "nearest_bone"
            if not isinstance(method, str):
                raise TypeError(f"{bind_label}.method must be a string")
            if method in _RIGID_METHODS:
                if not bone_name:
                    raise ValueError(f"{bind_label} method {method!r} requires 'bone'")
                if bone_name not in bone_set:
                    raise ValueError(f"{bind_label} bone {bone_name!r} is not in rig {name!r}")
            elif method in _SKIN_METHODS:
                pass
            else:
                raise ValueError(
                    f"{bind_label}.method must be one of {sorted(_RIGID_METHODS | _SKIN_METHODS)}, got {method!r}"
                )
            item: dict[str, Any] = {"mesh": mesh_name, "method": method}
            if bone_name and method in _RIGID_METHODS:
                item["bone"] = bone_name
            if "falloff" in binding:
                if method not in _SKIN_METHODS:
                    raise ValueError(f"{bind_label}.falloff is only valid for skinned binds")
                falloff = binding["falloff"]
                if (isinstance(falloff, bool) or not isinstance(falloff, (int, float))
                        or not math.isfinite(falloff) or falloff <= 0):
                    raise ValueError(f"{bind_label}.falloff must be a positive number")
                item["falloff"] = float(falloff)
            if "max_influences" in binding:
                if method not in _SKIN_METHODS:
                    raise ValueError(f"{bind_label}.max_influences is only valid for skinned binds")
                item["max_influences"] = _influence_limit(binding["max_influences"])
            if "weight_locks" in binding:
                if method not in _SKIN_METHODS:
                    raise ValueError(f"{bind_label}.weight_locks requires a skinned bind")
                _validate_locks(binding["weight_locks"], bone_set, item.get("max_influences"))
                item["weight_locks"] = binding["weight_locks"]
            if method == "harmonic" and ("weight_locks" not in item or item.get("falloff", 1) != 1):
                raise ValueError(f"{bind_label}: harmonic requires weight_locks and no falloff adjustment")
            if "keep_transform" in binding:
                if not isinstance(binding["keep_transform"], bool):
                    raise TypeError(f"{bind_label}.keep_transform must be a boolean")
                item["keep_transform"] = bool(binding["keep_transform"])
            bindings_out.append(item)

        poses_out: list[dict[str, Any]] = []
        raw_poses = rig.get("poses", [])
        if raw_poses is None:
            raw_poses = []
        if not isinstance(raw_poses, list):
            raise TypeError(f"{label}.poses must be a list")
        seen_frames: set[int] = set()
        for pose_index, pose_entry in enumerate(raw_poses):
            pose_label = f"{label}.poses[{pose_index}]"
            if not isinstance(pose_entry, dict):
                raise TypeError(f"{pose_label} must be a dict")
            pose_unknown = set(pose_entry.keys()) - {"frame", "poses", "interpolation"}
            if pose_unknown:
                raise ValueError(f"{pose_label} has unknown keys {sorted(pose_unknown)}")
            channels = pose_entry.get("poses")
            if not isinstance(channels, dict) or not channels:
                raise ValueError(f"{pose_label}.poses must be a non-empty bone map")
            posed: dict[str, Any] = {}
            for bone_name, bone_pose in channels.items():
                if not isinstance(bone_name, str) or bone_name not in bone_set:
                    raise ValueError(f"{pose_label} references unknown bone {bone_name!r}")
                posed[bone_name] = _normalize_pose_channels(bone_pose, f"{pose_label}.poses[{bone_name!r}]")
            item = {"poses": posed}
            if "frame" in pose_entry and pose_entry["frame"] is not None:
                frame = _as_frame(pose_entry["frame"], f"{pose_label}.frame")
                if frame in seen_frames:
                    raise ValueError(f"{label} has duplicate pose frame {frame}")
                seen_frames.add(frame)
                item["frame"] = frame
            if "interpolation" in pose_entry and pose_entry["interpolation"] is not None:
                interp = str(pose_entry["interpolation"]).upper()
                if interp not in animation._INTERPOLATIONS:
                    raise ValueError(f"{pose_label}.interpolation {pose_entry['interpolation']!r} is not supported")
                item["interpolation"] = interp
            poses_out.append(item)

        item = {
            "name": name,
            "bones": bones,
            "bindings": bindings_out,
            "poses": poses_out,
            "location": list(_as_vec3(rig.get("location", (0.0, 0.0, 0.0)), f"{label}.location")),
            "rotation": list(_as_vec3(rig.get("rotation", (0.0, 0.0, 0.0)), f"{label}.rotation")),
        }
        if rig.get("collection") is not None:
            if not isinstance(rig["collection"], str) or not rig["collection"].strip():
                raise ValueError(f"{label}.collection must be a collection name")
            item["collection"] = rig["collection"]
        if rig.get("interpolation") is not None:
            interp = str(rig["interpolation"]).upper()
            if interp not in animation._INTERPOLATIONS:
                raise ValueError(f"{label}.interpolation {rig['interpolation']!r} is not supported")
            item["interpolation"] = interp
        normalized.append(item)
    return normalized


def _apply_limits(pose_bone: blinder.types.PoseBone, limits: dict[str, Any]) -> None:
    constraint = pose_bone.constraints.new("LIMIT_ROTATION")
    constraint.name = "BlinderLimitRotation"
    constraint.owner_space = "LOCAL"
    constraint.influence = 1.0
    for axis in _LIMIT_AXES:
        use_key = f"use_limit_{axis}"
        if use_key not in limits:
            setattr(constraint, use_key, False)
            continue
        setattr(constraint, use_key, bool(limits[use_key]))
        min_key = f"min_{axis}_deg"
        max_key = f"max_{axis}_deg"
        if min_key in limits:
            setattr(constraint, f"min_{axis}", math.radians(float(limits[min_key])))
        if max_key in limits:
            setattr(constraint, f"max_{axis}", math.radians(float(limits[max_key])))


def _stored_rolls(arm_obj: blinder.types.Object) -> dict[str, float]:
    """Bone roll is only on EditBone in Blender 5.3, so creation stores it."""
    raw = arm_obj.get(_ROLLS_PROP)
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    rolls: dict[str, float] = {}
    for name, value in parsed.items():
        try:
            rolls[str(name)] = float(value)
        except (TypeError, ValueError):
            continue
    return rolls


def _bone_records(arm_obj: blinder.types.Object) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for bone in arm_obj.data.bones:
        records.append(
            {
                "name": bone.name,
                "parent": None if bone.parent is None else bone.parent.name,
                "head": _round3(bone.head_local),
                "tail": _round3(bone.tail_local),
                "length": round(float(bone.length), 6),
            }
        )
    records.sort(key=lambda item: item["name"])
    return records


def _store_bind(mesh_obj: blinder.types.Object, arm_obj: blinder.types.Object, bone_name: str | None, method: str) -> None:
    world = mesh_obj.matrix_world.copy()
    flat = [float(world[row][col]) for row in range(4) for col in range(4)]
    mesh_obj[_BIND_ARMATURE] = arm_obj.name
    mesh_obj[_BIND_BONE] = "" if not bone_name else bone_name
    mesh_obj[_BIND_METHOD] = method
    if _BIND_SETTINGS in mesh_obj:
        del mesh_obj[_BIND_SETTINGS]
    mesh_obj[_BIND_WORLD] = json.dumps(flat)


def _clear_armature_binding(mesh_obj: blinder.types.Object, arm_obj: blinder.types.Object) -> None:
    bone_names = {bone.name for bone in arm_obj.data.bones}
    for group in list(mesh_obj.vertex_groups):
        if group.name in bone_names:
            mesh_obj.vertex_groups.remove(group)
    for modifier in list(mesh_obj.modifiers):
        if modifier.type == "ARMATURE" and getattr(modifier, "object", None) == arm_obj:
            mesh_obj.modifiers.remove(modifier)


def _parent_keep(child: blinder.types.Object, parent: blinder.types.Object, *, parent_type: str, parent_bone: str, keep_transform: bool) -> None:
    world = child.matrix_world.copy() if keep_transform else None
    child.parent = parent
    child.parent_type = parent_type
    child.parent_bone = parent_bone
    if keep_transform and world is not None:
        api.sync()
        child.matrix_world = world
    else:
        child.matrix_parent_inverse = Matrix.Identity(4)
    api.sync()


def _influence_limit(value):
    if type(value) is not int or not 1 <= value <= 32:
        raise ValueError("max_influences must be an integer from 1 through 32")
    return value


def _validate_locks(locks, bones, limit, count=None):
    """Check the entire patch before replacing any existing deform groups."""
    if not isinstance(locks, list) or not locks:
        raise ValueError("weight_locks must be a non-empty array")
    seen = set()
    for lock in locks:
        if not isinstance(lock, dict) or set(lock) != {"vertices", "weights"}:
            raise ValueError("Each lock requires vertices and weights")
        vertices, weights = lock["vertices"], lock["weights"]
        if not isinstance(vertices, list) or not vertices:
            raise ValueError("Lock vertices must be a non-empty index array")
        for index in vertices:
            if type(index) is not int or index < 0 or (count is not None and index >= count) or index in seen:
                raise ValueError(f"Invalid or repeated locked vertex {index!r}")
            seen.add(index)
        if not isinstance(weights, dict) or not weights or len(weights) > (limit or 32):
            raise ValueError("Lock weights must be a non-empty bone map within the influence limit")
        for name, weight in weights.items():
            if name not in bones or type(weight) not in (float, int) or not 0 < weight <= 1:
                raise ValueError(f"Invalid locked influence on {name!r}: {weight!r}")
        if abs(math.fsum(weights.values()) - 1) > 1e-6:
            raise ValueError("Locked weights must sum to one")
    return seen


def _skin_weights(mesh, transform, bones, method, falloff, limit, locks=None):
    """Compute segment distance in bulk. Diffusion only crosses mesh edges."""
    import numpy as np

    count = len(mesh.vertices)
    points = np.empty((count, 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", points.ravel())
    matrix = np.asarray(transform)
    points = points @ matrix[:3, :3].T + matrix[:3, 3]
    if method == "harmonic":
        from .skin_fields import harmonic

        edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
        mesh.edges.foreach_get("vertices", edges.ravel())
        order = {bone.name: i for i, bone in enumerate(bones)}
        indices, weights = harmonic(points, edges, order, locks, limit or 32)
        rows, slots = weights.nonzero()
        yield 0, rows, indices[rows, slots], weights[rows, slots]
        return
    heads = np.array([tuple(b.head_local) for b in bones])
    spans = np.array([tuple(b.tail_local) for b in bones]) - heads
    lengths = np.maximum(np.linalg.norm(spans, axis=1), 1e-6)
    directions = spans / lengths[:, None]
    batch = max(1, 131072 // len(bones))
    nearest = np.empty(count, dtype=int)

    def normalized(offset, weights):
        if limit and limit < len(bones):
            top = np.argsort(-weights, axis=1, kind="stable")[:, :limit]
            kept = np.zeros_like(weights)
            np.put_along_axis(kept, top, np.take_along_axis(weights, top, axis=1), axis=1)
            weights = kept
        totals = weights.sum(axis=1)
        empty = totals <= 1e-12
        weights[empty] = 0
        weights[empty, nearest[offset:offset + len(weights)][empty]] = 1
        weights[weights < totals[:, None] * 1e-4] = 0
        weights /= weights.sum(axis=1, keepdims=True)
        rows, cols = weights.nonzero()
        yield offset, rows, cols, weights[rows, cols]

    for start in range(0, count, batch):
        delta = points[start:start + batch, None, :] - heads
        along = np.einsum("ijk,jk->ij", delta, directions).clip(0, lengths)
        delta -= directions * along[:, :, None]
        squared = np.einsum("ijk,ijk->ij", delta, delta)
        nearest[start:start + batch] = squared.argmin(axis=1)
        if method == "diffusion":
            continue
        if method == "envelope":
            radius = np.maximum(lengths * .65, 1e-4) * falloff
            weights = np.maximum(0, 1 - np.sqrt(squared) / radius) ** 2
        else:
            sigma = max(lengths.mean() * .35 * falloff, 1e-4)
            weights = np.exp(-squared / (2 * sigma * sigma))
        yield from normalized(start, weights)

    if method == "diffusion" and count:
        if count * len(bones) > 32_000_000:
            raise ValueError("Diffusion exceeds 32M vertex-bone pairs; use envelope or split the mesh")
        edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
        mesh.edges.foreach_get("vertices", edges.ravel())
        source, target = np.concatenate((edges, edges[:, ::-1])).T
        conductance = 1 / np.maximum(np.linalg.norm(points[source] - points[target], axis=1), 1e-8)
        degree = np.bincount(target, conductance, minlength=count)
        conductance /= degree[target]
        weights = np.zeros((count, len(bones)), dtype=np.float32)
        weights[np.arange(count), nearest] = 1
        # Lazy random walk avoids alternation on bipartite grids. One column
        # at a time keeps scratch storage independent of edges * bone count.
        for col in np.unique(nearest):
            w = weights[:, col]
            for _ in range(max(1, round(min(8, falloff) * 8))):
                adjacent = np.bincount(target, conductance * w[source], minlength=count)
                w[:] = np.where(degree > 0, (w + adjacent) * .5, w)
        for start in range(0, count, batch):
            yield from normalized(start, weights[start:start + batch])


def _apply_pose_channel(pose_bone: blinder.types.PoseBone, channels: dict[str, Any], label: str) -> list[str]:
    written: list[str] = []
    if "location" in channels:
        pose_bone.location = Vector(_as_vec3(channels["location"], f"{label}.location"))
        written.append("location")
    if "scale" in channels:
        pose_bone.scale = Vector(_as_vec3(channels["scale"], f"{label}.scale"))
        written.append("scale")
    if "rotation" in channels or "rotation_degrees" in channels:
        if "rotation_degrees" in channels:
            degrees = _as_vec3(channels["rotation_degrees"], f"{label}.rotation_degrees")
            rotation = tuple(math.radians(component) for component in degrees)
        else:
            rotation = _as_vec3(channels["rotation"], f"{label}.rotation")
        if pose_bone.rotation_mode == "QUATERNION":
            pose_bone.rotation_quaternion = Euler(rotation, "XYZ").to_quaternion()
            written.append("rotation_quaternion")
        else:
            pose_bone.rotation_euler = Euler(rotation, pose_bone.rotation_mode)
            written.append("rotation_euler")
    if not written:
        raise ValueError(f"{label} must include location, rotation, rotation_degrees, or scale")
    return written


def _apply_pose_interpolation(arm_obj: blinder.types.Object, frames: set[int], interpolation: str) -> None:
    for fcurve in animation._action_fcurves(arm_obj):
        if not str(fcurve.data_path).startswith("pose.bones["):
            continue
        changed = False
        for key in fcurve.keyframe_points:
            frame = int(round(float(key.co[0])))
            if frame not in frames:
                continue
            key.interpolation = interpolation
            changed = True
        if changed and hasattr(fcurve, "update"):
            fcurve.update()


def _capture_posed_bones(arm_obj: blinder.types.Object, names: list[str]) -> dict[str, Any]:
    api.sync()
    world = arm_obj.matrix_world
    posed: dict[str, Any] = {}
    for name in names:
        pose_bone = arm_obj.pose.bones[name]
        if pose_bone.rotation_mode == "QUATERNION":
            euler = pose_bone.rotation_quaternion.to_euler("XYZ")
        else:
            euler = pose_bone.rotation_euler
        head = world @ Vector(pose_bone.head)
        tail = world @ Vector(pose_bone.tail)
        posed[name] = {
            "world_head": _round3(head),
            "world_tail": _round3(tail),
            "rotation_euler": _round3(euler),
        }
    return posed


def _limits_from_constraints(pose_bone: blinder.types.PoseBone) -> dict[str, Any] | None:
    for constraint in pose_bone.constraints:
        if constraint.type != "LIMIT_ROTATION":
            continue
        limits: dict[str, Any] = {}
        for axis in _LIMIT_AXES:
            if not getattr(constraint, f"use_limit_{axis}"):
                continue
            limits[f"use_limit_{axis}"] = True
            limits[f"min_{axis}_deg"] = round(math.degrees(float(getattr(constraint, f"min_{axis}"))), 6)
            limits[f"max_{axis}_deg"] = round(math.degrees(float(getattr(constraint, f"max_{axis}"))), 6)
        return limits or None
    return None


def _constraint_summary(pose_bone: blinder.types.PoseBone) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for constraint in pose_bone.constraints:
        item: dict[str, Any] = {
            "name": constraint.name,
            "type": constraint.type,
            "influence": round(float(constraint.influence), 6),
        }
        if constraint.type == "LIMIT_ROTATION":
            limits = _limits_from_constraints(pose_bone)
            if limits:
                item["limits"] = limits
        summaries.append(item)
    return summaries


def bind_rest_transform(mesh_obj: blinder.types.Object) -> tuple[list[float], list[float], list[float]]:
    """World location, XYZ euler, and scale captured when the mesh was bound."""
    raw = mesh_obj.get(_BIND_WORLD)
    matrix: Matrix | None = None
    if isinstance(raw, str) and raw:
        try:
            flat = json.loads(raw)
        except ValueError:
            flat = None
        if isinstance(flat, list) and len(flat) == 16:
            matrix = Matrix((flat[0:4], flat[4:8], flat[8:12], flat[12:16]))
    if matrix is None:
        matrix = mesh_obj.matrix_world.copy()
    return (
        _round3(matrix.to_translation()),
        _round3(matrix.to_euler("XYZ")),
        _round3(matrix.to_scale()),
    )


def create_armature(
    name: str,
    bones: list[dict[str, Any]],
    *,
    location: tuple[float, float, float] | list[float] = (0.0, 0.0, 0.0),
    rotation: tuple[float, float, float] | list[float] = (0.0, 0.0, 0.0),
    collection: str | None = None,
    replace: bool = True,
) -> dict[str, Any]:
    """Create an armature and its edit-bone hierarchy, then configure pose joints.

    ``bones`` entries accept ``name``, ``head``, ``tail``, optional ``parent``,
    ``connected``, ``roll`` (radians), ``rotation_mode`` (``XYZ`` or
    ``QUATERNION``, default ``XYZ``), and ``limits`` (local ``LIMIT_ROTATION``
    in degrees). Edit mode is used only while ``edit_bones`` are authored.
    """
    import blinder
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a non-empty string")
    if not isinstance(bones, list) or not bones:
        raise ValueError("'bones' must be a non-empty list")
    if not isinstance(replace, bool):
        raise TypeError("'replace' must be a boolean")
    normalized = [_normalize_bone(bone, index) for index, bone in enumerate(bones)]
    names = [bone["name"] for bone in normalized]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate bone names in armature")
    ordered = _topo_bones(normalized)
    loc = _as_vec3(location, "location")
    rot = _as_vec3(rotation, "rotation")
    if collection is not None and (not isinstance(collection, str) or not collection.strip()):
        raise ValueError("'collection' must be a collection name or None")

    arm_obj: blinder.types.Object | None = None
    with _preserve_mode_and_selection():
        try:
            existing = blinder.data.objects.get(name)
            if existing is not None:
                if not replace:
                    raise ValueError(f"Object {name!r} already exists")
                _delete_armature_object(existing)
            arm_data = blinder.data.armatures.new(name)
            arm_obj = blinder.data.objects.new(name, arm_data)
            arm_obj.name = name
            api._resolve_collection(collection).objects.link(arm_obj)
            arm_obj.location = Vector(loc)
            arm_obj.rotation_mode = "XYZ"
            arm_obj.rotation_euler = Euler(rot, "XYZ")
            arm_obj[RIG_PROP] = True
            api.sync()

            _enter_edit_mode(arm_obj)
            rolls: dict[str, float] = {}
            try:
                edit_bones = arm_obj.data.edit_bones
                for spec in ordered:
                    edit_bone = edit_bones.new(spec["name"])
                    edit_bone.head = Vector(spec["head"])
                    edit_bone.tail = Vector(spec["tail"])
                    edit_bone.use_deform = True
                    if spec.get("parent"):
                        edit_bone.parent = edit_bones[spec["parent"]]
                        edit_bone.use_connect = bool(spec["connected"])
                    edit_bone.roll = float(spec["roll"])
                for edit_bone in arm_obj.data.edit_bones:
                    rolls[edit_bone.name] = float(edit_bone.roll)
            finally:
                _force_object_mode()
            arm_obj[_ROLLS_PROP] = json.dumps(rolls)

            for spec in ordered:
                pose_bone = arm_obj.pose.bones[spec["name"]]
                pose_bone.rotation_mode = spec["rotation_mode"]
                if spec.get("limits"):
                    _apply_limits(pose_bone, spec["limits"])
            api.sync()
            result = {"armature": arm_obj.name, "bones": _bone_records(arm_obj)}
        except Exception:
            _force_object_mode()
            if arm_obj is not None and arm_obj.name in blinder.data.objects:
                try:
                    api.delete(arm_obj, purge_data=True)
                except Exception:
                    pass
            raise
    return result


def bind_rigid(
    mesh_obj: api.ObjectRef,
    armature_obj: api.ObjectRef,
    bone_name: str,
    *,
    method: str = "weights",
    keep_transform: bool = True,
) -> dict[str, Any]:
    """Bind a rigid part to one bone.

    ``weights`` (default) assigns every vertex to ``bone_name`` and adds an
    Armature modifier, which exports as a glTF / USD skin. ``bone_parent`` sets
    ``parent_type='BONE'`` instead. ``keep_transform`` preserves the mesh world
    matrix.
    """
    if not isinstance(bone_name, str) or not bone_name.strip():
        raise ValueError("'bone_name' must be a non-empty string")
    if method not in _RIGID_METHODS:
        raise ValueError(f"'method' must be one of {sorted(_RIGID_METHODS)}, got {method!r}")
    if not isinstance(keep_transform, bool):
        raise TypeError("'keep_transform' must be a boolean")
    mesh = _require_mesh(mesh_obj)
    arm = _require_armature(armature_obj)
    if mesh == arm:
        raise ValueError("Cannot bind an armature to itself")
    if bone_name not in arm.data.bones:
        raise KeyError(f"Armature {arm.name!r} has no bone {bone_name!r}")

    with _preserve_mode_and_selection():
        _clear_armature_binding(mesh, arm)
        if method == "weights":
            group = mesh.vertex_groups.new(name=bone_name)
            indexes = list(range(len(mesh.data.vertices)))
            if indexes:
                group.add(indexes, 1.0, "REPLACE")
            modifier = mesh.modifiers.new(name="Armature", type="ARMATURE")
            modifier.object = arm
            modifier.use_vertex_groups = True
            modifier.use_bone_envelopes = False
            _parent_keep(mesh, arm, parent_type="OBJECT", parent_bone="", keep_transform=keep_transform)
        else:
            _parent_keep(mesh, arm, parent_type="BONE", parent_bone=bone_name, keep_transform=keep_transform)
        _store_bind(mesh, arm, bone_name, method)
    return {"mesh": mesh.name, "armature": arm.name, "bone": bone_name, "method": method}


def bind_skinned(
    mesh_obj: api.ObjectRef,
    armature_obj: api.ObjectRef,
    *,
    method: str = "envelope",
    falloff: float = 1.0,
    max_influences: int | None = None,
    weight_locks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Skin ``mesh_obj`` to every deform bone with deterministic distance weights.

    Weights are seeded from bone-segment distance. ``envelope`` uses
    a smooth finite radius; ``nearest_bone`` uses a gaussian around the nearest
    segment. ``diffusion`` smooths nearest assignments along connected edges
    for up to 64 steps. Optional weight_locks replace complete rows after
    smoothing, leaving automatic weights elsewhere unchanged. With
    ``harmonic`` the locks instead drive the fit on every mesh island.
    All attach an Armature modifier and parent the mesh to the
    armature. This does not call ``blinder.ops.object.parent_set``.
    """
    if method not in _SKIN_METHODS:
        raise ValueError(f"'method' must be one of {sorted(_SKIN_METHODS)}, got {method!r}")
    if max_influences is not None:
        _influence_limit(max_influences)
    if (isinstance(falloff, bool) or not isinstance(falloff, (int, float))
            or not math.isfinite(falloff) or falloff <= 0):
        raise ValueError("'falloff' must be a positive number")
    falloff_value = float(falloff)
    mesh = _require_mesh(mesh_obj)
    arm = _require_armature(armature_obj)
    if mesh == arm:
        raise ValueError("Cannot bind an armature to itself")
    deform_bones = [bone for bone in arm.data.bones if bone.use_deform]
    if not deform_bones:
        raise ValueError(f"Armature {arm.name!r} has no deform bones")
    columns_by_name = {bone.name: i for i, bone in enumerate(deform_bones)}
    locked = set() if weight_locks is None else _validate_locks(
        weight_locks, columns_by_name, max_influences, len(mesh.data.vertices))
    if method == "harmonic" and (not locked or falloff_value != 1):
        raise ValueError("Harmonic binding requires weight_locks and no falloff adjustment")

    with _preserve_mode_and_selection():
        api.sync()
        transform = arm.matrix_world.inverted() @ mesh.matrix_world
        batches = list(_skin_weights(mesh.data, transform, deform_bones, method, falloff_value, max_influences,
                                     weight_locks))
        _clear_armature_binding(mesh, arm)
        groups = [mesh.vertex_groups.new(name=bone.name) for bone in deform_bones]
        for offset, rows, columns, weights in batches:
            for row, column, weight in zip(rows.tolist(), columns.tolist(), weights.tolist()):
                if offset + row not in locked:
                    groups[column].add([offset + row], weight, "REPLACE")
        for lock in weight_locks or ():
            for name, weight in lock["weights"].items():
                groups[columns_by_name[name]].add(lock["vertices"], weight, "REPLACE")
        modifier = mesh.modifiers.new(name="Armature", type="ARMATURE")
        modifier.object = arm
        modifier.use_vertex_groups = True
        modifier.use_bone_envelopes = False
        _parent_keep(mesh, arm, parent_type="OBJECT", parent_bone="", keep_transform=True)
        _store_bind(mesh, arm, None, method)
        settings = {"falloff": falloff_value}
        if weight_locks:
            settings["weight_locks"] = weight_locks
        if max_influences is not None:
            settings["max_influences"] = max_influences
        mesh[_BIND_SETTINGS] = json.dumps(settings)
        vertex_count = len(mesh.data.vertices)
        group_names = sorted(group.name for group in groups)
    return {
        "mesh": mesh.name,
        "armature": arm.name,
        "method": method,
        "vertex_groups": group_names,
        "vertex_count": vertex_count,
        "locked_vertices": len(locked),
    }


def set_pose(
    armature_obj: api.ObjectRef,
    poses: dict[str, dict[str, Any]],
    *,
    frame: int | None = None,
    interpolation: str = "LINEAR",
) -> dict[str, Any]:
    """Pose bones directly and optionally insert a keyed frame.

    ``rotation`` is radians. ``rotation_degrees`` is converted to radians.
    Quaternion bones receive the euler converted to a quaternion. When ``frame``
    is set, keys are written on the Blender 5.3 action slot and interpolation
    is applied on the pose-bone channelbag fcurves. The scene frame is restored.
    """
    if not isinstance(poses, dict) or not poses:
        raise ValueError("'poses' must be a non-empty dict of bone name to channels")
    interp = str(interpolation).upper()
    if interp not in animation._INTERPOLATIONS:
        raise ValueError(f"Unsupported interpolation {interpolation!r}. Expected one of {sorted(animation._INTERPOLATIONS)}")
    keyed_frame = None if frame is None else _as_frame(frame, "frame")
    arm = _require_armature(armature_obj)
    normalized: dict[str, dict[str, Any]] = {}
    for bone_name, channels in poses.items():
        if not isinstance(bone_name, str) or bone_name not in arm.pose.bones:
            raise KeyError(f"Armature {arm.name!r} has no pose bone {bone_name!r}")
        if not isinstance(channels, dict):
            raise TypeError(f"poses[{bone_name!r}] must be a dict")
        normalized[bone_name] = _normalize_pose_channels(channels, f"poses[{bone_name!r}]")

    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    names = list(normalized)
    with _preserve_mode_and_selection():
        previous_frame = int(scene.frame_current)
        try:
            view_layer = _view_layer()
            if arm.name in view_layer.objects:
                view_layer.objects.active = arm
            for bone_name, channels in normalized.items():
                written = _apply_pose_channel(arm.pose.bones[bone_name], channels, f"poses[{bone_name!r}]")
                if keyed_frame is not None:
                    for data_path in written:
                        arm.pose.bones[bone_name].keyframe_insert(data_path=data_path, frame=keyed_frame)
            if keyed_frame is not None:
                api.sync()
                _apply_pose_interpolation(arm, {keyed_frame}, interp)
                scene.frame_set(keyed_frame)
            api.sync()
            posed = _capture_posed_bones(arm, names)
        finally:
            if keyed_frame is not None and int(scene.frame_current) != previous_frame:
                scene.frame_set(previous_frame)
    return {"armature": arm.name, "frame": keyed_frame, "posed_bones": posed}


def reset_pose(armature_obj: api.ObjectRef) -> dict[str, Any]:
    """Reset every pose bone to identity location, rotation, and scale."""
    arm = _require_armature(armature_obj)
    names: list[str] = []
    with _preserve_mode_and_selection():
        for pose_bone in arm.pose.bones:
            pose_bone.location = Vector((0.0, 0.0, 0.0))
            pose_bone.scale = Vector((1.0, 1.0, 1.0))
            pose_bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            pose_bone.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
            if pose_bone.rotation_mode == "AXIS_ANGLE":
                pose_bone.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
            names.append(pose_bone.name)
        api.sync()
    return {"armature": arm.name, "bones": names}


def inspect_rig(armature_obj: api.ObjectRef) -> dict[str, Any]:
    """Return rest and posed world joints, constraints, and bound meshes."""
    arm = _require_armature(armature_obj)
    api.sync()
    world = arm.matrix_world.copy()
    rolls = _stored_rolls(arm)
    bones: list[dict[str, Any]] = []
    for bone in arm.data.bones:
        pose_bone = arm.pose.bones.get(bone.name)
        if pose_bone is not None and pose_bone.rotation_mode == "QUATERNION":
            euler = pose_bone.rotation_quaternion.to_euler("XYZ")
            rotation_mode = "QUATERNION"
        elif pose_bone is not None:
            euler = pose_bone.rotation_euler
            rotation_mode = str(pose_bone.rotation_mode)
        else:
            euler = Euler((0.0, 0.0, 0.0), "XYZ")
            rotation_mode = "XYZ"
        rest_head = world @ Vector(bone.head_local)
        rest_tail = world @ Vector(bone.tail_local)
        if pose_bone is not None:
            pose_head = world @ Vector(pose_bone.head)
            pose_tail = world @ Vector(pose_bone.tail)
            constraints = _constraint_summary(pose_bone)
        else:
            pose_head = rest_head
            pose_tail = rest_tail
            constraints = []
        bones.append(
            {
                "name": bone.name,
                "parent": None if bone.parent is None else bone.parent.name,
                "connected": bool(bone.use_connect),
                "roll": round(float(rolls.get(bone.name, 0.0)), 6),
                "length": round(float(bone.length), 6),
                "rotation_mode": rotation_mode,
                "rest_head": _round3(rest_head),
                "rest_tail": _round3(rest_tail),
                "head": _round3(pose_head),
                "tail": _round3(pose_tail),
                "rotation_euler": _round3(euler),
                "constraints": constraints,
            }
        )
    bones.sort(key=lambda item: item["name"])

    bound: list[dict[str, Any]] = []
    seen: set[str] = set()
    for obj in api.list_objects():
        if obj.type != "MESH":
            continue
        method = None
        bone_name = None
        if obj.get(_BIND_ARMATURE) == arm.name:
            method = str(obj.get(_BIND_METHOD) or "")
            bone_name = str(obj.get(_BIND_BONE) or "") or None
        elif obj.parent == arm and obj.parent_type == "BONE":
            method = "bone_parent"
            bone_name = obj.parent_bone or None
        elif any(mod.type == "ARMATURE" and getattr(mod, "object", None) == arm for mod in obj.modifiers):
            method = "weights"
            groups = [group.name for group in obj.vertex_groups if group.name in arm.data.bones]
            bone_name = groups[0] if len(groups) == 1 else None
            if len(groups) != 1:
                method = "nearest_bone"
        else:
            continue
        if obj.name in seen:
            continue
        seen.add(obj.name)
        item = {"mesh": obj.name, "method": method}
        if bone_name:
            item["bone"] = bone_name
        bound.append(item)
    bound.sort(key=lambda item: item["mesh"])
    return {
        "armature": arm.name,
        "location": _round3(arm.location),
        "rotation": _round3(arm.rotation_euler),
        "bones": bones,
        "bound_meshes": bound,
    }


def _extract_pose_clip(arm_obj: blinder.types.Object, bone_names: set[str]) -> list[dict[str, Any]]:
    grouped: dict[int, dict[str, dict[str, list[float | None]]]] = {}
    interpolations: list[str] = []
    for fcurve in animation._action_fcurves(arm_obj):
        match = _POSE_PATH.match(str(fcurve.data_path))
        if match is None:
            continue
        bone_name, attr = match.group(1), match.group(2)
        if bone_name not in bone_names:
            continue
        index = int(fcurve.array_index)
        width = 4 if attr == "rotation_quaternion" else 3
        if index < 0 or index >= width:
            continue
        channel = "rotation" if attr in ("rotation_euler", "rotation_quaternion") else attr
        for key in fcurve.keyframe_points:
            frame = int(round(float(key.co[0])))
            record = grouped.setdefault(frame, {}).setdefault(bone_name, {})
            vector = record.setdefault(channel, [None] * width)
            if attr == "rotation_quaternion":
                vector[index] = float(key.co[1])
            else:
                vector[index] = round(float(key.co[1]), 6)
            interpolations.append(str(key.interpolation))
    if not grouped:
        return []
    interpolation = interpolations[0] if interpolations and all(item == interpolations[0] for item in interpolations) else "LINEAR"
    poses: list[dict[str, Any]] = []
    for frame in sorted(grouped):
        bone_map: dict[str, Any] = {}
        for bone_name, channels in sorted(grouped[frame].items()):
            item: dict[str, Any] = {}
            for channel, values in channels.items():
                if channel == "rotation" and len(values) == 4:
                    if any(value is None for value in values):
                        continue
                    quat = values
                    euler = Quaternion((float(quat[0]), float(quat[1]), float(quat[2]), float(quat[3]))).to_euler("XYZ")
                    item["rotation"] = _round3(euler)
                    continue
                filled = [0.0 if value is None else float(value) for value in values[:3]]
                item[channel] = [round(component, 6) for component in filled]
            if item:
                bone_map[bone_name] = item
        if bone_map:
            poses.append({"frame": frame, "poses": bone_map, "interpolation": interpolation})
    return poses


def extract_rigs() -> list[dict[str, Any]]:
    """Build a Scene IR ``rigs`` list from tagged armatures in the live scene."""
    rigs: list[dict[str, Any]] = []
    for arm in api.list_objects(object_type="ARMATURE"):
        if not bool(arm.get(RIG_PROP)):
            continue
        bone_names = {bone.name for bone in arm.data.bones}
        rolls = _stored_rolls(arm)
        bones: list[dict[str, Any]] = []
        for bone in arm.data.bones:
            pose_bone = arm.pose.bones.get(bone.name)
            item: dict[str, Any] = {
                "name": bone.name,
                "head": _round3(bone.head_local),
                "tail": _round3(bone.tail_local),
                "parent": None if bone.parent is None else bone.parent.name,
                "connected": bool(bone.use_connect),
                "roll": round(float(rolls.get(bone.name, 0.0)), 6),
                "rotation_mode": "QUATERNION" if pose_bone is not None and pose_bone.rotation_mode == "QUATERNION" else "XYZ",
            }
            if pose_bone is not None and pose_bone.rotation_mode not in ("XYZ", "QUATERNION"):
                item["rotation_mode"] = "XYZ"
            if pose_bone is not None:
                limits = _limits_from_constraints(pose_bone)
                if limits:
                    item["limits"] = limits
            bones.append(item)
        bones.sort(key=lambda item: (item["parent"] is not None, item["name"]))
        bindings: list[dict[str, Any]] = []
        for obj in api.list_objects(object_type="MESH"):
            if obj.get(_BIND_ARMATURE) != arm.name and not (
                obj.parent == arm or any(mod.type == "ARMATURE" and getattr(mod, "object", None) == arm for mod in obj.modifiers)
            ):
                continue
            method = str(obj.get(_BIND_METHOD) or "")
            bone_name = str(obj.get(_BIND_BONE) or "")
            if not method:
                if obj.parent == arm and obj.parent_type == "BONE":
                    method = "bone_parent"
                    bone_name = obj.parent_bone or ""
                else:
                    method = "nearest_bone"
            binding: dict[str, Any] = {"mesh": obj.name, "method": method}
            if method in _SKIN_METHODS and _BIND_SETTINGS in obj:
                binding.update(json.loads(obj[_BIND_SETTINGS]))
            if method in _RIGID_METHODS and bone_name:
                binding["bone"] = bone_name
            bindings.append(binding)
        bindings.sort(key=lambda item: item["mesh"])
        rig: dict[str, Any] = {
            "name": arm.name,
            "location": _round3(arm.location),
            "rotation": _round3(arm.rotation_euler),
            "bones": bones,
            "bindings": bindings,
            "poses": _extract_pose_clip(arm, bone_names),
        }
        rigs.append(rig)
    rigs.sort(key=lambda item: item["name"])
    return rigs


def apply_rig_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Compile one normalized Scene IR rig onto meshes that already exist."""
    created = create_armature(
        spec["name"],
        spec["bones"],
        location=tuple(spec.get("location", (0.0, 0.0, 0.0))),
        rotation=tuple(spec.get("rotation", (0.0, 0.0, 0.0))),
        collection=spec.get("collection"),
        replace=True,
    )
    bindings: list[dict[str, Any]] = []
    for binding in spec.get("bindings", []):
        mesh = api.get_object(binding["mesh"])
        method = binding["method"]
        if method in _SKIN_METHODS:
            result = bind_skinned(mesh, created["armature"], method=method, falloff=float(binding.get("falloff", 1.0)),
                                  max_influences=binding.get("max_influences"), weight_locks=binding.get("weight_locks"))
        else:
            result = bind_rigid(
                mesh,
                created["armature"],
                binding["bone"],
                method=method,
                keep_transform=bool(binding.get("keep_transform", True)),
            )
        bindings.append(result)
    default_interp = str(spec.get("interpolation", "LINEAR"))
    frames: list[int] = []
    for pose_entry in spec.get("poses", []):
        result = set_pose(
            created["armature"],
            pose_entry["poses"],
            frame=pose_entry.get("frame"),
            interpolation=pose_entry.get("interpolation", default_interp),
        )
        if result["frame"] is not None:
            frames.append(int(result["frame"]))
    return {
        "armature": created["armature"],
        "bone_count": len(created["bones"]),
        "bindings": bindings,
        "pose_frames": frames,
    }


__all__ = [
    "RIG_PROP",
    "apply_rig_spec",
    "bind_rest_transform",
    "bind_rigid",
    "bind_skinned",
    "create_armature",
    "extract_rigs",
    "inspect_rig",
    "normalize_rigs",
    "reset_pose",
    "set_pose",
]
