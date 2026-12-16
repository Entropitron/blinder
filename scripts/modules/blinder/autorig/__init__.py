# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Template auto-rig. Skinning is ``blinder.rigging.bind_skinned``."""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from .checks import mesh_edges, summarize_weights, verdict_for, vertex_weight_rows
from .joints import place_joints
from .templates import (
    BUILTIN_NAMES,
    TemplateError,
    joint_names,
    list_builtin,
    load_builtin,
    load_document,
    mirror_map,
    validate_template,
)
from .weights import plan_rows, rows_to_locks, symmetrize_rows
from .pose import pose


DESCRIPTION = (
    "Build a skeleton from a body template, place joints from the mesh, and bind skin weights "
    "through blinder_rig bind_skinned. "
    "action is exactly one of templates, create, adjust, weights, edit_weights, check, template_save, remove. "
    "template is biped, quadruped, bird, custom, or a saved template name. "
    "custom uses the built-in custom arm, or the inline custom object when it is given. "
    "weights.method is geodesic_voxel (default), bone_heat, proximity, from_regions, or blender_auto. "
    "max_influences defaults to 4. "
    "geodesic_voxel writes distance weights first, then a voxel geodesic when the grid stays under 4096 cells. "
    "check reports weight sum error, influence counts, and zero-weight vertices. "
    "There is no pose library."
)

PROP = "blinder_autorig"
_ROLLS = "blinder_bone_rolls"
_ACTIONS = (
    "templates",
    "create",
    "adjust",
    "weights",
    "edit_weights",
    "check",
    "template_save",
    "remove",
)
_METHODS = ("geodesic_voxel", "bone_heat", "proximity", "from_regions", "blender_auto")
_EDIT_OPS = ("set", "add", "scale", "smooth", "normalize", "limit_influences")
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
_CREATE_KEYS = (
    "mesh", "template", "custom", "name", "placement", "weights", "controls", "collection", "display",
)
_PLACE_KEYS = ("method", "landmarks", "snap_to_medial", "orientation", "scale", "symmetry")
_WEIGHT_KEYS = (
    "mesh", "rig", "method", "proxy", "max_influences", "min_weight", "falloff",
    "region_hints", "rigid_parts", "smooth", "volume_preserve", "symmetrize",
)
_ADJUST_KEYS = ("rig", "joints", "mirror")
_CHECK_KEYS = ("mesh", "rig", "poses", "metrics", "thresholds", "renders", "write_fields")
_EDIT_KEYS = ("object", "bone", "region", "op", "value")
_SAVE_KEYS = ("rig", "name", "description")
_REMOVE_KEYS = ("rig", "keep_weights")

__all__ = ["DESCRIPTION", "autorig", "pose"]


def autorig(
    *,
    action: dict[str, Any] | None = None,
    dry_run: bool = False,
    verify: Any = None,
    checkpoint: Any = None,
    device: Any = None,
    threads: Any = None,
    seed: int = 0,
    request_id: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Run one ``blinder_autorig`` action."""
    started = time.perf_counter()
    try:
        if extra:
            unknown = sorted(extra)
            _fail("INVALID_PARAM", f"Unknown key {unknown[0]!r}.", unknown[0], {"valid_keys": ["action"]})
        if not isinstance(dry_run, bool):
            _fail("INVALID_PARAM", "dry_run must be a boolean.", "dry_run", {})
        if type(seed) is not int:
            _fail("INVALID_PARAM", "seed must be an integer.", "seed", {})
        if request_id is not None and not isinstance(request_id, str):
            _fail("INVALID_PARAM", "request_id must be a string.", "request_id", {})
        _checkpoint_name(checkpoint)
        if not isinstance(action, dict):
            _fail("INVALID_PARAM", "action must be an object with one of " + ", ".join(_ACTIONS) + ".", "action", {})
        unknown = sorted(set(action) - set(_ACTIONS))
        if unknown:
            _fail("INVALID_PARAM", f"Unknown action {unknown[0]!r}.", f"action.{unknown[0]}", {"valid": list(_ACTIONS)})
        chosen = [key for key in _ACTIONS if key in action]
        if len(chosen) != 1:
            _fail("INVALID_PARAM", "action needs exactly one of " + ", ".join(_ACTIONS) + ".", "action", {})
        key = chosen[0]
        body = action[key]
        if body is None:
            body = {}
        if not isinstance(body, dict):
            _fail("INVALID_PARAM", f"action.{key} must be an object.", f"action.{key}", {})
        warnings: list[dict[str, str]] = []
        if verify is not None:
            warnings.append({
                "code": "UNSUPPORTED_IN_V1",
                "message": "verify renders are not part of blinder_autorig.",
            })
        _ = (device, threads)
        if key == "templates":
            result = _templates(body)
        elif key == "create":
            result = _create(body, dry_run=dry_run, warnings=warnings)
        elif key == "adjust":
            result = _adjust(body, dry_run=dry_run, warnings=warnings)
        elif key == "weights":
            result = _weights(body, dry_run=dry_run, warnings=warnings)
        elif key == "edit_weights":
            result = _edit_weights(body, dry_run=dry_run, warnings=warnings)
        elif key == "check":
            result = _check(body, warnings=warnings)
        elif key == "template_save":
            result = _template_save(body, dry_run=dry_run, warnings=warnings)
        else:
            result = _remove(body, dry_run=dry_run, warnings=warnings)
        committed = bool(result.get("committed"))
        if committed and checkpoint is not False:
            label = checkpoint if isinstance(checkpoint, str) else f"autorig {key}"
            result["checkpoint"] = _undo(label)
        return _envelope(result, request_id, seed, started, warnings)
    except TemplateError as exc:
        return exc_dict(exc, request_id)


def exc_dict(exc: TemplateError, request_id: str | None) -> dict[str, Any]:
    return {
        "ok": False,
        "request_id": request_id,
        "committed": False,
        "warnings": [],
        "error": {
            "code": exc.code,
            "message": exc.message,
            "path": exc.path,
            "details": exc.details,
            "hint": exc.details.get("hint", ""),
        },
    }


def _envelope(result: dict[str, Any], request_id: str | None, seed: int, started: float, warnings: list[dict[str, str]]) -> dict[str, Any]:
    merged = list(warnings)
    for item in result.get("warnings") or []:
        if item not in merged:
            merged.append(item)
    result["ok"] = True
    result["request_id"] = request_id
    result["warnings"] = merged
    result["device"] = {
        "used": "cpu",
        "name": "numpy",
        "queued_ms": 0,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
    }
    result["determinism"] = {"seed": int(seed)}
    return result


def _templates(body: dict[str, Any]) -> dict[str, Any]:
    _keys(body, "action.templates", ())
    saved = _saved_summaries()
    return {"committed": False, "templates": list_builtin() + saved}


def _create(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.create", _CREATE_KEYS)
    meshes = _meshes(body.get("mesh"), "action.create.mesh")
    template = _resolve_template(body.get("template"), body.get("custom"))
    placement = _placement_args(body.get("placement"), template)
    weight_args = _weight_args(body.get("weights"), require_targets=False)
    controls = body.get("controls")
    if controls is not None:
        if not isinstance(controls, dict):
            _fail("INVALID_PARAM", "controls must be an object.", "action.create.controls", {})
        if controls.get("ik"):
            warnings.append({
                "code": "UNSUPPORTED_IN_V1",
                "message": "controls.ik is not created by blinder_autorig.",
            })
    display = body.get("display") or {}
    if not isinstance(display, dict):
        _fail("INVALID_PARAM", "display must be an object.", "action.create.display", {})
    shape = display.get("bone_shape", "octahedral")
    if shape not in ("octahedral", "stick"):
        _fail("INVALID_PARAM", "display.bone_shape must be octahedral or stick.", "action.create.display.bone_shape", {})
    collection = body.get("collection")
    if collection is not None and (not isinstance(collection, str) or not collection.strip()):
        _fail("INVALID_PARAM", "collection must be a collection name.", "action.create.collection", {})
    rig_name = body.get("name") or f"{meshes[0].name}_Rig"
    if not isinstance(rig_name, str) or not rig_name.strip():
        _fail("INVALID_PARAM", "name must be a non-empty string.", "action.create.name", {})
    points = _concat_world(meshes)
    placed = place_joints(template, points, **placement)
    for name in placed["outside"]:
        warnings.append({
            "code": "PLACEMENT_OUTSIDE_MESH",
            "message": f"Joint {name} stayed far from the mesh. Pass a landmark or move it with adjust.",
        })
    preview = None
    if weight_args is not None:
        preview = _preview_weights(_world_points(meshes[0]), meshes[0], placed["bones"], weight_args, template)
        if preview.get("warning"):
            warnings.append(preview["warning"])
    if dry_run:
        return {
            "committed": False,
            "rig": rig_name,
            "template": {"name": template["name"], "version": int(template.get("version", 1))},
            "bones": len(placed["bones"]),
            "joint_names": [bone["name"] for bone in placed["bones"]],
            "placement": placed["placement"],
            "landmarks_used": placed["landmarks_used"],
            "landmarks_missing": placed["landmarks_missing"],
            "weights": None if preview is None else preview["summary"],
            "warnings": warnings,
        }
    import blinder

    if blinder.data.objects.get(rig_name) is not None:
        _fail(
            "RIG_EXISTS",
            f"Object {rig_name!r} already exists.",
            "action.create.name",
            {"hint": "adjust or remove"},
        )
    from blinder.rigging import create_armature

    created = create_armature(
        rig_name,
        placed["bones"],
        collection=collection,
    )
    arm = blinder.data.objects[created["armature"]]
    _display(arm, shape, bool(display.get("in_front", False)))
    _store(arm, template, [mesh.name for mesh in meshes], weight_args, points)
    skinned = None
    if weight_args is not None:
        try:
            skinned = _bind_meshes(meshes, arm, weight_args, template, warnings)
        except TemplateError:
            _remove_object(arm, keep_weights=False)
            raise
        except (ValueError, KeyError, TypeError, RuntimeError) as exc:
            _remove_object(arm, keep_weights=False)
            _fail("INVALID_PARAM", str(exc), "action.create.weights", {"hint": "proximity"})
    from blinder import api

    api.sync()
    return {
        "committed": True,
        "rig": arm.name,
        "template": {"name": template["name"], "version": int(template.get("version", 1))},
        "bones": len(arm.data.bones),
        "joint_names": [bone["name"] for bone in placed["bones"]],
        "placement": placed["placement"],
        "landmarks_used": placed["landmarks_used"],
        "landmarks_missing": placed["landmarks_missing"],
        "weights": None if skinned is None else skinned,
        "armatures": [arm.name],
        "warnings": warnings,
    }


def _adjust(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.adjust", _ADJUST_KEYS)
    arm = _armature(body.get("rig"), "action.adjust.rig")
    joints = body.get("joints") or []
    if not isinstance(joints, list):
        _fail("INVALID_PARAM", "joints must be a list.", "action.adjust.joints", {})
    mirror = body.get("mirror", False)
    if not isinstance(mirror, bool):
        _fail("INVALID_PARAM", "mirror must be a boolean.", "action.adjust.mirror", {})
    state = _load_state(arm)
    explicit = []
    for index, item in enumerate(joints):
        if not isinstance(item, dict):
            _fail("INVALID_PARAM", "each joint edit must be an object.", f"action.adjust.joints[{index}]", {})
        unknown = set(item) - {"name", "position", "roll_deg"}
        if unknown:
            _fail("INVALID_PARAM", f"Unknown joint key {sorted(unknown)[0]!r}.", f"action.adjust.joints[{index}]", {})
        name = item.get("name")
        if not isinstance(name, str) or name not in arm.data.bones:
            _fail("INVALID_PARAM", f"Rig has no joint {name!r}.", f"action.adjust.joints[{index}].name", {})
        if "position" in item:
            _vec3(item["position"], f"action.adjust.joints[{index}].position")
        if "roll_deg" in item and (isinstance(item["roll_deg"], bool) or not isinstance(item["roll_deg"], (int, float))):
            _fail("INVALID_PARAM", "roll_deg must be a number.", f"action.adjust.joints[{index}].roll_deg", {})
        explicit.append(item)
    if dry_run:
        return {"committed": False, "rig": arm.name, "joints": [item["name"] for item in explicit], "warnings": warnings}
    _apply_joint_edits(arm, explicit, mirror=mirror, state=state)
    heads = {bone.name: [float(v) for v in (arm.matrix_world @ bone.head_local)] for bone in arm.data.bones}
    return {"committed": True, "rig": arm.name, "heads": heads, "warnings": warnings}


def _weights(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.weights", _WEIGHT_KEYS)
    weight_args = _weight_args(body, require_targets=True)
    assert weight_args is not None
    meshes = _meshes(weight_args["mesh"], "action.weights.mesh")
    arm = _armature(weight_args["rig"], "action.weights.rig")
    template = _load_state(arm).get("template") or {"name": arm.name, "version": 1, "joints": [], "symmetry": "none"}
    if dry_run:
        points = _concat_world(meshes)
        bones = _bone_dicts(arm)
        preview = _preview_weights(points, meshes[0], bones, weight_args, template)
        if preview.get("warning"):
            warnings.append(preview["warning"])
        return {"committed": False, "rig": arm.name, "weights": preview["summary"], "warnings": warnings}
    summary = _bind_meshes(meshes, arm, weight_args, template, warnings)
    return {"committed": True, "rig": arm.name, "weights": summary, "warnings": warnings}


def _edit_weights(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.edit_weights", _EDIT_KEYS)
    mesh = _mesh(body.get("object"), "action.edit_weights.object")
    bone = body.get("bone")
    if not isinstance(bone, str) or not bone.strip():
        _fail("INVALID_PARAM", "bone must be a vertex group name.", "action.edit_weights.bone", {})
    op = body.get("op")
    if op not in _EDIT_OPS:
        _fail("INVALID_PARAM", f"op must be one of {list(_EDIT_OPS)}.", "action.edit_weights.op", {"valid": list(_EDIT_OPS)})
    value = body.get("value")
    if op in ("set", "add", "scale") and (isinstance(value, bool) or not isinstance(value, (int, float))):
        _fail("INVALID_PARAM", f"{op} needs a numeric value.", "action.edit_weights.value", {})
    region = _region_indices(mesh, body.get("region"))
    if dry_run:
        return {"committed": False, "object": mesh.name, "bone": bone, "op": op, "vertices": len(region), "warnings": warnings}
    rows = vertex_weight_rows(mesh, None)
    _apply_weight_op(mesh, rows, bone, op, value, region)
    _write_rows(mesh, rows)
    summary = summarize_weights(vertex_weight_rows(mesh, None), max_influences=4, edges=mesh_edges(mesh.data))
    return {"committed": True, "object": mesh.name, "bone": bone, "op": op, "weights": summary, "warnings": warnings}


def _check(body: dict[str, Any], *, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.check", _CHECK_KEYS)
    mesh = _mesh(body.get("mesh"), "action.check.mesh")
    arm = _armature(body.get("rig"), "action.check.rig")
    for key in ("poses", "metrics", "thresholds", "renders", "write_fields"):
        if key in body and key != "write_fields":
            warnings.append({
                "code": "UNSUPPORTED_IN_V1",
                "message": f"check.{key} is not evaluated. Weight sums and influence counts are returned.",
            })
    if body.get("write_fields"):
        warnings.append({
            "code": "UNSUPPORTED_IN_V1",
            "message": "check.write_fields is not written by this action.",
        })
    state = _load_state(arm)
    limit = int(state.get("max_influences") or 4)
    bone_names = {bone.name for bone in arm.data.bones}
    summary = summarize_weights(
        vertex_weight_rows(mesh, bone_names),
        max_influences=limit,
        edges=mesh_edges(mesh.data),
    )
    verdict, failed, weight_warnings = verdict_for(summary)
    warnings.extend(weight_warnings)
    return {
        "committed": False,
        "rig": arm.name,
        "mesh": mesh.name,
        "poses": [],
        "weights": summary,
        "verdict": verdict,
        "failed": failed,
        "warnings": warnings,
    }


def _template_save(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.template_save", _SAVE_KEYS)
    arm = _armature(body.get("rig"), "action.template_save.rig")
    name = body.get("name")
    if not isinstance(name, str) or not _NAME.match(name):
        _fail("INVALID_PARAM", "name must match [A-Za-z0-9_-]+.", "action.template_save.name", {})
    if name in BUILTIN_NAMES:
        _fail("INVALID_PARAM", f"{name!r} is a built-in template.", "action.template_save.name", {"hint": "choose another name"})
    description = body.get("description")
    if description is not None and not isinstance(description, str):
        _fail("INVALID_PARAM", "description must be a string.", "action.template_save.description", {})
    document = _document_from_arm(arm, name, description)
    path = _saved_dir() / f"{name}.json"
    if dry_run:
        return {"committed": False, "name": name, "path": str(path), "joints": joint_names(document), "warnings": warnings}
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return {"committed": True, "name": name, "path": str(path), "joints": joint_names(document), "warnings": warnings}


def _remove(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.remove", _REMOVE_KEYS)
    arm = _armature(body.get("rig"), "action.remove.rig")
    keep = body.get("keep_weights", False)
    if not isinstance(keep, bool):
        _fail("INVALID_PARAM", "keep_weights must be a boolean.", "action.remove.keep_weights", {})
    rig_name = arm.name
    if dry_run:
        return {"committed": False, "rig": rig_name, "keep_weights": keep, "warnings": warnings}
    _remove_object(arm, keep_weights=keep)
    return {"committed": True, "rig": rig_name, "keep_weights": keep, "warnings": warnings}


def _bind_meshes(meshes: list[Any], arm: Any, params: dict[str, Any], template: dict[str, Any], warnings: list[dict[str, str]]) -> dict[str, Any]:
    from blinder.rigging import bind_rigid, bind_skinned

    rigid = set(params["rigid_parts"])
    bone_names = [bone.name for bone in arm.data.bones]
    summaries = []
    method_used = params["method"]
    for mesh in meshes:
        if mesh.name in rigid:
            bone = _nearest_bone_name(mesh, arm)
            bind_rigid(mesh, arm, bone, method="weights")
            summaries.append({"mesh": mesh.name, "rigid": bone})
            continue
        skin_method = "diffusion" if params["method"] == "bone_heat" else "nearest_bone"
        names = set(bone_names)
        prior = vertex_weight_rows(mesh, names) if params["method"] == "from_regions" else None
        bind_skinned(
            mesh,
            arm,
            method=skin_method,
            falloff=params["falloff"],
            max_influences=params["max_influences"],
        )
        from blinder import api

        api.sync()
        used = "bone_heat" if params["method"] == "bone_heat" else "proximity"
        if params["method"] == "blender_auto":
            warnings.append({
                "code": "UNSUPPORTED_IN_V1",
                "message": "blender_auto is not called headless. Distance weights were written.",
            })
        locks, used_locks, warning = _locks_for(mesh, arm, params, template, bone_names, prior)
        if warning:
            warnings.append(warning)
        if locks:
            bind_skinned(
                mesh,
                arm,
                method=skin_method,
                falloff=params["falloff"],
                max_influences=params["max_influences"],
                weight_locks=locks,
            )
            used = used_locks
        method_used = used
        bone_set = set(bone_names)
        summary = summarize_weights(
            vertex_weight_rows(mesh, bone_set),
            max_influences=params["max_influences"],
            edges=mesh_edges(mesh.data),
        )
        summary["mesh"] = mesh.name
        summary["method"] = used
        summaries.append(summary)
        _, _, weight_warnings = verdict_for(summary)
        warnings.extend(weight_warnings)
    _store_method(arm, method_used, params["max_influences"])
    first = next((item for item in summaries if "sum_error_max" in item), summaries[0] if summaries else {})
    report = dict(first)
    report["method"] = method_used
    report["meshes"] = [item.get("mesh") for item in summaries]
    report["unweighted_verts"] = int(report.get("zero_weight_verts", 0))
    modifiers = []
    for mesh in meshes:
        modifiers.extend(mod for mod in mesh.modifiers if mod.type == "ARMATURE" and getattr(mod, "object", None) == arm)
    report["armature_modifiers"] = len(modifiers)
    return report


def _locks_for(
    mesh: Any,
    arm: Any,
    params: dict[str, Any],
    template: dict[str, Any],
    bone_names: list[str],
    prior: list[dict[str, float]] | None,
) -> tuple[list[dict[str, Any]] | None, str, dict[str, str] | None]:
    method = params["method"]
    if method in ("proximity", "bone_heat", "blender_auto"):
        return None, "proximity" if method != "bone_heat" else "bone_heat", None
    names = set(bone_names)
    if method == "from_regions":
        if prior and all(row and abs(math.fsum(row.values()) - 1.0) <= 1e-3 for row in prior):
            locks = rows_to_locks(prior, params["max_influences"])
            if locks and _locks_ok(locks, names, len(mesh.data.vertices), params["max_influences"]):
                return locks, "from_regions", None
        return None, "proximity", {
            "code": "REGION_EMPTY",
            "message": "from_regions found no complete bone vertex groups. Distance weights were kept.",
        }
    if params.get("proxy") is False:
        return None, "proximity", None
    points = _world_points(mesh)
    bones = _bone_dicts(arm)
    rows, solved = plan_rows(
        points,
        mesh_edges(mesh.data),
        bones,
        method="geodesic_voxel",
        max_influences=params["max_influences"],
        min_weight=params["min_weight"],
        max_cells=params["max_cells"],
    )
    if rows is None or solved != "geodesic_voxel":
        return None, "proximity", {
            "code": "MESH_NOT_VOXELIZABLE",
            "message": "The voxel geodesic was not used. Distance weights from bind_skinned were kept.",
            "hint": "proximity",
        }
    if _want_symmetry(params, template, points):
        axis_name = template.get("symmetry", "x")
        if isinstance(params.get("symmetrize"), dict) and params["symmetrize"].get("axis") in ("x", "y", "z"):
            axis_name = params["symmetrize"]["axis"]
        axis = {"x": 0, "y": 1, "z": 2}[axis_name]
        center = float((points[:, axis].min() + points[:, axis].max()) * 0.5)
        rows = symmetrize_rows(points, rows, mirror_map(template), axis, center)
    locks = rows_to_locks(rows, params["max_influences"])
    if not locks or not _locks_ok(locks, names, len(points), params["max_influences"]):
        return None, "proximity", {
            "code": "MESH_NOT_VOXELIZABLE",
            "message": "Voxel weights could not be locked. Distance weights from bind_skinned were kept.",
            "hint": "proximity",
        }
    return locks, "geodesic_voxel", None


def _locks_ok(locks: list[dict[str, Any]], names: set[str], count: int, limit: int) -> bool:
    seen: set[int] = set()
    for lock in locks:
        if set(lock) != {"vertices", "weights"}:
            return False
        vertices = lock["vertices"]
        if not isinstance(vertices, list) or not vertices:
            return False
        for index in vertices:
            if type(index) is not int or index < 0 or index >= count or index in seen:
                return False
            seen.add(index)
        weights = lock["weights"]
        if not isinstance(weights, dict) or not weights or len(weights) > limit:
            return False
        for name, weight in weights.items():
            if name not in names or type(weight) is not float or not 0.0 < weight <= 1.0:
                return False
        if abs(math.fsum(weights.values()) - 1.0) > 1e-6:
            return False
    return bool(seen)


def _want_symmetry(params: dict[str, Any], template: dict[str, Any], points: np.ndarray) -> bool:
    flag = params.get("symmetrize")
    if flag is False:
        return False
    axis_name = template.get("symmetry", "none")
    if isinstance(flag, dict) and flag.get("axis") in ("x", "y", "z"):
        axis_name = flag["axis"]
    if axis_name not in ("x", "y", "z"):
        return False
    if flag is True or isinstance(flag, dict):
        return True
    return _mirror_close(points, {"x": 0, "y": 1, "z": 2}[axis_name])


def _mirror_close(points: np.ndarray, axis: int) -> bool:
    if len(points) == 0 or len(points) > 4000:
        return False
    center = float((points[:, axis].min() + points[:, axis].max()) * 0.5)
    reflected = np.array(points, copy=True)
    reflected[:, axis] = (2.0 * center) - reflected[:, axis]
    step = max(1, len(points) // 64)
    diagonal = float(np.linalg.norm(points.max(axis=0) - points.min(axis=0)))
    tolerance = max(1e-3, 0.03 * diagonal)
    for point in reflected[::step]:
        if float(np.min(np.linalg.norm(points - point, axis=1))) > tolerance:
            return False
    return True


def _preview_weights(points: np.ndarray, mesh: Any, bones: list[dict[str, Any]], params: dict[str, Any], template: dict[str, Any]) -> dict[str, Any]:
    if params["method"] == "bone_heat":
        summary = {"method": "bone_heat", "preview": True, "vertex_count": int(len(points)), "max_influences": params["max_influences"]}
        return {"summary": summary, "warning": None}
    rows, solved = plan_rows(
        points,
        mesh_edges(mesh.data),
        bones,
        method="geodesic_voxel" if params["method"] == "geodesic_voxel" and params.get("proxy") is not False else "proximity",
        max_influences=params["max_influences"],
        min_weight=params["min_weight"],
        max_cells=params["max_cells"],
    )
    warning = None
    if params["method"] == "geodesic_voxel" and solved != "geodesic_voxel":
        warning = {
            "code": "MESH_NOT_VOXELIZABLE",
            "message": "Preview kept distance weights.",
            "hint": "proximity",
        }
    if rows is None:
        rows = []
    summary = summarize_weights(rows, max_influences=params["max_influences"], edges=mesh_edges(mesh.data))
    summary["method"] = solved
    summary["preview"] = True
    summary["template"] = template.get("name")
    return {"summary": summary, "warning": warning}


def _weight_args(value: Any, *, require_targets: bool) -> dict[str, Any] | None:
    if value is False:
        if require_targets:
            _fail("INVALID_PARAM", "weights needs mesh and rig.", "action.weights", {})
        return None
    if value is None:
        value = {}
    if not isinstance(value, dict):
        _fail("INVALID_PARAM", "weights must be an object or false.", "weights", {})
    _keys(value, "weights", _WEIGHT_KEYS)
    method = value.get("method", "geodesic_voxel")
    if method not in _METHODS:
        _fail("INVALID_PARAM", f"method must be one of {list(_METHODS)}.", "weights.method", {"valid": list(_METHODS)})
    limit = value.get("max_influences", 4)
    if type(limit) is not int or not 1 <= limit <= 32:
        _fail("INVALID_PARAM", "max_influences must be an integer from 1 through 32.", "weights.max_influences", {})
    minimum = value.get("min_weight", 0.01)
    if isinstance(minimum, bool) or not isinstance(minimum, (int, float)) or not 0.0 <= float(minimum) < 1.0:
        _fail("INVALID_PARAM", "min_weight must be a number in [0, 1).", "weights.min_weight", {})
    falloff = _sharpness(value.get("falloff", 1.0))
    proxy = value.get("proxy", {})
    max_cells = 4096
    if proxy is False:
        pass
    elif proxy is None or isinstance(proxy, dict):
        if isinstance(proxy, dict) and "max_cells" in proxy:
            raw_cells = proxy["max_cells"]
            if isinstance(raw_cells, bool) or not isinstance(raw_cells, (int, float)) or raw_cells < 1:
                _fail("INVALID_PARAM", "proxy.max_cells must be a positive number.", "weights.proxy.max_cells", {})
            max_cells = min(4096, int(raw_cells))
    else:
        _fail("INVALID_PARAM", "proxy must be an object or false.", "weights.proxy", {})
    rigid = value.get("rigid_parts") or []
    if not isinstance(rigid, list) or any(not isinstance(item, str) for item in rigid):
        _fail("INVALID_PARAM", "rigid_parts must be a list of object names.", "weights.rigid_parts", {})
    symmetrize = value.get("symmetrize", None)
    if symmetrize is not None and not isinstance(symmetrize, (bool, dict)):
        _fail("INVALID_PARAM", "symmetrize must be a boolean or {axis}.", "weights.symmetrize", {})
    mesh = value.get("mesh")
    rig = value.get("rig")
    if require_targets:
        if mesh is None or rig is None:
            _fail("INVALID_PARAM", "weights needs mesh and rig.", "action.weights", {})
    return {
        "mesh": mesh,
        "rig": rig,
        "method": method,
        "max_influences": limit,
        "min_weight": float(minimum),
        "falloff": falloff,
        "proxy": proxy,
        "max_cells": max_cells,
        "region_hints": value.get("region_hints", True) is not False,
        "rigid_parts": list(rigid),
        "symmetrize": symmetrize,
    }


def _sharpness(value: Any) -> float:
    if isinstance(value, dict):
        _keys(value, "weights.falloff", ("sharpness", "joint_blend_m"))
        value = value.get("sharpness", 1.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0.0:
        _fail("INVALID_PARAM", "falloff sharpness must be a positive number.", "weights.falloff", {})
    return float(value)


def _placement_args(value: Any, template: dict[str, Any]) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        _fail("INVALID_PARAM", "placement must be an object.", "action.create.placement", {})
    _keys(value, "placement", _PLACE_KEYS)
    method = value.get("method", "hybrid")
    if method not in ("landmarks", "proportions", "hybrid"):
        _fail("INVALID_PARAM", "placement.method must be landmarks, proportions, or hybrid.", "placement.method", {})
    landmarks = {}
    for index, item in enumerate(value.get("landmarks") or []):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            _fail("INVALID_PARAM", "each landmark needs a name and a point.", f"placement.landmarks[{index}]", {})
        landmarks[item["name"]] = np.array(_vec3(item.get("point"), f"placement.landmarks[{index}].point"), dtype=np.float64)
    snap = value.get("snap_to_medial", True)
    if not isinstance(snap, bool):
        _fail("INVALID_PARAM", "snap_to_medial must be a boolean.", "placement.snap_to_medial", {})
    scale = value.get("scale", "auto")
    scale_value = None
    if scale != "auto":
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(float(scale)) or float(scale) <= 0:
            _fail("INVALID_PARAM", "placement.scale must be 'auto' or a positive number.", "placement.scale", {})
        scale_value = float(scale)
    up = None
    forward = None
    orientation = value.get("orientation")
    if orientation is not None:
        if not isinstance(orientation, dict):
            _fail("INVALID_PARAM", "orientation must be an object.", "placement.orientation", {})
        _keys(orientation, "placement.orientation", ("up", "forward"))
        if "up" in orientation:
            up = np.array(_vec3(orientation["up"], "placement.orientation.up"), dtype=np.float64)
        if "forward" in orientation:
            forward = np.array(_vec3(orientation["forward"], "placement.orientation.forward"), dtype=np.float64)
    return {
        "method": method,
        "landmarks": landmarks,
        "snap": snap,
        "scale": scale_value,
        "up": up,
        "forward": forward,
    }


def _resolve_template(name: Any, custom: Any) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        _fail("INVALID_PARAM", "template must be a name.", "action.create.template", {"templates": list(BUILTIN_NAMES)})
    if name == "custom" and custom is not None:
        try:
            return load_document(custom, "custom")
        except TemplateError:
            raise
    if name in BUILTIN_NAMES:
        return load_builtin(name)
    path = _saved_dir() / f"{name}.json"
    if path.is_file():
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            _fail("TEMPLATE_NOT_FOUND", f"Saved template {name!r} could not be read.", "template", {})
        validate_template(document, name)
        return document
    known = list(BUILTIN_NAMES) + [item["name"] for item in _saved_summaries()]
    _fail("TEMPLATE_NOT_FOUND", f"Template {name!r} was not found.", "template", {"templates": known, "hint": "templates"})
    raise AssertionError("unreachable")


def _meshes(value: Any, path: str) -> list[Any]:
    if isinstance(value, str):
        names = [value]
    elif isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        names = list(value)
    else:
        _fail("INVALID_PARAM", "mesh must be an object name or a list of names.", path, {})
    return [_mesh(name, path) for name in names]


def _mesh(name: Any, path: str) -> Any:
    import blinder

    if not isinstance(name, str) or not name.strip():
        _fail("OBJECT_NOT_FOUND", "mesh must name a mesh object.", path, {})
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        _fail("OBJECT_NOT_FOUND", f"Mesh {name!r} was not found.", path, {"hint": "create the mesh first"})
    if len(obj.data.vertices) == 0:
        _fail("INVALID_PARAM", f"Mesh {name!r} has no vertices.", path, {})
    return obj


def _armature(name: Any, path: str) -> Any:
    import blinder

    if not isinstance(name, str) or not name.strip():
        _fail("OBJECT_NOT_FOUND", "rig must name an armature.", path, {})
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "ARMATURE":
        _fail("OBJECT_NOT_FOUND", f"Rig {name!r} was not found.", path, {})
    if len(obj.data.bones) == 0:
        _fail("INVALID_PARAM", f"Rig {name!r} has no bones.", path, {})
    return obj


def _concat_world(meshes: list[Any]) -> np.ndarray:
    chunks = [_world_points(mesh) for mesh in meshes]
    return np.vstack(chunks)


def _world_points(obj: Any) -> np.ndarray:
    mesh = obj.data
    count = len(mesh.vertices)
    local = np.empty(count * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", local)
    local = local.reshape(-1, 3).astype(np.float64)
    homo = np.concatenate([local, np.ones((count, 1), dtype=np.float64)], axis=1)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    return (homo @ matrix.T)[:, :3]


def _bone_dicts(arm: Any) -> list[dict[str, Any]]:
    bones = []
    for bone in arm.data.bones:
        head = arm.matrix_world @ bone.head_local
        tail = arm.matrix_world @ bone.tail_local
        bones.append({
            "name": bone.name,
            "head": [float(head.x), float(head.y), float(head.z)],
            "tail": [float(tail.x), float(tail.y), float(tail.z)],
        })
    return bones


def _nearest_bone_name(mesh: Any, arm: Any) -> str:
    points = _world_points(mesh)
    center = points.mean(axis=0)
    best_name = None
    best = None
    for bone in _bone_dicts(arm):
        head = np.array(bone["head"])
        tail = np.array(bone["tail"])
        span = tail - head
        length = float(np.linalg.norm(span))
        if length < 1e-8:
            distance = float(np.linalg.norm(center - head))
        else:
            direction = span / length
            along = float(np.clip((center - head) @ direction, 0.0, length))
            distance = float(np.linalg.norm(center - (head + direction * along)))
        if best is None or distance < best:
            best = distance
            best_name = bone["name"]
    if best_name is None:
        _fail("INVALID_PARAM", "The rig has no bones to bind.", "weights.rigid_parts", {})
    return best_name


def _store(arm: Any, template: dict[str, Any], meshes: list[str], params: dict[str, Any] | None, points: np.ndarray) -> None:
    center = ((points.min(axis=0) + points.max(axis=0)) * 0.5).tolist()
    arm[PROP] = json.dumps({
        "template_name": template["name"],
        "version": int(template.get("version", 1)),
        "template": template,
        "meshes": meshes,
        "max_influences": 4 if params is None else params["max_influences"],
        "method": None if params is None else params["method"],
        "symmetry": template.get("symmetry", "none"),
        "symmetry_center": [float(v) for v in center],
    })


def _store_method(arm: Any, method: str, max_influences: int) -> None:
    state = _load_state(arm)
    state["method"] = method
    state["max_influences"] = max_influences
    arm[PROP] = json.dumps(state)


def _load_state(arm: Any) -> dict[str, Any]:
    raw = arm.get(PROP)
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _display(arm: Any, shape: str, in_front: bool) -> None:
    try:
        arm.data.display_type = "STICK" if shape == "stick" else "OCTAHEDRAL"
    except (AttributeError, TypeError, ValueError):
        pass
    try:
        arm.show_in_front = bool(in_front)
    except (AttributeError, TypeError):
        pass


def _apply_joint_edits(arm: Any, edits: list[dict[str, Any]], *, mirror: bool, state: dict[str, Any]) -> None:
    import blinder
    from mathutils import Vector

    pairs = {}
    template = state.get("template") if isinstance(state.get("template"), dict) else {}
    if template:
        pairs = mirror_map(template)
    explicit = {item["name"] for item in edits}
    queued = list(edits)
    if mirror:
        for item in edits:
            other = pairs.get(item["name"])
            if other and other not in explicit and other in arm.data.bones:
                copy = {"name": other}
                if "position" in item:
                    copy["position"] = _reflect_world(item["position"], state)
                if "roll_deg" in item:
                    copy["roll_deg"] = item["roll_deg"]
                queued.append(copy)
    with _EditBones(arm):
        edit_bones = arm.data.edit_bones
        for item in queued:
            bone = edit_bones[item["name"]]
            if "position" in item:
                local = arm.matrix_world.inverted() @ Vector(_vec3(item["position"], "position"))
                old_head = Vector(bone.head)
                delta = local - old_head
                bone.head = local
                bone.tail = Vector(bone.tail) + delta
                for other in edit_bones:
                    if other.name == bone.name:
                        continue
                    if (Vector(other.tail) - old_head).length <= 1e-5:
                        other.tail = Vector(other.tail) + delta
            if "roll_deg" in item:
                bone.roll = math.radians(float(item["roll_deg"]))
        rolls = {bone.name: float(bone.roll) for bone in edit_bones}
    arm[_ROLLS] = json.dumps(rolls)
    blinder.context.view_layer.update()


def _reflect_world(point: Any, state: dict[str, Any]) -> list[float]:
    coords = list(_vec3(point, "position"))
    axis_name = state.get("symmetry") or "x"
    axis = {"x": 0, "y": 1, "z": 2}.get(axis_name, 0)
    center = state.get("symmetry_center") or [0.0, 0.0, 0.0]
    coords[axis] = (2.0 * float(center[axis])) - coords[axis]
    return coords


class _EditBones:
    def __init__(self, arm: Any):
        self.arm = arm

    def __enter__(self) -> Any:
        import blinder

        view = blinder.context.view_layer
        self.view = view
        active = view.objects.active
        self.prev_active = active
        self.prev_mode = active.mode if active is not None else "OBJECT"
        self.selected = [obj.name for obj in view.objects if obj.select_get()]
        if self.prev_mode != "OBJECT":
            blinder.ops.object.mode_set(mode="OBJECT")
        for obj in view.objects:
            if obj.select_get():
                obj.select_set(False)
        self.arm.select_set(True)
        view.objects.active = self.arm
        blinder.ops.object.mode_set(mode="EDIT")
        return self.arm.data.edit_bones

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        import blinder

        try:
            if getattr(self.arm, "mode", "OBJECT") != "OBJECT":
                blinder.ops.object.mode_set(mode="OBJECT")
        except (RuntimeError, AttributeError, TypeError):
            pass
        view = self.view
        for obj in list(view.objects):
            try:
                if obj.select_get():
                    obj.select_set(False)
            except (ReferenceError, RuntimeError):
                continue
        for name in self.selected:
            obj = blinder.data.objects.get(name)
            if obj is None:
                continue
            try:
                obj.select_set(True)
            except (ReferenceError, RuntimeError):
                continue
        if self.prev_active is not None:
            try:
                view.objects.active = self.prev_active
                if self.prev_mode not in (None, "OBJECT"):
                    blinder.ops.object.mode_set(mode=self.prev_mode)
            except (ReferenceError, RuntimeError, AttributeError, TypeError):
                pass
        return False


def _document_from_arm(arm: Any, name: str, description: str | None) -> dict[str, Any]:
    state = _load_state(arm)
    previous = state.get("template") if isinstance(state.get("template"), dict) else {}
    meshes = []
    import blinder

    for mesh_name in state.get("meshes") or []:
        obj = blinder.data.objects.get(mesh_name)
        if obj is not None and obj.type == "MESH" and len(obj.data.vertices):
            meshes.append(obj)
    if not meshes:
        meshes = _bound_meshes(arm)
    if not meshes:
        _fail("INVALID_PARAM", "template_save needs a bound mesh to store proportions.", "action.template_save.rig", {})
    points = _concat_world(meshes)
    lo = points.min(axis=0)
    size = np.maximum(points.max(axis=0) - lo, 1e-8)
    joints = []
    for bone in arm.data.bones:
        head = np.array(arm.matrix_world @ bone.head_local, dtype=np.float64)
        frac = (head - lo) / size
        parent = None if bone.parent is None else bone.parent.name
        joints.append({
            "name": bone.name,
            "parent": parent,
            "rest": {
                "rule": "proportion",
                "args": {"x": float(frac[0]), "y": float(frac[1]), "z": float(frac[2])},
            },
        })
    document = {
        "name": name,
        "version": int(previous.get("version", 1)),
        "description": description if description is not None else previous.get("description", ""),
        "up": previous.get("up", "z"),
        "forward": previous.get("forward", "+y"),
        "symmetry": previous.get("symmetry", state.get("symmetry", "none")),
        "joints": joints,
        "chains": previous.get("chains") or [],
        "landmarks": previous.get("landmarks") or [],
    }
    validate_template(document, name)
    return document


def _bound_meshes(arm: Any) -> list[Any]:
    import blinder

    found = []
    seen: set[str] = set()
    for obj in blinder.data.objects:
        if getattr(obj, "type", None) != "MESH" or obj.name in seen:
            continue
        linked = obj.parent == arm or any(
            mod.type == "ARMATURE" and getattr(mod, "object", None) == arm for mod in obj.modifiers
        )
        if linked:
            seen.add(obj.name)
            found.append(obj)
    return found


def _remove_object(arm: Any, *, keep_weights: bool) -> None:
    from blinder import api

    bone_names = {bone.name for bone in arm.data.bones}
    for mesh in _bound_meshes(arm):
        for modifier in list(mesh.modifiers):
            if modifier.type == "ARMATURE" and getattr(modifier, "object", None) == arm:
                mesh.modifiers.remove(modifier)
        if mesh.parent == arm:
            api.clear_parent(mesh, keep_transform=True)
        if not keep_weights:
            for group in list(mesh.vertex_groups):
                if group.name in bone_names:
                    mesh.vertex_groups.remove(group)
    api.delete(arm)


def _saved_dir() -> Path:
    import blinder

    root = Path(blinder.app.tempdir) / "blinder_autorig" / "templates"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _saved_summaries() -> list[dict[str, Any]]:
    root = _saved_dir()
    found = []
    for path in sorted(root.glob("*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            validate_template(document, path.stem)
        except (OSError, UnicodeError, json.JSONDecodeError, TemplateError):
            continue
        found.append({
            "name": document["name"],
            "version": int(document.get("version", 1)),
            "description": document.get("description") or "",
            "source": "saved",
            "joints": joint_names(document),
            "symmetry": document.get("symmetry", "none"),
            "up": document.get("up", "z"),
            "forward": document.get("forward", "+y"),
        })
    return found


def _region_indices(mesh: Any, region: Any) -> list[int]:
    count = len(mesh.data.vertices)
    if region is None:
        return list(range(count))
    if not isinstance(region, dict):
        _fail("INVALID_PARAM", "region must be an object.", "action.edit_weights.region", {})
    _keys(region, "region", ("vertices", "min", "max"))
    if "vertices" in region:
        indexes = region["vertices"]
        if not isinstance(indexes, list) or not indexes:
            _fail("INVALID_PARAM", "region.vertices must be a non-empty index list.", "region.vertices", {})
        cleaned = []
        for index in indexes:
            if type(index) is not int or index < 0 or index >= count:
                _fail("INVALID_PARAM", f"region vertex {index!r} is outside the mesh.", "region.vertices", {})
            cleaned.append(index)
        return cleaned
    if "min" in region or "max" in region:
        lo = np.array(_vec3(region.get("min"), "region.min"), dtype=np.float64)
        hi = np.array(_vec3(region.get("max"), "region.max"), dtype=np.float64)
        coords = _world_points(mesh)
        mask = np.all((coords >= lo) & (coords <= hi), axis=1)
        return [int(index) for index in np.nonzero(mask)[0]]
    return list(range(count))


def _apply_weight_op(mesh: Any, rows: list[dict[str, float]], bone: str, op: str, value: Any, region: list[int]) -> None:
    if op == "normalize":
        for index in region:
            rows[index] = _normalize_row(rows[index])
        return
    if op == "limit_influences":
        cap = 4 if value is None else value
        if type(cap) is not int or not 1 <= cap <= 32:
            _fail("INVALID_PARAM", "limit_influences value must be an integer from 1 through 32.", "action.edit_weights.value", {})
        for index in region:
            rows[index] = _limit_row(rows[index], cap)
        return
    if op == "smooth":
        iterations = 1 if value is None else value
        if type(iterations) is not int or not 1 <= iterations <= 32:
            _fail("INVALID_PARAM", "smooth value must be an integer from 1 through 32.", "action.edit_weights.value", {})
        _smooth(rows, mesh_edges(mesh.data), bone, region, iterations)
        return
    number = float(value)
    for index in region:
        current = float(rows[index].get(bone, 0.0))
        if op == "set":
            updated = number
        elif op == "add":
            updated = current + number
        else:
            updated = current * number
        updated = min(1.0, max(0.0, updated))
        if updated <= 1e-8:
            rows[index].pop(bone, None)
        else:
            rows[index][bone] = updated


def _smooth(rows: list[dict[str, float]], edges: list[tuple[int, int]], bone: str, region: list[int], iterations: int) -> None:
    count = len(rows)
    values = [float(row.get(bone, 0.0)) for row in rows]
    for _ in range(iterations):
        acc = list(values)
        degree = [1] * count
        for left, right in edges:
            if left < 0 or right < 0 or left >= count or right >= count:
                continue
            acc[left] += values[right]
            acc[right] += values[left]
            degree[left] += 1
            degree[right] += 1
        values = [acc[index] / degree[index] for index in range(count)]
    for index in region:
        if values[index] <= 1e-8:
            rows[index].pop(bone, None)
        else:
            rows[index][bone] = float(values[index])


def _normalize_row(row: dict[str, float]) -> dict[str, float]:
    items = [(name, float(weight)) for name, weight in row.items() if float(weight) > 1e-8]
    if not items:
        return {}
    total = math.fsum(weight for _, weight in items)
    values = [weight / total for _, weight in items]
    best = max(range(len(values)), key=lambda index: values[index])
    values[best] += 1.0 - math.fsum(values)
    return {items[index][0]: values[index] for index in range(len(items)) if values[index] > 1e-8}


def _limit_row(row: dict[str, float], cap: int) -> dict[str, float]:
    items = sorted(
        ((name, float(weight)) for name, weight in row.items() if float(weight) > 1e-8),
        key=lambda item: (-item[1], item[0]),
    )
    return _normalize_row(dict(items[:cap]))


def _write_rows(obj: Any, rows: list[dict[str, float]]) -> None:
    names = sorted({name for row in rows for name in row})
    existing = {group.name: group for group in obj.vertex_groups}
    for name in names:
        if name not in existing:
            existing[name] = obj.vertex_groups.new(name=name)
    indexes = list(range(len(obj.data.vertices)))
    for name in names:
        if indexes:
            existing[name].remove(indexes)
    for index, row in enumerate(rows):
        for name, weight in row.items():
            if weight > 1e-8 and name in existing:
                existing[name].add([int(index)], float(weight), "REPLACE")


def _keys(value: dict[str, Any], path: str, allowed: tuple[str, ...]) -> None:
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: {list(allowed)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(allowed), "unknown": unknown},
        )


def _vec3(value: Any, path: str) -> tuple[float, float, float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail("INVALID_PARAM", f"{path} must be a 3-vector.", path, {})
    coords = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(float(item)):
            _fail("INVALID_PARAM", f"{path} must be a finite 3-vector.", path, {})
        coords.append(float(item))
    return (coords[0], coords[1], coords[2])


def _checkpoint_name(checkpoint: Any) -> None:
    if checkpoint is None or isinstance(checkpoint, bool):
        return
    if not isinstance(checkpoint, str) or not checkpoint:
        _fail("INVALID_PARAM", "checkpoint must be a boolean or a non-empty string.", "checkpoint", {})
    if len(checkpoint.encode("utf-8")) > 63:
        _fail("INVALID_PARAM", "checkpoint must be at most 63 UTF-8 bytes.", "checkpoint", {})


def _undo(label: str) -> bool:
    import blinder

    try:
        blinder.ops.ed.undo_push(message=str(label)[:63])
    except (RuntimeError, AttributeError, TypeError):
        return False
    return True


def _fail(code: str, message: str, path: str, details: dict | None = None) -> None:
    raise TemplateError(code, message, path, details)
