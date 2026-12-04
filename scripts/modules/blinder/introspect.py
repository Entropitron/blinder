# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Live runtime introspection for Blinder's Python API, Blender 5.3 operators, RNA types, and nodes."""

from __future__ import annotations

import inspect as py_inspect
from typing import Any

import blinder

from .node_allowlist import node_type_allowed
from .protocol import to_jsonable

_NODE_TREE_PREFIXES: dict[str, tuple[str, ...]] = {
    "SHADER": ("ShaderNode",),
    "GEOMETRY": ("GeometryNode", "FunctionNode"),
    "FUNCTION": ("FunctionNode",),
    "COMPOSITOR": ("CompositorNode",),
    "ALL": ("ShaderNode", "GeometryNode", "FunctionNode", "CompositorNode"),
}

_ABSTRACT_NODE_TYPES = frozenset(
    {
        "Node",
        "NodeInternal",
        "ShaderNode",
        "ShaderNodeCustomGroup",
        "GeometryNode",
        "GeometryNodeCustomGroup",
        "FunctionNode",
        "CompositorNode",
        "CompositorNodeCustomGroup",
    }
)


def _first_paragraph(doc: str | None) -> str:
    if not doc:
        return ""
    lines: list[str] = []
    for raw in doc.strip().splitlines():
        s = raw.strip()
        if not s:
            if lines:
                break
            continue
        lines.append(s)
    return " ".join(lines)


def get_api_reference(
    *,
    module: str | None = None,
    search: str | None = None,
) -> dict[str, Any]:
    """Return live signatures and doc summaries for Blinder's public Python API."""
    from . import (
        animation,
        api,
        bake,
        export,
        generators,
        inspect as b_inspect,
        lighting,
        nodes,
        optimize,
        qa,
        render,
        report,
        rigging,
        scene_ir,
        spatial,
        textures,
        usd_tools,
    )

    modules = {
        "api": api,
        "inspect": b_inspect,
        "spatial": spatial,
        "generators": generators,
        "nodes": nodes,
        "scene_ir": scene_ir,
        "usd_tools": usd_tools,
        "animation": animation,
        "rigging": rigging,
        "lighting": lighting,
        "optimize": optimize,
        "render": render,
        "report": report,
        "bake": bake,
        "textures": textures,
        "qa": qa,
        "export": export,
        "introspect": __import__(__name__, fromlist=["*"]),
    }

    if module is not None:
        if not isinstance(module, str) or module not in modules:
            raise ValueError(f"Unknown module {module!r}. Expected one of {sorted(modules)}")
        selected = {module: modules[module]}
    else:
        selected = modules

    needle = search.lower().strip() if isinstance(search, str) and search.strip() else None

    functions: list[dict[str, Any]] = []
    for mod_name, mod in selected.items():
        exported = getattr(mod, "__all__", None)
        names = sorted(exported) if exported is not None else sorted(n for n in dir(mod) if not n.startswith("_"))
        for name in names:
            obj = getattr(mod, name, None)
            if not callable(obj) or isinstance(obj, type):
                continue
            doc = _first_paragraph(py_inspect.getdoc(obj))
            if needle is not None and needle not in name.lower() and needle not in doc.lower() and needle not in mod_name:
                continue
            try:
                sig = str(py_inspect.signature(obj))
            except (TypeError, ValueError):
                sig = "(...)"
            functions.append(
                {
                    "name": f"blinder.{name}",
                    "module": mod_name,
                    "signature": f"blinder.{name}{sig}",
                    "summary": doc,
                }
            )

    return {
        "blinder_version": blinder.app.version_string,
        "module_filter": module,
        "search": search,
        "count": len(functions),
        "functions": functions,
        "constants": {
            "NAMED_VIEWS": sorted(render.NAMED_VIEWS.keys()),
            "RENDER_MODES": list(render.RENDER_MODES),
            "MATERIAL_PRESETS": sorted(nodes.MATERIAL_PRESETS.keys()),
            "LIGHTING_PRESETS": sorted(lighting.LIGHTING_PRESETS.keys()),
            "QA_PRESETS": sorted(qa.QA_PRESETS.keys()),
            "EXPORT_PROFILES": sorted(export.EXPORT_PROFILES.keys()),
            "GENERATORS": sorted(generators.GENERATOR_CATALOG.keys()),
        },
    }


def _describe_rna_property(prop: blinder.types.Property) -> dict[str, Any]:
    info: dict[str, Any] = {
        "identifier": prop.identifier,
        "name": prop.name,
        "type": prop.type,
        "readonly": bool(prop.is_readonly),
    }
    if prop.description:
        info["description"] = prop.description

    if prop.type == "ENUM":
        info["is_enum_flag"] = bool(getattr(prop, "is_enum_flag", False))
        try:
            items = [it.identifier for it in prop.enum_items]
        except Exception:
            items = []
        info["enum_items"] = items
        try:
            default = getattr(prop, "default_flag", None) if info["is_enum_flag"] else getattr(prop, "default", None)
            info["default"] = to_jsonable(default)
        except Exception:
            pass
    elif prop.type in ("BOOLEAN", "INT", "FLOAT", "STRING"):
        is_array = bool(getattr(prop, "is_array", False))
        if is_array:
            info["array_length"] = int(getattr(prop, "array_length", 0))
            try:
                info["default"] = to_jsonable(list(getattr(prop, "default_array", ())))
            except Exception:
                pass
        else:
            try:
                info["default"] = to_jsonable(getattr(prop, "default", None))
            except Exception:
                pass
        if prop.type in ("INT", "FLOAT"):
            try:
                info["soft_min"] = to_jsonable(getattr(prop, "soft_min", None))
                info["soft_max"] = to_jsonable(getattr(prop, "soft_max", None))
            except Exception:
                pass
    elif prop.type in ("POINTER", "COLLECTION"):
        fixed = getattr(prop, "fixed_type", None)
        if fixed is not None:
            info["fixed_type"] = fixed.identifier

    return info


def describe_operator(operator_id: str) -> dict[str, Any]:
    """Introspect a Blender 5.3 operator (`'<category>.<name>'`) directly from live RNA."""
    import blinder
    if not isinstance(operator_id, str) or "." not in operator_id:
        raise ValueError("'operator_id' must be in '<category>.<name>' format (e.g. 'mesh.bevel')")

    cat_name, op_name = operator_id.split(".", 1)
    cat = getattr(blinder.ops, cat_name, None)
    op_fn = getattr(cat, op_name, None) if cat is not None else None
    if op_fn is None:
        raise KeyError(f"Operator not found: {operator_id!r}")

    try:
        rna = op_fn.get_rna_type()
    except KeyError as exc:
        raise KeyError(f"Operator {operator_id!r} is not registered in this Blinder build") from exc

    props = [
        _describe_rna_property(p)
        for p in rna.properties
        if p.identifier != "rna_type" and not getattr(p, "is_hidden", False)
    ]

    return {
        "operator": operator_id,
        "idname": rna.identifier,
        "label": rna.name,
        "description": rna.description,
        "property_count": len(props),
        "properties": props,
    }


def _probe_node_sockets(type_name: str) -> dict[str, Any] | None:
    if type_name in _ABSTRACT_NODE_TYPES:
        return None
    if type_name.startswith("ShaderNode"):
        tree_type = "ShaderNodeTree"
    elif type_name.startswith(("GeometryNode", "FunctionNode")):
        tree_type = "GeometryNodeTree"
    elif type_name.startswith("CompositorNode"):
        tree_type = "CompositorNodeTree"
    else:
        return None

    tmp_tree = blinder.data.node_groups.new("__blinder_introspect_tmp__", tree_type)
    try:
        node = tmp_tree.nodes.new(type_name)
        if node is None:
            return None

        def _sock_list(sockets) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for s in sockets:
                entry: dict[str, Any] = {
                    "name": s.name,
                    "identifier": s.identifier,
                    "type": s.type,
                    "enabled": bool(getattr(s, "enabled", True)),
                }
                if hasattr(s, "default_value"):
                    try:
                        dv = s.default_value
                        if hasattr(dv, "__len__") and not isinstance(dv, str):
                            entry["default"] = to_jsonable(list(dv))
                        else:
                            entry["default"] = to_jsonable(dv)
                    except Exception:
                        pass
                out.append(entry)
            return out

        return {
            "tree_type": tree_type,
            "inputs": _sock_list(node.inputs),
            "outputs": _sock_list(node.outputs),
        }
    except Exception:
        return None
    finally:
        try:
            blinder.data.node_groups.remove(tmp_tree)
        except Exception:
            pass


def describe_rna_type(
    type_name: str,
    *,
    search: str | None = None,
    include_sockets: bool = True,
) -> dict[str, Any]:
    """Introspect any `blinder.types.<type_name>` RNA struct (including live sockets for node types)."""
    import blinder
    if not isinstance(type_name, str) or not type_name.strip():
        raise ValueError("'type_name' must be a non-empty blinder.types name (e.g. 'BevelModifier', 'GeometryNodeMeshCube')")

    cls = getattr(blinder.types, type_name, None)
    if cls is None or not hasattr(cls, "bl_rna"):
        raise KeyError(f"blinder.types.{type_name} not found")

    rna = cls.bl_rna
    needle = search.lower().strip() if isinstance(search, str) and search.strip() else None

    props: list[dict[str, Any]] = []
    for p in rna.properties:
        if p.identifier == "rna_type":
            continue
        if needle is not None and needle not in p.identifier.lower() and needle not in (p.name or "").lower():
            continue
        props.append(_describe_rna_property(p))

    result: dict[str, Any] = {
        "identifier": rna.identifier,
        "name": rna.name,
        "description": rna.description,
        "base": rna.base.identifier if rna.base is not None else None,
        "property_count": len(props),
        "properties": props,
    }

    if include_sockets and issubclass(cls, blinder.types.Node):
        if type_name not in _ABSTRACT_NODE_TYPES and not node_type_allowed(type_name):
            raise KeyError(f"blinder.types.{type_name} is not in the Blinder node allow-list")
        sockets = _probe_node_sockets(type_name)
        if sockets is not None:
            result["sockets"] = sockets

    return result


def list_node_types(
    *,
    tree_type: str = "ALL",
    search: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """List node `bl_idname`s the agent compiler accepts."""
    import blinder
    key = tree_type.upper() if isinstance(tree_type, str) else ""
    if key not in _NODE_TREE_PREFIXES:
        raise ValueError(f"Unknown tree_type {tree_type!r}. Expected one of {sorted(_NODE_TREE_PREFIXES)}")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 1000:
        raise ValueError("'limit' must be an integer in [1..1000]")

    prefixes = _NODE_TREE_PREFIXES[key]
    needle = search.lower().strip() if isinstance(search, str) and search.strip() else None

    matches: list[dict[str, Any]] = []
    for name in sorted(dir(blinder.types)):
        if name in _ABSTRACT_NODE_TYPES or not name.startswith(prefixes):
            continue
        if not node_type_allowed(name):
            continue
        cls = getattr(blinder.types, name, None)
        if cls is None or not hasattr(cls, "bl_rna"):
            continue
        try:
            if not issubclass(cls, blinder.types.Node):
                continue
        except TypeError:
            continue
        rna = cls.bl_rna
        label = rna.name or ""
        desc = rna.description or ""
        if needle is not None and needle not in name.lower() and needle not in label.lower() and needle not in desc.lower():
            continue
        matches.append(
            {
                "bl_idname": name,
                "name": label,
                "description": desc,
            }
        )

    total = len(matches)
    return {
        "tree_type": key,
        "search": search,
        "total_matched": total,
        "truncated": total > limit,
        "nodes": matches[:limit],
    }


__all__ = [
    "describe_operator",
    "describe_rna_type",
    "get_api_reference",
    "list_node_types",
]
