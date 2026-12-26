# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Declarative Shader & Geometry Nodes graph compiler, presets, inspector, and patcher."""

from __future__ import annotations

import os
import re
from typing import Any, Iterable

import blinder

from . import api
from .node_allowlist import node_type_allowed
from .protocol import to_jsonable

_GEOMETRY_NODE_SCOPE = (
    "Blinder compiles the shader nodes materials and lighting build, "
    "and geometry nodes other than volume, grease pencil, simulation zones, SDF, and grids."
)

_SOCKET_TYPE_MAP: dict[str, str] = {
    "GEOMETRY": "NodeSocketGeometry",
    "FLOAT": "NodeSocketFloat",
    "VALUE": "NodeSocketFloat",
    "INT": "NodeSocketInt",
    "INTEGER": "NodeSocketInt",
    "BOOL": "NodeSocketBool",
    "BOOLEAN": "NodeSocketBool",
    "VECTOR": "NodeSocketVector",
    "RGBA": "NodeSocketColor",
    "COLOR": "NodeSocketColor",
    "STRING": "NodeSocketString",
    "ROTATION": "NodeSocketRotation",
    "MATRIX": "NodeSocketMatrix",
    "MATERIAL": "NodeSocketMaterial",
    "OBJECT": "NodeSocketObject",
    "COLLECTION": "NodeSocketCollection",
    "IMAGE": "NodeSocketImage",
    "FONT": "NodeSocketFont",
    "SHADER": "NodeSocketShader",
}

_REMOVED_NODE_HINTS: dict[str, str] = {
    "ShaderNodeTexMusgrave": "ShaderNodeTexMusgrave was merged into 'ShaderNodeTexNoise' in Blender 4.1+ (set properties={'noise_type': 'MULTIFRACTAL'}).",
}

_SOCKET_ALIASES: dict[str, dict[str, str]] = {
    "ShaderNodeBsdfPrincipled": {
        "Subsurface": "Subsurface Weight",
        "Specular": "Specular IOR Level",
        "Clearcoat": "Coat Weight",
        "Clearcoat Roughness": "Coat Roughness",
        "Clearcoat Normal": "Coat Normal",
        "Transmission": "Transmission Weight",
        "Sheen": "Sheen Weight",
        "Emission": "Emission Color",
    },
    "ShaderNodeMix": {
        "Fac": "Factor",
        "Color1": "A",
        "Color2": "B",
        "Color": "Result",
    },
}

_INDEXED_SOCKET_RE = re.compile(r"^(.+)\[(\d+)\]$")

_SKIP_INSPECT_PROPS = frozenset(
    {
        "rna_type",
        "type",
        "name",
        "label",
        "location",
        "location_absolute",
        "width",
        "height",
        "dimensions",
        "color",
        "use_custom_color",
        "select",
        "show_options",
        "show_preview",
        "hide",
        "mute",
        "show_texture",
        "parent",
        "bl_idname",
        "bl_label",
        "bl_description",
        "bl_icon",
        "bl_static_type",
        "bl_width_default",
        "bl_width_min",
        "bl_width_max",
        "bl_height_default",
        "bl_height_min",
        "bl_height_max",
        "internal_links",
        "inputs",
        "outputs",
        "warning_propagation",
        "color_ramp",
        "texture_mapping",
        "color_mapping",
        "image_user",
        "interface",
    }
)


def _normalize_socket_type(sock_type: str) -> str:
    if not isinstance(sock_type, str) or not sock_type.strip():
        raise ValueError("Interface socket 'type' must be a non-empty string")
    raw = sock_type.strip()
    if raw.startswith("NodeSocket"):
        return raw
    key = raw.upper()
    if key in _SOCKET_TYPE_MAP:
        return _SOCKET_TYPE_MAP[key]
    raise ValueError(
        f"Unknown socket type {sock_type!r}; use a NodeSocket* idname or one of {sorted(_SOCKET_TYPE_MAP)}"
    )


def _format_enabled_sockets(sockets: Any) -> list[str]:
    enabled = [s for s in sockets if getattr(s, "enabled", True)]
    counts: dict[str, int] = {}
    for s in enabled:
        counts[s.name] = counts.get(s.name, 0) + 1
    seen: dict[str, int] = {}
    out: list[str] = []
    for s in enabled:
        if counts[s.name] > 1:
            idx = seen.get(s.name, 0)
            seen[s.name] = idx + 1
            out.append(f"{s.name}[{idx}] ({s.type})")
        else:
            out.append(f"{s.name} ({s.type})")
    return out


def _resolve_socket(
    sockets: Any,
    ref: str | int,
    *,
    node: blinder.types.Node,
    direction: str,
    warnings: list[str],
) -> blinder.types.NodeSocket:
    if isinstance(ref, int) and not isinstance(ref, bool):
        if 0 <= ref < len(sockets):
            return sockets[ref]
        raise ValueError(
            f"Socket index {ref} out of range on node {node.name!r} ({node.bl_idname}) {direction}s; "
            f"available: {_format_enabled_sockets(sockets)}"
        )

    if not isinstance(ref, str) or not ref:
        raise ValueError(f"Invalid socket reference {ref!r} on node {node.name!r}")

    if ref.isdigit():
        idx = int(ref)
        if 0 <= idx < len(sockets):
            return sockets[idx]
        raise ValueError(
            f"Socket index {idx} out of range on node {node.name!r} ({node.bl_idname}) {direction}s; "
            f"available: {_format_enabled_sockets(sockets)}"
        )

    enabled = [s for s in sockets if getattr(s, "enabled", True)]

    m = _INDEXED_SOCKET_RE.match(ref)
    if m:
        base_name = m.group(1)
        occ_idx = int(m.group(2))
        enabled_matches = [s for s in enabled if s.name == base_name]
        if 0 <= occ_idx < len(enabled_matches):
            return enabled_matches[occ_idx]
        all_matches = [s for s in sockets if s.name == base_name]
        if 0 <= occ_idx < len(all_matches):
            chosen = all_matches[occ_idx]
            if not getattr(chosen, "enabled", True):
                warnings.append(
                    f"Socket {ref!r} on {node.bl_idname} ({node.name!r}) is disabled; using it anyway"
                )
            return chosen
        raise ValueError(
            f"Socket {ref!r} not found on node {node.name!r} ({node.bl_idname}) {direction}s; "
            f"available: {_format_enabled_sockets(sockets)}"
        )

    # 1. Exact identifier match among enabled sockets.
    for s in enabled:
        if s.identifier == ref:
            return s

    # 2. Exact name match among enabled sockets.
    for s in enabled:
        if s.name == ref:
            return s

    # 3. Blender 3.x/4.x compatibility alias on enabled sockets.
    alias = _SOCKET_ALIASES.get(node.bl_idname, {}).get(ref)
    if alias is not None:
        for s in enabled:
            if s.name == alias:
                warnings.append(
                    f"Mapped legacy socket {ref!r} -> {alias!r} on {node.bl_idname} ({node.name!r})"
                )
                return s

    # 4. Case-insensitive name match among enabled sockets.
    ref_lower = ref.lower()
    for s in enabled:
        if s.name.lower() == ref_lower:
            return s

    # 5. Fallback to disabled sockets only if explicitly matched by identifier or name.
    for s in sockets:
        if s.identifier == ref or s.name == ref:
            return s

    raise ValueError(
        f"Unknown {direction} socket {ref!r} on node {node.name!r} ({node.bl_idname}); "
        f"available enabled {direction}s: {_format_enabled_sockets(sockets)}"
    )


class _SkipSocketValue:
    """A data-block name that could not be resolved. Callers leave the socket alone."""


def _coerce_datablock(kind: str, val: Any, *, skip_missing: bool = False) -> Any:
    if val is None or not isinstance(val, str):
        return val
    coll_map = {
        "MATERIAL": blinder.data.materials,
        "OBJECT": blinder.data.objects,
        "COLLECTION": blinder.data.collections,
        "IMAGE": blinder.data.images,
        "FONT": blinder.data.fonts,
    }
    coll = coll_map.get(kind)
    if coll is None:
        return val
    item = coll.get(val)
    if item is None:
        if kind == "IMAGE" and os.path.isfile(val):
            return blinder.data.images.load(os.path.abspath(val), check_existing=True)
        if skip_missing:
            return _SkipSocketValue()
        raise ValueError(f"{kind.title()} {val!r} not found in blinder.data")
    return item


def _match_enum_value(prop: Any, val: Any, *, label: str) -> Any:
    """Accept an enum identifier or its UI name, in either case, and return the string RNA stores."""
    if prop is None or getattr(prop, "type", None) != "ENUM" or not isinstance(val, str):
        return val
    items = list(prop.enum_items)
    if not items:
        return val
    for item in items:
        if val == item.identifier:
            return item.identifier
    folded = val.casefold()
    for item in items:
        if folded == item.identifier.casefold() or folded == item.name.casefold():
            return item.identifier
    choices = sorted({item.identifier for item in items} | {item.name for item in items})
    raise ValueError(f"{label} value {val!r} is not one of {choices}")


def _assign_default_value(sock: blinder.types.NodeSocket, val: Any, *, label: str) -> None:
    """Assign a socket default. Menu enums list their choices only in the TypeError, in UI case."""
    try:
        sock.default_value = val
        return
    except TypeError as exc:
        if not isinstance(val, str):
            raise
        choices = re.findall(r"'((?:\\'|[^'])*)'", str(exc))
        folded = val.casefold()
        for choice in choices:
            if choice.casefold() == folded:
                sock.default_value = choice
                return
        if choices:
            raise ValueError(f"{label} value {val!r} is not one of {choices}") from exc
        raise


def _coerce_socket_value(sock: blinder.types.NodeSocket, val: Any) -> Any:
    stype = getattr(sock, "type", "")
    if stype in ("MATERIAL", "OBJECT", "COLLECTION", "IMAGE", "FONT"):
        return _coerce_datablock(stype, val, skip_missing=True)
    if stype == "MENU":
        prop = sock.bl_rna.properties.get("default_value") if hasattr(sock, "bl_rna") else None
        return _match_enum_value(prop, val, label=f"Menu socket {sock.name!r}")
    if stype == "RGBA":
        if isinstance(val, (list, tuple)):
            if len(val) == 3:
                return (float(val[0]), float(val[1]), float(val[2]), 1.0)
            if len(val) == 4:
                return tuple(float(v) for v in val)
        raise ValueError(f"RGBA socket {sock.name!r} expects a 3- or 4-element color sequence, got {val!r}")
    if stype in ("VECTOR", "ROTATION"):
        cur = getattr(sock, "default_value", None)
        expected_len = len(cur) if cur is not None and hasattr(cur, "__len__") else 3
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return tuple(float(val) for _ in range(expected_len))
        if isinstance(val, (list, tuple)) and len(val) == expected_len:
            return tuple(float(v) for v in val)
        raise ValueError(
            f"{stype} socket {sock.name!r} expects a {expected_len}-element sequence or scalar, got {val!r}"
        )
    if stype == "VALUE":
        return float(val)
    if stype == "INT":
        return int(val)
    if stype == "BOOLEAN":
        return bool(val)
    if stype == "STRING":
        return str(val)
    return val


def _configure_color_ramp(node: blinder.types.Node, ramp_spec: dict[str, Any]) -> None:
    cr = getattr(node, "color_ramp", None)
    if cr is None:
        raise ValueError(f"Node {node.name!r} ({node.bl_idname}) has no color_ramp attribute")
    if not isinstance(ramp_spec, dict):
        raise ValueError("'color_ramp' must be a dict")

    if "color_mode" in ramp_spec:
        cr.color_mode = str(ramp_spec["color_mode"])
    if "interpolation" in ramp_spec:
        cr.interpolation = str(ramp_spec["interpolation"])
    if "hue_interpolation" in ramp_spec:
        cr.hue_interpolation = str(ramp_spec["hue_interpolation"])

    stops = ramp_spec.get("stops")
    if stops is not None:
        if not isinstance(stops, list) or len(stops) < 1:
            raise ValueError("'color_ramp.stops' must be a non-empty list")
        sorted_stops = sorted(stops, key=lambda s: float(s["position"]))
        # Keep existing elements while adjusting count (Blinder requires >= 1 element).
        while len(cr.elements) > len(sorted_stops):
            cr.elements.remove(cr.elements[-1])
        while len(cr.elements) < len(sorted_stops):
            cr.elements.new(0.5)
        for elem, stop in zip(cr.elements, sorted_stops):
            elem.position = float(stop["position"])
            col = stop["color"]
            if len(col) == 3:
                elem.color = (float(col[0]), float(col[1]), float(col[2]), 1.0)
            elif len(col) == 4:
                elem.color = tuple(float(v) for v in col)
            else:
                raise ValueError(f"Color ramp stop color must have 3 or 4 channels, got {col!r}")


def _configure_curve_mapping(node: blinder.types.Node, mapping_spec: dict[str, Any]) -> None:
    mapping = getattr(node, "mapping", None)
    if mapping is None:
        raise ValueError(f"Node {node.name!r} ({node.bl_idname}) has no curve mapping")
    if not isinstance(mapping_spec, dict):
        raise ValueError("'curve_mapping' must be a dict")
    points = mapping_spec.get("points")
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError("'curve_mapping.points' must be a list of at least two [x, y] points")
    parsed: list[tuple[float, float]] = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError(f"Curve mapping point must be [x, y], got {point!r}")
        parsed.append((float(point[0]), float(point[1])))
    parsed.sort(key=lambda item: item[0])
    for curve in mapping.curves:
        while len(curve.points) > 2:
            curve.points.remove(curve.points[1])
        curve.points[0].location = parsed[0]
        curve.points[-1].location = parsed[-1]
        for x_pos, y_pos in parsed[1:-1]:
            curve.points.new(x_pos, y_pos)
    mapping.update()


def _configure_image_node(node: blinder.types.Node, node_spec: dict[str, Any]) -> None:
    import blinder
    img_ref = node_spec.get("image")
    if img_ref is None:
        return
    if not hasattr(node, "image"):
        raise ValueError(f"Node {node.name!r} ({node.bl_idname}) has no 'image' property")
    if isinstance(img_ref, blinder.types.Image):
        img = img_ref
    elif isinstance(img_ref, str):
        img = blinder.data.images.get(img_ref)
        if img is None:
            path = os.path.abspath(img_ref)
            if not os.path.isfile(path):
                raise ValueError(f"Image {img_ref!r} not found in blinder.data.images or on disk")
            img = blinder.data.images.load(path, check_existing=True)
    else:
        raise ValueError(f"Invalid 'image' value: {img_ref!r}")

    colorspace = node_spec.get("colorspace")
    if isinstance(colorspace, str) and colorspace:
        img.colorspace_settings.name = colorspace
    node.image = img


def _apply_node_config(
    node: blinder.types.Node,
    node_spec: dict[str, Any],
    *,
    warnings: list[str],
) -> None:
    if "label" in node_spec and node_spec["label"] is not None:
        node.label = str(node_spec["label"])
    if "mute" in node_spec:
        node.mute = bool(node_spec["mute"])
    if "location" in node_spec and node_spec["location"] is not None:
        loc = node_spec["location"]
        node.location = (float(loc[0]), float(loc[1]))

    # Attach referenced node group first so group sockets materialize before input setting.
    # Scene IR names the reference `node_group`; Blender's property is `node_tree`.
    if "node_group" in node_spec and node_spec["node_group"] is not None and node_spec.get("node_tree") is None:
        node_spec = dict(node_spec)
        node_spec["node_tree"] = node_spec["node_group"]
    if "node_tree" in node_spec and node_spec["node_tree"] is not None:
        nt_ref = node_spec["node_tree"]
        if isinstance(nt_ref, str):
            nt_obj = blinder.data.node_groups.get(nt_ref)
            if nt_obj is None:
                raise ValueError(f"Referenced node_group {nt_ref!r} not found in blinder.data.node_groups")
            node.node_tree = nt_obj
        else:
            node.node_tree = nt_ref

    # Apply node properties BEFORE setting inputs (e.g. Mix.data_type or Math.operation toggles sockets!).
    props = node_spec.get("properties")
    if props is not None:
        if not isinstance(props, dict):
            raise ValueError(f"Node {node.name!r} 'properties' must be a dict")
        for key, val in props.items():
            if not hasattr(node, key):
                raise ValueError(f"Node {node.name!r} ({node.bl_idname}) has no property {key!r}")
            prop = node.bl_rna.properties.get(key) if hasattr(node, "bl_rna") else None
            setattr(node, key, _match_enum_value(prop, val, label=f"Node {node.name!r} property {key!r}"))

    if "color_ramp" in node_spec and node_spec["color_ramp"] is not None:
        _configure_color_ramp(node, node_spec["color_ramp"])

    if "curve_mapping" in node_spec and node_spec["curve_mapping"] is not None:
        _configure_curve_mapping(node, node_spec["curve_mapping"])

    if "image" in node_spec and node_spec["image"] is not None:
        _configure_image_node(node, node_spec)

    inputs = node_spec.get("inputs")
    if inputs is not None:
        if not isinstance(inputs, dict):
            raise ValueError(f"Node {node.name!r} 'inputs' must be a dict")
        for sock_ref, val in inputs.items():
            sock = _resolve_socket(node.inputs, sock_ref, node=node, direction="input", warnings=warnings)
            if not hasattr(sock, "default_value"):
                raise ValueError(
                    f"Input socket {sock.name!r} ({sock.type}) on {node.name!r} cannot hold a constant default_value"
                )
            coerced = _coerce_socket_value(sock, val)
            if isinstance(coerced, _SkipSocketValue):
                warnings.append(
                    f"Skipped {sock.type} socket {sock.name!r} on {node.name!r}: {val!r} is not a loaded data-block"
                )
                continue
            _assign_default_value(sock, coerced, label=f"Input socket {sock.name!r} on {node.name!r}")


def _parse_endpoint(endpoint: str) -> tuple[str, str]:
    if not isinstance(endpoint, str) or "." not in endpoint:
        raise ValueError(f"Link endpoint must be '<node_id>.<socket>', got {endpoint!r}")
    node_id, sock_ref = endpoint.split(".", 1)
    if not node_id or not sock_ref:
        raise ValueError(f"Link endpoint must be '<node_id>.<socket>', got {endpoint!r}")
    return node_id, sock_ref


def _parse_link_spec(link_spec: Any) -> tuple[str, str | int, str, str | int]:
    if isinstance(link_spec, (list, tuple)) and len(link_spec) == 2:
        src_node, src_sock = _parse_endpoint(str(link_spec[0]))
        dst_node, dst_sock = _parse_endpoint(str(link_spec[1]))
        return src_node, src_sock, dst_node, dst_sock
    if isinstance(link_spec, dict):
        if "from" in link_spec and "to" in link_spec:
            src_node, src_sock = _parse_endpoint(str(link_spec["from"]))
            dst_node, dst_sock = _parse_endpoint(str(link_spec["to"]))
            return src_node, src_sock, dst_node, dst_sock
        if {"from_node", "from_socket", "to_node", "to_socket"}.issubset(link_spec.keys()):
            return (
                str(link_spec["from_node"]),
                link_spec["from_socket"],
                str(link_spec["to_node"]),
                link_spec["to_socket"],
            )
    raise ValueError(
        "Each link must be ['src_id.Socket', 'dst_id.Socket'] or "
        "{'from_node', 'from_socket', 'to_node', 'to_socket'}"
    )


def _auto_layout_nodes(
    node_tree: blinder.types.NodeTree,
    explicit_locations: set[str],
) -> None:
    """Arrange nodes into clean left-to-right topological columns."""
    import blinder
    nodes = list(node_tree.nodes)
    if not nodes:
        return
    preds: dict[str, set[str]] = {n.name: set() for n in nodes}
    for link in node_tree.links:
        if link.from_node and link.to_node and link.from_node.name != link.to_node.name:
            preds.setdefault(link.to_node.name, set()).add(link.from_node.name)

    depth: dict[str, int] = {}

    def compute_depth(name: str, visiting: set[str]) -> int:
        if name in depth:
            return depth[name]
        if name in visiting:
            return 0
        visiting.add(name)
        ps = preds.get(name, set())
        d = 0 if not ps else 1 + max(compute_depth(p, visiting) for p in ps)
        visiting.remove(name)
        depth[name] = d
        return d

    for n in nodes:
        compute_depth(n.name, set())

    columns: dict[int, list[blinder.types.Node]] = {}
    for n in nodes:
        columns.setdefault(depth.get(n.name, 0), []).append(n)

    for col in sorted(columns.keys()):
        col_nodes = columns[col]
        for row, n in enumerate(col_nodes):
            if n.name not in explicit_locations:
                n.location = (float(col * 280), float(-row * 260))


def _apply_interface_spec(
    node_tree: blinder.types.NodeTree,
    interface_spec: dict[str, Any] | None,
    *,
    clear_existing: bool = True,
) -> list[dict[str, Any]]:
    if not hasattr(node_tree, "interface"):
        return []
    if clear_existing:
        node_tree.interface.clear()

    if not interface_spec:
        return []
    if not isinstance(interface_spec, dict):
        raise ValueError("'interface' must be a dict with optional 'inputs' and 'outputs' lists")

    created: list[dict[str, Any]] = []
    for direction, key in (("INPUT", "inputs"), ("OUTPUT", "outputs")):
        items = interface_spec.get(key) or []
        if not isinstance(items, list):
            raise ValueError(f"'interface.{key}' must be a list")
        for item_spec in items:
            if not isinstance(item_spec, dict) or not item_spec.get("name"):
                raise ValueError(f"Each interface {key[:-1]} entry must be a dict with 'name' and 'type'")
            sock_name = str(item_spec["name"])
            sock_type = _normalize_socket_type(str(item_spec.get("type", "FLOAT")))
            sock = node_tree.interface.new_socket(
                name=sock_name,
                in_out=direction,
                socket_type=sock_type,
                description=str(item_spec.get("description", "")),
            )
            if "default" in item_spec and hasattr(sock, "default_value"):
                val = item_spec["default"]
                if sock_type == "NodeSocketColor" and isinstance(val, (list, tuple)) and len(val) == 3:
                    val = (float(val[0]), float(val[1]), float(val[2]), 1.0)
                elif sock_type in ("NodeSocketVector", "NodeSocketRotation") and isinstance(val, (int, float)):
                    val = (float(val), float(val), float(val))
                elif sock_type == "NodeSocketMaterial":
                    val = _coerce_datablock("MATERIAL", val)
                elif sock_type == "NodeSocketObject":
                    val = _coerce_datablock("OBJECT", val)
                elif sock_type == "NodeSocketCollection":
                    val = _coerce_datablock("COLLECTION", val)
                elif sock_type == "NodeSocketImage":
                    val = _coerce_datablock("IMAGE", val, skip_missing=True)
                elif sock_type == "NodeSocketFont":
                    val = _coerce_datablock("FONT", val, skip_missing=True)
                if isinstance(val, _SkipSocketValue):
                    continue
                _assign_default_value(sock, val, label=f"Interface socket {sock_name!r}")
            if "min" in item_spec and hasattr(sock, "min_value"):
                sock.min_value = item_spec["min"]
            if "max" in item_spec and hasattr(sock, "max_value"):
                sock.max_value = item_spec["max"]
            created.append(
                {
                    "name": sock.name,
                    "identifier": sock.identifier,
                    "in_out": sock.in_out,
                    "socket_type": sock.socket_type,
                }
            )
    return created


def _compile_graph_into_tree(
    node_tree: blinder.types.NodeTree,
    spec: dict[str, Any],
    *,
    clear_existing: bool = True,
) -> dict[str, Any]:
    import blinder
    if not isinstance(spec, dict):
        raise ValueError("Node graph 'spec' must be a dict")

    warnings: list[str] = []
    if clear_existing:
        node_tree.nodes.clear()

    interface_entries: list[dict[str, Any]] = []
    if "interface" in spec:
        interface_entries = _apply_interface_spec(node_tree, spec.get("interface"), clear_existing=clear_existing)

    nodes_spec = spec.get("nodes")
    if not isinstance(nodes_spec, list) or not nodes_spec:
        raise ValueError("Node graph 'spec.nodes' must be a non-empty list")

    id_to_node: dict[str, blinder.types.Node] = {}
    explicit_locations: set[str] = set()

    for idx, nspec in enumerate(nodes_spec):
        if not isinstance(nspec, dict):
            raise ValueError(f"spec.nodes[{idx}] must be a dict")
        node_id = nspec.get("id") or nspec.get("name")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError(f"spec.nodes[{idx}] requires a non-empty string 'id'")
        node_id = node_id.strip()
        if node_id in id_to_node:
            raise ValueError(f"Duplicate node id {node_id!r} in spec.nodes")

        node_type = nspec.get("type")
        if not isinstance(node_type, str) or not node_type.strip():
            raise ValueError(f"Node {node_id!r} requires a non-empty Blinder node 'type'")
        node_type = node_type.strip()
        if node_type in _REMOVED_NODE_HINTS:
            raise ValueError(f"Unsupported node type {node_type!r}: {_REMOVED_NODE_HINTS[node_type]}")
        if not node_type_allowed(node_type):
            raise ValueError(
                f"Unsupported node type {node_type!r}. {_GEOMETRY_NODE_SCOPE}"
            )

        try:
            node = node_tree.nodes.new(type=node_type)
        except Exception as exc:
            raise ValueError(f"Failed to create node {node_id!r} of type {node_type!r}: {exc}") from exc

        node.name = node_id
        _apply_node_config(node, nspec, warnings=warnings)
        if "location" in nspec and nspec["location"] is not None:
            explicit_locations.add(node.name)
        id_to_node[node_id] = node

    links_spec = spec.get("links") or []
    if not isinstance(links_spec, list):
        raise ValueError("Node graph 'spec.links' must be a list")

    created_links: list[list[str]] = []
    for lspec in links_spec:
        src_id, src_sock_ref, dst_id, dst_sock_ref = _parse_link_spec(lspec)
        if src_id not in id_to_node:
            raise ValueError(f"Link source node {src_id!r} not defined in spec.nodes")
        if dst_id not in id_to_node:
            raise ValueError(f"Link destination node {dst_id!r} not defined in spec.nodes")
        src_node = id_to_node[src_id]
        dst_node = id_to_node[dst_id]
        out_sock = _resolve_socket(src_node.outputs, src_sock_ref, node=src_node, direction="output", warnings=warnings)
        in_sock = _resolve_socket(dst_node.inputs, dst_sock_ref, node=dst_node, direction="input", warnings=warnings)
        node_tree.links.new(out_sock, in_sock)
        created_links.append([f"{src_id}.{out_sock.name}", f"{dst_id}.{in_sock.name}"])

    _auto_layout_nodes(node_tree, explicit_locations)

    return {
        "interface": interface_entries,
        "node_count": len(node_tree.nodes),
        "link_count": len(node_tree.links),
        "nodes": [{"id": n.name, "type": n.bl_idname} for n in node_tree.nodes],
        "links": created_links,
        "warnings": warnings,
    }


def _get_gn_interface_inputs(node_group: blinder.types.NodeTree) -> dict[str, Any]:
    """Map interface input names and identifiers to their interface socket items."""
    by_key: dict[str, Any] = {}
    if not hasattr(node_group, "interface"):
        return by_key
    for item in node_group.interface.items_tree:
        if getattr(item, "item_type", None) == "SOCKET" and getattr(item, "in_out", None) == "INPUT":
            if item.socket_type == "NodeSocketGeometry":
                continue
            by_key[item.identifier] = item
            by_key.setdefault(item.name, item)
    return by_key


def _to_plain_value(val: Any) -> Any:
    """Convert Blinder mathutils/bpy_prop_array/ID values to plain JSON-serializable primitives."""
    import blinder
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, blinder.types.ID):
        return val.name
    if isinstance(val, dict):
        return {str(k): _to_plain_value(v) for k, v in val.items()}
    if not isinstance(val, (bytes, bytearray)) and (hasattr(val, "__iter__") or hasattr(val, "__len__")):
        try:
            items = [_to_plain_value(v) for v in val]
            return [round(v, 6) if isinstance(v, float) else v for v in items]
        except TypeError:
            pass
    return to_jsonable(val)


def _read_modifier_inputs(mod: blinder.types.Modifier) -> dict[str, Any]:
    ng = getattr(mod, "node_group", None)
    if ng is None or not hasattr(ng, "interface"):
        return {}
    out: dict[str, Any] = {}
    props_inputs = getattr(getattr(mod, "properties", None), "inputs", None)
    for item in ng.interface.items_tree:
        if getattr(item, "item_type", None) != "SOCKET" or getattr(item, "in_out", None) != "INPUT":
            continue
        if item.socket_type == "NodeSocketGeometry":
            continue
        val: Any = None
        if props_inputs is not None and hasattr(props_inputs, item.identifier):
            sock_prop = getattr(props_inputs, item.identifier)
            val = getattr(sock_prop, "value", None)
        else:
            try:
                val = mod[item.identifier]
            except Exception:
                val = None
        out[item.name] = _to_plain_value(val)
    return out


def _coerce_interface_value(socket_type: str, val: Any) -> Any:
    if socket_type == "NodeSocketMaterial":
        return _coerce_datablock("MATERIAL", val)
    if socket_type == "NodeSocketObject":
        return _coerce_datablock("OBJECT", val)
    if socket_type == "NodeSocketCollection":
        return _coerce_datablock("COLLECTION", val)
    if socket_type == "NodeSocketImage":
        return _coerce_datablock("IMAGE", val, skip_missing=True)
    if socket_type == "NodeSocketFont":
        return _coerce_datablock("FONT", val, skip_missing=True)
    if socket_type == "NodeSocketColor":
        if isinstance(val, (list, tuple)) and len(val) == 3:
            return (float(val[0]), float(val[1]), float(val[2]), 1.0)
        return tuple(float(v) for v in val)
    if socket_type in ("NodeSocketVector", "NodeSocketRotation"):
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return (float(val), float(val), float(val))
        return tuple(float(v) for v in val)
    if socket_type == "NodeSocketFloat":
        return float(val)
    if socket_type == "NodeSocketInt":
        return int(val)
    if socket_type == "NodeSocketBool":
        return bool(val)
    if socket_type == "NodeSocketString":
        return str(val)
    return val


def _apply_modifier_inputs(mod: blinder.types.Modifier, inputs: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(inputs, dict):
        raise ValueError("'modifier_inputs' must be a dict mapping input name or identifier to value")
    ng = getattr(mod, "node_group", None)
    if ng is None:
        raise ValueError(f"Modifier {mod.name!r} has no node_group assigned")

    by_key = _get_gn_interface_inputs(ng)
    props_inputs = getattr(getattr(mod, "properties", None), "inputs", None)
    available_names = sorted({item.name for item in by_key.values()})

    for key, raw_val in inputs.items():
        item = by_key.get(key)
        if item is None:
            raise ValueError(
                f"Geometry Nodes modifier {mod.name!r} has no input {key!r}; available inputs: {available_names}"
            )
        coerced = _coerce_interface_value(item.socket_type, raw_val)
        if isinstance(coerced, _SkipSocketValue):
            continue
        if props_inputs is not None and hasattr(props_inputs, item.identifier):
            sock_prop = getattr(props_inputs, item.identifier)
            sock_prop.value = coerced
        else:
            mod[item.identifier] = coerced

    return _read_modifier_inputs(mod)


def _evaluated_mesh_stats(obj: blinder.types.Object) -> dict[str, int] | None:
    if obj.type != "MESH":
        return None
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    try:
        return {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "polygons": len(mesh.polygons),
        }
    finally:
        ev.to_mesh_clear()


# ---------------------------------------------------------------------------
# Curated Procedural PBR Material Presets (dogfooding the declarative compiler!)
# ---------------------------------------------------------------------------


def _preset_brushed_metal(p: dict[str, Any]) -> dict[str, Any]:
    base_color = list(p.get("base_color", [0.76, 0.78, 0.81, 1.0]))
    roughness = float(p.get("roughness", 0.28))
    metallic = float(p.get("metallic", 1.0))
    scale = float(p.get("scale", 25.0))
    stretch = float(p.get("stretch", 14.0))
    bump_strength = float(p.get("bump_strength", 0.08))
    return {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {"id": "mapping", "type": "ShaderNodeMapping", "inputs": {"Scale": [1.0, stretch, 1.0]}},
            {
                "id": "noise",
                "type": "ShaderNodeTexNoise",
                "inputs": {"Scale": scale, "Detail": 10.0, "Roughness": 0.65},
            },
            {
                "id": "rough_ramp",
                "type": "ShaderNodeValToRGB",
                "color_ramp": {
                    "stops": [
                        {"position": 0.25, "color": [max(roughness - 0.10, 0.04)] * 3 + [1.0]},
                        {"position": 0.75, "color": [min(roughness + 0.12, 0.95)] * 3 + [1.0]},
                    ]
                },
            },
            {"id": "bump", "type": "ShaderNodeBump", "inputs": {"Strength": bump_strength, "Distance": 0.01}},
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {
                    "Base Color": base_color,
                    "Metallic": metallic,
                    "Anisotropic": 0.65,
                },
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "mapping.Vector"],
            ["mapping.Vector", "noise.Vector"],
            ["noise.Fac", "rough_ramp.Fac"],
            ["rough_ramp.Color", "bsdf.Roughness"],
            ["noise.Fac", "bump.Height"],
            ["bump.Normal", "bsdf.Normal"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }


def _preset_wood(p: dict[str, Any]) -> dict[str, Any]:
    color_light = list(p.get("color_light", [0.42, 0.24, 0.11, 1.0]))
    color_dark = list(p.get("color_dark", [0.16, 0.08, 0.03, 1.0]))
    roughness = float(p.get("roughness", 0.42))
    scale = float(p.get("scale", 6.0))
    bump_strength = float(p.get("bump_strength", 0.12))
    return {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {"id": "mapping", "type": "ShaderNodeMapping", "inputs": {"Scale": [1.0, 1.0, 5.0]}},
            {
                "id": "wave",
                "type": "ShaderNodeTexWave",
                "properties": {"wave_type": "RINGS", "rings_direction": "Z", "wave_profile": "SIN"},
                "inputs": {"Scale": scale, "Distortion": 6.5, "Detail": 6.0, "Detail Scale": 2.0},
            },
            {
                "id": "ramp",
                "type": "ShaderNodeValToRGB",
                "color_ramp": {
                    "stops": [
                        {"position": 0.15, "color": color_dark},
                        {"position": 0.85, "color": color_light},
                    ]
                },
            },
            {"id": "bump", "type": "ShaderNodeBump", "inputs": {"Strength": bump_strength, "Distance": 0.015}},
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {"Metallic": 0.0, "Roughness": roughness, "Coat Weight": 0.15, "Coat Roughness": 0.25},
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "mapping.Vector"],
            ["mapping.Vector", "wave.Vector"],
            ["wave.Fac", "ramp.Fac"],
            ["ramp.Color", "bsdf.Base Color"],
            ["wave.Fac", "bump.Height"],
            ["bump.Normal", "bsdf.Normal"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }


def _preset_concrete(p: dict[str, Any]) -> dict[str, Any]:
    base_color = list(p.get("base_color", [0.42, 0.42, 0.40, 1.0]))
    dark_color = [max(c * 0.65, 0.02) for c in base_color[:3]] + [1.0]
    roughness = float(p.get("roughness", 0.85))
    scale = float(p.get("scale", 9.0))
    bump_strength = float(p.get("bump_strength", 0.22))
    return {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {
                "id": "noise_macro",
                "type": "ShaderNodeTexNoise",
                "inputs": {"Scale": scale, "Detail": 10.0, "Roughness": 0.72},
            },
            {
                "id": "noise_micro",
                "type": "ShaderNodeTexNoise",
                "inputs": {"Scale": scale * 6.0, "Detail": 8.0, "Roughness": 0.8},
            },
            {
                "id": "color_mix",
                "type": "ShaderNodeMix",
                "properties": {"data_type": "RGBA"},
                "inputs": {"A": dark_color, "B": base_color},
            },
            {
                "id": "bump_mix",
                "type": "ShaderNodeMix",
                "properties": {"data_type": "FLOAT"},
                "inputs": {"Factor": 0.35},
            },
            {"id": "bump", "type": "ShaderNodeBump", "inputs": {"Strength": bump_strength, "Distance": 0.02}},
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {"Metallic": 0.0, "Roughness": roughness},
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "noise_macro.Vector"],
            ["coord.Object", "noise_micro.Vector"],
            ["noise_macro.Fac", "color_mix.Factor"],
            ["color_mix.Result", "bsdf.Base Color"],
            ["noise_macro.Fac", "bump_mix.A"],
            ["noise_micro.Fac", "bump_mix.B"],
            ["bump_mix.Result", "bump.Height"],
            ["bump.Normal", "bsdf.Normal"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }


def _preset_frosted_glass(p: dict[str, Any]) -> dict[str, Any]:
    base_color = list(p.get("base_color", [0.92, 0.96, 0.98, 1.0]))
    roughness = float(p.get("roughness", 0.18))
    ior = float(p.get("ior", 1.48))
    transmission = float(p.get("transmission", 0.95))
    scale = float(p.get("scale", 45.0))
    return {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {"id": "noise", "type": "ShaderNodeTexNoise", "inputs": {"Scale": scale, "Detail": 5.0, "Roughness": 0.5}},
            {
                "id": "rough_ramp",
                "type": "ShaderNodeValToRGB",
                "color_ramp": {
                    "stops": [
                        {"position": 0.2, "color": [max(roughness - 0.06, 0.02)] * 3 + [1.0]},
                        {"position": 0.8, "color": [min(roughness + 0.08, 0.9)] * 3 + [1.0]},
                    ]
                },
            },
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {
                    "Base Color": base_color,
                    "Metallic": 0.0,
                    "IOR": ior,
                    "Transmission Weight": transmission,
                },
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "noise.Vector"],
            ["noise.Fac", "rough_ramp.Fac"],
            ["rough_ramp.Color", "bsdf.Roughness"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }


def _preset_ceramic(p: dict[str, Any]) -> dict[str, Any]:
    base_color = list(p.get("base_color", [0.88, 0.85, 0.79, 1.0]))
    roughness = float(p.get("roughness", 0.16))
    coat_weight = float(p.get("coat_weight", 0.85))
    bump_strength = float(p.get("bump_strength", 0.03))
    return {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {"id": "noise", "type": "ShaderNodeTexNoise", "inputs": {"Scale": 18.0, "Detail": 3.0, "Roughness": 0.45}},
            {"id": "bump", "type": "ShaderNodeBump", "inputs": {"Strength": bump_strength, "Distance": 0.005}},
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {
                    "Base Color": base_color,
                    "Metallic": 0.0,
                    "Roughness": roughness,
                    "Coat Weight": coat_weight,
                    "Coat Roughness": 0.06,
                },
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "noise.Vector"],
            ["noise.Fac", "bump.Height"],
            ["bump.Normal", "bsdf.Normal"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }


def _preset_fabric(p: dict[str, Any]) -> dict[str, Any]:
    base_color = list(p.get("base_color", [0.24, 0.30, 0.42, 1.0]))
    thread_color = [min(c * 1.25, 1.0) for c in base_color[:3]] + [1.0]
    roughness = float(p.get("roughness", 0.88))
    weave_scale = float(p.get("weave_scale", 80.0))
    sheen_weight = float(p.get("sheen_weight", 0.75))
    return {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {
                "id": "brick",
                "type": "ShaderNodeTexBrick",
                "inputs": {
                    "Scale": weave_scale,
                    "Mortar Size": 0.08,
                    "Mortar Smooth": 0.3,
                    "Brick Width": 0.5,
                    "Row Height": 0.25,
                    "Color1": base_color,
                    "Color2": thread_color,
                    "Mortar": [max(c * 0.55, 0.02) for c in base_color[:3]] + [1.0],
                },
            },
            {"id": "bump", "type": "ShaderNodeBump", "inputs": {"Strength": 0.18, "Distance": 0.008}},
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {
                    "Metallic": 0.0,
                    "Roughness": roughness,
                    "Sheen Weight": sheen_weight,
                    "Sheen Roughness": 0.55,
                },
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "brick.Vector"],
            ["brick.Color", "bsdf.Base Color"],
            ["brick.Fac", "bump.Height"],
            ["bump.Normal", "bsdf.Normal"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }


def _preset_matte_plastic(p: dict[str, Any]) -> dict[str, Any]:
    base_color = list(p.get("base_color", [0.16, 0.52, 0.84, 1.0]))
    roughness = float(p.get("roughness", 0.42))
    specular = float(p.get("specular", 0.5))
    return {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {"id": "noise", "type": "ShaderNodeTexNoise", "inputs": {"Scale": 90.0, "Detail": 4.0, "Roughness": 0.55}},
            {"id": "bump", "type": "ShaderNodeBump", "inputs": {"Strength": 0.03, "Distance": 0.004}},
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {
                    "Base Color": base_color,
                    "Metallic": 0.0,
                    "Roughness": roughness,
                    "Specular IOR Level": specular,
                },
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "noise.Vector"],
            ["noise.Fac", "bump.Height"],
            ["bump.Normal", "bsdf.Normal"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }


def _preset_emissive_neon(p: dict[str, Any]) -> dict[str, Any]:
    color = list(p.get("color", [0.15, 0.82, 1.0, 1.0]))
    strength = float(p.get("strength", 6.0))
    return {
        "nodes": [
            {"id": "emit", "type": "ShaderNodeEmission", "inputs": {"Color": color, "Strength": strength}},
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["emit.Emission", "out.Surface"],
        ],
    }


MATERIAL_PRESETS: dict[str, dict[str, Any]] = {
    "brushed_metal": {
        "description": "Anisotropic brushed metal with procedural micro-roughness variation and subtle linear scratch bump.",
        "defaults": {
            "base_color": [0.76, 0.78, 0.81, 1.0],
            "roughness": 0.28,
            "metallic": 1.0,
            "scale": 25.0,
            "stretch": 14.0,
            "bump_strength": 0.08,
        },
        "builder": _preset_brushed_metal,
    },
    "wood": {
        "description": "Procedural ringed wood grain with two-tone ramp, satin clearcoat, and subtle grain bump.",
        "defaults": {
            "color_light": [0.42, 0.24, 0.11, 1.0],
            "color_dark": [0.16, 0.08, 0.03, 1.0],
            "roughness": 0.42,
            "scale": 6.0,
            "bump_strength": 0.12,
        },
        "builder": _preset_wood,
    },
    "concrete": {
        "description": "Layered macro/micro procedural concrete with mottled shading and surface pitting bump.",
        "defaults": {
            "base_color": [0.42, 0.42, 0.40, 1.0],
            "roughness": 0.85,
            "scale": 9.0,
            "bump_strength": 0.22,
        },
        "builder": _preset_concrete,
    },
    "frosted_glass": {
        "description": "Transmissive dielectric glass with procedural micro-frosted roughness variation.",
        "defaults": {
            "base_color": [0.92, 0.96, 0.98, 1.0],
            "roughness": 0.18,
            "ior": 1.48,
            "transmission": 0.95,
            "scale": 45.0,
        },
        "builder": _preset_frosted_glass,
    },
    "ceramic": {
        "description": "Glazed ceramic with high clearcoat sheen and subtle organic surface micro-ripple.",
        "defaults": {
            "base_color": [0.88, 0.85, 0.79, 1.0],
            "roughness": 0.16,
            "coat_weight": 0.85,
            "bump_strength": 0.03,
        },
        "builder": _preset_ceramic,
    },
    "fabric": {
        "description": "Woven procedural textile with micro-weave bump and soft fabric sheen.",
        "defaults": {
            "base_color": [0.24, 0.30, 0.42, 1.0],
            "roughness": 0.88,
            "weave_scale": 80.0,
            "sheen_weight": 0.75,
        },
        "builder": _preset_fabric,
    },
    "matte_plastic": {
        "description": "Molded matte polymer with fine micro-grain roughness and balanced dielectric specular.",
        "defaults": {
            "base_color": [0.16, 0.52, 0.84, 1.0],
            "roughness": 0.42,
            "specular": 0.5,
        },
        "builder": _preset_matte_plastic,
    },
    "emissive_neon": {
        "description": "Clean glowing emission shader for light accents, screens, and emissive indicators.",
        "defaults": {
            "color": [0.15, 0.82, 1.0, 1.0],
            "strength": 6.0,
        },
        "builder": _preset_emissive_neon,
    },
}


def list_material_presets() -> dict[str, Any]:
    """Return all curated procedural PBR material presets and their customizable default parameters."""
    return {
        "presets": {
            key: {
                "description": meta["description"],
                "defaults": meta["defaults"],
            }
            for key, meta in MATERIAL_PRESETS.items()
        }
    }


def build_shader_graph(
    name: str,
    spec: dict[str, Any],
    *,
    assign_to: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    replace: bool = True,
) -> dict[str, Any]:
    """Compile a declarative node-graph spec into a Cycles shader material and optionally assign it."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a non-empty material name")
    mat_name = name.strip()

    existing = blinder.data.materials.get(mat_name)
    created_new = False
    if existing is not None and replace:
        mat = existing
    else:
        mat = blinder.data.materials.new(name=mat_name)
        created_new = True

    try:
        if mat.node_tree is None:
            raise RuntimeError(f"Material {mat.name!r} has no node tree")
        compiled = _compile_graph_into_tree(mat.node_tree, spec, clear_existing=True)
    except Exception:
        if created_new:
            blinder.data.materials.remove(mat)
        raise

    assigned_names: list[str] = []
    if assign_to is not None:
        targets = api._resolve_objects(assign_to)
        for obj in targets:
            api.assign_material(obj, mat)
            assigned_names.append(obj.name)

    return {
        "material": mat.name,
        "assigned_to": assigned_names,
        "node_count": compiled["node_count"],
        "link_count": compiled["link_count"],
        "nodes": compiled["nodes"],
        "links": compiled["links"],
        "warnings": compiled["warnings"],
    }


def create_material_preset(
    preset: str,
    name: str | None = None,
    *,
    params: dict[str, Any] | None = None,
    assign_to: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    replace: bool = True,
) -> dict[str, Any]:
    """Instantiate one of Blinder's curated procedural PBR material presets with optional overrides."""
    if not isinstance(preset, str) or preset not in MATERIAL_PRESETS:
        raise ValueError(f"Unknown material preset {preset!r}; available: {sorted(MATERIAL_PRESETS)}")
    meta = MATERIAL_PRESETS[preset]
    merged = dict(meta["defaults"])
    if params is not None:
        if not isinstance(params, dict):
            raise ValueError("'params' must be a dict of parameter overrides")
        merged.update(params)

    mat_name = name.strip() if isinstance(name, str) and name.strip() else f"Mat_{preset}"
    spec = meta["builder"](merged)
    res = build_shader_graph(mat_name, spec, assign_to=assign_to, replace=replace)
    res["preset"] = preset
    res["params"] = to_jsonable(merged)
    return res


def build_geometry_nodes(
    name: str,
    spec: dict[str, Any],
    *,
    target: api.ObjectRef | None = None,
    modifier_name: str | None = None,
    modifier_inputs: dict[str, Any] | None = None,
    apply_modifier: bool = False,
    replace: bool = True,
) -> dict[str, Any]:
    """Compile a declarative Geometry Nodes spec into a GeometryNodeTree and optionally attach it to an object."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a non-empty node group name")
    group_name = name.strip()

    existing = blinder.data.node_groups.get(group_name)
    created_new = False
    if existing is not None and replace and existing.bl_idname == "GeometryNodeTree":
        ng = existing
    else:
        ng = blinder.data.node_groups.new(name=group_name, type="GeometryNodeTree")
        created_new = True

    try:
        # Ensure a sensible default Geometry pass-through interface if the spec omits `interface`
        # and uses NodeGroupInput / NodeGroupOutput.
        effective_spec = dict(spec)
        if "interface" not in effective_spec:
            node_types = {str(n.get("type", "")) for n in (spec.get("nodes") or []) if isinstance(n, dict)}
            in_socks = [{"name": "Geometry", "type": "GEOMETRY"}] if "NodeGroupInput" in node_types else []
            out_socks = [{"name": "Geometry", "type": "GEOMETRY"}] if "NodeGroupOutput" in node_types else []
            if in_socks or out_socks:
                effective_spec["interface"] = {"inputs": in_socks, "outputs": out_socks}

        compiled = _compile_graph_into_tree(ng, effective_spec, clear_existing=True)
    except Exception:
        if created_new:
            blinder.data.node_groups.remove(ng)
        raise

    attached_target: str | None = None
    used_mod_name: str | None = None
    bound_inputs: dict[str, Any] = {}
    eval_stats: dict[str, int] | None = None

    if target is not None:
        obj = api.get_object(target)
        mname = modifier_name.strip() if isinstance(modifier_name, str) and modifier_name.strip() else ng.name
        mod = obj.modifiers.get(mname)
        if mod is None or mod.type != "NODES":
            mod = obj.modifiers.new(name=mname, type="NODES")
        mod.node_group = ng
        if modifier_inputs:
            bound_inputs = _apply_modifier_inputs(mod, modifier_inputs)
        else:
            bound_inputs = _read_modifier_inputs(mod)

        attached_target = obj.name
        used_mod_name = mod.name
        if apply_modifier:
            api.apply_modifier(obj, mod.name)
        eval_stats = _evaluated_mesh_stats(obj)

    return {
        "node_group": ng.name,
        "interface": compiled["interface"],
        "node_count": compiled["node_count"],
        "link_count": compiled["link_count"],
        "nodes": compiled["nodes"],
        "links": compiled["links"],
        "target": attached_target,
        "modifier_name": used_mod_name,
        "modifier_applied": bool(apply_modifier and attached_target is not None),
        "modifier_inputs": bound_inputs,
        "evaluated_mesh": eval_stats,
        "warnings": compiled["warnings"],
    }


def set_geometry_node_inputs(
    target: api.ObjectRef,
    modifier_name: str,
    inputs: dict[str, Any],
) -> dict[str, Any]:
    """Update named Geometry Nodes modifier inputs on an object (Blender 5.3 compatible)."""
    obj = api.get_object(target)
    mod = obj.modifiers.get(modifier_name)
    if mod is None or mod.type != "NODES":
        avail = [m.name for m in obj.modifiers if m.type == "NODES"]
        raise ValueError(
            f"Object {obj.name!r} has no Geometry Nodes modifier named {modifier_name!r}; available: {avail}"
        )
    bound = _apply_modifier_inputs(mod, inputs)
    return {
        "target": obj.name,
        "modifier_name": mod.name,
        "node_group": mod.node_group.name if mod.node_group else None,
        "modifier_inputs": bound,
        "evaluated_mesh": _evaluated_mesh_stats(obj),
    }


def _resolve_target_tree(
    target: Any,
    *,
    tree_type: str = "AUTO",
    modifier_name: str | None = None,
) -> tuple[blinder.types.NodeTree, dict[str, Any]]:
    import blinder
    mode = str(tree_type).upper()
    if mode not in ("AUTO", "SHADER", "GEOMETRY", "NODE_GROUP"):
        raise ValueError(f"tree_type must be AUTO, SHADER, GEOMETRY, or NODE_GROUP; got {tree_type!r}")

    if isinstance(target, blinder.types.NodeTree):
        return target, {"kind": target.bl_idname, "name": target.name}

    if isinstance(target, blinder.types.Material):
        if target.node_tree is None:
            raise ValueError(f"Material {target.name!r} has no node tree")
        return target.node_tree, {"kind": "SHADER", "material": target.name}

    if isinstance(target, blinder.types.Object):
        return _resolve_object_tree(target, mode=mode, modifier_name=modifier_name)

    if isinstance(target, str):
        if mode == "SHADER":
            mat = blinder.data.materials.get(target)
            if mat is not None:
                if mat.node_tree is None:
                    raise ValueError(f"Material {mat.name!r} has no node tree")
                return mat.node_tree, {"kind": "SHADER", "material": mat.name}
            obj = blinder.data.objects.get(target)
            if obj is not None:
                return _resolve_object_tree(obj, mode="SHADER", modifier_name=modifier_name)
            raise ValueError(f"Shader target {target!r} not found as a material or object")

        if mode in ("GEOMETRY", "NODE_GROUP"):
            ng = blinder.data.node_groups.get(target)
            if ng is not None:
                return ng, {"kind": ng.bl_idname, "node_group": ng.name}
            obj = blinder.data.objects.get(target)
            if obj is not None:
                return _resolve_object_tree(obj, mode="GEOMETRY", modifier_name=modifier_name)
            raise ValueError(f"Geometry target {target!r} not found as a node_group or object")

        # AUTO lookup order: explicit modifier_name -> object first, else material -> node_group -> object.
        if modifier_name:
            obj = blinder.data.objects.get(target)
            if obj is not None:
                return _resolve_object_tree(obj, mode="GEOMETRY", modifier_name=modifier_name)
        mat = blinder.data.materials.get(target)
        if mat is not None and mat.node_tree is not None:
            return mat.node_tree, {"kind": "SHADER", "material": mat.name}
        ng = blinder.data.node_groups.get(target)
        if ng is not None:
            return ng, {"kind": ng.bl_idname, "node_group": ng.name}
        obj = blinder.data.objects.get(target)
        if obj is not None:
            return _resolve_object_tree(obj, mode="AUTO", modifier_name=modifier_name)
        raise ValueError(f"Node tree target {target!r} not found in materials, node_groups, or objects")

    raise ValueError(f"Unsupported target type: {type(target).__name__}")


def _resolve_object_tree(
    obj: blinder.types.Object,
    *,
    mode: str,
    modifier_name: str | None,
) -> tuple[blinder.types.NodeTree, dict[str, Any]]:
    if mode in ("GEOMETRY", "AUTO"):
        gn_mods = [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None]
        if modifier_name:
            mod = obj.modifiers.get(modifier_name)
            if mod is None or mod.type != "NODES" or mod.node_group is None:
                raise ValueError(f"Object {obj.name!r} has no Geometry Nodes modifier {modifier_name!r}")
            return mod.node_group, {
                "kind": "GEOMETRY",
                "object": obj.name,
                "modifier_name": mod.name,
                "node_group": mod.node_group.name,
                "_modifier": mod,
            }
        if gn_mods:
            mod = gn_mods[0]
            return mod.node_group, {
                "kind": "GEOMETRY",
                "object": obj.name,
                "modifier_name": mod.name,
                "node_group": mod.node_group.name,
                "_modifier": mod,
            }
        if mode == "GEOMETRY":
            raise ValueError(f"Object {obj.name!r} has no Geometry Nodes modifiers")

    mat = obj.active_material
    if mat is None and obj.data is not None and hasattr(obj.data, "materials") and len(obj.data.materials) > 0:
        mat = obj.data.materials[0]
    if mat is None or mat.node_tree is None:
        raise ValueError(f"Object {obj.name!r} has no active node-based material")
    return mat.node_tree, {"kind": "SHADER", "object": obj.name, "material": mat.name}


def _socket_ref_string(sockets: Any, sock: blinder.types.NodeSocket) -> str:
    enabled = [s for s in sockets if getattr(s, "enabled", True)]
    same_name = [s for s in enabled if s.name == sock.name]
    if len(same_name) > 1:
        for i, s in enumerate(same_name):
            if s == sock:
                return f"{sock.name}[{i}]"
    return sock.name


def _serialize_socket_value(sock: blinder.types.NodeSocket) -> Any:
    if not hasattr(sock, "default_value"):
        return None
    return _to_plain_value(sock.default_value)


def inspect_node_tree(
    target: Any,
    *,
    tree_type: str = "AUTO",
    modifier_name: str | None = None,
) -> dict[str, Any]:
    """Serialize a Shader or Geometry node tree into Blinder's declarative JSON spec format."""
    nt, meta = _resolve_target_tree(target, tree_type=tree_type, modifier_name=modifier_name)
    mod = meta.pop("_modifier", None)

    interface_out: dict[str, list[dict[str, Any]]] | None = None
    if hasattr(nt, "interface"):
        in_items: list[dict[str, Any]] = []
        out_items: list[dict[str, Any]] = []
        for item in nt.interface.items_tree:
            if getattr(item, "item_type", None) != "SOCKET":
                continue
            entry: dict[str, Any] = {
                "name": item.name,
                "identifier": item.identifier,
                "type": item.socket_type,
            }
            if hasattr(item, "default_value"):
                entry["default"] = _to_plain_value(item.default_value)
            if item.in_out == "INPUT":
                in_items.append(entry)
            else:
                out_items.append(entry)
        interface_out = {"inputs": in_items, "outputs": out_items}

    nodes_out: list[dict[str, Any]] = []
    for node in nt.nodes:
        props_out: dict[str, Any] = {}
        for rna_prop in node.bl_rna.properties:
            pid = rna_prop.identifier
            if pid in _SKIP_INSPECT_PROPS or rna_prop.is_readonly:
                continue
            if rna_prop.type not in ("ENUM", "BOOLEAN", "INT", "FLOAT", "STRING"):
                continue
            try:
                cur_val = getattr(node, pid)
                if rna_prop.type == "ENUM" and hasattr(rna_prop, "default") and cur_val == rna_prop.default:
                    continue
                if rna_prop.type in ("BOOLEAN", "INT", "FLOAT", "STRING") and hasattr(rna_prop, "default"):
                    if not getattr(rna_prop, "is_array", False) and cur_val == rna_prop.default:
                        continue
                props_out[pid] = to_jsonable(cur_val)
            except Exception:
                continue

        inputs_out: dict[str, Any] = {}
        enabled_inputs = [s for s in node.inputs if getattr(s, "enabled", True)]
        for s in enabled_inputs:
            if s.is_linked or not hasattr(s, "default_value"):
                continue
            key = _socket_ref_string(node.inputs, s)
            inputs_out[key] = _serialize_socket_value(s)

        entry: dict[str, Any] = {
            "id": node.name,
            "type": node.bl_idname,
            "location": [round(float(node.location.x), 2), round(float(node.location.y), 2)],
        }
        if node.label:
            entry["label"] = node.label
        if node.mute:
            entry["mute"] = True
        if props_out:
            entry["properties"] = props_out
        if inputs_out:
            entry["inputs"] = inputs_out
        if getattr(node, "color_ramp", None) is not None:
            cr = node.color_ramp
            entry["color_ramp"] = {
                "color_mode": cr.color_mode,
                "interpolation": cr.interpolation,
                "stops": [
                    {
                        "position": round(float(e.position), 6),
                        "color": [round(float(c), 6) for c in e.color],
                    }
                    for e in cr.elements
                ],
            }
        if getattr(node, "image", None) is not None:
            img = node.image
            entry["image"] = img.filepath or img.name
            entry["colorspace"] = img.colorspace_settings.name
        if getattr(node, "node_tree", None) is not None:
            entry["node_tree"] = node.node_tree.name

        nodes_out.append(entry)

    links_out: list[list[str]] = []
    for link in nt.links:
        if link.from_node and link.to_node:
            from_ref = _socket_ref_string(link.from_node.outputs, link.from_socket)
            to_ref = _socket_ref_string(link.to_node.inputs, link.to_socket)
            links_out.append([f"{link.from_node.name}.{from_ref}", f"{link.to_node.name}.{to_ref}"])

    result: dict[str, Any] = {
        **meta,
        "tree_type": nt.bl_idname,
        "node_count": len(nodes_out),
        "link_count": len(links_out),
        "nodes": nodes_out,
        "links": links_out,
    }
    if interface_out is not None:
        result["interface"] = interface_out
    if mod is not None:
        result["modifier_inputs"] = _read_modifier_inputs(mod)
    return result


def patch_node_tree(
    target: Any,
    patch: dict[str, Any],
    *,
    tree_type: str = "AUTO",
    modifier_name: str | None = None,
) -> dict[str, Any]:
    """Incrementally patch an existing Shader or Geometry node tree without rebuilding from scratch."""
    if not isinstance(patch, dict):
        raise ValueError("'patch' must be a dict")
    nt, meta = _resolve_target_tree(target, tree_type=tree_type, modifier_name=modifier_name)
    mod = meta.pop("_modifier", None)
    warnings: list[str] = []
    changes = {
        "removed_links": 0,
        "removed_nodes": [],
        "added_nodes": [],
        "updated_nodes": [],
        "added_links": [],
        "added_interface": [],
    }

    # 1. Optional new interface sockets (for GeometryNodeTree / node groups).
    if "add_interface" in patch and patch["add_interface"] is not None:
        changes["added_interface"] = _apply_interface_spec(nt, patch["add_interface"], clear_existing=False)

    # 2. Remove specified links first.
    for lspec in patch.get("remove_links") or []:
        src_id, src_sock_ref, dst_id, dst_sock_ref = _parse_link_spec(lspec)
        src_node = nt.nodes.get(src_id)
        dst_node = nt.nodes.get(dst_id)
        if src_node is None or dst_node is None:
            continue
        out_sock = _resolve_socket(src_node.outputs, src_sock_ref, node=src_node, direction="output", warnings=warnings)
        in_sock = _resolve_socket(dst_node.inputs, dst_sock_ref, node=dst_node, direction="input", warnings=warnings)
        for link in list(nt.links):
            if link.from_socket == out_sock and link.to_socket == in_sock:
                nt.links.remove(link)
                changes["removed_links"] += 1

    # 3. Remove specified nodes.
    for nid in patch.get("remove_nodes") or []:
        node = nt.nodes.get(str(nid))
        if node is None:
            raise ValueError(f"Cannot remove node {nid!r}: not found in node tree")
        nt.nodes.remove(node)
        changes["removed_nodes"].append(str(nid))

    # 4. Add new nodes.
    for nspec in patch.get("add_nodes") or []:
        node_id = nspec.get("id") or nspec.get("name")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError("Each entry in 'add_nodes' requires a non-empty string 'id'")
        node_id = node_id.strip()
        if nt.nodes.get(node_id) is not None:
            raise ValueError(f"Node {node_id!r} already exists in node tree")
        node_type = str(nspec.get("type", "")).strip()
        if node_type in _REMOVED_NODE_HINTS:
            raise ValueError(f"Unsupported node type {node_type!r}: {_REMOVED_NODE_HINTS[node_type]}")
        if not node_type_allowed(node_type):
            raise ValueError(
                f"Unsupported node type {node_type!r}. {_GEOMETRY_NODE_SCOPE}"
            )
        node = nt.nodes.new(type=node_type)
        node.name = node_id
        _apply_node_config(node, nspec, warnings=warnings)
        changes["added_nodes"].append(node.name)

    # 5. Update existing nodes (properties, inputs, color_ramp, image, label, mute, location).
    updates = patch.get("update_nodes") or {}
    if not isinstance(updates, dict):
        raise ValueError("'update_nodes' must be a dict mapping node id/name to update spec")
    for nid, uspec in updates.items():
        node = nt.nodes.get(str(nid))
        if node is None:
            raise ValueError(
                f"Cannot update node {nid!r}: not found in node tree; existing nodes: {[n.name for n in nt.nodes]}"
            )
        _apply_node_config(node, uspec, warnings=warnings)
        changes["updated_nodes"].append(node.name)

    # 6. Add new links.
    for lspec in patch.get("add_links") or []:
        src_id, src_sock_ref, dst_id, dst_sock_ref = _parse_link_spec(lspec)
        src_node = nt.nodes.get(src_id)
        dst_node = nt.nodes.get(dst_id)
        if src_node is None:
            raise ValueError(f"Link source node {src_id!r} not found in node tree")
        if dst_node is None:
            raise ValueError(f"Link destination node {dst_id!r} not found in node tree")
        out_sock = _resolve_socket(src_node.outputs, src_sock_ref, node=src_node, direction="output", warnings=warnings)
        in_sock = _resolve_socket(dst_node.inputs, dst_sock_ref, node=dst_node, direction="input", warnings=warnings)
        nt.links.new(out_sock, in_sock)
        changes["added_links"].append([f"{src_id}.{out_sock.name}", f"{dst_id}.{in_sock.name}"])

    # 7. Optional modifier inputs update if targeting an object's Geometry Nodes modifier.
    bound_inputs: dict[str, Any] | None = None
    if "modifier_inputs" in patch and patch["modifier_inputs"] is not None:
        if mod is None:
            raise ValueError("'modifier_inputs' requires targeting an object's Geometry Nodes modifier")
        bound_inputs = _apply_modifier_inputs(mod, patch["modifier_inputs"])

    res: dict[str, Any] = {
        **meta,
        "tree_type": nt.bl_idname,
        "node_count": len(nt.nodes),
        "link_count": len(nt.links),
        "changes": changes,
        "warnings": warnings,
    }
    if bound_inputs is not None:
        res["modifier_inputs"] = bound_inputs
    return res


__all__ = [
    "MATERIAL_PRESETS",
    "build_geometry_nodes",
    "build_shader_graph",
    "create_material_preset",
    "inspect_node_tree",
    "list_material_presets",
    "patch_node_tree",
    "set_geometry_node_inputs",
]
