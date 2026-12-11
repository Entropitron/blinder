# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apply mesh booleans and bake the result into the target mesh.

The agent build links GMP (the Exact solver) and the Float solver. It does not
link the Manifold library, so ``MANIFOLD`` is rejected instead of failing inside
the modifier. Each cutter is applied immediately, in order, and the Boolean
modifier is removed. The target is tagged ``blinder_boolean_baked``. Scene IR keeps the operands
and the ``booleans`` entry so save, load, and rebuild replay the cut.
"""

from __future__ import annotations

from typing import Any

import blinder

from . import api

BAKED_PROP = "blinder_boolean_baked"
OPERATIONS = ("DIFFERENCE", "UNION", "INTERSECT")
SOLVERS = ("FLOAT", "EXACT")


def _label(index: int | None) -> str:
    return "boolean" if index is None else f"booleans[{index}]"


def _cutter_names(value: Any, label: str) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value:
        raise ValueError(f"{label} 'cutters' must be a non-empty name or list of names")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{label} 'cutters' entries must be non-empty strings")
        names.append(item)
    if len(set(names)) != len(names):
        raise ValueError(f"{label} 'cutters' contains duplicates")
    return names


def normalize_boolean_op(spec: Any, *, index: int | None = None) -> dict[str, Any]:
    """Validate one boolean operation dict. Does not touch the scene."""
    label = _label(index)
    if not isinstance(spec, dict):
        raise TypeError(f"{label} must be a dict")
    target = spec.get("target")
    if not isinstance(target, str) or not target.strip():
        raise ValueError(f"{label} requires a non-empty 'target'")
    cutters = _cutter_names(spec.get("cutters"), label)
    if target in cutters:
        raise ValueError(f"{label} lists the target {target!r} as a cutter")
    operation = str(spec.get("operation", "DIFFERENCE")).upper()
    if operation not in OPERATIONS:
        raise ValueError(f"{label} operation must be one of {list(OPERATIONS)}, got {operation!r}")
    solver = str(spec.get("solver", "EXACT")).upper()
    if solver not in SOLVERS:
        raise ValueError(
            f"{label} solver must be one of {list(SOLVERS)}, got {solver!r}. "
            "The agent build does not include the Manifold boolean library."
        )
    for flag in ("delete_cutters", "hide_cutters", "hole_tolerant", "use_self"):
        if flag in spec and not isinstance(spec[flag], bool):
            raise TypeError(f"{label} '{flag}' must be a boolean")
    return {
        "target": target,
        "cutters": cutters,
        "operation": operation,
        "solver": solver,
        "delete_cutters": bool(spec.get("delete_cutters", False)),
        "hide_cutters": bool(spec.get("hide_cutters", False)),
        "hole_tolerant": bool(spec.get("hole_tolerant", False)),
        "use_self": bool(spec.get("use_self", False)),
    }


def _apply_cutter(target_obj: blinder.types.Object, cutter: blinder.types.Object, op: dict[str, Any]) -> None:
    mod = target_obj.modifiers.new(name="BlinderBoolean", type="BOOLEAN")
    try:
        mod.operation = op["operation"]
        mod.solver = op["solver"]
        mod.operand_type = "OBJECT"
        mod.object = cutter
        mod.use_self = op["use_self"]
        if op["solver"] == "EXACT":
            mod.use_hole_tolerant = op["hole_tolerant"]
        api.apply_modifier(target_obj, mod.name)
    except Exception:
        if mod.name in target_obj.modifiers:
            target_obj.modifiers.remove(mod)
        raise


def mesh_boolean(
    target: api.ObjectRef,
    cutters: api.ObjectRef | list[api.ObjectRef] | tuple[api.ObjectRef, ...],
    operation: str = "DIFFERENCE",
    *,
    solver: str = "EXACT",
    delete_cutters: bool = False,
    hide_cutters: bool = False,
    hole_tolerant: bool = False,
    use_self: bool = False,
) -> dict[str, Any]:
    """Boolean ``cutters`` into ``target`` and apply the modifier.

    ``operation`` is ``DIFFERENCE``, ``UNION``, or ``INTERSECT``. ``solver`` is
    ``EXACT`` (GMP, default) or ``FLOAT``. Cutters are applied one at a time.
    ``delete_cutters`` removes them afterwards; otherwise ``hide_cutters`` hides
    them from the viewport and the render. The target's mode and the caller's
    selection are left unchanged.
    """
    import blinder
    target_obj = api.get_object(target)
    if target_obj.type != "MESH":
        raise TypeError(f"boolean target {target_obj.name!r} is {target_obj.type}, expected MESH")

    if isinstance(cutters, (str, blinder.types.Object)):
        cutter_inputs: list[api.ObjectRef] = [cutters]
    else:
        try:
            cutter_inputs = list(cutters)
        except TypeError as exc:
            raise TypeError("'cutters' must be a mesh object or a list of mesh objects") from exc
    if not cutter_inputs:
        raise ValueError("at least one cutter mesh is required")

    cutter_objs: list[blinder.types.Object] = []
    seen: set[str] = set()
    for item in cutter_inputs:
        cutter = api.get_object(item)
        if cutter.name in seen:
            raise ValueError(f"duplicate cutter {cutter.name!r}")
        seen.add(cutter.name)
        if cutter.name == target_obj.name:
            raise ValueError(f"cutter {cutter.name!r} is the boolean target")
        if cutter.type != "MESH":
            raise TypeError(f"cutter {cutter.name!r} is {cutter.type}, expected MESH")
        cutter_objs.append(cutter)

    op = normalize_boolean_op(
        {
            "target": target_obj.name,
            "cutters": [obj.name for obj in cutter_objs],
            "operation": operation,
            "solver": solver,
            "delete_cutters": bool(delete_cutters),
            "hide_cutters": bool(hide_cutters),
            "hole_tolerant": bool(hole_tolerant),
            "use_self": bool(use_self),
        }
    )

    from . import scene_ir as scene_ir_mod

    scene_ir_mod.remember_boolean_operands(target_obj, cutter_objs, op)
    api.sync()
    verts_before = len(target_obj.data.vertices)
    faces_before = len(target_obj.data.polygons)
    for cutter in cutter_objs:
        _apply_cutter(target_obj, cutter, op)
    api.sync()
    target_obj[BAKED_PROP] = True

    cutter_names = [obj.name for obj in cutter_objs]
    deleted: list[str] = []
    if op["delete_cutters"]:
        for cutter in cutter_objs:
            deleted.append(cutter.name)
            api.delete(cutter)
    elif op["hide_cutters"]:
        for cutter in cutter_objs:
            cutter.hide_viewport = True
            cutter.hide_render = True

    return {
        "target": target_obj.name,
        "operation": op["operation"],
        "solver": op["solver"],
        "cutters": cutter_names,
        "deleted_cutters": deleted,
        "hidden_cutters": cutter_names if op["hide_cutters"] and not op["delete_cutters"] else [],
        "vertices_before": verts_before,
        "vertices_after": len(target_obj.data.vertices),
        "faces_before": faces_before,
        "faces_after": len(target_obj.data.polygons),
    }
