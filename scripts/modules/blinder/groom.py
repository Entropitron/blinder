# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Surface grooms as curve objects, and mesh hair cards for glTF.

The curves datablock keeps the scattered strands, ``curve_id``, and the surface
attachment. A Geometry Nodes modifier on that object runs the native hair
nodes: Generate, Shape, Clump, FrizzCurl, and Part, plus Interpolate Curves
when guide curve objects are set and Deform Curves on Surface when a deform
surface is set. Set Material assigns the hair material on that output, so the
generated strands render with it. The same seed repeats both the datablock
scatter and the native generate node.

USD already writes ``OB_CURVES`` as ``UsdGeomBasisCurves``. glTF has no curve
primitive, so the card mesh is the exchange surface and the export report says
the groom curves were omitted. A groom with clump ids becomes one card per
clump. Coarser card meshes and fur shells copy the surface skin.
"""

from __future__ import annotations

import bisect
import json
import math
import os
from typing import Any

import blinder
from mathutils import Vector

from . import api

# GeometryNodeBlinderHairGenerate stops at this Count. Fur and manes need more
# than the old API cap of 4096, and a request past this limit is an error.
GROOM_COUNT_MAX = 500_000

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
        "density_attribute",
        "length_attribute",
        "direction_attribute",
        "material",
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
_SURFACE_ATTRIBUTE_KEYS = (
    "density_attribute",
    "length_attribute",
    "direction_attribute",
)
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
    density_attribute: str | None = None,
    length_attribute: str | None = None,
    direction_attribute: str | None = None,
    material: str | None = None,
) -> dict[str, Any]:
    """Scatter a poly-curve groom and style it with the native hair nodes.

    ``count`` strands, each with ``points`` control points, are written on the
    curves datablock along the sampled face normal for ``length``. The same
    ``seed`` repeats those roots and the Generate node. Optional styling
    (density, taper, gravity/fall, clump, frizz, curl, part, deform surface)
    is a Geometry Nodes modifier. It does not replace ``curve_id`` or the
    surface UV attachment stored on the curves.

    ``density_attribute``, ``length_attribute``, and ``direction_attribute``
    name surface point attributes. Omit them and the scalar density, the
    scalar length, and the face normal are used everywhere.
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
            "density_attribute": density_attribute,
            "length_attribute": length_attribute,
            "direction_attribute": direction_attribute,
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
    # One area table. Scanning every face again for each strand made 4096
    # strands on a 406k-face mesh take about 10 minutes.
    cumulative = _polygon_cumulative(mesh)
    samples = [_sample_polygon(mesh, rng, cumulative) for _ in range(count_i)]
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
    explicit_material = material is not None
    material_name = _assign_hair_material(groom, material)
    _rebuild_modifier(
        groom,
        state,
        touch_attachment=False,
        explicit_material_name=material_name if explicit_material else None,
    )
    _remember(groom, state, material_name)
    return _public_result(groom, state, material_name)


def groom_update(name: str, changes: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    """Change styling on an existing groom without rewriting curve identity.

    ``curve_id``, ``surface_uv_coordinate``, and the curves' point positions
    stay on the datablock. The native node sockets take the new values.
    ``density_attribute``, ``length_attribute``, and ``direction_attribute``
    name surface point attributes. Omit a name to leave it, and pass null to
    clear it.
    """
    groom = _require_groom(name)
    incoming = dict(changes or {})
    incoming.update(kwargs)
    has_material_change = "material" in incoming
    requested_material = incoming.pop("material", None) if has_material_change else None
    overlay = _styling_kwargs(incoming)
    before = _identity_snapshot(groom)
    state = groom_state(groom)
    state.update(overlay)
    state = _canonical_style(state)
    touch = "deform_surface" in overlay
    if has_material_change:
        material_name = _assign_hair_material(groom, requested_material)
        explicit_mat: str | None = material_name if requested_material is not None else None
    else:
        explicit_mat = _modifier_material_name(groom)
    _rebuild_modifier(groom, state, touch_attachment=touch, explicit_material_name=explicit_mat)
    _assert_same_identity(before, _identity_snapshot(groom))
    material_name = _material_name(groom)
    _remember(groom, state, material_name)
    result = _public_result(groom, state, material_name)
    updated_keys = sorted(overlay)
    if has_material_change:
        updated_keys = sorted(set(updated_keys) | {"material"})
    result["updated"] = updated_keys
    return result


def groom_guides(name: str, guides: Any) -> dict[str, Any]:
    """Drive Interpolate Curves on a groom from real guide curve objects."""
    groom = _require_groom(name)
    guide_names = _resolve_guide_names(groom, guides)
    before = _identity_snapshot(groom)
    state = groom_state(groom)
    state["guides"] = guide_names
    state = _canonical_style(state)
    _rebuild_modifier(
        groom,
        state,
        touch_attachment=False,
        explicit_material_name=_modifier_material_name(groom),
    )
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
    if "material" in params:
        kwargs["material"] = params["material"]
    return groom_on_surface(name, **kwargs)


def groom_update_from_rpc(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("'name' must be a non-empty groom object name")
    name = name.strip()
    changes = _styling_kwargs(params)
    if "material" in params:
        changes["material"] = params["material"]
    return groom_update(name, changes)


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
        "density_attribute": _named_attribute_into(group, generate, "Density"),
        "length_attribute": _named_attribute_into(group, generate, "Length Scale"),
        "direction_attribute": _named_attribute_into(group, generate, "Direction"),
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
    for key in _SURFACE_ATTRIBUTE_KEYS:
        if state.get(key):
            groom[key] = state[key]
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
        "count": _positive_int(raw.get("count", 24), "count", maximum=GROOM_COUNT_MAX),
        "length": _length_value(raw.get("length", 0.08)),
        "seed": _seed_value(raw.get("seed", 0)),
        "points": _positive_int(raw.get("points", 4), "points", minimum=2, maximum=32),
        "density": _number(raw.get("density", 1.0), "density", minimum=0.0),
        "density_attribute": _optional_attribute(raw.get("density_attribute"), "density_attribute"),
        "length_attribute": _optional_attribute(raw.get("length_attribute"), "length_attribute"),
        "direction_attribute": _optional_attribute(raw.get("direction_attribute"), "direction_attribute"),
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
        out["count"] = _positive_int(params["count"], "count", maximum=GROOM_COUNT_MAX)
    if "length" in params:
        out["length"] = _length_value(params["length"])
    if "seed" in params:
        out["seed"] = _seed_value(params["seed"])
    if "points" in params:
        out["points"] = _positive_int(params["points"], "points", minimum=2, maximum=32)
    if "density" in params:
        out["density"] = _number(params["density"], "density", minimum=0.0)
    for key in _SURFACE_ATTRIBUTE_KEYS:
        if key in params:
            out[key] = _optional_attribute(params[key], key)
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


def _optional_attribute(value: Any, label: str) -> str | None:
    """A surface attribute name, or None when the map input is off."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 63:
        raise ValueError(f"'{label}' must be an attribute name of 1 to 63 characters")
    return value.strip()


def _linked_from(group: Any, node: Any, socket_name: str) -> Any:
    for link in group.links:
        if link.to_node != node:
            continue
        socket = link.to_socket
        if socket.identifier == socket_name or socket.name == socket_name:
            return link.from_node
    return None


def _named_attribute_into(group: Any, node: Any, socket_name: str) -> str | None:
    """Attribute name wired into a Generate socket, if that map input is on."""
    source = _linked_from(group, node, socket_name)
    if source is None:
        return None
    if source.bl_idname == "ShaderNodeMath":
        source = _linked_from(group, source, "Value")
        if source is None:
            return None
    if source.bl_idname != "GeometryNodeInputNamedAttribute":
        return None
    raw = source.inputs["Name"].default_value
    text = raw.strip() if isinstance(raw, str) else str(raw).strip()
    return text or None


def _length_value(value: Any) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) <= 0
    ):
        raise ValueError("'length' must be a finite number > 0")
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
    for key in _SURFACE_ATTRIBUTE_KEYS:
        if not payload.get(key):
            payload.pop(key, None)
    payload["material"] = material_name
    groom[GROOM_PROP] = json.dumps(payload)


_DATA_MAT_PROP = "_blinder_groom_data_mat"


def _modifier_material_name(groom: blinder.types.Object) -> str | None:
    modifier = _groom_modifier(groom)
    if modifier is None or modifier.node_group is None:
        return None
    from .nodes import _read_modifier_inputs

    inputs = _read_modifier_inputs(modifier)
    mat_name = inputs.get("Material")
    if isinstance(mat_name, str) and mat_name:
        return mat_name
    return None


def _material_name(groom: blinder.types.Object) -> str | None:
    mod_mat = _modifier_material_name(groom)
    if mod_mat:
        return mod_mat
    slots = getattr(groom, "material_slots", None)
    if slots and slots[0].material is not None:
        return slots[0].material.name
    materials = getattr(groom.data, "materials", None)
    if not materials or materials[0] is None:
        return None
    return materials[0].name


def sync_groom_material(
    groom: blinder.types.Object,
    mat: blinder.types.Material,
    *,
    set_modifier_input: bool | None = None,
) -> None:
    """Bind ``mat`` across data slot, object slot, and optional GN Material input."""
    if groom.data is None:
        return
    if groom.data.materials:
        groom.data.materials[0] = mat
    else:
        groom.data.materials.append(mat)
    if groom.material_slots:
        groom.material_slots[0].link = "OBJECT"
        groom.material_slots[0].material = mat
    groom[_DATA_MAT_PROP] = mat.name
    modifier = _groom_modifier(groom)
    if modifier is not None and modifier.node_group is not None:
        should_set = set_modifier_input
        if should_set is None:
            should_set = _modifier_material_name(groom) is not None
        if should_set:
            from .nodes import _apply_modifier_inputs

            _apply_modifier_inputs(modifier, {"Material": mat.name})


def _sync_groom_materials_handler(*_args: Any) -> None:
    """Mirror direct ``obj.data.materials[0] = mat`` writes onto the OBJECT slot."""
    objects = getattr(getattr(blinder, "data", None), "objects", None)
    if objects is None:
        return
    for obj in objects:
        if obj.type != "CURVES" or GROOM_PROP not in obj or obj.data is None:
            continue
        if _modifier_material_name(obj) is not None:
            continue
        if not obj.data.materials or not obj.material_slots:
            continue
        data_mat = obj.data.materials[0]
        if data_mat is None:
            continue
        last_name = obj.get(_DATA_MAT_PROP)
        if obj.material_slots[0].link == "OBJECT":
            if last_name != data_mat.name:
                obj.material_slots[0].material = data_mat
                obj[_DATA_MAT_PROP] = data_mat.name


def _ensure_material_sync_handlers() -> None:
    handlers = getattr(getattr(blinder, "app", None), "handlers", None)
    if handlers is None:
        return
    persistent = getattr(handlers, "persistent", None)
    fn = _sync_groom_materials_handler
    if callable(persistent) and not getattr(fn, "_blinder_persistent", False):
        persistent(fn)
        setattr(fn, "_blinder_persistent", True)
    for attr in ("depsgraph_update_post", "render_pre"):
        bucket = getattr(handlers, attr, None)
        if bucket is not None and fn not in bucket:
            bucket.append(fn)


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
    if groom.material_slots:
        groom.material_slots[0].link = "OBJECT"
        groom.material_slots[0].material = mat
    groom[_DATA_MAT_PROP] = mat.name
    _ensure_material_sync_handlers()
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


def _rebuild_modifier(
    groom: blinder.types.Object,
    state: dict[str, Any],
    *,
    touch_attachment: bool,
    explicit_material_name: str | None = None,
) -> None:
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
        modifier_inputs={"Material": explicit_material_name},
        replace=True,
    )
    skipped = [warning for warning in built.get("warnings") or [] if "Skipped" in warning]
    if skipped:
        raise RuntimeError(f"groom node graph skipped inputs: {skipped}")


def _modifier_spec(
    surface_name: str,
    uv_name: str,
    state: dict[str, Any],
) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = [
        {"id": "input", "type": "NodeGroupInput"},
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
    if state.get("density_attribute"):
        # 0 on the attribute drops that part of the surface. 1 keeps the scalar density.
        nodes.append(
            {
                "id": "density_attr",
                "type": "GeometryNodeInputNamedAttribute",
                "inputs": {"Name": state["density_attribute"]},
            }
        )
        nodes.append(
            {
                "id": "density_scale",
                "type": "ShaderNodeMath",
                "properties": {"operation": "MULTIPLY"},
                "inputs": {"Value[1]": state["density"]},
            }
        )
        links.append(["density_attr.Attribute", "density_scale.Value"])
        links.append(["density_scale.Value", "generate.Density"])
    if state.get("length_attribute"):
        # The attribute multiplies the scalar length, which stays in meters.
        nodes.append(
            {
                "id": "length_attr",
                "type": "GeometryNodeInputNamedAttribute",
                "inputs": {"Name": state["length_attribute"]},
            }
        )
        links.append(["length_attr.Attribute", "generate.Length Scale"])
    if state.get("direction_attribute"):
        # A non-zero tangent replaces the face normal. A zero vector leaves it.
        nodes.append(
            {
                "id": "direction_attr",
                "type": "GeometryNodeInputNamedAttribute",
                "properties": {"data_type": "FLOAT_VECTOR"},
                "inputs": {"Name": state["direction_attribute"]},
            }
        )
        links.append(["direction_attr.Attribute", "generate.Direction"])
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
    # Hair Generate replaces the curves. Route Set Material through a top-level
    # modifier Material socket so leaving it unset falls through to the object's
    # active material slot (no hardcoded override), while explicit material
    # bindings can still be driven from the modifier interface.
    nodes.append(
        {
            "id": "set_material",
            "type": "GeometryNodeSetMaterial",
        }
    )
    links.append([f"{current}.Curves", "set_material.Geometry"])
    links.append(["input.Material", "set_material.Material"])
    nodes.append({"id": "output", "type": "NodeGroupOutput"})
    links.append(["set_material.Geometry", "output.Geometry"])
    return {
        "interface": {
            "inputs": [{"name": "Material", "type": "MATERIAL"}],
            "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
        },
        "nodes": nodes,
        "links": links,
    }


def _public_result(groom: blinder.types.Object, state: dict[str, Any], material_name: str | None) -> dict[str, Any]:
    modifier = _groom_modifier(groom)
    node_types = []
    if modifier is not None and modifier.node_group is not None:
        node_types = [node.bl_idname for node in modifier.node_group.nodes]
    resolved_material = material_name or ""
    result = {
        "surface": state["surface"],
        "groom": groom.name,
        "groom_name": groom.name,
        "curves": state["count"],
        "points_per_curve": state["points"],
        "length": state["length"],
        "seed": state["seed"],
        "curve_type": "POLY",
        "material": material_name,
        "material_name": resolved_material,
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
    for key in _SURFACE_ATTRIBUTE_KEYS:
        if state.get(key):
            result[key] = state[key]
    return result


def hair_cards(
    name: str,
    *,
    width: float = 0.004,
    atlas_path: str,
    card_name: str | None = None,
    lod_levels: int = 2,
) -> dict[str, Any]:
    """Build glTF hair cards, a strand atlas, and coarser LOD meshes.

    Without a clump, one ribbon is built per curve on the curves datablock.
    When the groom's clump node is active and the evaluated curves carry
    ``clump_id``, one card is built per clump, wide enough to cover it. The
    atlas is one PNG grid of root-to-tip strand looks; each card samples a
    cell. ``lod_levels`` coarser meshes (fewer cards, wider cards) are named
    ``<cards>_LOD1`` and parented to the base mesh. Cards copy the surface
    armature weights from each strand's ``surface_uv_coordinate``.
    """
    groom = api.get_object(name)
    if groom.type != "CURVES" or groom.data is None:
        raise ValueError(f"{name!r} is not a hair curves object")
    if isinstance(width, bool) or not isinstance(width, (int, float)) or float(width) <= 0:
        raise ValueError("'width' must be a number > 0")
    atlas = _require_atlas_path(atlas_path)
    width_f = float(width)
    lod_count = _positive_int(lod_levels, "lod_levels", minimum=0, maximum=4)
    if card_name is not None and (not isinstance(card_name, str) or not card_name.strip()):
        raise ValueError("'card_name' must be a non-empty string")
    if len(groom.data.curves) == 0:
        raise ValueError(f"{groom.name!r} has no curves")

    mode, cards = _card_strands(groom, width_f)
    if not cards:
        raise ValueError(f"{groom.name!r} has no curves long enough for cards")
    levels = [cards]
    current = cards
    for _level in range(lod_count):
        current = _fewer_wider(current, _LOD_WIDEN)
        if not current:
            break
        levels.append(current)

    atlas_file = _write_strand_atlas(atlas)
    base_name = card_name.strip() if isinstance(card_name, str) else f"{groom.name}_cards"
    surface = _groom_surface_object(groom)
    armature = _armature_from_mesh(surface)
    material = _strand_material(f"{base_name}_mat", atlas_file)
    world = groom.matrix_world.copy()
    parent = armature if armature is not None else groom

    objects: list[blinder.types.Object] = []
    face_counts: list[int] = []
    for level, level_cards in enumerate(levels):
        mesh_name = base_name if level == 0 else f"{base_name}_LOD{level}"
        obj, face_count = _create_card_object(
            mesh_name,
            level_cards,
            material,
            surface,
            armature,
            world,
            parent if level == 0 else None,
            level,
        )
        objects.append(obj)
        face_counts.append(face_count)
    base = objects[0]
    for lod in objects[1:]:
        _adopt(lod, base, base.matrix_world.copy())
        lod.hide_render = True

    group_names = [group.name for group in base.vertex_groups]
    ribbons = len(groom.data.curves) if mode == "strand" else len(cards)
    return {
        "groom": groom.name,
        "cards": base.name,
        "ribbons": ribbons,
        "faces": face_counts[0],
        "atlas": atlas_file,
        "width": width_f,
        "mode": mode,
        "clumps": len(cards) if mode == "clump" else 0,
        "card_width": _max_width(cards),
        "lods": [obj.name for obj in objects[1:]],
        "lod_ribbons": [len(level) for level in levels[1:]],
        "lod_faces": face_counts[1:],
        "lod_widths": [_max_width(level) for level in levels[1:]],
        "atlas_grid": [_ATLAS_COLS, _ATLAS_ROWS],
        "skinned": bool(group_names) and armature is not None,
        "armature": armature.name if armature is not None and group_names else None,
        "vertex_groups": group_names,
    }


def fur_shells(
    name: str,
    *,
    layers: int = 3,
    thickness: float = 0.02,
    atlas_path: str,
    shell_name: str | None = None,
) -> dict[str, Any]:
    """Bake concentric fur shells offset along the surface normal.

    ``name`` is a groom or the surface mesh. Each layer is a copy of the
    surface pushed out along its normals. The shell PNG keeps a fur mask in
    alpha. Shell vertices copy the surface armature weights so a posed
    armature deforms the stack. This is the fallback when cards are not wanted.
    """
    layer_count = _positive_int(layers, "layers", minimum=2, maximum=8)
    if isinstance(thickness, bool) or not isinstance(thickness, (int, float)) or float(thickness) <= 0:
        raise ValueError("'thickness' must be a number > 0")
    if shell_name is not None and (not isinstance(shell_name, str) or not shell_name.strip()):
        raise ValueError("'shell_name' must be a non-empty string")
    atlas = _require_atlas_path(atlas_path)
    thickness_f = float(thickness)
    source = api.get_object(name)
    groom = None
    if source.type == "CURVES":
        groom = source
        surface = _groom_surface_object(source)
        if surface is None:
            raise ValueError(f"{source.name!r} has no surface mesh for fur shells")
    elif source.type == "MESH" and source.data is not None:
        surface = source
    else:
        raise ValueError(f"{name!r} is not a mesh or hair curves object")
    if len(surface.data.polygons) == 0:
        raise ValueError(f"{surface.name!r} has no faces to grow fur shells on")

    vertices, faces, loop_uvs, owners = _shell_geometry(surface, layer_count, thickness_f)
    mesh_name = shell_name.strip() if isinstance(shell_name, str) else f"{surface.name}_shells"
    shell = api.create_mesh(mesh_name, vertices, faces)
    mesh = shell.data
    if loop_uvs:
        uv_layer = mesh.uv_layers.new(name="UVMap")
        for index, uv in enumerate(loop_uvs):
            uv_layer.data[index].uv = uv
    for poly in mesh.polygons:
        poly.use_smooth = True
    atlas_file = _write_fur_mask(atlas)
    material = _strand_material(f"{shell.name}_mat", atlas_file)
    mesh.materials.append(material)
    armature = _armature_from_mesh(surface)
    group_names: list[str] = []
    if armature is not None:
        rows = _vertex_weight_rows(surface)
        if rows:
            per_vertex = [dict(rows[index]) for index in owners]
            group_names = _assign_weight_rows(shell, per_vertex, armature)
    world = surface.matrix_world.copy()
    _adopt(shell, armature if armature is not None else surface, world)
    return {
        "surface": surface.name,
        "groom": None if groom is None else groom.name,
        "shells": shell.name,
        "layers": layer_count,
        "faces": len(faces),
        "vertices": len(vertices),
        "atlas": atlas_file,
        "thickness": thickness_f,
        "skinned": bool(group_names),
        "armature": armature.name if armature is not None and group_names else None,
        "vertex_groups": group_names,
    }


def _positive_int(value: object, label: str, *, minimum: int = 1, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or value > maximum:
        raise ValueError(f"'{label}' must be an integer from {minimum} to {maximum}")
    return value


def _polygon_cumulative(mesh: blinder.types.Mesh) -> list[float]:
    """Inclusive area totals, one entry per polygon, in polygon order."""
    cumulative: list[float] = []
    total = 0.0
    for poly in mesh.polygons:
        total += max(float(poly.area), 0.0)
        cumulative.append(total)
    return cumulative


def _sample_polygon(
    mesh: blinder.types.Mesh,
    rng: Any,
    cumulative: list[float],
) -> tuple[Vector, Vector, tuple[float, float]]:
    polygons = mesh.polygons
    total = cumulative[-1] if cumulative else 0.0
    if total <= 0.0:
        poly = polygons[rng.randrange(len(polygons))]
    else:
        pick = rng.random() * total
        index = bisect.bisect_left(cumulative, pick)
        if index >= len(polygons):
            index = len(polygons) - 1
        poly = polygons[index]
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


_ATLAS_COLS = 4
_ATLAS_ROWS = 2
_ATLAS_CELL_W = 16
_ATLAS_CELL_H = 32
_LOD_WIDEN = 2.0
_ATLAS_COLORS = (
    (0.72, 0.48, 0.28),
    (0.55, 0.32, 0.16),
    (0.80, 0.62, 0.40),
    (0.46, 0.26, 0.14),
    (0.66, 0.42, 0.24),
    (0.84, 0.66, 0.44),
    (0.52, 0.30, 0.18),
    (0.70, 0.50, 0.32),
)


def _require_atlas_path(atlas_path: str) -> str:
    if not isinstance(atlas_path, str) or not atlas_path.strip():
        raise ValueError("'atlas_path' must be a non-empty file path")
    return os.path.abspath(atlas_path)


def _write_strand_atlas(path: str) -> str:
    """One PNG grid. Each cell is a strand look: color, width, root-to-tip alpha."""
    cols, rows = _ATLAS_COLS, _ATLAS_ROWS
    cell_w, cell_h = _ATLAS_CELL_W, _ATLAS_CELL_H
    width, height = cols * cell_w, rows * cell_h
    pixels = [0.0] * (width * height * 4)
    for row in range(rows):
        for col in range(cols):
            color = _ATLAS_COLORS[(row * cols + col) % len(_ATLAS_COLORS)]
            narrow = 0.62 if col % 2 else 1.0
            for y in range(cell_h):
                along = y / (cell_h - 1)
                tip = 1.0 - along * 0.38
                for x in range(cell_w):
                    across = abs(x - (cell_w - 1) / 2.0) / (cell_w / 2.0)
                    shade = max(0.45, 1.0 - across * 0.4)
                    edge = max(0.0, 1.0 - across / narrow)
                    alpha = min(1.0, tip * (0.72 + 0.28 * edge))
                    px = col * cell_w + x
                    py = row * cell_h + y
                    index = (py * width + px) * 4
                    pixels[index] = color[0] * shade
                    pixels[index + 1] = color[1] * shade
                    pixels[index + 2] = color[2] * shade
                    pixels[index + 3] = alpha
    return _save_image("HairAtlas", width, height, pixels, path)


def _write_fur_mask(path: str) -> str:
    """Shell texture. Alpha is a fiber mask; RGB stays in the card albedo range."""
    width = height = 128
    pixels: list[float] = []
    for y in range(height):
        for x in range(width):
            column = x % 5
            on_fiber = column in (1, 2)
            broken = _hash01(x // 2, y // 4)
            if on_fiber and broken > 0.22:
                noise = _hash01(x, y)
                alpha = 0.45 + 0.55 * noise
                shade = 0.62 + 0.38 * noise
            else:
                alpha = 0.04
                shade = 0.45
            pixels.extend((0.55 * shade, 0.34 * shade, 0.18 * shade, alpha))
    return _save_image("FurMask", width, height, pixels, path)


def _hash01(x: int, y: int) -> float:
    value = (int(x) * 374761393 + int(y) * 668265263) & 0xFFFFFFFF
    value = (value ^ (value >> 13)) * 1274126177 & 0xFFFFFFFF
    return ((value ^ (value >> 16)) & 255) / 255.0


def _save_image(name: str, width: int, height: int, pixels: list[float], path: str) -> str:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    image = blinder.data.images.new(name, width, height, alpha=True, float_buffer=False)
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
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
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
    if "Alpha" in tex.outputs and "Alpha" in bsdf.inputs:
        tree.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat


def _card_strands(groom: blinder.types.Object, width: float) -> tuple[str, list[dict[str, Any]]]:
    if _clump_strength(groom) <= 1e-8:
        return "strand", _datablock_cards(groom, width)
    strands = _read_evaluated_strands(groom)
    if not any(strand["clump_id"] is not None and strand["clump_id"] >= 0 for strand in strands):
        return "strand", [_strand_card(strand, width, index) for index, strand in enumerate(strands)]
    grouped: dict[int, list[dict[str, Any]]] = {}
    order: list[int] = []
    singles: list[dict[str, Any]] = []
    for strand in strands:
        clump_id = strand["clump_id"]
        if clump_id is None or clump_id < 0:
            singles.append(strand)
            continue
        if clump_id not in grouped:
            grouped[clump_id] = []
            order.append(clump_id)
        grouped[clump_id].append(strand)
    cards: list[dict[str, Any]] = []
    cell = 0
    for clump_id in order:
        cards.append(_clump_card(grouped[clump_id], width, cell))
        cell += 1
    for strand in singles:
        cards.append(_strand_card(strand, width, cell))
        cell += 1
    return "clump", [card for card in cards if len(card["points"]) >= 2]


def _clump_strength(groom: blinder.types.Object) -> float:
    modifier = _groom_modifier(groom)
    if modifier is None or modifier.node_group is None:
        return 0.0
    node = _find_node(modifier.node_group, "clump", "GeometryNodeBlinderHairClump")
    if node is None or "Clump Strength" not in node.inputs:
        return 0.0
    try:
        return max(0.0, float(node.inputs["Clump Strength"].default_value))
    except (TypeError, ValueError):
        return 0.0


def _datablock_cards(groom: blinder.types.Object, width: float) -> list[dict[str, Any]]:
    data = groom.data
    uvs = _curve_float2_attr(data, "surface_uv_coordinate")
    cards: list[dict[str, Any]] = []
    cell = 0
    for index, curve in enumerate(data.curves):
        points = [Vector((float(point.position[0]), float(point.position[1]), float(point.position[2]))) for point in curve.points]
        if len(points) < 2:
            continue
        uv = None if uvs is None else uvs[index]
        cards.append(_strand_card({"points": points, "uv": uv}, width, cell))
        cell += 1
    return cards


def _read_evaluated_strands(groom: blinder.types.Object) -> list[dict[str, Any]]:
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = groom.evaluated_get(depsgraph)
    data = evaluated.data
    if not hasattr(data, "curves") or len(data.curves) == 0:
        raise ValueError(f"{groom.name!r} did not evaluate to hair curves")
    clump_ids = _curve_int_attr(data, "clump_id")
    uvs = _curve_float2_attr(data, "surface_uv_coordinate")
    if uvs is None:
        uvs = _curve_float2_attr(groom.data, "surface_uv_coordinate")
    strands: list[dict[str, Any]] = []
    for index, curve in enumerate(data.curves):
        points = [
            Vector((float(point.position[0]), float(point.position[1]), float(point.position[2])))
            for point in curve.points
        ]
        if len(points) < 2:
            continue
        clump_id = None if clump_ids is None or index >= len(clump_ids) else clump_ids[index]
        uv = None if uvs is None or index >= len(uvs) else uvs[index]
        strands.append({"points": points, "uv": uv, "clump_id": clump_id})
    if not strands:
        raise ValueError(f"{groom.name!r} has no curves long enough for cards")
    return strands


def _curve_int_attr(data: Any, name: str) -> list[int] | None:
    attr = data.attributes.get(name)
    if attr is None or getattr(attr, "domain", "CURVE") != "CURVE":
        return None
    count = len(data.curves)
    if count == 0:
        return []
    values = [0] * count
    attr.data.foreach_get("value", values)
    return [int(value) for value in values]


def _curve_float2_attr(data: Any, name: str) -> list[tuple[float, float]] | None:
    attr = data.attributes.get(name)
    if attr is None or getattr(attr, "domain", "CURVE") != "CURVE":
        return None
    count = len(data.curves)
    if count == 0:
        return []
    values = [0.0] * (count * 2)
    attr.data.foreach_get("vector", values)
    return [(float(values[index]), float(values[index + 1])) for index in range(0, len(values), 2)]


def _strand_card(strand: dict[str, Any], width: float, cell: int) -> dict[str, Any]:
    points = [Vector(point) for point in strand["points"]]
    return {
        "points": points,
        "widths": [float(width)] * len(points),
        "uv": strand.get("uv"),
        "cell": cell % (_ATLAS_COLS * _ATLAS_ROWS),
    }


def _clump_card(members: list[dict[str, Any]], width: float, cell: int) -> dict[str, Any]:
    count = max(len(member["points"]) for member in members)
    resampled = [_resample_points(member["points"], count) for member in members]
    points: list[Vector] = []
    for index in range(count):
        center = Vector((0.0, 0.0, 0.0))
        for strand in resampled:
            center += strand[index]
        points.append(center / len(resampled))
    widths: list[float] = []
    for index, center in enumerate(points):
        radius = 0.0
        for strand in resampled:
            radius = max(radius, (strand[index] - center).length)
        widths.append(max(float(width), radius * 2.0))
    uv = next((member["uv"] for member in members if member.get("uv") is not None), None)
    return {
        "points": points,
        "widths": widths,
        "uv": uv,
        "cell": cell % (_ATLAS_COLS * _ATLAS_ROWS),
    }


def _fewer_wider(cards: list[dict[str, Any]], widen: float) -> list[dict[str, Any]]:
    if not cards:
        return []
    if len(cards) == 1:
        only = cards[0]
        return [_copy_card(only, [value * widen for value in only["widths"]])]
    order = sorted(range(len(cards)), key=lambda index: _root_key(cards[index]))
    merged: list[dict[str, Any]] = []
    step = 0
    while step < len(order):
        if step + 1 < len(order):
            merged.append(_merge_cards(cards[order[step]], cards[order[step + 1]], widen))
            step += 2
        else:
            last = cards[order[step]]
            merged.append(_copy_card(last, [value * widen for value in last["widths"]]))
            step += 1
    return merged


def _copy_card(card: dict[str, Any], widths: list[float]) -> dict[str, Any]:
    return {
        "points": [Vector(point) for point in card["points"]],
        "widths": list(widths),
        "uv": card.get("uv"),
        "cell": card["cell"],
    }


def _merge_cards(left: dict[str, Any], right: dict[str, Any], widen: float) -> dict[str, Any]:
    count = max(len(left["points"]), len(right["points"]))
    a = _resample_points(left["points"], count)
    b = _resample_points(right["points"], count)
    points = [(a[index] + b[index]) * 0.5 for index in range(count)]
    widths: list[float] = []
    for index, center in enumerate(points):
        cover = max((a[index] - center).length, (b[index] - center).length) * 2.0
        src = max(
            _sample_series(left["widths"], index, count),
            _sample_series(right["widths"], index, count),
        )
        widths.append(max(src, cover) * widen)
    return {
        "points": points,
        "widths": widths,
        "uv": left.get("uv") if left.get("uv") is not None else right.get("uv"),
        "cell": left["cell"],
    }


def _sample_series(values: list[float], index: int, count: int) -> float:
    if not values:
        return 0.0
    if len(values) == 1 or count <= 1:
        return float(values[0])
    position = (index / (count - 1)) * (len(values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    frac = position - lower
    return float(values[lower]) * (1.0 - frac) + float(values[upper]) * frac


def _root_key(card: dict[str, Any]) -> tuple[float, float, float]:
    root = card["points"][0]
    return (float(root.x), float(root.y), float(root.z))


def _resample_points(points: list[Vector], count: int) -> list[Vector]:
    if len(points) == count:
        return [Vector(point) for point in points]
    if len(points) < 2:
        return [Vector(points[0]) for _ in range(count)]
    lengths = [0.0]
    for index in range(1, len(points)):
        lengths.append(lengths[-1] + (points[index] - points[index - 1]).length)
    total = lengths[-1]
    if total <= 1e-8:
        return [Vector(points[0]) for _ in range(count)]
    resampled: list[Vector] = []
    for index in range(count):
        distance = total * index / (count - 1)
        segment = 1
        while segment < len(lengths) - 1 and lengths[segment] < distance:
            segment += 1
        span = lengths[segment] - lengths[segment - 1]
        if span <= 1e-8:
            resampled.append(Vector(points[segment]))
            continue
        factor = (distance - lengths[segment - 1]) / span
        resampled.append(points[segment - 1].lerp(points[segment], factor))
    return resampled


def _max_width(cards: list[dict[str, Any]]) -> float:
    peak = 0.0
    for card in cards:
        if card["widths"]:
            peak = max(peak, max(card["widths"]))
    return peak


def _atlas_uv(along: float, across: float, cell: int) -> tuple[float, float]:
    col = cell % _ATLAS_COLS
    row = (cell // _ATLAS_COLS) % _ATLAS_ROWS
    inset_u = 0.5 / _ATLAS_CELL_W
    inset_v = 0.5 / _ATLAS_CELL_H
    u = (col + inset_u + across * (1.0 - 2.0 * inset_u)) / _ATLAS_COLS
    v = (row + inset_v + along * (1.0 - 2.0 * inset_v)) / _ATLAS_ROWS
    return (u, v)


def _ribbon_geometry(
    cards: list[dict[str, Any]],
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int, int]], list[tuple[float, float]], list[int]]:
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    loop_uvs: list[tuple[float, float]] = []
    owners: list[int] = []
    for card_index, card in enumerate(cards):
        points = card["points"]
        widths = card["widths"]
        if len(points) < 2:
            continue
        base = len(vertices)
        steps = len(points) - 1
        for index, point in enumerate(points):
            side = _ribbon_side(points, index)
            half = side * (float(widths[index]) * 0.5)
            left = point - half
            right = point + half
            vertices.append((float(left.x), float(left.y), float(left.z)))
            vertices.append((float(right.x), float(right.y), float(right.z)))
            owners.extend((card_index, card_index))
        for step in range(steps):
            a = base + step * 2
            b = a + 1
            c = base + (step + 1) * 2 + 1
            d = base + (step + 1) * 2
            faces.append((a, b, c, d))
            along0 = step / steps
            along1 = (step + 1) / steps
            loop_uvs.extend(
                (
                    _atlas_uv(along0, 0.0, card["cell"]),
                    _atlas_uv(along0, 1.0, card["cell"]),
                    _atlas_uv(along1, 1.0, card["cell"]),
                    _atlas_uv(along1, 0.0, card["cell"]),
                )
            )
    return vertices, faces, loop_uvs, owners


def _create_card_object(
    name: str,
    cards: list[dict[str, Any]],
    material: blinder.types.Material,
    surface: blinder.types.Object | None,
    armature: blinder.types.Object | None,
    world: Any,
    parent: blinder.types.Object | None,
    level: int,
) -> tuple[blinder.types.Object, int]:
    vertices, faces, loop_uvs, owners = _ribbon_geometry(cards)
    if not faces:
        raise ValueError(f"{name!r} has no curves long enough for cards")
    obj = api.create_mesh(name, vertices, faces)
    mesh = obj.data
    uv_layer = mesh.uv_layers.new(name="UVMap")
    if len(loop_uvs) != len(uv_layer.data):
        raise RuntimeError(f"{name!r} UV loop count does not match the card mesh")
    for index, uv in enumerate(loop_uvs):
        uv_layer.data[index].uv = uv
    mesh.materials.append(material)
    if armature is not None and surface is not None:
        _transfer_card_weights(obj, owners, cards, surface, armature, world)
    if parent is not None:
        _adopt(obj, parent, world)
    obj["blinder_hair_lod"] = int(level)
    return obj, len(faces)


def _transfer_card_weights(
    obj: blinder.types.Object,
    owners: list[int],
    cards: list[dict[str, Any]],
    surface: blinder.types.Object,
    armature: blinder.types.Object,
    world: Any,
) -> None:
    rows = _vertex_weight_rows(surface)
    if not rows:
        return
    attachments: list[dict[str, float]] = []
    for card in cards:
        root = world @ card["points"][0]
        attachments.append(_attachment_weights(surface, rows, card.get("uv"), root))
    per_vertex = [dict(attachments[owner]) for owner in owners]
    _assign_weight_rows(obj, per_vertex, armature)


def _shell_geometry(
    surface: blinder.types.Object,
    layers: int,
    thickness: float,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, ...]], list[tuple[float, float]], list[int]]:
    mesh = surface.data
    mesh.update()
    coords = [Vector(vert.co) for vert in mesh.vertices]
    normals: list[Vector] = []
    for vert in mesh.vertices:
        normal = Vector(vert.normal)
        if normal.length <= 1e-8:
            normal = Vector(vert.co)
        if normal.length <= 1e-8:
            normal = Vector((0.0, 0.0, 1.0))
        normals.append(normal.normalized())
    src_uvs = _mesh_loop_uvs(mesh)
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    loop_uvs: list[tuple[float, float]] = []
    owners: list[int] = []
    vert_count = len(coords)
    for layer in range(layers):
        distance = thickness * (layer + 1) / layers
        offset = layer * vert_count
        for co, normal in zip(coords, normals):
            point = co + normal * distance
            vertices.append((float(point.x), float(point.y), float(point.z)))
            owners.append(len(owners) % vert_count if vert_count else 0)
        for poly in mesh.polygons:
            faces.append(tuple(int(index) + offset for index in poly.vertices))
        if src_uvs:
            shift_u = layer * 0.17
            shift_v = layer * 0.11
            loop_uvs.extend((uv[0] + shift_u, uv[1] + shift_v) for uv in src_uvs)
    # owners was appended with a running length; rebuild as the source vertex index.
    owners = [index % vert_count for index in range(len(vertices))]
    return vertices, faces, loop_uvs, owners


def _mesh_loop_uvs(mesh: blinder.types.Mesh) -> list[tuple[float, float]]:
    if not mesh.uv_layers:
        return []
    layer = mesh.uv_layers.active or mesh.uv_layers[0]
    uvs: list[tuple[float, float]] = []
    for poly in mesh.polygons:
        for loop_index in poly.loop_indices:
            uv = layer.data[loop_index].uv
            uvs.append((float(uv[0]), float(uv[1])))
    return uvs


def _groom_surface_object(groom: blinder.types.Object) -> blinder.types.Object | None:
    surface = getattr(groom.data, "surface", None)
    if surface is not None and getattr(surface, "type", None) == "MESH":
        return surface
    modifier = _groom_modifier(groom)
    if modifier is not None and modifier.node_group is not None:
        node = _find_node(modifier.node_group, "surface", "GeometryNodeObjectInfo")
        if node is not None:
            surface_name = _socket_object_name(node, "Object")
            if surface_name:
                obj = blinder.data.objects.get(surface_name)
                if obj is not None and obj.type == "MESH":
                    return obj
    if groom.parent is not None and groom.parent.type == "MESH":
        return groom.parent
    return None


def _armature_from_mesh(mesh_obj: blinder.types.Object | None) -> blinder.types.Object | None:
    if mesh_obj is None:
        return None
    for modifier in mesh_obj.modifiers:
        if modifier.type == "ARMATURE" and getattr(modifier, "object", None) is not None:
            return modifier.object
    return None


def _vertex_weight_rows(mesh_obj: blinder.types.Object) -> list[dict[str, float]]:
    if not mesh_obj.vertex_groups:
        return []
    names = {group.index: group.name for group in mesh_obj.vertex_groups}
    rows: list[dict[str, float]] = []
    for vert in mesh_obj.data.vertices:
        row: dict[str, float] = {}
        for item in vert.groups:
            name = names.get(item.group)
            if name and item.weight > 1e-8:
                row[name] = float(item.weight)
        rows.append(row)
    return rows


def _attachment_weights(
    surface: blinder.types.Object,
    rows: list[dict[str, float]],
    uv: tuple[float, float] | None,
    root_world: Vector,
) -> dict[str, float]:
    if uv is not None and surface.data.uv_layers:
        found = _weights_for_uv(surface.data, uv, rows)
        if found:
            return found
    return _nearest_weight(surface, rows, root_world)


def _weights_for_uv(
    mesh: blinder.types.Mesh,
    uv: tuple[float, float],
    rows: list[dict[str, float]],
) -> dict[str, float] | None:
    layer = mesh.uv_layers.active or mesh.uv_layers[0]
    point = Vector((float(uv[0]), float(uv[1])))
    best: dict[str, float] | None = None
    best_dist: float | None = None
    for poly in mesh.polygons:
        loops = list(zip(poly.loop_indices, poly.vertices))
        if len(loops) < 3:
            continue
        uvs = [Vector((float(layer.data[loop_index].uv[0]), float(layer.data[loop_index].uv[1]))) for loop_index, _ in loops]
        verts = [vert_index for _, vert_index in loops]
        for index in range(1, len(verts) - 1):
            bary = _barycentric_uv(point, uvs[0], uvs[index], uvs[index + 1])
            if bary is None:
                continue
            ids = (verts[0], verts[index], verts[index + 1])
            if all(component >= -1e-5 for component in bary):
                return _blend_weights(rows, ids, bary)
            clamped = tuple(max(0.0, component) for component in bary)
            scale = sum(clamped) or 1.0
            clamped = tuple(component / scale for component in clamped)
            projected = uvs[0] * clamped[0] + uvs[index] * clamped[1] + uvs[index + 1] * clamped[2]
            dist = (projected - point).length
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best = _blend_weights(rows, ids, clamped)
    return best


def _barycentric_uv(point: Vector, a: Vector, b: Vector, c: Vector) -> tuple[float, float, float] | None:
    v0 = b - a
    v1 = c - a
    v2 = point - a
    det = v0.x * v1.y - v1.x * v0.y
    if abs(det) < 1e-12:
        return None
    v = (v2.x * v1.y - v1.x * v2.y) / det
    w = (v0.x * v2.y - v2.x * v0.y) / det
    u = 1.0 - v - w
    return (u, v, w)


def _blend_weights(
    rows: list[dict[str, float]],
    verts: tuple[int, int, int],
    bary: tuple[float, float, float],
) -> dict[str, float]:
    acc: dict[str, float] = {}
    for vert, weight in zip(verts, bary):
        if weight <= 0.0 or vert >= len(rows):
            continue
        for name, value in rows[vert].items():
            acc[name] = acc.get(name, 0.0) + value * weight
    total = sum(acc.values())
    if total > 1e-8:
        acc = {name: value / total for name, value in acc.items()}
    return acc


def _nearest_weight(
    surface: blinder.types.Object,
    rows: list[dict[str, float]],
    root_world: Vector,
) -> dict[str, float]:
    if not rows:
        return {}
    local = surface.matrix_world.inverted() @ root_world
    best_index = 0
    best_dist: float | None = None
    for vert in surface.data.vertices:
        dist = (vert.co - local).length_squared
        if best_dist is None or dist < best_dist:
            best_dist = dist
            best_index = vert.index
    if best_index >= len(rows):
        return {}
    return dict(rows[best_index])


def _assign_weight_rows(
    obj: blinder.types.Object,
    per_vertex: list[dict[str, float]],
    armature: blinder.types.Object,
) -> list[str]:
    names = sorted({name for row in per_vertex for name in row})
    if not names:
        return []
    groups = {name: obj.vertex_groups.new(name=name) for name in names}
    for index, row in enumerate(per_vertex):
        for name, weight in row.items():
            if name in groups and weight > 1e-8:
                groups[name].add([index], float(weight), "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature
    modifier.use_vertex_groups = True
    modifier.use_bone_envelopes = False
    return names


def _adopt(obj: blinder.types.Object, parent: blinder.types.Object, world: Any) -> None:
    collections = list(parent.users_collection) or [blinder.context.scene.collection]
    for collection in collections:
        if obj.name not in collection.objects:
            collection.objects.link(obj)
    obj.matrix_world = world.copy()
    obj.parent = parent
    obj.matrix_world = world.copy()
