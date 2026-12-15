# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Surface grooms as curve objects, and mesh hair cards for glTF.

The curves datablock keeps the scattered strands, ``curve_id``, and the surface
attachment. A Geometry Nodes modifier on that object runs the native hair
nodes: Generate, Shape, Clump, FrizzCurl, and Part, plus Interpolate Curves
when guide curve objects are set and Deform Curves on Surface when a deform
surface is set. The same seed repeats both the datablock scatter and the
native generate node.

USD already writes ``OB_CURVES`` as ``UsdGeomBasisCurves``. glTF has no curve
primitive, so the card mesh is the exchange surface and the export report says
the groom curves were omitted. Cards are built from the curve points here.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any

import blinder
from mathutils import Vector

from . import api

# Parameters the worker accepts. ``timeout_s`` is consumed by the worker, not here.
CREATE_PARAM_KEYS = frozenset(
    {
        "name",
        "count",
        "length",
        "seed",
        "points",
        "groom_name",
        "timeout_s",
        "density",
        "root_radius",
        "tip_radius",
        "taper",
        "gravity",
        "fall",
        "clump_strength",
        "clump_count",
        "frizz",
        "curl",
        "part",
        "part_mode",
        "part_point",
        "part_normal",
        "part_id",
        "part_attribute",
        "part_push",
        "part_width",
        "deform_surface",
    }
)
UPDATE_PARAM_KEYS = CREATE_PARAM_KEYS - {"groom_name"}
GUIDES_PARAM_KEYS = frozenset({"name", "guides", "timeout_s"})

GROOM_PROP = "blinder_groom"
MODIFIER_NAME = "BlinderGroom"

# Melanin concentration, not the near-black reflectance default. Coat and
# roughness keep the Cycles shader from reading as flat gray.
_HAIR_MELANIN = 0.55
_HAIR_REDNESS = 1.25
_HAIR_ROUGHNESS = 0.35
_HAIR_RADIAL_ROUGHNESS = 0.4
_HAIR_COAT = 0.45

_PART_FIELDS = frozenset({"mode", "point", "normal", "id", "attribute", "push", "width"})
_PART_FLAT = {
    "part_mode": "mode",
    "part_point": "point",
    "part_normal": "normal",
    "part_id": "id",
    "part_attribute": "attribute",
    "part_push": "push",
    "part_width": "width",
}


def groom_on_surface(
    name: str,
    *,
    count: int = 24,
    length: float = 0.08,
    seed: int = 0,
    points: int = 4,
    groom_name: str | None = None,
    density: float = 1.0,
    root_radius: float = 0.002,
    tip_radius: float = 0.0003,
    taper: float = 1.0,
    gravity: Any = (0.0, 0.0, -1.0),
    fall: float = 0.0,
    clump_strength: float = 0.0,
    clump_count: int = 64,
    frizz: float = 0.0,
    curl: float = 0.0,
    part: dict[str, Any] | None = None,
    deform_surface: str | None = None,
    material: str | None = None,
) -> dict[str, Any]:
    """Scatter a poly-curve groom and style it with the native hair nodes.

    ``count`` strands, each with ``points`` control points, are written on the
    curves datablock along the sampled face normal for ``length``. The same
    ``seed`` repeats those roots and the Generate node. Optional styling
    (density, taper, gravity/fall, clump, frizz, curl, part, deform surface)
    is a Geometry Nodes modifier. It does not replace ``curve_id`` or the
    surface UV attachment stored on the curves.
    """
    surface = _require_mesh(name, "surface")
    state = _canonical_style(
        {
            "count": count,
            "length": length,
            "seed": seed,
            "points": points,
            "density": density,
            "root_radius": root_radius,
            "tip_radius": tip_radius,
            "taper": taper,
            "gravity": gravity,
            "fall": fall,
            "clump_strength": clump_strength,
            "clump_count": clump_count,
            "frizz": frizz,
            "curl": curl,
            "part": part,
            "deform_surface": deform_surface,
            "guides": [],
            "surface": surface.name,
        }
    )
    deform_obj = _prepare_attachment(surface, state["deform_surface"])
    points_i = state["points"]
    length_f = state["length"]
    count_i = state["count"]

    desired = groom_name.strip() if isinstance(groom_name, str) and groom_name.strip() else f"{surface.name}_groom"
    if isinstance(groom_name, str) and not groom_name.strip():
        raise ValueError("'groom_name' must be a non-empty string")
    mesh = surface.data
    mesh.calc_loop_triangles()
    if len(mesh.polygons) == 0:
        raise ValueError(f"{surface.name!r} has no faces to grow hair on")

    import random

    rng = random.Random(state["seed"])
    samples = [_sample_polygon(mesh, rng) for _ in range(count_i)]
    curves_id = blinder.data.hair_curves.new(desired)
    curves_id.add_curves([points_i] * count_i)
    curves_id.set_types(type="POLY")
    flat: list[float] = []
    for root, normal, _uv in samples:
        direction = _strand_direction(normal, rng)
        for step in range(points_i):
            t = step / (points_i - 1)
            pos = root + direction * (length_f * t)
            flat.extend((float(pos.x), float(pos.y), float(pos.z)))
    curves_id.points.foreach_set("position", flat)
    radius = max(length_f * 0.02, 1e-4)
    curves_id.points.foreach_set("radius", [radius] * (count_i * points_i))
    _write_curve_identity(curves_id, [sample[2] for sample in samples])

    groom = blinder.data.objects.new(curves_id.name, curves_id)
    _link_matching_surface(groom, surface)
    _set_surface_attachment(curves_id, deform_obj or surface, state)
    material_name = _assign_hair_material(groom, material)
    _rebuild_modifier(groom, state, touch_attachment=False)
    _remember(groom, state, material_name)
    return _public_result(groom, state, material_name)


def groom_update(name: str, changes: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    """Change styling on an existing groom without rewriting curve identity.

    ``curve_id``, ``surface_uv_coordinate``, and the curves' point positions
    stay on the datablock. The native node sockets take the new values.
    """
    groom = _require_groom(name)
    incoming = dict(changes or {})
    incoming.update(kwargs)
    overlay = _styling_kwargs(incoming)
    before = _identity_snapshot(groom)
    state = groom_state(groom)
    state.update(overlay)
    state = _canonical_style(state)
    touch = "deform_surface" in overlay
    _rebuild_modifier(groom, state, touch_attachment=touch)
    _assert_same_identity(before, _identity_snapshot(groom))
    material_name = _material_name(groom)
    _remember(groom, state, material_name)
    result = _public_result(groom, state, material_name)
    result["updated"] = sorted(overlay)
    return result


def groom_guides(name: str, guides: Any) -> dict[str, Any]:
    """Drive Interpolate Curves on a groom from real guide curve objects."""
    groom = _require_groom(name)
    guide_names = _resolve_guide_names(groom, guides)
    before = _identity_snapshot(groom)
    state = groom_state(groom)
    state["guides"] = guide_names
    state = _canonical_style(state)
    _rebuild_modifier(groom, state, touch_attachment=False)
    _assert_same_identity(before, _identity_snapshot(groom))
    material_name = _material_name(groom)
    _remember(groom, state, material_name)
    result = _public_result(groom, state, material_name)
    result["guides"] = guide_names
    return result


def groom_from_rpc(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a non-empty mesh name")
    name = name.strip()
    kwargs = _styling_kwargs(params)
    if "groom_name" in params:
        groom_name = params["groom_name"]
        if not isinstance(groom_name, str) or not groom_name.strip():
            raise ValueError("'groom_name' must be a non-empty string")
        kwargs["groom_name"] = groom_name.strip()
    return groom_on_surface(name, **kwargs)


def groom_update_from_rpc(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a non-empty groom object name")
    name = name.strip()
    return groom_update(name, _styling_kwargs(params))


def groom_guides_from_rpc(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a non-empty groom object name")
    name = name.strip()
    if "guides" not in params:
        raise ValueError("'guides' is required")
    return groom_guides(name, params["guides"])


def groom_state(obj_or_name: Any) -> dict[str, Any]:
    """Read native-node parameters from a groom, including guide object names."""
    groom = obj_or_name if not isinstance(obj_or_name, str) else _require_groom(obj_or_name)
    modifier = _groom_modifier(groom)
    if modifier is None or modifier.node_group is None:
        raise ValueError(f"{getattr(groom, 'name', groom)!r} is not a blinder groom")
    group = modifier.node_group
    generate = _find_node(group, "generate", "GeometryNodeBlinderHairGenerate")
    shape = _find_node(group, "shape", "GeometryNodeBlinderHairShape")
    clump = _find_node(group, "clump", "GeometryNodeBlinderHairClump")
    frizz = _find_node(group, "frizz", "GeometryNodeBlinderHairFrizzCurl")
    part_node = _find_node(group, "part", "GeometryNodeBlinderHairPart")
    surface_node = _find_node(group, "surface", "GeometryNodeObjectInfo")
    if None in (generate, shape, clump, frizz, part_node, surface_node):
        raise ValueError(f"{groom.name!r} is not a blinder groom")
    surface_name = _socket_object_name(surface_node, "Object")
    if not surface_name:
        raise ValueError(f"{groom.name!r} groom has no surface object")
    deform = _find_node(group, "deform", "GeometryNodeDeformCurvesOnSurface")
    deform_name = None
    if deform is not None and groom.data.surface is not None:
        deform_name = groom.data.surface.name
    state = {
        "surface": surface_name,
        "count": _socket_int(generate, "Count"),
        "points": _socket_int(generate, "Points Per Strand"),
        "length": _round_float(_socket_float(generate, "Length")),
        "seed": _socket_int(generate, "Seed"),
        "density": _round_float(_socket_float(generate, "Density")),
        "root_radius": _round_float(_socket_float(generate, "Root Radius")),
        "tip_radius": _round_float(_socket_float(generate, "Tip Radius")),
        "taper": _round_float(_socket_float(generate, "Taper Power")),
        "gravity": _socket_vector(shape, "Gravity"),
        "fall": _round_float(_socket_float(shape, "Gravity Strength")),
        "clump_strength": _round_float(_socket_float(clump, "Clump Strength")),
        "clump_count": _socket_int(clump, "Clump Count"),
        "frizz": _round_float(_socket_float(frizz, "Frizz Amplitude")),
        "curl": _round_float(_socket_float(frizz, "Curl Amplitude")),
        "part": _part_from_group(group, part_node),
        "deform_surface": deform_name,
        "guides": _guide_names_from_group(group),
    }
    return state


def extract_groom_fields(obj: Any) -> dict[str, Any] | None:
    """Scene IR fields for a groom, or None when the object is not one."""
    if getattr(obj, "type", None) != "CURVES":
        return None
    try:
        state = groom_state(obj)
    except ValueError:
        return None
    groom = {key: state[key] for key in (
        "count",
        "length",
        "seed",
        "points",
        "density",
        "root_radius",
        "tip_radius",
        "taper",
        "gravity",
        "fall",
        "clump_strength",
        "clump_count",
        "frizz",
        "curl",
    )}
    if state.get("part") is not None:
        groom["part"] = state["part"]
    if state.get("deform_surface"):
        groom["deform_surface"] = state["deform_surface"]
    fields: dict[str, Any] = {
        "kind": "groom",
        "surface": state["surface"],
        "groom": groom,
    }
    if state.get("guides"):
        fields["guides"] = list(state["guides"])
        snapshots = _snapshot_plain_guides(state["guides"])
        if snapshots:
            fields["guide_curves"] = snapshots
    material = _material_name(obj)
    if material is not None:
        fields["material"] = material
    return fields


def _canonical_style(raw: dict[str, Any]) -> dict[str, Any]:
    part = raw.get("part")
    guides = raw.get("guides") or []
    if isinstance(guides, str):
        guides = [guides]
    return {
        "surface": _required_name(raw.get("surface"), "surface mesh name"),
        "count": _positive_int(raw.get("count", 24), "count", maximum=4096),
        "length": _length_value(raw.get("length", 0.08)),
        "seed": _seed_value(raw.get("seed", 0)),
        "points": _positive_int(raw.get("points", 4), "points", minimum=2, maximum=32),
        "density": _number(raw.get("density", 1.0), "density", minimum=0.0),
        "root_radius": _number(raw.get("root_radius", 0.002), "root_radius", minimum=0.0),
        "tip_radius": _number(raw.get("tip_radius", 0.0003), "tip_radius", minimum=0.0),
        "taper": _number(raw.get("taper", 1.0), "taper", minimum=0.05),
        "gravity": _vec3(raw.get("gravity", (0.0, 0.0, -1.0)), "gravity"),
        "fall": _number(raw.get("fall", 0.0), "fall", minimum=0.0),
        "clump_strength": _number(raw.get("clump_strength", 0.0), "clump_strength", minimum=0.0, maximum=1.0),
        "clump_count": _positive_int(raw.get("clump_count", 64), "clump_count", maximum=100000),
        "frizz": _number(raw.get("frizz", 0.0), "frizz", minimum=0.0),
        "curl": _number(raw.get("curl", 0.0), "curl", minimum=0.0),
        "part": None if part is None else _normalize_part(part),
        "deform_surface": _optional_name(raw.get("deform_surface"), "deform_surface"),
        "guides": [_required_name(item, "guide curve name") for item in guides],
    }


def _styling_kwargs(params: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "count" in params:
        out["count"] = _positive_int(params["count"], "count", maximum=4096)
    if "length" in params:
        out["length"] = _length_value(params["length"])
    if "seed" in params:
        out["seed"] = _seed_value(params["seed"])
    if "points" in params:
        out["points"] = _positive_int(params["points"], "points", minimum=2, maximum=32)
    if "density" in params:
        out["density"] = _number(params["density"], "density", minimum=0.0)
    if "root_radius" in params:
        out["root_radius"] = _number(params["root_radius"], "root_radius", minimum=0.0)
    if "tip_radius" in params:
        out["tip_radius"] = _number(params["tip_radius"], "tip_radius", minimum=0.0)
    if "taper" in params:
        out["taper"] = _number(params["taper"], "taper", minimum=0.05)
    if "gravity" in params:
        out["gravity"] = _vec3(params["gravity"], "gravity")
    if "fall" in params:
        out["fall"] = _number(params["fall"], "fall", minimum=0.0)
    if "clump_strength" in params:
        out["clump_strength"] = _number(params["clump_strength"], "clump_strength", minimum=0.0, maximum=1.0)
    if "clump_count" in params:
        out["clump_count"] = _positive_int(params["clump_count"], "clump_count", maximum=100000)
    if "frizz" in params:
        out["frizz"] = _number(params["frizz"], "frizz", minimum=0.0)
    if "curl" in params:
        out["curl"] = _number(params["curl"], "curl", minimum=0.0)
    if "deform_surface" in params:
        out["deform_surface"] = _optional_name(params["deform_surface"], "deform_surface")
    part = _fold_part(params)
    if part is not _MISSING:
        out["part"] = part
    return out


def _fold_part(params: dict[str, Any]) -> Any:
    flat = {dest: params[src] for src, dest in _PART_FLAT.items() if src in params}
    if "part" not in params and not flat:
        return _MISSING
    if "part" in params and params["part"] is None:
        if flat:
            raise ValueError("'part' is null and cannot be combined with part_* fields")
        return None
    base: dict[str, Any] = {}
    if "part" in params:
        if not isinstance(params["part"], dict):
            raise ValueError("'part' must be an object")
        base.update(params["part"])
    base.update(flat)
    return _normalize_part(base)


def _normalize_part(part: dict[str, Any]) -> dict[str, Any]:
    unknown = set(part) - _PART_FIELDS
    if unknown:
        raise ValueError(f"Unknown part fields: {sorted(unknown)}")
    mode = part.get("mode", "plane" if "attribute" not in part and "id" not in part else "field")
    if mode not in ("plane", "field"):
        raise ValueError("'part.mode' must be 'plane' or 'field'")
    push = _number(part.get("push", 0.0), "part.push", minimum=0.0)
    width = _number(part.get("width", 0.05), "part.width", minimum=0.001)
    if mode == "plane":
        if "id" in part or "attribute" in part:
            raise ValueError("plane parting does not take 'id' or 'attribute'")
        point = _vec3(part.get("point", (0.0, 0.0, 0.0)), "part.point")
        normal = _vec3(part.get("normal", (1.0, 0.0, 0.0)), "part.normal")
        if sum(component * component for component in normal) <= 1e-12:
            raise ValueError("'part.normal' must be a non-zero vector")
        return {"mode": "plane", "point": point, "normal": normal, "push": push, "width": width}
    if "id" in part and "attribute" in part:
        raise ValueError("field parting takes 'id' or 'attribute', not both")
    if "attribute" in part:
        attribute = part["attribute"]
        if not isinstance(attribute, str) or not attribute.strip() or len(attribute.strip()) > 63:
            raise ValueError("'part.attribute' must be a non-empty attribute name")
        return {"mode": "field", "attribute": attribute.strip(), "push": push, "width": width}
    if "id" not in part or isinstance(part["id"], bool) or not isinstance(part["id"], int) or part["id"] < 0:
        raise ValueError("field parting requires 'id' >= 0 or 'attribute'")
    return {"mode": "field", "id": int(part["id"]), "push": push, "width": width}


class _MissingType:
    pass


_MISSING = _MissingType()


def _require_mesh(name: str, label: str) -> blinder.types.Object:
    obj = api.get_object(_required_name(name, f"{label} mesh name"))
    if obj.type != "MESH" or obj.data is None:
        raise ValueError(f"{label} {name!r} is not a mesh")
    if len(obj.data.polygons) == 0:
        raise ValueError(f"{obj.name!r} has no faces to grow hair on")
    return obj


def _require_groom(name: str) -> blinder.types.Object:
    obj = api.get_object(_required_name(name, "groom object name"))
    if obj.type != "CURVES" or obj.data is None:
        raise ValueError(f"{name!r} is not a hair curves object")
    if _groom_modifier(obj) is None:
        raise ValueError(f"{obj.name!r} is not a blinder groom")
    return obj


def _required_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _optional_name(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{label}' must be a non-empty object name")
    return value.strip()


def _length_value(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) <= 0:
        raise ValueError("'length' must be a number > 0")
    return float(value)


def _seed_value(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("'seed' must be an integer >= 0")
    return value


def _number(value: Any, label: str, *, minimum: float | None = None, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"'{label}' must be a finite number")
    number = float(value)
    if minimum is not None and number < minimum:
        raise ValueError(f"'{label}' must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise ValueError(f"'{label}' must be <= {maximum}")
    return number


def _vec3(value: Any, label: str) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"'{label}' must be a 3-number vector")
    return [_number(component, label) for component in value]


def _round_float(value: float) -> float:
    return round(float(value), 6)


def _prepare_attachment(surface: blinder.types.Object, deform_name: str | None) -> blinder.types.Object | None:
    if deform_name is None:
        return None
    deform = _require_mesh(deform_name, "deform_surface")
    mesh = deform.data
    if not mesh.uv_layers:
        api.uv_smart_project(deform)
    if mesh.attributes.get("rest_position") is None:
        attr = mesh.attributes.new("rest_position", "FLOAT_VECTOR", "POINT")
        flat: list[float] = []
        for vert in mesh.vertices:
            flat.extend((float(vert.co.x), float(vert.co.y), float(vert.co.z)))
        attr.data.foreach_set("vector", flat)
    return deform


def _active_uv_name(mesh: blinder.types.Mesh) -> str:
    if not mesh.uv_layers:
        return ""
    layer = mesh.uv_layers.active or mesh.uv_layers[0]
    return layer.name


def _set_surface_attachment(
    curves_id: blinder.types.Curves,
    attachment: blinder.types.Object,
    state: dict[str, Any],
) -> None:
    curves_id.surface = attachment
    uv_name = _active_uv_name(attachment.data)
    if not uv_name and state.get("deform_surface") is None:
        uv_name = _active_uv_name(blinder.data.objects[state["surface"]].data)
    if uv_name:
        curves_id.surface_uv_map = uv_name


def _write_curve_identity(curves_id: blinder.types.Curves, uvs: list[tuple[float, float]]) -> None:
    count = len(curves_id.curves)
    curve_ids = curves_id.attributes.new("curve_id", "INT", "CURVE")
    curve_ids.data.foreach_set("value", list(range(count)))
    uv_attr = curves_id.attributes.new("surface_uv_coordinate", "FLOAT2", "CURVE")
    flat: list[float] = []
    for uv in uvs:
        flat.extend((float(uv[0]), float(uv[1])))
    uv_attr.data.foreach_set("vector", flat)


def _vertex_uv(mesh: blinder.types.Mesh, poly: Any, vert_index: int) -> tuple[float, float]:
    layer = mesh.uv_layers.active if mesh.uv_layers else None
    if layer is None and mesh.uv_layers:
        layer = mesh.uv_layers[0]
    if layer is None:
        return (0.0, 0.0)
    for loop_index, index in zip(poly.loop_indices, poly.vertices):
        if index == vert_index:
            uv = layer.data[loop_index].uv
            return (float(uv[0]), float(uv[1]))
    return (0.0, 0.0)


def _identity_snapshot(groom: blinder.types.Object) -> tuple[Any, ...]:
    data = groom.data
    count = len(data.curves)
    point_count = len(data.points)
    ids = None
    curve_attr = data.attributes.get("curve_id")
    if curve_attr is not None and count:
        ids = [0] * count
        curve_attr.data.foreach_get("value", ids)
        ids = list(ids)
    uvs = None
    uv_attr = data.attributes.get("surface_uv_coordinate")
    if uv_attr is not None and count:
        uvs = [0.0] * (count * 2)
        uv_attr.data.foreach_get("vector", uvs)
        uvs = [round(float(value), 6) for value in uvs]
    positions = None
    if point_count:
        positions = [0.0] * (point_count * 3)
        data.points.foreach_get("position", positions)
        positions = [round(float(value), 6) for value in positions]
    return (count, point_count, ids, uvs, positions)


def _assert_same_identity(before: tuple[Any, ...], after: tuple[Any, ...]) -> None:
    if before != after:
        raise RuntimeError("groom update changed curve identity or surface attachment coordinates")


def _remember(groom: blinder.types.Object, state: dict[str, Any], material_name: str | None) -> None:
    payload = dict(state)
    payload["material"] = material_name
    groom[GROOM_PROP] = json.dumps(payload)


def _material_name(groom: blinder.types.Object) -> str | None:
    materials = getattr(groom.data, "materials", None)
    if not materials or materials[0] is None:
        return None
    return materials[0].name


def _assign_hair_material(groom: blinder.types.Object, material: str | None) -> str:
    if material is not None:
        if not isinstance(material, str) or not material.strip():
            raise ValueError("'material' must be a material name")
        mat = blinder.data.materials.get(material)
        if mat is None:
            raise KeyError(f"Material not found: {material!r}")
    else:
        mat = _principled_hair_material(f"{groom.name}_hair")
    api.assign_material(groom, mat)
    return mat.name


def _principled_hair_material(name: str) -> blinder.types.Material:
    mat = blinder.data.materials.new(name)
    mat.use_nodes = True
    tree = mat.node_tree
    if tree is None:
        raise RuntimeError(f"Material {name!r} has no node tree")
    tree.nodes.clear()
    bsdf = tree.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.model = "CHIANG"
    bsdf.parametrization = "MELANIN"
    bsdf.inputs["Melanin"].default_value = _HAIR_MELANIN
    bsdf.inputs["Melanin Redness"].default_value = _HAIR_REDNESS
    bsdf.inputs["Roughness"].default_value = _HAIR_ROUGHNESS
    bsdf.inputs["Radial Roughness"].default_value = _HAIR_RADIAL_ROUGHNESS
    bsdf.inputs["Coat"].default_value = _HAIR_COAT
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat


def _groom_modifier(groom: blinder.types.Object) -> Any:
    modifier = groom.modifiers.get(MODIFIER_NAME)
    if modifier is not None and modifier.type == "NODES" and modifier.node_group is not None:
        return modifier
    for modifier in groom.modifiers:
        if modifier.type != "NODES" or modifier.node_group is None:
            continue
        if any(node.bl_idname == "GeometryNodeBlinderHairGenerate" for node in modifier.node_group.nodes):
            return modifier
    return None


def _find_node(group: Any, name: str, bl_idname: str) -> Any:
    node = group.nodes.get(name)
    if node is not None and node.bl_idname == bl_idname:
        return node
    found = [candidate for candidate in group.nodes if candidate.bl_idname == bl_idname]
    if name == "surface":
        found = [candidate for candidate in found if candidate.name == "surface" or candidate.name.startswith("surface")]
    if len(found) == 1:
        return found[0]
    return None


def _socket_float(node: Any, name: str) -> float:
    return float(node.inputs[name].default_value)


def _socket_int(node: Any, name: str) -> int:
    return int(node.inputs[name].default_value)


def _socket_vector(node: Any, name: str) -> list[float]:
    return [_round_float(component) for component in node.inputs[name].default_value]


def _socket_object_name(node: Any, name: str) -> str | None:
    value = node.inputs[name].default_value
    if value is None:
        return None
    return value.name


def _guide_names_from_group(group: Any) -> list[str]:
    single = group.nodes.get("guides")
    if single is not None and single.bl_idname == "GeometryNodeObjectInfo":
        name = _socket_object_name(single, "Object")
        return [name] if name else []
    names: list[str] = []
    index = 0
    while True:
        node = group.nodes.get(f"guide_{index}")
        if node is None:
            break
        name = _socket_object_name(node, "Object")
        if name:
            names.append(name)
        index += 1
    return names


def _part_from_group(group: Any, part_node: Any) -> dict[str, Any] | None:
    push = _round_float(_socket_float(part_node, "Push Strength"))
    width = _round_float(_socket_float(part_node, "Push Width"))
    point = _socket_vector(part_node, "Parting Plane Point")
    normal = _socket_vector(part_node, "Parting Plane Normal")
    attribute = None
    for link in group.links:
        if link.to_node != part_node or link.to_socket.name != "Parting ID":
            continue
        source = link.from_node
        if source.bl_idname == "GeometryNodeInputNamedAttribute":
            attribute = str(source.inputs["Name"].default_value)
    if attribute:
        return {"mode": "field", "attribute": attribute, "push": push, "width": width}
    parting_id = _socket_int(part_node, "Parting ID")
    if parting_id >= 0:
        return {"mode": "field", "id": parting_id, "push": push, "width": width}
    untouched = (
        abs(push) <= 1e-8
        and abs(width - 0.05) <= 1e-6
        and all(abs(component) <= 1e-6 for component in point)
        and abs(normal[0] - 1.0) <= 1e-6
        and abs(normal[1]) <= 1e-6
        and abs(normal[2]) <= 1e-6
    )
    if untouched:
        return None
    return {"mode": "plane", "point": point, "normal": normal, "push": push, "width": width}


def _snapshot_plain_guides(names: list[str]) -> list[dict[str, Any]]:
    """Curve geometry for guides that are not themselves grooms.

    Groom guides are already scene objects. Plain guide curves are not a Scene
    IR kind, so their control points travel with the groom that references them.
    """
    snapshots: list[dict[str, Any]] = []
    for name in names:
        guide = blinder.data.objects.get(name)
        if guide is None or guide.type != "CURVES" or guide.data is None:
            continue
        if _groom_modifier(guide) is not None:
            continue
        data = guide.data
        counts = [len(curve.points) for curve in data.curves]
        point_count = len(data.points)
        positions = [0.0] * (point_count * 3)
        if point_count:
            data.points.foreach_get("position", positions)
        snapshots.append(
            {
                "name": guide.name,
                "counts": counts,
                "positions": [_round_float(value) for value in positions],
                "location": [_round_float(value) for value in guide.location],
                "rotation": [_round_float(value) for value in guide.rotation_euler],
                "scale": [_round_float(value) for value in guide.scale],
            }
        )
    return snapshots


def restore_guide_curves(specs: list[dict[str, Any]]) -> list[str]:
    """Recreate plain guide curves that a Scene IR groom recorded."""
    restored: list[str] = []
    for spec in specs:
        if not isinstance(spec, dict):
            raise ValueError("guide_curves entries must be objects")
        name = _required_name(spec.get("name"), "guide curve name")
        if name in blinder.data.objects:
            continue
        counts = spec.get("counts")
        positions = spec.get("positions")
        if not isinstance(counts, list) or not counts or not all(isinstance(item, int) and item >= 2 for item in counts):
            raise ValueError(f"Guide {name!r} needs curve point counts of at least 2")
        expected = sum(counts) * 3
        if not isinstance(positions, list) or len(positions) != expected:
            raise ValueError(f"Guide {name!r} positions must be {expected} numbers")
        curves_id = blinder.data.hair_curves.new(name)
        curves_id.name = name
        curves_id.add_curves(list(counts))
        curves_id.set_types(type="POLY")
        curves_id.points.foreach_set("position", [float(value) for value in positions])
        obj = blinder.data.objects.new(name, curves_id)
        obj.name = name
        blinder.context.scene.collection.objects.link(obj)
        if isinstance(spec.get("location"), list) and len(spec["location"]) == 3:
            obj.location = spec["location"]
        if isinstance(spec.get("rotation"), list) and len(spec["rotation"]) == 3:
            obj.rotation_euler = spec["rotation"]
        if isinstance(spec.get("scale"), list) and len(spec["scale"]) == 3:
            obj.scale = spec["scale"]
        restored.append(obj.name)
    return restored


def _resolve_guide_names(groom: blinder.types.Object, guides: Any) -> list[str]:
    if isinstance(guides, str):
        raw = [guides]
    elif isinstance(guides, list) and guides:
        raw = guides
    else:
        raise ValueError("'guides' must be a curve object name or a non-empty list of names")
    names: list[str] = []
    for item in raw:
        guide = api.get_object(_required_name(item, "guide curve name"))
        if guide.type != "CURVES" or guide.data is None:
            raise ValueError(f"{item!r} is not a curve object")
        if guide.name == groom.name:
            raise ValueError("A groom cannot use itself as a guide")
        names.append(guide.name)
    return names


def _rebuild_modifier(groom: blinder.types.Object, state: dict[str, Any], *, touch_attachment: bool) -> None:
    surface = _require_mesh(state["surface"], "surface")
    if touch_attachment:
        deform = _prepare_attachment(surface, state.get("deform_surface"))
        _set_surface_attachment(groom.data, deform or surface, state)
    elif groom.data.surface is None:
        _set_surface_attachment(groom.data, surface, state)
    grow_uv = _active_uv_name(surface.data)
    spec = _modifier_spec(surface.name, grow_uv, state)
    from .nodes import build_geometry_nodes

    built = build_geometry_nodes(
        f"{groom.name}_groom_nodes",
        spec,
        target=groom,
        modifier_name=MODIFIER_NAME,
        replace=True,
    )
    skipped = [warning for warning in built.get("warnings") or [] if "Skipped" in warning]
    if skipped:
        raise RuntimeError(f"groom node graph skipped inputs: {skipped}")


def _modifier_spec(surface_name: str, uv_name: str, state: dict[str, Any]) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = [
        {
            "id": "surface",
            "type": "GeometryNodeObjectInfo",
            "properties": {"transform_space": "RELATIVE"},
            "inputs": {"Object": surface_name, "As Instance": False},
        },
        {
            "id": "generate",
            "type": "GeometryNodeBlinderHairGenerate",
            "inputs": {
                "Count": state["count"],
                "Points Per Strand": state["points"],
                "Length": state["length"],
                "Length Jitter": 0.0,
                "Density": state["density"],
                "Root Radius": state["root_radius"],
                "Tip Radius": state["tip_radius"],
                "Taper Power": state["taper"],
                "Seed": state["seed"],
                "Curve Type": 1,
                "UV Map": uv_name,
            },
        },
    ]
    links = [["surface.Geometry", "generate.Mesh"]]
    current = "generate"
    guides = state.get("guides") or []
    if guides:
        # Curve to Points count mode cannot emit a single root (its minimum is 2).
        # Keep the first control point of each generated strand, then convert those.
        nodes.extend(
            [
                {"id": "spline_index", "type": "GeometryNodeSplineParameter"},
                {
                    "id": "not_root",
                    "type": "FunctionNodeCompare",
                    "properties": {"data_type": "INT", "operation": "GREATER_THAN"},
                    "inputs": {"B": 0},
                },
                {
                    "id": "drop_tail",
                    "type": "GeometryNodeDeleteGeometry",
                    "properties": {"domain": "POINT", "mode": "ALL"},
                },
                {
                    "id": "roots",
                    "type": "GeometryNodeCurveToPoints",
                    "properties": {"mode": "EVALUATED"},
                },
            ]
        )
        links.extend(
            [
                ["spline_index.Index", "not_root.A"],
                ["generate.Curves", "drop_tail.Geometry"],
                ["not_root.Result", "drop_tail.Selection"],
                ["drop_tail.Geometry", "roots.Curve"],
            ]
        )
        if len(guides) == 1:
            nodes.append(
                {
                    "id": "guides",
                    "type": "GeometryNodeObjectInfo",
                    "properties": {"transform_space": "RELATIVE"},
                    "inputs": {"Object": guides[0], "As Instance": False},
                }
            )
            guide_out = "guides.Geometry"
        else:
            for index, guide_name in enumerate(guides):
                nodes.append(
                    {
                        "id": f"guide_{index}",
                        "type": "GeometryNodeObjectInfo",
                        "properties": {"transform_space": "RELATIVE"},
                        "inputs": {"Object": guide_name, "As Instance": False},
                    }
                )
                links.append([f"guide_{index}.Geometry", "guide_join.Geometry"])
            nodes.append({"id": "guide_join", "type": "GeometryNodeJoinGeometry"})
            guide_out = "guide_join.Geometry"
        nodes.append(
            {
                "id": "interpolate",
                "type": "GeometryNodeInterpolateCurves",
                "inputs": {"Max Neighbors": 4},
            }
        )
        links.extend(
            [
                [guide_out, "interpolate.Guide Curves"],
                ["roots.Points", "interpolate.Points"],
            ]
        )
        current = "interpolate"

    nodes.append(
        {
            "id": "shape",
            "type": "GeometryNodeBlinderHairShape",
            "inputs": {
                "Gravity": state["gravity"],
                "Gravity Strength": state["fall"],
                "Surface Collision": state["fall"] > 0.0,
                "Seed": state["seed"],
                "Taper Power": state["taper"],
                "Root Radius": state["root_radius"],
                "Tip Radius": state["tip_radius"],
            },
        }
    )
    links.append([f"{current}.Curves", "shape.Curves"])
    if state["fall"] > 0.0:
        links.append(["surface.Geometry", "shape.Surface"])
    nodes.append(
        {
            "id": "clump",
            "type": "GeometryNodeBlinderHairClump",
            "inputs": {
                "Clump Count": state["clump_count"],
                "Clump Strength": state["clump_strength"],
                "Seed": state["seed"],
            },
        }
    )
    links.append(["shape.Curves", "clump.Curves"])
    nodes.append(
        {
            "id": "frizz",
            "type": "GeometryNodeBlinderHairFrizzCurl",
            "inputs": {
                "Frizz Amplitude": state["frizz"],
                "Curl Amplitude": state["curl"],
                "Seed": state["seed"],
            },
        }
    )
    links.append(["clump.Curves", "frizz.Curves"])
    part = state.get("part")
    part_inputs: dict[str, Any] = {
        "Push Strength": 0.0,
        "Push Width": 0.05,
        "Parting ID": -1,
        "Parting Plane Point": [0.0, 0.0, 0.0],
        "Parting Plane Normal": [1.0, 0.0, 0.0],
    }
    if part and part["mode"] == "plane":
        part_inputs["Push Strength"] = part["push"]
        part_inputs["Push Width"] = part["width"]
        part_inputs["Parting Plane Point"] = part["point"]
        part_inputs["Parting Plane Normal"] = part["normal"]
    elif part and part["mode"] == "field":
        part_inputs["Push Strength"] = part["push"]
        part_inputs["Push Width"] = part["width"]
        if "id" in part:
            part_inputs["Parting ID"] = part["id"]
        else:
            nodes.append(
                {
                    "id": "part_field",
                    "type": "GeometryNodeInputNamedAttribute",
                    "properties": {"data_type": "INT"},
                    "inputs": {"Name": part["attribute"]},
                }
            )
    nodes.append({"id": "part", "type": "GeometryNodeBlinderHairPart", "inputs": part_inputs})
    links.append(["frizz.Curves", "part.Curves"])
    if part and part.get("attribute"):
        links.append(["part_field.Attribute", "part.Parting ID"])
    current = "part"
    if state.get("deform_surface"):
        nodes.append({"id": "deform", "type": "GeometryNodeDeformCurvesOnSurface"})
        links.append(["part.Curves", "deform.Curves"])
        current = "deform"
    nodes.append({"id": "output", "type": "NodeGroupOutput"})
    links.append([f"{current}.Curves", "output.Geometry"])
    return {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": nodes,
        "links": links,
    }


def _public_result(groom: blinder.types.Object, state: dict[str, Any], material_name: str | None) -> dict[str, Any]:
    modifier = _groom_modifier(groom)
    node_types = []
    if modifier is not None and modifier.node_group is not None:
        node_types = [node.bl_idname for node in modifier.node_group.nodes]
    return {
        "surface": state["surface"],
        "groom": groom.name,
        "curves": state["count"],
        "points_per_curve": state["points"],
        "length": state["length"],
        "seed": state["seed"],
        "curve_type": "POLY",
        "material": material_name,
        "modifier": modifier.name if modifier is not None else None,
        "node_group": modifier.node_group.name if modifier is not None and modifier.node_group else None,
        "density": state["density"],
        "root_radius": state["root_radius"],
        "tip_radius": state["tip_radius"],
        "taper": state["taper"],
        "gravity": state["gravity"],
        "fall": state["fall"],
        "clump_strength": state["clump_strength"],
        "clump_count": state["clump_count"],
        "frizz": state["frizz"],
        "curl": state["curl"],
        "part": state.get("part"),
        "deform_surface": state.get("deform_surface"),
        "guides": list(state.get("guides") or []),
        "nodes": node_types,
        "curve_id_count": len(groom.data.curves),
        "surface_attachment": groom.data.surface.name if groom.data.surface is not None else None,
    }


def hair_cards(
    name: str,
    *,
    width: float = 0.004,
    atlas_path: str,
    card_name: str | None = None,
) -> dict[str, Any]:
    """Build one ribbon mesh per groom curve and a shared strand atlas.

    The ribbons use the curve points as the centerline. glTF exports this mesh
    and the atlas; it does not export the curves.
    """
    groom = api.get_object(name)
    if groom.type != "CURVES" or groom.data is None:
        raise ValueError(f"{name!r} is not a hair curves object")
    if isinstance(width, bool) or not isinstance(width, (int, float)) or float(width) <= 0:
        raise ValueError("'width' must be a number > 0")
    if not isinstance(atlas_path, str) or not atlas_path.strip():
        raise ValueError("'atlas_path' must be a non-empty file path")
    width_f = float(width)
    curves_id = groom.data
    if len(curves_id.curves) == 0:
        raise ValueError(f"{groom.name!r} has no curves")

    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    loop_uvs: list[tuple[float, float]] = []
    for curve in curves_id.curves:
        pts = [Vector(point.position) for point in curve.points]
        if len(pts) < 2:
            continue
        base = len(vertices)
        steps = len(pts) - 1
        for index, point in enumerate(pts):
            side = _ribbon_side(pts, index)
            half = side * (width_f * 0.5)
            vertices.append(tuple(point - half))
            vertices.append(tuple(point + half))
        for step in range(steps):
            a = base + step * 2
            b = a + 1
            c = base + (step + 1) * 2 + 1
            d = base + (step + 1) * 2
            faces.append((a, b, c, d))
            u0 = step / steps
            u1 = (step + 1) / steps
            loop_uvs.extend(((u0, 0.0), (u0, 1.0), (u1, 1.0), (u1, 0.0)))
    if not faces:
        raise ValueError(f"{groom.name!r} has no curves long enough for cards")

    card = api.create_mesh(card_name or f"{groom.name}_cards", vertices, faces)
    mesh = card.data
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for index, uv in enumerate(loop_uvs):
        uv_layer.data[index].uv = uv
    atlas = _write_strand_atlas(os.path.abspath(atlas_path))
    material = _strand_material(f"{card.name}_mat", atlas)
    mesh.materials.append(material)
    _link_matching_surface(card, groom)
    return {
        "groom": groom.name,
        "cards": card.name,
        "ribbons": len(curves_id.curves),
        "faces": len(faces),
        "atlas": atlas,
        "width": width_f,
    }


def _positive_int(value: object, label: str, *, minimum: int = 1, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or value > maximum:
        raise ValueError(f"'{label}' must be an integer from {minimum} to {maximum}")
    return value


def _sample_polygon(mesh: blinder.types.Mesh, rng: Any) -> tuple[Vector, Vector, tuple[float, float]]:
    polygons = list(mesh.polygons)
    total = 0.0
    cumulative: list[float] = []
    for poly in polygons:
        total += max(float(poly.area), 0.0)
        cumulative.append(total)
    if total <= 0.0:
        poly = polygons[rng.randrange(len(polygons))]
    else:
        pick = rng.random() * total
        poly = polygons[-1]
        for candidate, end in zip(polygons, cumulative):
            if pick <= end:
                poly = candidate
                break
    coords = [Vector(mesh.vertices[index].co) for index in poly.vertices]
    if len(coords) < 3:
        return coords[0], Vector(poly.normal).normalized(), _vertex_uv(mesh, poly, poly.vertices[0])
    hinge = rng.randrange(1, len(coords) - 1)
    a, b, c = coords[0], coords[hinge], coords[hinge + 1]
    u = rng.random()
    v = rng.random()
    if u + v > 1.0:
        u = 1.0 - u
        v = 1.0 - v
    point = a * (1.0 - u - v) + b * u + c * v
    normal = Vector(poly.normal)
    if normal.length <= 1e-8:
        normal = Vector((0.0, 0.0, 1.0))
    uv_a = _vertex_uv(mesh, poly, poly.vertices[0])
    uv_b = _vertex_uv(mesh, poly, poly.vertices[hinge])
    uv_c = _vertex_uv(mesh, poly, poly.vertices[hinge + 1])
    uv = (
        uv_a[0] * (1.0 - u - v) + uv_b[0] * u + uv_c[0] * v,
        uv_a[1] * (1.0 - u - v) + uv_b[1] * u + uv_c[1] * v,
    )
    return point, normal.normalized(), uv


def _strand_direction(normal: Vector, rng: Any) -> Vector:
    jitter = Vector((rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0)))
    tangent = jitter - normal * jitter.dot(normal)
    if tangent.length <= 1e-8:
        return normal
    return (normal + tangent.normalized() * 0.2).normalized()


def _ribbon_side(points: list[Vector], index: int) -> Vector:
    if index + 1 < len(points):
        tangent = points[index + 1] - points[index]
    else:
        tangent = points[index] - points[index - 1]
    if tangent.length <= 1e-8:
        tangent = Vector((0.0, 0.0, 1.0))
    tangent.normalize()
    up = Vector((0.0, 0.0, 1.0))
    if abs(tangent.dot(up)) > 0.9:
        up = Vector((1.0, 0.0, 0.0))
    side = tangent.cross(up)
    if side.length <= 1e-8:
        side = Vector((1.0, 0.0, 0.0))
    return side.normalized()


def _link_matching_surface(obj: blinder.types.Object, source: blinder.types.Object) -> None:
    collections = list(source.users_collection) or [blinder.context.scene.collection]
    for collection in collections:
        if obj.name not in collection.objects:
            collection.objects.link(obj)
    # Local coordinates stay in the source object's space: the surface for a
    # groom, and the groom for its cards.
    world = source.matrix_world.copy()
    obj.matrix_world = world
    obj.parent = source
    obj.matrix_world = world


def _write_strand_atlas(path: str) -> str:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    width, height = 16, 64
    pixels: list[float] = []
    for y in range(height):
        for x in range(width):
            band = abs(x - (width - 1) / 2.0) / (width / 2.0)
            shade = max(0.15, 1.0 - band)
            pixels.extend((0.72 * shade, 0.48 * shade, 0.28 * shade, 1.0))
    image = blinder.data.images.new("HairAtlas", width, height, alpha=True, float_buffer=False)
    image.pixels.foreach_set(pixels)
    image.filepath_raw = path
    image.file_format = "PNG"
    image.save()
    return path


def _strand_material(name: str, atlas_path: str) -> blinder.types.Material:
    image = blinder.data.images.load(atlas_path, check_existing=True)
    image.colorspace_settings.name = "sRGB"
    mat = blinder.data.materials.new(name=name)
    mat.use_nodes = True
    tree = mat.node_tree
    if tree is None:
        raise RuntimeError(f"Material {name!r} has no node tree")
    tree.nodes.clear()
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.interpolation = "Linear"
    tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat
