# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sculpt_topology``: voxel, quad, decimate, and fix, then transfer.

The actions call the existing functions. ``voxel`` calls
``optimize.remesh_voxel``. ``quad`` calls ``remesh_quadriflow`` (the
QuadriFlow path ``blinder_remesh`` uses). ``decimate`` calls
``optimize.decimate_mesh``. ``fix`` calls ``meshtools.repair``. Those
functions are not replaced, and their other callers are unchanged.

``project_uvs`` is false on the voxel wrap so a new UV projection is not
written over UVs the remesh dropped. Decimate keeps the existing
``preserve_uvs`` default.
"""

from __future__ import annotations

from .regions import InputError
from .transfer import (
    EPOCH_PROP,
    _positions,
    _surface,
    apply_transfer,
    connectivity_token,
    exceeds_transfer_limit,
    read_epoch,
    read_state,
    resolution_advice,
    transfer_error_m,
    transfer_limit_m,
    write_epoch,
)

DESCRIPTION = (
    "Change one mesh's connectivity and carry sculpt data onto the new surface by closest point. "
    "Actions are voxel, quad, decimate, and fix. "
    "voxel wraps optimize.remesh_voxel. quad wraps remesh_quadriflow, the QuadriFlow path blinder_remesh uses. "
    "decimate wraps optimize.decimate_mesh. fix runs the blinder_mesh_repair code (meshtools.repair) "
    "and does not change that tool. "
    "Lengths are metres. voxel_size and feature_m are metres. "
    "resolution_advice is min_feature = 2.5 * local mean edge length. "
    "A feature_m smaller than that min_feature returns RESOLUTION_INSUFFICIENT and does not remesh. "
    "After a connectivity change, sculpt layers (.sculpt_layer_<name>, .sculpt_base, blinder_sculpt_layers), "
    "masks (.sculpt_mask_<name>, blinder_sculpt_masks), face sets (.sculpt_face_set), "
    "anchors (blinder_sculpt_anchors), and vertex groups are transferred with mathutils.bvhtree. "
    "epoch is the integer mesh custom property blinder_sculpt_epoch. It increments by 1 when connectivity changes. "
    "A transfer whose error is not below one quarter of the local mean edge length is refused with TRANSFER_ERROR. "
    "The message names that error in metres, and the mesh is left as it was before the action. "
    "The remesh replaces the mesh datablock, so UVs and shape keys on the old mesh are not kept. "
    "UVs, vertex colors, and shape keys on the old mesh do not carry over when the action does not keep them. "
    "Unknown keys are INVALID_PARAM and list the valid keys."
)

_COMMON = ("object", "action", "feature_m", "request_id")
_ACTION_KEYS = {
    "voxel": _COMMON + ("voxel_size", "adaptivity", "smooth_normals"),
    "quad": _COMMON + ("target_faces", "preserve_sharp", "seed"),
    "decimate": _COMMON + ("target_triangles", "ratio", "mode", "triangulate"),
    "fix": _COMMON + ("preset", "pipeline"),
}
_ALL_KEYS = tuple(dict.fromkeys(key for keys in _ACTION_KEYS.values() for key in keys))
_DECIMATE_MODES = ("COLLAPSE", "UNSUBDIVIDE", "DISSOLVE")
_LOSS_ORDER = ("UVs", "vertex colors", "shape keys")


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _number(
    value,
    path: str,
    *,
    low: float | None = None,
    high: float | None = None,
    exclusive_low: bool = False,
    metres: bool = False,
) -> float:
    unit = " Lengths are metres." if metres else ""
    if not _is_number(value) or value != value or value in (float("inf"), float("-inf")):
        _fail(f"{path} must be a finite number.{unit}", path, {})
    number = float(value)
    if exclusive_low and low is not None and number <= low:
        _fail(f"{path} must be greater than {low}.{unit}", path, {})
    if not exclusive_low and low is not None and number < low:
        _fail(f"{path} must be at least {low}.{unit}", path, {})
    if high is not None and number > high:
        _fail(f"{path} must be at most {high}.", path, {})
    return number


def _boolean(value, path: str) -> bool:
    if not isinstance(value, bool):
        _fail(f"{path} must be a boolean.", path, {})
    return value


def _integer(value, path: str, *, low: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{path} must be an integer.", path, {})
    if low is not None and value < low:
        _fail(f"{path} must be >= {low}.", path, {})
    return int(value)


def _lookup(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        _fail("object must be a non-empty mesh name.", "object", {})
    obj = blinder.data.objects.get(name)
    if obj is None:
        raise InputError("OBJECT_NOT_FOUND", f"No object named {name!r}.", "object", {})
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        raise InputError(
            "NOT_A_MESH",
            f"Object {name!r} is {obj.type}, not a mesh.",
            "object",
            {"type": str(obj.type)},
        )
    return obj


def _has_vertex_colors(mesh) -> bool:
    colors = getattr(mesh, "color_attributes", None)
    if colors is not None and len(colors) > 0:
        return True
    legacy = getattr(mesh, "vertex_colors", None)
    if legacy is not None and len(legacy) > 0:
        return True
    for attr in getattr(mesh, "attributes", []):
        if attr.data_type in {"BYTE_COLOR", "FLOAT_COLOR"} and not str(attr.name).startswith(".sculpt"):
            return True
    return False


def _carried(mesh) -> set[str]:
    found: set[str] = set()
    uv_layers = getattr(mesh, "uv_layers", None)
    if uv_layers is not None and len(uv_layers) > 0:
        found.add("UVs")
    shape_keys = getattr(mesh, "shape_keys", None)
    if shape_keys is not None and len(shape_keys.key_blocks) > 0:
        found.add("shape keys")
    if _has_vertex_colors(mesh):
        found.add("vertex colors")
    return found


def _loss_message(lost: list[str]) -> str | None:
    if not lost:
        return None
    if lost == ["UVs", "shape keys"]:
        return "The remesh replaces the mesh datablock, so UVs and shape keys on the old mesh are not kept."
    if lost == ["UVs", "vertex colors", "shape keys"]:
        return "UVs, vertex colors, and shape keys on the old mesh do not carry over."
    return "The remesh replaces the mesh datablock, so " + " and ".join(lost) + " on the old mesh are not kept."


def _has_shape_keys(obj) -> bool:
    keys = getattr(obj.data, "shape_keys", None)
    return keys is not None and len(keys.key_blocks) > 0


def _clear_shape_keys(obj) -> None:
    if _has_shape_keys(obj):
        obj.shape_key_clear()


def _counts(mesh) -> dict:
    return {
        "vertices": len(mesh.vertices),
        "edges": len(mesh.edges),
        "faces": len(mesh.polygons),
    }


def _restore(obj, backup, group_names: list[str]) -> None:
    import blinder

    current = obj.data
    for mod_name in ("BlinderRemesh", "BlinderDecimate"):
        if current is not None and mod_name in getattr(obj, "modifiers", []):
            obj.modifiers.remove(obj.modifiers[mod_name])
    obj.data = backup
    if current is not None and current != backup and getattr(current, "users", 1) == 0:
        blinder.data.meshes.remove(current)
    names = [group.name for group in obj.vertex_groups]
    if names != list(group_names):
        while obj.vertex_groups:
            obj.vertex_groups.remove(obj.vertex_groups[0])
        for group_name in group_names:
            obj.vertex_groups.new(name=group_name)


def _drop_backup(backup) -> None:
    import blinder

    try:
        if backup is not None and backup.users == 0:
            blinder.data.meshes.remove(backup)
    except Exception:
        return


def _run_voxel(name: str, voxel_size: float, adaptivity: float, smooth_normals: bool) -> dict:
    from ..optimize import remesh_voxel

    result = remesh_voxel(
        name,
        voxel_size=voxel_size,
        adaptivity=adaptivity,
        smooth_normals=smooth_normals,
        project_uvs=False,
    )
    return {
        "vertices_before": int(result["before"]["vertices"]),
        "faces_before": int(result["before"]["faces"]),
        "vertices": int(result["after"]["vertices"]),
        "faces": int(result["after"]["faces"]),
        "voxel_size": float(result["voxel_size"]),
        "adaptivity": float(result["adaptivity"]),
    }


def _run_quad(name: str, target_faces: int, preserve_sharp: bool, seed: int) -> dict:
    from ..remesh import remesh_quadriflow

    result = remesh_quadriflow(
        name,
        target_faces=target_faces,
        preserve_sharp=preserve_sharp,
        seed=seed,
    )
    return {
        "vertices_before": int(result["verts_before"]),
        "faces_before": int(result["faces_before"]),
        "vertices": int(result["verts"]),
        "faces": int(result["faces"]),
        "quads": int(result["quads"]),
        "target_faces": int(result["target_faces"]),
        "preserve_sharp": bool(result["preserve_sharp"]),
        "seed": int(result["seed"]),
    }


def _run_decimate(name: str, target_triangles, ratio, mode: str, triangulate: bool) -> dict:
    from ..optimize import decimate_mesh

    result = decimate_mesh(
        name,
        target_triangles=target_triangles,
        ratio=ratio,
        mode=mode,
        preserve_uvs=True,
        triangulate=triangulate,
    )
    mesh = result["object"].data
    return {
        "before_triangles": int(result["before_triangles"]),
        "after_triangles": int(result["after_triangles"]),
        "achieved_ratio": float(result["achieved_ratio"]),
        "vertices": len(mesh.vertices),
        "faces": len(mesh.polygons),
        "mode": mode,
    }


def _run_fix(name: str, preset, pipeline) -> dict:
    from ..meshtools.repair import repair as mesh_repair

    kwargs = {"checkpoint": False, "dry_run": False}
    if pipeline is not None:
        kwargs["pipeline"] = pipeline
    if preset is not None:
        kwargs["preset"] = preset
    if pipeline is None and preset is None:
        kwargs["preset"] = "minimal"
    return mesh_repair(None, object=name, **kwargs)


def _execute(name, action, values) -> tuple[dict | None, dict, list, bool]:
    """Run one action. A repair error dict is returned unchanged for the caller to restore."""
    if action == "voxel":
        summary = _run_voxel(
            name,
            values["voxel_size"],
            values["adaptivity"],
            values["smooth_normals"],
        )
        return None, summary, [], True
    if action == "quad":
        summary = _run_quad(name, values["target_faces"], values["preserve_sharp"], values["seed"])
        return None, summary, [], True
    if action == "decimate":
        summary = _run_decimate(
            name,
            values["target_triangles"],
            values["ratio"],
            values["mode"],
            values["triangulate"],
        )
        return None, summary, [], True
    result = _run_fix(name, values["preset"], values["pipeline"])
    if not result.get("ok"):
        return result, {}, [], False
    summary = {
        "vertices": int(result.get("stats", {}).get("after", {}).get("vertices", 0)),
        "repair_committed": bool(result.get("committed")),
    }
    return None, summary, list(result.get("warnings") or []), bool(result.get("committed"))


def _execute_with_shape_keys(obj, action, values) -> tuple[dict | None, dict, list, bool]:
    """Retry voxel and decimate once after dropping shape keys the modifier cannot keep."""
    try:
        return _execute(obj.name, action, values)
    except RuntimeError as exc:
        text = str(exc)
        if action not in ("voxel", "decimate") or not _has_shape_keys(obj):
            raise
        if "shape keys" not in text and "CANCELLED" not in text:
            raise
        _clear_shape_keys(obj)
        return _execute(obj.name, action, values)


def _reject_foreign(action: str, provided: dict) -> None:
    allowed = _ACTION_KEYS[action]
    foreign = sorted(key for key in provided if key not in allowed)
    if not foreign:
        return
    _fail(
        f"Unknown key {foreign[0]!r} for action {action!r}. Valid keys: {list(allowed)}.",
        foreign[0],
        {"valid_keys": list(allowed), "unknown": foreign},
    )


def _given(arguments: dict, key: str, default):
    value = arguments.get(key)
    return default if value is None else value


def _values(action: str, arguments: dict) -> dict:
    feature_m = arguments.get("feature_m")
    if feature_m is not None:
        feature_m = _number(feature_m, "feature_m", low=0.0, exclusive_low=True, metres=True)
    values = {"feature_m": feature_m}
    if action == "voxel":
        values["voxel_size"] = _number(
            _given(arguments, "voxel_size", 0.05), "voxel_size", low=0.0, exclusive_low=True, metres=True
        )
        values["adaptivity"] = _number(_given(arguments, "adaptivity", 0.0), "adaptivity", low=0.0, high=1.0)
        values["smooth_normals"] = _boolean(_given(arguments, "smooth_normals", True), "smooth_normals")
    elif action == "quad":
        values["target_faces"] = _integer(_given(arguments, "target_faces", 400), "target_faces", low=1)
        values["preserve_sharp"] = _boolean(_given(arguments, "preserve_sharp", False), "preserve_sharp")
        values["seed"] = _integer(_given(arguments, "seed", 0), "seed", low=0)
    elif action == "decimate":
        ratio = arguments.get("ratio")
        target_triangles = arguments.get("target_triangles")
        if (ratio is None) == (target_triangles is None):
            _fail(
                "Provide exactly one of target_triangles or ratio.",
                "ratio",
                {"valid_keys": ["ratio", "target_triangles"]},
            )
        values["ratio"] = None if ratio is None else _number(ratio, "ratio", low=0.0, high=1.0, exclusive_low=True)
        values["target_triangles"] = (
            None if target_triangles is None else _integer(target_triangles, "target_triangles", low=1)
        )
        mode = _given(arguments, "mode", "COLLAPSE")
        if not isinstance(mode, str) or mode not in _DECIMATE_MODES:
            _fail(
                f"mode must be one of {list(_DECIMATE_MODES)}.",
                "mode",
                {"valid_keys": list(_DECIMATE_MODES)},
            )
        values["mode"] = mode
        values["triangulate"] = _boolean(_given(arguments, "triangulate", False), "triangulate")
    else:
        preset = arguments.get("preset")
        pipeline = arguments.get("pipeline")
        if preset is not None and not isinstance(preset, str):
            _fail("preset must be a string.", "preset", {})
        if pipeline is not None and not isinstance(pipeline, list):
            _fail("pipeline must be a list.", "pipeline", {})
        values["preset"] = preset
        values["pipeline"] = pipeline
    return values


def _resolution_error(feature_m: float, advice: dict, epoch: int, request_id) -> dict:
    message = (
        f"Requested feature {feature_m} m is finer than min_feature {advice['min_feature']} m. "
        f"{advice['formula']}."
    )
    return {
        "ok": False,
        "request_id": request_id,
        "committed": False,
        "epoch": epoch,
        "error": {
            "code": "RESOLUTION_INSUFFICIENT",
            "message": message,
            "path": "feature_m",
            "details": {"resolution_advice": advice, "feature_m": feature_m},
        },
    }


def _transfer_error(error_m: float, mean_edge_m: float, epoch: int, request_id) -> dict:
    limit = transfer_limit_m(mean_edge_m)
    message = (
        f"TRANSFER_ERROR: transfer error {error_m:.6g} m is not below one quarter "
        f"of the local mean edge length ({limit:.6g} m)."
    )
    return {
        "ok": False,
        "request_id": request_id,
        "committed": False,
        "epoch": epoch,
        "error": {
            "code": "TRANSFER_ERROR",
            "message": message,
            "path": "action",
            "details": {
                "transfer_error_m": error_m,
                "limit_m": limit,
                "mean_edge_m": mean_edge_m,
            },
        },
    }


def _failure(exc: Exception, request_id) -> dict:
    if isinstance(exc, InputError):
        payload = exc.as_dict()
        payload["request_id"] = request_id
        payload["committed"] = False
        return payload
    code = "INVALID_PARAM" if isinstance(exc, (ValueError, TypeError)) else "REMESH_FAILED"
    if isinstance(exc, RuntimeError):
        from ..meshtools.quadriflow_errors import classify_quadriflow_failure

        classified = classify_quadriflow_failure(str(exc))
        if classified == "DEPENDENCY_MISSING" or (
            classified == "QUADRIFLOW_REJECTED" and "quadriflow" in str(exc).lower()
        ):
            code = classified
    return {
        "ok": False,
        "request_id": request_id,
        "committed": False,
        "error": {"code": code, "message": str(exc), "path": "action", "details": {}},
    }


def topology(
    object: str,
    action: str | None = None,
    feature_m: float | None = None,
    voxel_size: float | None = None,
    adaptivity: float | None = None,
    smooth_normals: bool | None = None,
    target_faces: int | None = None,
    preserve_sharp: bool | None = None,
    seed: int | None = None,
    target_triangles: int | None = None,
    ratio: float | None = None,
    mode: str | None = None,
    triangulate: bool | None = None,
    preset: str | None = None,
    pipeline: list | None = None,
    request_id: str | None = None,
    **extra,
):
    """Remesh, decimate, or repair one mesh and transfer sculpt fields."""
    backup = None
    obj = None
    group_names: list[str] = []
    try:
        if extra:
            unknown = sorted(extra)
            _fail(
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_ALL_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_ALL_KEYS), "unknown": unknown},
            )
        if request_id is not None and (not isinstance(request_id, str) or not request_id):
            _fail("request_id must be a non-empty string.", "request_id", {})
        if not isinstance(action, str) or action not in _ACTION_KEYS:
            _fail(
                "action must be voxel, quad, decimate, or fix.",
                "action",
                {"valid": list(_ACTION_KEYS), "valid_keys": list(_ACTION_KEYS)},
            )
        arguments = {
            "object": object,
            "action": action,
            "feature_m": feature_m,
            "voxel_size": voxel_size,
            "adaptivity": adaptivity,
            "smooth_normals": smooth_normals,
            "target_faces": target_faces,
            "preserve_sharp": preserve_sharp,
            "seed": seed,
            "target_triangles": target_triangles,
            "ratio": ratio,
            "mode": mode,
            "triangulate": triangulate,
            "preset": preset,
            "pipeline": pipeline,
            "request_id": request_id,
        }
        provided = {key: value for key, value in arguments.items() if value is not None or key in ("object", "action")}
        _reject_foreign(action, provided)
        values = _values(action, arguments)
        obj = _lookup(object)
        from .mesh import from_object

        mean_edge = float(from_object(obj).mean_edge_m)
        advice = resolution_advice(mean_edge)
        epoch_before = read_epoch(obj.data)
        if values["feature_m"] is not None and values["feature_m"] < advice["min_feature"]:
            return _resolution_error(values["feature_m"], advice, epoch_before, request_id)
        if len(obj.data.polygons) < 1:
            _fail("The mesh has no faces to remesh.", "object", {})
        state = read_state(obj.data, obj)
        surface = _surface(obj.data)
        before_carried = _carried(obj.data)
        token_before = connectivity_token(obj.data)
        group_names = [group.name for group in obj.vertex_groups]
        backup = obj.data.copy()
        try:
            error, summary, extra_warnings, action_committed = _execute_with_shape_keys(obj, action, values)
            if error is not None:
                _restore(obj, backup, group_names)
                backup = None
                return error
            changed = connectivity_token(obj.data) != token_before
            empty = len(obj.data.vertices) < 1 or len(obj.data.polygons) < 1
            if changed and not empty:
                error_m, hits = transfer_error_m(surface, _positions(obj.data))
            else:
                error_m, hits = (0.0, None)
            if empty or (changed and exceeds_transfer_limit(error_m, mean_edge)):
                _restore(obj, backup, group_names)
                backup = None
                if empty:
                    return {
                        "ok": False,
                        "request_id": request_id,
                        "committed": False,
                        "epoch": epoch_before,
                        "error": {
                            "code": "TRANSFER_ERROR",
                            "message": (
                                "TRANSFER_ERROR: the action produced a mesh with no faces, so sculpt data "
                                "cannot be transferred. The mesh was left as it was before the action."
                            ),
                            "path": "action",
                            "details": {
                                "transfer_error_m": None,
                                "limit_m": transfer_limit_m(mean_edge),
                                "mean_edge_m": mean_edge,
                            },
                        },
                    }
                return _transfer_error(error_m, mean_edge, epoch_before, request_id)
            if changed and hits is not None:
                apply_transfer(obj, state, surface, hits)
                epoch = epoch_before + 1
                write_epoch(obj.data, epoch)
            else:
                epoch = read_epoch(obj.data)
                if epoch_before > 0 and EPOCH_PROP not in obj.data.keys():
                    write_epoch(obj.data, epoch_before)
                    epoch = epoch_before
            after_carried = _carried(obj.data)
            lost = [name for name in _LOSS_ORDER if name in before_carried and name not in after_carried]
            message = _loss_message(lost)
            warnings = list(extra_warnings)
            if message is not None:
                warnings.append(message)
            kept = backup
            backup = None
            _drop_backup(kept)
            return {
                "ok": True,
                "request_id": request_id,
                "object": obj.name,
                "action": action,
                "committed": bool(changed or action_committed or lost),
                "epoch": int(epoch),
                "epoch_field": "blinder_sculpt_epoch",
                "resolution_advice": advice,
                "transfer": {
                    "error_m": None if not changed else float(error_m),
                    "limit_m": transfer_limit_m(mean_edge),
                    "mean_edge_m": mean_edge,
                },
                "lost": lost,
                "warnings": warnings,
                "counts": summary,
            }
        except Exception:
            if backup is not None and obj is not None:
                _restore(obj, backup, group_names)
                backup = None
            raise
    except Exception as exc:
        return _failure(exc, request_id)
