# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""B-Rep booleans on named solids, in millimeters."""

from __future__ import annotations

import math
from typing import Any

from . import store

_OPERATIONS = ("union", "cut", "intersect")


def boolean(
    operation: str,
    *,
    name: str | None = None,
    tool: str | None = None,
    tools: str | list[str] | tuple[str, ...] | None = None,
    output_name: str | None = None,
    fuzzy_mm: float | None = None,
    simplify: bool = True,
    keep_tools: bool = True,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if operation not in _OPERATIONS:
        raise ValueError("operation must be union, cut, or intersect")
    if not isinstance(simplify, bool):
        raise ValueError("simplify must be a boolean")
    if not isinstance(keep_tools, bool):
        raise ValueError("keep_tools must be a boolean")
    if not isinstance(auto_tessellate, bool):
        raise ValueError("auto_tessellate must be a boolean")
    base = store.get(_name(name))
    raw_tool_names = _tool_names(tool, tools)
    tool_names, group_parents = _expand_pattern_groups(raw_tool_names)
    if base.name in tool_names or base.name in group_parents:
        raise ValueError("a boolean tool cannot be the base solid")
    fuzzy = 0.0 if fuzzy_mm is None else _finite(fuzzy_mm, "fuzzy_mm")
    if fuzzy < 0.0:
        raise ValueError("fuzzy_mm must be >= 0")
    shape = base.shape
    for tool_name in tool_names:
        shape = _apply(operation, shape, store.get(tool_name).shape, fuzzy)
    if simplify:
        shape = _unify(shape)
    shape = _require_solid(shape, operation)
    result_name = base.name if output_name is None else _name(output_name)
    record = store.SolidRecord(
        name=result_name,
        shape=shape,
        kind=operation,
        recipe={
            "operation": operation,
            "base": base.name,
            "tools": tool_names,
            "fuzzy_mm": fuzzy,
            "simplify": simplify,
        },
    )
    store.put(record)
    if not keep_tools:
        for tool_name in tool_names:
            if tool_name != result_name and tool_name in store.names():
                store.delete(tool_name)
        for group_name in group_parents:
            if group_name != result_name and group_name in store.names():
                store.delete(group_name)
    result = store.inspect_record(record)
    result["operation"] = operation
    result["tools"] = tool_names
    if auto_tessellate:
        from .meshing import tessellate_record

        result["mesh"] = tessellate_record(record, mesh_name=result_name)
    return result


def _tool_names(tool: str | None, tools: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if (tool is None) == (tools is None):
        raise ValueError("boolean requires exactly one of tool or tools")
    if tool is not None:
        return [_name(tool)]
    if isinstance(tools, str):
        return [_name(tools)]
    if not isinstance(tools, (list, tuple)) or not tools:
        raise ValueError("tools must be a non-empty list of solid names or a pattern group name")
    names = [_name(item) for item in tools]
    if len(set(names)) != len(names):
        raise ValueError("tools must not repeat a solid name")
    return names


def _expand_pattern_groups(names: list[str]) -> tuple[list[str], list[str]]:
    expanded: list[str] = []
    group_parents: list[str] = []
    seen: set[str] = set()
    available = set(store.names())
    for item in names:
        record = store.get(item)
        group_members = record.recipe.get("names") if isinstance(record.recipe, dict) else None
        if (
            record.kind in ("polar", "linear")
            and isinstance(group_members, list)
            and group_members
            and group_members != [item]
            and all(isinstance(member, str) and member in available for member in group_members)
        ):
            group_parents.append(item)
            for member in group_members:
                if member not in seen:
                    seen.add(member)
                    expanded.append(member)
        else:
            if item not in seen:
                seen.add(item)
                expanded.append(item)
    return expanded, group_parents


def _apply(operation: str, base: Any, tool: Any, fuzzy: float) -> Any:
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from nanocct.NCollection import NCollection_List__TopoDS_Shape

    makers = {
        "union": BRepAlgoAPI_Fuse,
        "cut": BRepAlgoAPI_Cut,
        "intersect": BRepAlgoAPI_Common,
    }
    arguments = NCollection_List__TopoDS_Shape()
    arguments.Append(base)
    tools = NCollection_List__TopoDS_Shape()
    tools.Append(tool)
    maker = makers[operation]()
    maker.SetArguments(arguments)
    maker.SetTools(tools)
    maker.SetFuzzyValue(float(fuzzy))
    maker.Build()
    if not maker.IsDone():
        raise ValueError(f"{operation} failed")
    return maker.Shape()


def _unify(shape: Any) -> Any:
    from nanocct.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    unifier = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    unifier.Build()
    unified = unifier.Shape()
    if unified is None or unified.IsNull():
        raise ValueError("boolean simplify produced an empty shape")
    return unified


def _require_solid(shape: Any, operation: str) -> Any:
    from nanocct.BRepCheck import BRepCheck_Analyzer
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps
    from nanocct.ShapeFix import ShapeFix_Shape

    if shape is None or shape.IsNull():
        raise ValueError(f"{operation} produced an empty shape")
    if not BRepCheck_Analyzer(shape).IsValid():
        fixer = ShapeFix_Shape(shape)
        fixer.Perform()
        shape = fixer.Shape()
    if not store.indexed_shapes(shape, "solid"):
        raise ValueError(f"{operation} did not produce a solid")
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    volume = float(props.Mass())
    if abs(volume) <= 1e-8:
        raise ValueError(f"{operation} produced a zero-volume solid")
    if volume < 0.0:
        shape = shape.Reversed()
    if not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"{operation} produced an invalid solid")
    return shape


def _name(name: str | None) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError("solid name must be a non-empty string")
    return name


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{label} must be a finite number")
    return float(value)
