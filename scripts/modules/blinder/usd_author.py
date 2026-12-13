# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Author a new native OpenUSD stage from structured prims.

``create_stage`` writes one new ``.usda`` or ``.usdc`` file with pxr. It does
not flatten a composed stage, rewrite an existing layer, or modify a Blender
scene. Importing this module does not import pxr or blinder.

``PROPERTIES`` and ``REQUIRED`` are the MCP argument contract.

Camera and light values are single defaults. Time samples belong on xform
ops and generic attributes. Mesh, Points and BasisCurves may also set
``point_samples``: the same point count at unique, increasing, finite times.
``points`` stays the required default. Those times join the inferred stage
range, and each sample is a native time sample on ``points`` and ``extent``.
Sample extents use the same width, radius and Catmull-Rom bounds as the
default. An explicit extent must enclose every sample. Mesh normals are
rejected together with point samples so a fixed normal array cannot go stale.
Basis curves default to linear. Cubic curves
take ``curve_type`` ``cubic`` and a ``basis`` of ``bezier``, ``bspline``, or
``catmullRom``, with ``wrap`` ``nonperiodic``, ``periodic`` or (for B-spline
and Catmull-Rom) ``pinned``. ``basis_curve_segments``
is the shared vertex-count and segment-cardinality check. SphereLight,
DistantLight, RectLight and DiskLight use UsdLux when that module imports, and
otherwise a typed prim plus attributes. Rect and disk lights require a positive
size. Their extent is the local XY footprint of that size, including a caller
extent only when it encloses the footprint. Extent does not include the
transform. Radiometric inputs are color, intensity, exposure, normalize and an
optional color temperature from 1000 to 10000 kelvin.

A mesh may group faces into ``materialBind`` subsets. ``subset_family_type`` is
``partition`` (every face once) or ``nonOverlapping`` (no shared faces). Indices
are face numbers. Subsets are unbound; a later finish binds them. A generated
subset path that matches an explicit child prim is rejected before the file is
written. Subsets are not time-sampled, and only the face element type is written.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
from typing import Any

from . import usd_domain_schemas as _domains

_SHAPES: dict[str, tuple[str, ...]] = {
    "Cube": ("size",),
    "Sphere": ("radius",),
    "Plane": ("width", "length"),
    "Cone": ("radius", "height"),
    "Cylinder": ("radius", "height"),
    "Capsule": ("radius", "height"),
    "Cylinder_1": ("radiusTop", "radiusBottom", "height"),
    "Capsule_1": ("radiusTop", "radiusBottom", "height"),
}
_SHAPE_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "Cube": (("size", "size"),),
    "Sphere": (("radius", "radius"),),
    "Plane": (("width", "width"), ("length", "length")),
    "Cone": (("radius", "radius"), ("height", "height")),
    "Cylinder": (("radius", "radius"), ("height", "height")),
    "Capsule": (("radius", "radius"), ("height", "height")),
    "Cylinder_1": (("radius_top", "radiusTop"), ("radius_bottom", "radiusBottom"), ("height", "height")),
    "Capsule_1": (("radius_top", "radiusTop"), ("radius_bottom", "radiusBottom"), ("height", "height")),
}
_SHAPE_AXIS = ("Plane", "Cone", "Cylinder", "Capsule", "Cylinder_1", "Capsule_1")
_DOME_FORMATS = ("automatic", "latlong", "mirroredBall", "angular", "cubeMapVerticalCross")
_DOME_POLES = ("scene", "Y", "Z")
_LIGHTS = ("SphereLight", "DistantLight", "RectLight", "DiskLight", "CylinderLight", "DomeLight", "DomeLight_1")
_ARCS = ("Reference", "Payload")
PRIM_TYPES = ("Class", "Xform", "Mesh", "Points", "BasisCurves", *_SHAPES, "Camera", *_LIGHTS, *_ARCS)

_PRIM_RE = re.compile(r"^/(?:[A-Za-z_][A-Za-z0-9_]*)(?:/[A-Za-z_][A-Za-z0-9_]*)*$")
_PROP_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?::[A-Za-z_][A-Za-z0-9_]*)*$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_OPS = {
    "translate": ("AddTranslateOp", 3, "double"),
    "rotateXYZ": ("AddRotateXYZOp", 3, "float"),
    "rotateX": ("AddRotateXOp", 1, "float"),
    "rotateY": ("AddRotateYOp", 1, "float"),
    "rotateZ": ("AddRotateZOp", 1, "float"),
    "scale": ("AddScaleOp", 3, "float"),
    "orient": ("AddOrientOp", 4, "float"),
    "transform": ("AddTransformOp", 16, "double"),
}
_PRIMVAR_DIM = {
    "float": 0,
    "float2": 2,
    "texCoord2f": 2,
    "float3": 3,
    "color3f": 3,
    "normal3f": 3,
    "point3f": 3,
}
_ATTR_DIM = {
    "bool": None,
    "int": None,
    "float": 0,
    "double": 0,
    "string": None,
    "token": None,
    "float2": 2,
    "float3": 3,
    "double3": 3,
    "color3f": 3,
    "point3f": 3,
    "normal3f": 3,
    "texCoord2f": 2,
}
_ATTR_ARRAYS = ("float[]", "int[]", "token[]", "color3f[]", "point3f[]", "texCoord2f[]", "float2[]", "float3[]")
_INTERP = ("constant", "uniform", "vertex", "faceVarying")
_KINDS = ("component", "group", "assembly", "subcomponent")
_PURPOSES = ("default", "render", "proxy", "guide")
_VISIBILITY = ("inherited", "invisible")
_SUBDIV = ("none", "catmullClark", "bilinear", "loop")
_CURVE_MIN = {"nonperiodic": 2, "periodic": 3}
_CURVE_TYPES = ("linear", "cubic")
_CURVE_VSTEP = {"bezier": 3, "bspline": 1, "catmullRom": 1}
_CURVE_WIDTH_INTERP = ("constant", "uniform", "varying", "vertex")
_PXR: tuple[Any, Any, Any, Any, Any] | None = None

_STRING = {"type": "string", "minLength": 1}
_NUMBER = {"type": "number"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}


def _vec_schema(width: int) -> dict[str, Any]:
    return {"type": "array", "items": _NUMBER, "minItems": width, "maxItems": width}


def _list_schema(items: dict[str, Any], minimum: int = 1) -> dict[str, Any]:
    return {"type": "array", "minItems": minimum, "items": items}


_SAMPLE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["time", "value"],
    "properties": {"time": _NUMBER, "value": {}},
}
_SAMPLES = _list_schema(_SAMPLE)
_POINT_SAMPLE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["time", "value"],
    "properties": {"time": _NUMBER, "value": _list_schema(_vec_schema(3))},
}
_POINT_SAMPLES = _list_schema(_POINT_SAMPLE)
_XFORM_OP = {
    "type": "object",
    "additionalProperties": False,
    "required": ["op"],
    "anyOf": [{"required": ["value"]}, {"required": ["time_samples"]}],
    "properties": {
        "op": {"type": "string", "enum": list(_OPS)},
        "suffix": _STRING,
        "precision": {"type": "string", "enum": ["double", "float"]},
        "value": {},
        "time_samples": _SAMPLES,
    },
}
_RELATIONSHIP = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "targets"],
    "properties": {
        "name": _STRING,
        "targets": _list_schema(_STRING),
        "custom": _BOOL,
    },
}
_ATTRIBUTE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "type"],
    "anyOf": [{"required": ["value"]}, {"required": ["time_samples"]}],
    "properties": {
        "name": _STRING,
        "type": {"type": "string", "enum": list(_ATTR_DIM) + list(_ATTR_ARRAYS)},
        "value": {},
        "custom": _BOOL,
        "variability": {"type": "string", "enum": ["varying", "uniform"]},
        "time_samples": _SAMPLES,
    },
}
_PRIMVAR = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "type", "interpolation", "values"],
    "properties": {
        "name": _STRING,
        "type": {"type": "string", "enum": list(_PRIMVAR_DIM)},
        "interpolation": {"type": "string", "enum": list(_INTERP)},
        "values": _list_schema({}),
        "indices": _list_schema(_INT),
    },
}
_COMMON = {
    "active": _BOOL,
    "documentation": _STRING,
    "kind": {"type": "string", "enum": list(_KINDS)},
    "purpose": {"type": "string", "enum": list(_PURPOSES)},
    "visibility": {"type": "string", "enum": list(_VISIBILITY)},
    "inherits": _list_schema(_STRING),
    "specializes": _list_schema(_STRING),
    "relationships": _list_schema(_RELATIONSHIP),
    "xform_ops": _list_schema(_XFORM_OP),
    "attributes": _list_schema(_ATTRIBUTE),
}
_SUBSET = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "indices"],
    "properties": {
        "name": _STRING,
        "indices": _list_schema({"type": "integer", "minimum": 0}),
    },
}
_FAMILY = ("partition", "nonOverlapping")
_MESH_EXTRA = {
    "points": _list_schema(_vec_schema(3)),
    "point_samples": _POINT_SAMPLES,
    "face_vertex_counts": _list_schema({"type": "integer", "minimum": 3}),
    "face_vertex_indices": _list_schema({"type": "integer", "minimum": 0}, 3),
    "subsets": _list_schema(_SUBSET),
    "subset_family_type": {"type": "string", "enum": list(_FAMILY)},
    "orientation": {"type": "string", "enum": ["rightHanded", "leftHanded"]},
    "subdivision_scheme": {"type": "string", "enum": list(_SUBDIV)},
    "double_sided": _BOOL,
    "normals": _list_schema(_vec_schema(3)),
    "normals_interpolation": {"type": "string", "enum": list(_INTERP)},
    "extent": {"type": "array", "minItems": 2, "maxItems": 2, "items": _vec_schema(3)},
    "primvars": _list_schema(_PRIMVAR),
}
_POINTS_EXTRA = {
    "points": _list_schema(_vec_schema(3)),
    "point_samples": _POINT_SAMPLES,
    "widths": _list_schema(_NUMBER),
    "ids": _list_schema(_INT),
    "extent": _MESH_EXTRA["extent"],
}
_CURVE_EXTRA = {
    "points": _list_schema(_vec_schema(3), 2),
    "point_samples": _POINT_SAMPLES,
    "curve_vertex_counts": _list_schema({"type": "integer", "minimum": 2}),
    "curve_type": {"type": "string", "enum": list(_CURVE_TYPES)},
    "basis": {"type": "string", "enum": list(_CURVE_VSTEP)},
    "wrap": {"type": "string", "enum": [*_CURVE_MIN, "pinned"]},
    "widths": _list_schema(_NUMBER),
    "widths_interpolation": {"type": "string", "enum": list(_CURVE_WIDTH_INTERP)},
    "extent": _MESH_EXTRA["extent"],
}
_CAMERA_EXTRA = {
    "focal_length": {"type": "number", "exclusiveMinimum": 0},
    "horizontal_aperture": {"type": "number", "exclusiveMinimum": 0},
    "vertical_aperture": {"type": "number", "exclusiveMinimum": 0},
    "clipping_range": _vec_schema(2),
    "projection": {"type": "string", "enum": ["perspective", "orthographic"]},
    "focus_distance": {"type": "number", "exclusiveMinimum": 0},
    "f_stop": {"type": "number", "exclusiveMinimum": 0},
}
_LIGHT_COMMON = {
    "color": _vec_schema(3),
    "intensity": _NUMBER,
}
_RADIOMETRIC = {
    **_LIGHT_COMMON,
    "exposure": _NUMBER,
    "normalize": _BOOL,
    "enable_color_temperature": _BOOL,
    "color_temperature": {"type": "number", "minimum": 1000, "maximum": 10000},
}
_SPHERE_EXTRA = {**_LIGHT_COMMON, "radius": {"type": "number", "minimum": 0}, "exposure": _NUMBER}
_DISTANT_EXTRA = {**_LIGHT_COMMON, "angle": {"type": "number", "minimum": 0}}
_RECT_EXTRA = {
    **_RADIOMETRIC,
    "width": {"type": "number", "exclusiveMinimum": 0},
    "height": {"type": "number", "exclusiveMinimum": 0},
    "extent": _MESH_EXTRA["extent"],
}
_DISK_EXTRA = {
    **_RADIOMETRIC,
    "radius": {"type": "number", "exclusiveMinimum": 0},
    "extent": _MESH_EXTRA["extent"],
}
_CYLINDER_LIGHT_EXTRA = {
    **_RADIOMETRIC,
    "length": {"type": "number", "exclusiveMinimum": 0},
    "radius": {"type": "number", "exclusiveMinimum": 0},
    "treat_as_line": _BOOL,
    "extent": _MESH_EXTRA["extent"],
}
_DOME_EXTRA = {
    **_RADIOMETRIC,
    "texture_file": _STRING,
    "texture_format": {"type": "string", "enum": list(_DOME_FORMATS)},
    "guide_radius": {"type": "number", "exclusiveMinimum": 0},
}
_DOME_1_EXTRA = {
    **_DOME_EXTRA,
    "pole_axis": {"type": "string", "enum": list(_DOME_POLES)},
}
_POS_NUM = {"type": "number", "exclusiveMinimum": 0}


def _shape_extra(kind: str) -> dict[str, Any]:
    fields = {field: _POS_NUM for field, _attr in _SHAPE_FIELDS[kind]}
    sample = {
        "type": "object",
        "additionalProperties": False,
        "required": ["time", *fields],
        "properties": {"time": _NUMBER, **fields},
    }
    extra: dict[str, Any] = {
        **fields,
        "dimension_samples": _list_schema(sample),
        "extent": _MESH_EXTRA["extent"],
    }
    if kind in _SHAPE_AXIS:
        extra["axis"] = {"type": "string", "enum": ["X", "Y", "Z"]}
    return extra


_ARC_EXTRA = {
    "asset_path": {**_STRING, "description": "Local USD file, relative to the output directory or absolute."},
    "target_prim": {**_STRING, "description": "Absolute source prim path; omit to use the asset's default prim."},
    "offset": {**_NUMBER, "default": 0, "description": "Offset in destination time codes."},
    "scale": {**_NUMBER, "exclusiveMinimum": 0, "default": 1},
}
_TYPE_EXTRA = {
    **{kind: _ARC_EXTRA for kind in _ARCS},
    **{kind: _shape_extra(kind) for kind in _SHAPES},
    "Class": {},
    "Xform": {},
    "Mesh": _MESH_EXTRA,
    "Points": _POINTS_EXTRA,
    "BasisCurves": _CURVE_EXTRA,
    "Camera": _CAMERA_EXTRA,
    "SphereLight": _SPHERE_EXTRA,
    "DistantLight": _DISTANT_EXTRA,
    "RectLight": _RECT_EXTRA,
    "DiskLight": _DISK_EXTRA,
    "CylinderLight": _CYLINDER_LIGHT_EXTRA,
    "DomeLight": _DOME_EXTRA,
    "DomeLight_1": _DOME_1_EXTRA,
}
_REQUIRED = {
    **{kind: ("asset_path",) for kind in _ARCS},
    **{kind: tuple(field for field, _attr in _SHAPE_FIELDS[kind]) for kind in _SHAPES},
    "Class": (),
    "Xform": (),
    "Mesh": ("points", "face_vertex_counts", "face_vertex_indices"),
    "Points": ("points",),
    "BasisCurves": ("points", "curve_vertex_counts"),
    "Camera": (),
    "SphereLight": (),
    "DistantLight": (),
    "RectLight": ("width", "height"),
    "DiskLight": ("radius",),
    "CylinderLight": ("length", "radius"),
    "DomeLight": (),
    "DomeLight_1": (),
}

# Geom, Shade, Lux, and Volume prims stay in their own module so this file's
# existing shapes and lights remain the merge boundary.
from . import usd_geom_lux_shade as _geom_lux

PRIM_TYPES = (*PRIM_TYPES, *_geom_lux.PRIM_TYPES)
for _geom_name, _geom_extra in _geom_lux.TYPE_EXTRA.items():
    _TYPE_EXTRA.setdefault(_geom_name, {}).update(_geom_extra)
for _geom_name in _geom_lux.PRIM_TYPES:
    _REQUIRED.setdefault(_geom_name, ())
for _geom_name, _geom_fields in _geom_lux.REQUIRED.items():
    _REQUIRED[_geom_name] = tuple(dict.fromkeys((*_REQUIRED[_geom_name], *_geom_fields)))

_ALLOWED: dict[str, tuple[str, ...]] = {}
PRIM_TYPES = (*PRIM_TYPES, *_domains.PRIM_TYPES)
_COMMON.update(_domains.COMMON_PROPERTIES)
_TYPE_EXTRA.update(_domains.TYPE_EXTRA)
_REQUIRED.update(_domains.REQUIRED)


def _prim_schema(type_name: str) -> dict[str, Any]:
    properties = {"path": _STRING, "type": {"const": type_name}, **_COMMON, **_TYPE_EXTRA[type_name]}
    _ALLOWED[type_name] = tuple(properties)
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["path", "type", *_REQUIRED[type_name]],
        "properties": properties,
    }


PROPERTIES = {
    "output_path": {**_STRING, "description": "New .usda or .usdc file. Refuses to overwrite."},
    "prims": {
        "type": "array",
        "minItems": 1,
        "description": "Parents before children. Time samples belong on xform_ops, attributes, and point_samples.",
        "items": {"oneOf": [_prim_schema(name) for name in PRIM_TYPES]},
    },
    "default_prim": {**_STRING, "description": "Absolute prim path defined in prims."},
    "up_axis": {"type": "string", "enum": ["Y", "Z"]},
    "meters_per_unit": {"type": "number", "exclusiveMinimum": 0},
    "fps": {"type": "number", "exclusiveMinimum": 0},
    "time_codes_per_second": {"type": "number", "exclusiveMinimum": 0, "description": "Defaults to fps."},
}
REQUIRED = ("output_path", "prims", "default_prim")


def create_stage(
    output_path: str,
    prims: list[dict[str, Any]],
    *,
    default_prim: str,
    up_axis: str = "Y",
    meters_per_unit: float = 1,
    fps: float = 24,
    time_codes_per_second: float | None = None,
) -> dict[str, Any]:
    """Write a new native stage and return a JSON-ready summary.

    Sample times are time codes. The range spans local samples and mapped
    source ranges. References and payloads are relative, not flattened.
    """
    spec = _validate(
        output_path,
        prims,
        default_prim=default_prim,
        up_axis=up_axis,
        meters_per_unit=meters_per_unit,
        fps=fps,
    )
    lux = _load_usd_lux()
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    path = spec["path"]
    spec["time_codes_per_second"] = (
        spec["fps"] if time_codes_per_second is None else _positive(time_codes_per_second, "time_codes_per_second")
    )
    _resolve_arcs(spec, Usd)
    # A sibling has the same relative asset resolution as the final file.
    # Publish by exclusive link only after reopening the serialized layer.
    fd, pending = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".stage-", suffix="." + spec["format"])
    os.close(fd)
    try:
        stage = Usd.Stage.CreateNew(pending)
        _author_stage(stage, spec, lux)
        if not stage.GetRootLayer().Save():
            raise RuntimeError("Failed to serialize USD layer")
        del stage
        reopened = Usd.Stage.Open(pending)
        if (not reopened or reopened.GetCompositionErrors() or not reopened.GetDefaultPrim()
                or not reopened.GetDefaultPrim().IsActive()):
            raise ValueError("USD layer did not compose with an active default prim")
        del reopened
        os.link(pending, path)
    finally:
        os.unlink(pending)
    spec.pop("_prims", None)
    spec["usd_lux"] = lux is not None
    spec["flattened"] = False
    return spec


def _resolve_arcs(spec, usd):
    directory = os.path.dirname(spec["path"])
    sources = {}
    for item in spec["_prims"]:
        if item["type"] not in _ARCS:
            continue
        arc = item["data"]
        path = os.path.abspath(os.path.join(directory, arc["asset_path"]))
        if not os.path.isfile(path):
            raise ValueError(f"Missing USD asset: {path}")
        if path not in sources:
            sources[path] = usd.Stage.Open(path, load=usd.Stage.LoadNone)
        source = sources[path]
        target = source.GetPrimAtPath(arc["target_prim"]) if arc["target_prim"] else source.GetDefaultPrim()
        if not target or not target.IsDefined() or not target.IsActive() or target.IsInstanceProxy():
            raise ValueError(f"Missing or invalid target prim in {path}: {arc['target_prim'] or 'defaultPrim'}")
        relative = os.path.relpath(path, directory).replace(os.sep, "/")
        arc["asset_path"] = relative if relative.startswith("../") else "./" + relative
        if source.HasAuthoredTimeCodeRange():
            scale = arc["scale"] * spec["time_codes_per_second"] / source.GetTimeCodesPerSecond()
            for key, time, combine in (("start_time_code", source.GetStartTimeCode(), min),
                                       ("end_time_code", source.GetEndTimeCode(), max)):
                mapped = _num(arc["offset"] + scale * time, key)
                spec[key] = mapped if spec[key] is None else combine(spec[key], mapped)


def _load_usd_lux() -> Any:
    try:
        from pxr import UsdLux
    except Exception:
        return None
    if any(getattr(UsdLux, name, None) is None for name in _LIGHTS):
        return None
    return UsdLux


def _pxr() -> tuple[Any, Any, Any, Any, Any]:
    global _PXR
    if _PXR is None:
        try:
            from pxr import Gf, Sdf, Usd, UsdGeom, Vt
        except Exception as exc:
            raise RuntimeError("pxr is unavailable") from exc
        _PXR = (Gf, Sdf, Usd, UsdGeom, Vt)
    return _PXR


def _validate(
    output_path: Any,
    prims: Any,
    *,
    default_prim: Any,
    up_axis: Any,
    meters_per_unit: Any,
    fps: Any,
) -> dict[str, Any]:
    path = _output_path(output_path)
    axis = _choice(up_axis, ("Y", "Z"), "up_axis")
    meters = _positive(meters_per_unit, "meters_per_unit")
    rate = _positive(fps, "fps")
    if not isinstance(prims, list) or not prims:
        raise ValueError("prims must be a non-empty list")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    times: list[float] = []
    for prim in prims:
        item = _validate_prim(prim, seen)
        normalized.append(item)
        seen.add(item["path"])
        times.extend(item.pop("times"))
    default = _prim_path(default_prim, "default_prim")
    if default not in seen:
        raise ValueError(f"default prim {default} is not defined")
    if default.count("/") != 1:
        raise ValueError("default_prim must name a root prim")
    if any(item["path"] == default and item["type"] == "Class" for item in normalized):
        raise ValueError("default_prim cannot be a Class prim")
    for item in normalized:
        for arc_name in ("inherits", "specializes"):
            for target in item[arc_name]:
                if target not in seen:
                    raise ValueError(f"{arc_name} target {target} on {item['path']} is not defined")
    paths = []
    for item in normalized:
        paths.append(item["path"])
        for subset in item["data"].get("subsets", ()):
            child = f"{item['path']}/{subset['name']}"
            if child in seen:
                raise ValueError(f"subset {child} collides with a prim")
            paths.append(child)
    return {
        "path": path,
        "format": "usdc" if path.endswith(".usdc") else "usda",
        "default_prim": default,
        "up_axis": axis,
        "meters_per_unit": meters,
        "fps": rate,
        "prims": paths,
        "start_time_code": min(times) if times else None,
        "end_time_code": max(times) if times else None,
        "_prims": normalized,
    }


def _validate_prim(prim: Any, seen: set[str]) -> dict[str, Any]:
    if not isinstance(prim, dict):
        raise ValueError("prim must be an object")
    kind = prim.get("type")
    if kind not in _ALLOWED:
        raise ValueError(f"unsupported prim type {kind!r}")
    _mapping(prim, _ALLOWED[kind], ("path", "type", *_REQUIRED[kind]), str(kind))
    path = _prim_path(prim["path"], "path")
    parent = path.rsplit("/", 1)[0]
    if parent and parent not in seen:
        raise ValueError(f"parent of {path} is missing")
    if path in seen:
        raise ValueError(f"duplicate prim {path}")
    times: list[float] = []
    item = {
        "path": path,
        "type": kind,
        "active": _optional_bool(prim, "active"),
        "documentation": _optional_str(prim, "documentation"),
        "kind": prim.get("kind"),
        "purpose": prim.get("purpose"),
        "visibility": prim.get("visibility"),
        "inherits": _arc_targets(prim.get("inherits"), path, "inherits"),
        "specializes": _arc_targets(prim.get("specializes"), path, "specializes"),
        "xform_ops": _xform_ops(prim.get("xform_ops"), times),
        "relationships": _relationships(prim.get("relationships")),
        "attributes": _attributes(prim.get("attributes"), times),
        "data": _payload(kind, prim, times),
        "domain": _domains.parse_domain(prim.get("domain")),
        "times": times,
    }
    return item


def _arc_targets(values: Any, prim_path: str, label: str) -> list[str]:
    if values is None:
        return []
    targets: list[str] = []
    seen: set[str] = set()
    for target in _list(values, label):
        path = _prim_path(target, label)
        if path == prim_path:
            raise ValueError(f"{label} on {prim_path} cannot target itself")
        if path in seen:
            raise ValueError(f"duplicate {label} target {path} on {prim_path}")
        seen.add(path)
        targets.append(path)
    return targets


def _payload(kind: str, prim: dict[str, Any], times: list[float]) -> dict[str, Any]:
    if kind in _geom_lux.PRIM_TYPES:
        data: dict[str, Any] = _geom_lux.payload(kind, prim, times)
    elif kind in _ARCS:
        data = {
            "asset_path": _text(prim["asset_path"], "asset_path"),
            "target_prim": _prim_path(prim["target_prim"], "target_prim") if "target_prim" in prim else "",
            "offset": _num(prim.get("offset", 0), "offset"),
            "scale": _positive(prim.get("scale", 1), "scale"),
        }
    elif kind in _SHAPES:
        data = _shape_payload(kind, prim, times)
    elif kind == "Mesh":
        data = _mesh_payload(prim, times)
    elif kind == "Points":
        data = _points_payload(prim, times)
    elif kind == "BasisCurves":
        data = _curve_payload(prim, times)
    elif kind == "Camera":
        data = _camera_payload(prim)
    elif kind in _LIGHTS:
        data = _light_payload(kind, prim)
    elif kind in _domains.PRIM_TYPES:
        data = _domains.payload(kind, prim, times)
    else:
        data = {}
    return _geom_lux.enrich(kind, prim, data)


def _shape_payload(kind: str, prim: dict[str, Any], times: list[float]) -> dict[str, Any]:
    fields = _SHAPE_FIELDS[kind]
    defaults = {usd_attr: _positive(prim[field], field) for field, usd_attr in fields}
    axis = _choice(prim.get("axis", "Z"), ("X", "Y", "Z"), "axis") if kind in _SHAPE_AXIS else None
    samples: list[tuple[float, dict[str, float]]] = []
    if "dimension_samples" in prim:
        allowed = ("time", *(field for field, _attr in fields))
        for index, sample in enumerate(_list(prim["dimension_samples"], "dimension_samples")):
            label = f"dimension_samples[{index}]"
            _mapping(sample, allowed, allowed, label)
            time = _num(sample["time"], f"{label}.time")
            if samples and time <= samples[-1][0]:
                raise ValueError("dimension_samples times must be unique and increasing")
            values = {usd_attr: _positive(sample[field], f"{label}.{field}") for field, usd_attr in fields}
            samples.append((time, values))
            times.append(time)
    extent = None
    if "extent" in prim:
        if len(_list(prim["extent"], "extent")) != 2:
            raise ValueError("extent must be two points")
        extent = [_vec(corner, 3, "extent") for corner in prim["extent"]]
        if any(extent[0][i] > extent[1][i] for i in range(3)):
            raise ValueError("extent min must be <= max")
    return {
        "defaults": defaults,
        "axis": axis,
        "dimension_samples": samples,
        "extent": extent,
    }


def _mesh_payload(prim: dict[str, Any], times: list[float]) -> dict[str, Any]:
    points = _points(prim["points"], "points")
    counts = [_int(value, "face_vertex_counts", 3) for value in _list(prim["face_vertex_counts"], "face_vertex_counts")]
    indices = [_int(value, "face_vertex_indices", 0) for value in _list(prim["face_vertex_indices"], "face_vertex_indices")]
    if sum(counts) != len(indices):
        raise ValueError("faceVertexIndices do not match faceVertexCounts")
    cursor = 0
    for count in counts:
        face = indices[cursor : cursor + count]
        cursor += count
        if any(index >= len(points) for index in face):
            raise ValueError("face vertex index out of range")
        if len(set(face)) != count:
            raise ValueError("degenerate face")
    normals = None
    interpolation = prim.get("normals_interpolation")
    if "point_samples" in prim and "normals" in prim:
        raise ValueError("point animation cannot include normals")
    if interpolation is not None and "normals" not in prim:
        raise ValueError("normals_interpolation requires normals")
    if "normals" in prim:
        normals = _points(prim["normals"], "normals")
        expected = _mesh_size(interpolation, len(counts), len(points), len(indices), len(normals))
        if interpolation is None:
            interpolation = expected
        elif _mesh_elements(interpolation, len(counts), len(points), len(indices)) != len(normals):
            raise ValueError(f"normals has {len(normals)} values, expected {_mesh_elements(interpolation, len(counts), len(points), len(indices))}")
    return {
        "points": points,
        "face_vertex_counts": counts,
        "face_vertex_indices": indices,
        "orientation": prim.get("orientation"),
        "subdivision_scheme": prim.get("subdivision_scheme"),
        "double_sided": _optional_bool(prim, "double_sided"),
        "normals": normals,
        "normals_interpolation": interpolation,
        "primvars": _primvars(prim.get("primvars"), len(counts), len(points), len(indices)),
        **_point_motion(prim, points, times),
        **_subsets(prim, len(counts)),
    }


def _subsets(prim: dict[str, Any], faces: int) -> dict[str, Any]:
    raw = prim.get("subsets")
    family = prim.get("subset_family_type")
    if raw is None and family is None:
        return {"subsets": [], "subset_family_type": None}
    if raw is None or family is None:
        raise ValueError("subsets require subset_family_type")
    family = _choice(family, _FAMILY, "subset_family_type")
    covered: set[int] = set()
    subsets = []
    names: set[str] = set()
    for index, item in enumerate(_list(raw, "subsets")):
        label = f"subsets[{index}]"
        _mapping(item, ("name", "indices"), ("name", "indices"), label)
        name = _ident(item["name"], f"{label}.name")
        if name in names:
            raise ValueError(f"duplicate subset {name}")
        names.add(name)
        indices = []
        for value in _list(item["indices"], f"{label}.indices"):
            face = _int(value, f"{label}.indices", 0)
            if face >= faces:
                raise ValueError("face subset index out of range")
            if face in covered:
                raise ValueError("overlapping face subset")
            covered.add(face)
            indices.append(face)
        subsets.append({"name": name, "indices": indices})
    if family == "partition" and len(covered) != faces:
        raise ValueError("partition must cover every face")
    return {"subsets": subsets, "subset_family_type": family}


def _mesh_size(interpolation: str | None, faces: int, points: int, corners: int, size: int) -> str:
    if interpolation is not None:
        if interpolation not in _INTERP:
            raise ValueError(f"normals_interpolation must be one of {_INTERP}")
        return interpolation
    matches = [
        name
        for name, count in (
            ("vertex", points),
            ("faceVarying", corners),
            ("uniform", faces),
            ("constant", 1),
        )
        if count == size
    ]
    if len(matches) != 1:
        raise ValueError("normals length does not match an interpolation")
    return matches[0]


def _mesh_elements(interpolation: str, faces: int, points: int, corners: int) -> int:
    return {"constant": 1, "uniform": faces, "vertex": points, "faceVarying": corners}[interpolation]


def _points_payload(prim: dict[str, Any], times: list[float]) -> dict[str, Any]:
    points = _points(prim["points"], "points")
    ids = None
    if "ids" in prim:
        ids = [_int(value, "ids", 0) for value in _list(prim["ids"], "ids")]
        if len(ids) != len(points):
            raise ValueError("ids must have one value per point")
        if len(set(ids)) != len(ids):
            raise ValueError("ids must be unique")
    return {
        "points": points,
        "widths": _widths(prim.get("widths"), len(points), None),
        "ids": ids,
        **_point_motion(prim, points, times),
    }


def basis_curve_segments(
    curve_vertex_counts: Any,
    *,
    curve_type: str = "linear",
    basis: str | None = None,
    wrap: str = "nonperiodic",
) -> list[int]:
    """Return one OpenUSD segment count per curve.

    ``curve_vertex_counts`` is a non-empty list of positive integers. ``basis``
    is required for ``cubic`` and rejected for ``linear``. ``wrap`` is
    ``nonperiodic``, ``periodic`` or ``pinned``. The point array is not checked here.
    """
    if wrap == "pinned":
        if curve_type != "cubic" or basis not in ("bspline", "catmullRom"):
            raise ValueError("pinned wrap requires a cubic bspline or catmullRom basis")
    elif wrap not in _CURVE_MIN:
        raise ValueError("wrap must be 'nonperiodic', 'periodic' or 'pinned'")
    if curve_type not in _CURVE_TYPES:
        raise ValueError("curve_type must be 'linear' or 'cubic'")
    if curve_type == "linear":
        if basis is not None:
            raise ValueError("basis is only valid for cubic curves")
    elif basis is None:
        raise ValueError("cubic curves require a basis")
    elif basis not in _CURVE_VSTEP:
        raise ValueError("basis must be 'bezier', 'bspline', or 'catmullRom'")
    counts = [_int(value, "curve_vertex_counts", 1) for value in _list(curve_vertex_counts, "curve_vertex_counts")]
    if wrap == "pinned":
        if min(counts) < 2:
            raise ValueError("curve vertex count must be >= 2 for pinned cubic curves")
        return [count - 1 for count in counts]
    if curve_type == "linear":
        minimum = _CURVE_MIN[wrap]
        for count in counts:
            if count < minimum:
                raise ValueError(f"curve vertex count must be >= {minimum} for {wrap} linear curves")
        if wrap == "nonperiodic":
            return [count - 1 for count in counts]
        return list(counts)
    vstep = _CURVE_VSTEP[basis]
    overlap = 4 - vstep if wrap == "nonperiodic" else 0
    for count in counts:
        if count < 4 or (count - overlap) % vstep:
            raise ValueError(f"curve vertex count {count} is not valid for {wrap} cubic {basis} curves")
    return [(count - overlap) // vstep for count in counts]


def varying_sizes(segments: list[int], curve_type: str, wrap: str) -> tuple[int, ...]:
    """The schema shares a periodic seam; OpenUSD 26 counts a separate
    endpoint for each periodic linear strand. Never mix the two layouts.
    """
    total = sum(segments)
    if wrap != "periodic":
        return (total + len(segments),)
    return (total, total + len(segments)) if curve_type == "linear" else (total,)


def _curve_payload(prim: dict[str, Any], times: list[float]) -> dict[str, Any]:
    curve_type = prim.get("curve_type", "linear")
    if curve_type == "linear" and "basis" in prim:
        raise ValueError("basis is only valid for cubic curves")
    basis = prim.get("basis")
    wrap = prim.get("wrap", "nonperiodic")
    counts = prim["curve_vertex_counts"]
    segments = basis_curve_segments(counts, curve_type=curve_type, basis=basis, wrap=wrap)
    points = _points(prim["points"], "points")
    if sum(counts) != len(points):
        raise ValueError("curveVertexCounts do not match points")
    if "widths_interpolation" in prim and "widths" not in prim:
        raise ValueError("widths_interpolation requires widths")
    widths = _widths(prim.get("widths"), len(points), len(counts),
                     interpolation=prim.get("widths_interpolation"),
                     varying=varying_sizes(segments, curve_type, wrap))
    radius = None
    if basis == "catmullRom" and widths and widths[0] == "vertex":
        # Diameters can overshoot, but don't change over time.
        hull = _catmull_hull([[w] for w in widths[1]], counts, segments, wrap, diameters=True)
        radius = max(w[0] for w in hull) / 2

    def bounds(values):
        return _catmull_hull(values, counts, segments, wrap) if basis == "catmullRom" else values

    return {
        "points": points,
        "curve_vertex_counts": counts,
        "curve_type": curve_type,
        "basis": basis,
        "wrap": wrap,
        "widths": widths,
        **_point_motion(prim, points, times, bounds, radius),
    }


def _point_motion(prim, points, times, bounds=None, radius=None):
    def extent(values):
        return _extent(prim, bounds(values) if bounds else values, radius)

    samples = []
    values = _list(prim["point_samples"], "point_samples") if "point_samples" in prim else []
    for index, sample in enumerate(values):
        label = f"point_samples[{index}]"
        _mapping(sample, ("time", "value"), ("time", "value"), label)
        time = _num(sample["time"], f"{label}.time")
        if samples and time <= samples[-1][0]:
            raise ValueError("point_samples times must be unique and increasing")
        value = _points(sample["value"], f"{label}.value")
        if len(value) != len(points):
            raise ValueError("point_samples must have the same point count")
        samples.append((time, value, extent(value)))
        times.append(time)
    return {"point_samples": samples, "extent": extent(points)}


def _catmull_hull(values, counts, segments, wrap, *, diameters=False):
    """Add the inner controls of the equivalent Beziers to bound spline overshoot."""
    bound = list(values)
    offset = 0
    for count, nseg in zip(counts, segments):
        strand = values[offset:offset + count]
        if wrap == "periodic":
            strand.extend(strand[:3])
        elif wrap == "pinned":
            # USD phantom points extrapolate the first and last edges.
            first = [2 * a - b for a, b in zip(strand[0], strand[1])]
            last = [2 * a - b for a, b in zip(strand[-1], strand[-2])]
            strand = [first, *strand, last]
        for segment in range(nseg):
            p0, p1, p2, p3 = strand[segment:segment + 4]
            bound.append([b + (c - a) / 6 for a, b, c in zip(p0, p1, p2)])
            bound.append([c - (d - b) / 6 for b, c, d in zip(p1, p2, p3)])
            if diameters:
                _check_diameter(p1[0], bound[-2][0], bound[-1][0], p2[0])
        offset += count
    return bound


def _check_diameter(a, b, c, d):
    """Negative inner Bezier controls need not imply a negative width. Test extrema."""
    if min(b, c) >= 0:
        return
    # Derivative / 3 = A t² + 2 B t + C. Endpoints were checked by _widths.
    A, B, C = d - 3*c + 3*b - a, a - 2*b + c, b - a
    disc = B*B - A*C
    if disc <= 0:
        return
    q = -B - math.copysign(math.sqrt(disc), B)
    for t in (q / A if A else 0, C / q):
        if 0 < t < 1:
            u = 1 - t
            if a*u**3 + 3*b*u*u*t + 3*c*u*t*t + d*t**3 < 0:
                raise ValueError("Catmull-Rom widths interpolate to a negative diameter")


def _widths(values: Any, n_points: int, n_curves: int | None, *,
            interpolation: str | None = None, varying: tuple[int, ...] = ()) -> tuple[str, list[float]] | None:
    if values is None:
        return None
    widths = [_num(value, "widths") for value in _list(values, "widths")]
    if any(width < 0 for width in widths):
        raise ValueError("widths must be >= 0")
    if interpolation is not None:
        expected = {"constant": (1,), "uniform": (n_curves,), "vertex": (n_points,), "varying": varying}
        if len(widths) not in expected.get(interpolation, ()):
            raise ValueError(f"widths length must match {interpolation} interpolation")
        return (interpolation, widths)
    if len(widths) == n_points:
        return ("vertex", widths)
    if len(widths) == 1:
        return ("constant", widths)
    if n_curves is not None and len(widths) == n_curves:
        return ("uniform", widths)
    raise ValueError("widths length must be 1, the point count, or the curve count")


def _camera_payload(prim: dict[str, Any]) -> dict[str, Any]:
    data = {
        "focal_length": _optional_positive(prim, "focal_length"),
        "horizontal_aperture": _optional_positive(prim, "horizontal_aperture"),
        "vertical_aperture": _optional_positive(prim, "vertical_aperture"),
        "projection": prim.get("projection"),
        "focus_distance": _optional_positive(prim, "focus_distance"),
        "f_stop": _optional_positive(prim, "f_stop"),
        "clipping_range": None,
    }
    if "clipping_range" in prim:
        near, far = _vec(prim["clipping_range"], 2, "clipping_range")
        if near <= 0 or far <= near:
            raise ValueError("clipping_range must be two numbers with 0 < near < far")
        data["clipping_range"] = [near, far]
    return data


def _light_payload(kind: str, prim: dict[str, Any]) -> dict[str, Any]:
    radius = None
    if "radius" in prim:
        radius = _positive(prim["radius"], "radius") if kind in ("DiskLight", "CylinderLight") else _nonnegative(prim["radius"], "radius")
    data = {
        "color": _vec(prim["color"], 3, "color") if "color" in prim else None,
        "intensity": _num(prim["intensity"], "intensity") if "intensity" in prim else None,
        "radius": radius,
        "length": _positive(prim["length"], "length") if "length" in prim else None,
        "treat_as_line": _optional_bool(prim, "treat_as_line"),
        "exposure": _num(prim["exposure"], "exposure") if "exposure" in prim else None,
        "angle": _nonnegative(prim["angle"], "angle") if "angle" in prim else None,
        "width": _positive(prim["width"], "width") if "width" in prim else None,
        "height": _positive(prim["height"], "height") if "height" in prim else None,
        "normalize": _optional_bool(prim, "normalize"),
        "enable_color_temperature": _optional_bool(prim, "enable_color_temperature"),
        "color_temperature": _kelvin(prim["color_temperature"]) if "color_temperature" in prim else None,
        "texture_file": _optional_str(prim, "texture_file"),
        "texture_format": _choice(prim["texture_format"], _DOME_FORMATS, "texture_format") if "texture_format" in prim else None,
        "guide_radius": _optional_positive(prim, "guide_radius"),
        "pole_axis": _choice(prim["pole_axis"], _DOME_POLES, "pole_axis") if "pole_axis" in prim else None,
    }
    if kind in ("RectLight", "DiskLight", "CylinderLight"):
        data["extent"] = _light_extent(kind, data, prim)
    return data


def _light_extent(kind: str, data: dict[str, Any], prim: dict[str, Any]) -> list[list[float]]:
    # Area lights lie in the local XY plane and emit along -Z; CylinderLight
    # lies along local X. Transforms stay on xform ops and do not enlarge extent.
    if kind == "RectLight":
        half_width = data["width"] / 2
        half_height = data["height"] / 2
        lower = [-half_width, -half_height, 0.0]
        upper = [half_width, half_height, 0.0]
    elif kind == "CylinderLight":
        half_length = data["length"] / 2
        radius = data["radius"]
        lower = [-half_length, -radius, -radius]
        upper = [half_length, radius, radius]
    else:
        radius = data["radius"]
        lower = [-radius, -radius, 0.0]
        upper = [radius, radius, 0.0]
    if "extent" not in prim:
        return [lower, upper]
    if len(_list(prim["extent"], "extent")) != 2:
        raise ValueError("extent must be two points")
    low, high = (_vec(corner, 3, "extent") for corner in prim["extent"])
    if any(low[index] > lower[index] or high[index] < upper[index] for index in range(3)):
        raise ValueError("extent must enclose the light")
    return [low, high]


def _kelvin(value: Any) -> float:
    number = _num(value, "color_temperature")
    if number < 1000 or number > 10000:
        raise ValueError("color_temperature must be from 1000 to 10000")
    return number


def _primvars(values: Any, faces: int, points: int, corners: int) -> list[dict[str, Any]]:
    if values is None:
        return []
    primvars = []
    names: set[str] = set()
    for index, primvar in enumerate(_list(values, "primvars")):
        label = f"primvars[{index}]"
        _mapping(primvar, ("name", "type", "interpolation", "values", "indices"), ("name", "type", "interpolation", "values"), label)
        name = _ident(primvar["name"], f"{label}.name")
        if name == "normals":
            raise ValueError("use normals for mesh normals")
        if name in names:
            raise ValueError(f"duplicate primvar {name}")
        names.add(name)
        type_name = _choice(primvar["type"], tuple(_PRIMVAR_DIM), f"{label}.type")
        interpolation = _choice(primvar["interpolation"], _INTERP, f"{label}.interpolation")
        expected = _mesh_elements(interpolation, faces, points, corners)
        items = _series(primvar["values"], _PRIMVAR_DIM[type_name], f"{label}.values")
        indices = None
        if "indices" in primvar:
            indices = [_int(value, f"{label}.indices", 0) for value in _list(primvar["indices"], f"{label}.indices")]
            if len(indices) != expected:
                raise ValueError(f"primvar {name} has {len(indices)} indices, expected {expected}")
            if any(item >= len(items) for item in indices):
                raise ValueError("primvar index out of range")
        elif len(items) != expected:
            raise ValueError(f"primvar {name} has {len(items)} values, expected {expected}")
        primvars.append(
            {"name": name, "type": type_name, "interpolation": interpolation, "values": items, "indices": indices}
        )
    return primvars


def _xform_ops(values: Any, times: list[float]) -> list[dict[str, Any]]:
    if values is None:
        return []
    ops = []
    names: set[str] = set()
    for index, op in enumerate(_list(values, "xform_ops")):
        label = f"xform_ops[{index}]"
        _mapping(op, ("op", "suffix", "precision", "value", "time_samples"), ("op",), label)
        if "value" not in op and "time_samples" not in op:
            raise ValueError(f"{label} needs value or time_samples")
        kind = _choice(op["op"], tuple(_OPS), f"{label}.op")
        _adder, width, default_precision = _OPS[kind]
        precision = _choice(op.get("precision", default_precision), ("double", "float"), f"{label}.precision")
        if kind == "transform" and precision != "double":
            raise ValueError("transform precision must be double")
        suffix = ""
        if "suffix" in op:
            suffix = _ident(op["suffix"], f"{label}.suffix")
        name = f"xformOp:{kind}" + (f":{suffix}" if suffix else "")
        if name in names:
            raise ValueError(f"duplicate xform op {name}")
        names.add(name)
        type_name = _op_type(kind, precision, width)
        value = None if "value" not in op else _op_value(op["value"], width, f"{label}.value")
        samples = _time_samples(op.get("time_samples"), lambda item: _op_value(item, width, label), label, times)
        ops.append(
            {
                "op": kind,
                "name": name,
                "suffix": suffix,
                "adder": _adder,
                "precision": precision,
                "type_name": type_name,
                "value": value,
                "samples": samples,
            }
        )
    return ops


def _op_type(kind: str, precision: str, width: int) -> str:
    if kind == "orient":
        return "quatf" if precision == "float" else "quatd"
    if kind == "transform":
        return "matrix4d"
    if width == 1:
        return precision
    return f"{precision}{width}"


def _op_value(value: Any, width: int, label: str) -> Any:
    if width == 1:
        return _num(value, label)
    if width == 16:
        return _matrix(value, label)
    return _vec(value, width, label)


def _relationships(values: Any) -> list[dict[str, Any]]:
    if values is None:
        return []
    relationships = []
    names: set[str] = set()
    for index, rel in enumerate(_list(values, "relationships")):
        label = f"relationships[{index}]"
        _mapping(rel, ("name", "targets", "custom"), ("name", "targets"), label)
        name = _prop_name(rel["name"], f"{label}.name")
        if name in names:
            raise ValueError(f"duplicate relationship {name}")
        names.add(name)
        targets = [_prim_path(target, f"{label}.targets") for target in _list(rel["targets"], f"{label}.targets")]
        custom = True if "custom" not in rel else rel["custom"]
        if not isinstance(custom, bool):
            raise ValueError(f"{label}.custom must be a boolean")
        relationships.append({"name": name, "targets": targets, "custom": custom})
    return relationships


def _attributes(values: Any, times: list[float]) -> list[dict[str, Any]]:
    if values is None:
        return []
    attributes = []
    names: set[str] = set()
    allowed = set(_ATTR_DIM) | set(_ATTR_ARRAYS)
    for index, attr in enumerate(_list(values, "attributes")):
        label = f"attributes[{index}]"
        _mapping(attr, ("name", "type", "value", "custom", "variability", "time_samples"), ("name", "type"), label)
        if "value" not in attr and "time_samples" not in attr:
            raise ValueError(f"{label} needs value or time_samples")
        name = _prop_name(attr["name"], f"{label}.name")
        if name.startswith("xformOp") or name.startswith("primvars:"):
            raise ValueError(f"attribute {name} must be authored with xform_ops or primvars")
        if name in names:
            raise ValueError(f"duplicate attribute {name}")
        names.add(name)
        type_name = _choice(attr["type"], tuple(sorted(allowed)), f"{label}.type")
        variability = _choice(attr.get("variability", "varying"), ("varying", "uniform"), f"{label}.variability")
        custom = True if "custom" not in attr else attr["custom"]
        if not isinstance(custom, bool):
            raise ValueError(f"{label}.custom must be a boolean")
        value = None if "value" not in attr else _attr_value(attr["value"], type_name, f"{label}.value")
        if variability == "uniform" and "time_samples" in attr:
            raise ValueError(f"uniform attribute {name} cannot have time samples")
        samples = _time_samples(attr.get("time_samples"), lambda item: _attr_value(item, type_name, label), label, times)
        attributes.append(
            {
                "name": name,
                "type": type_name,
                "custom": custom,
                "variability": variability,
                "value": value,
                "samples": samples,
            }
        )
    return attributes


def _attr_value(value: Any, type_name: str, label: str) -> Any:
    array = type_name.endswith("[]")
    base = type_name[:-2] if array else type_name
    if array:
        items = _list(value, label)
        if base in ("string", "token"):
            return [_text(item, label) for item in items]
        if base == "int":
            return [_int(item, label) for item in items]
        if base in ("float", "double"):
            return [_num(item, label) for item in items]
        return [_vec(item, _ATTR_DIM[base], label) for item in items]
    if base == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{label} must be a boolean")
        return value
    if base == "int":
        return _int(value, label)
    if base in ("string", "token"):
        if not isinstance(value, str):
            raise ValueError(f"{label} must be a string")
        return value
    if base in ("float", "double"):
        return _num(value, label)
    return _vec(value, _ATTR_DIM[base], label)


def _time_samples(values: Any, convert: Any, label: str, times: list[float]) -> list[tuple[float, Any]]:
    if values is None:
        return []
    samples = []
    seen: set[float] = set()
    for index, sample in enumerate(_list(values, f"{label}.time_samples")):
        item = f"{label}.time_samples[{index}]"
        _mapping(sample, ("time", "value"), ("time", "value"), item)
        time = _num(sample["time"], f"{item}.time")
        if time in seen:
            raise ValueError(f"duplicate time {time} on {label}")
        seen.add(time)
        samples.append((time, convert(sample["value"])))
    samples.sort(key=lambda pair: pair[0])
    times.extend(time for time, _value in samples)
    return samples


def _author_stage(stage: Any, spec: dict[str, Any], lux: Any) -> None:
    _Gf, Sdf, _Usd, UsdGeom, _Vt = _pxr()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y if spec["up_axis"] == "Y" else UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, spec["meters_per_unit"])
    stage.SetTimeCodesPerSecond(spec["time_codes_per_second"])
    stage.SetFramesPerSecond(spec["fps"])
    if spec["start_time_code"] is not None:
        stage.SetStartTimeCode(spec["start_time_code"])
        stage.SetEndTimeCode(spec["end_time_code"])
    defined: dict[str, Any] = {}
    for item in spec["_prims"]:
        prim = _define_prim(stage, item, lux)
        defined[item["path"]] = prim
    _geom_lux.finalize(stage, spec["_prims"])
    for item in spec["_prims"]:
        prim = defined[item["path"]]
        for target in item["inherits"]:
            if not prim.GetInherits().AddInherit(Sdf.Path(target)):
                raise ValueError(f"Failed to author inherit {target} on {item['path']}")
        for target in item["specializes"]:
            if not prim.GetSpecializes().AddSpecialize(Sdf.Path(target)):
                raise ValueError(f"Failed to author specialize {target} on {item['path']}")
    if stage.GetCompositionErrors():
        raise ValueError("USD composition error while authoring inherits/specializes")
    for item in spec["_prims"]:
        prim = defined[item["path"]]
        _author_meta(prim, item)
        raw_xform = item["type"] in _LIGHTS and lux is None
        _author_xform(prim, item["xform_ops"], raw_xform)
        # Custom properties must not replace validated topology, op order,
        # widths or other schema attributes through the generic path.
        for prop in (*item["relationships"], *item["attributes"]):
            if prop["name"].startswith(("primvars:", "inputs:", "xformOp:")) or (
                "targets" in prop and prim.HasProperty(prop["name"])
            ):
                raise ValueError(f"Property {prop['name']} conflicts with a schema field on {item['path']}")
        if {r["name"] for r in item["relationships"]} & {a["name"] for a in item["attributes"]}:
            raise ValueError("A relationship and attribute cannot share the same name")
        _author_relationships(prim, item["relationships"])
        allow_overrides = item["type"] in _ARCS or bool(item["inherits"]) or bool(item["specializes"])
        _author_attributes(prim, item["attributes"], allow_overrides=allow_overrides)
    default = defined[spec["default_prim"]]
    stage.SetDefaultPrim(default)


def _define_prim(stage: Any, item: dict[str, Any], lux: Any) -> Any:
    kind = item["type"]
    path = item["path"]
    data = item["data"]
    if kind == "Class":
        prim = stage.CreateClassPrim(path)
    elif kind in _ARCS:
        # Leave the spec untyped so the target's actual schema wins.
        prim = stage.DefinePrim(path)
        sdf = _pxr()[1]
        offset = sdf.LayerOffset(data["offset"], data["scale"])
        add = prim.GetReferences().AddReference if kind == "Reference" else prim.GetPayloads().AddPayload
        target = sdf.Path(data["target_prim"]) if data["target_prim"] else sdf.Path.emptyPath
        if not add(data["asset_path"], target, offset) or stage.GetCompositionErrors():
            raise ValueError(f"Failed to compose {kind} at {path}")
    elif kind == "Xform":
        prim = _pxr()[3].Xform.Define(stage, path).GetPrim()
    elif kind in _SHAPES:
        prim = _define_shape(stage, path, kind, data)
    elif kind == "Mesh":
        prim = _define_mesh(stage, path, data)
    elif kind == "Points":
        prim = _define_points(stage, path, data)
    elif kind == "BasisCurves":
        prim = _define_curves(stage, path, data)
    elif kind == "Camera":
        prim = _define_camera(stage, path, data)
    elif kind in _geom_lux.PRIM_TYPES:
        prim = _geom_lux.define_prim(stage, path, kind, data)
    elif kind in _domains.PRIM_TYPES:
        prim = _domains.define_prim(stage, path, kind, data)
    else:
        prim = _define_light(stage, path, kind, data, lux)
    if not prim or not prim.IsValid():
        raise RuntimeError(f"failed to define {path}")
    _geom_lux.apply_schemas(prim, data)
    if item.get("domain"):
        _domains.apply_domain(prim, item["domain"])
    return prim


def _shape_extent(prim: Any, time: Any) -> Any:
    _Gf, _Sdf, _Usd, UsdGeom, _Vt = _pxr()
    extent = UsdGeom.Boundable.ComputeExtentFromPlugins(UsdGeom.Boundable(prim), time)
    if extent is None or len(extent) != 2:
        raise ValueError(f"Failed to compute shape extent on {prim.GetPath()} at {time}")
    if not prim.GetAttribute("extent").Set(extent, time):
        raise RuntimeError(f"Failed to write extent on {prim.GetPath()} at {time}")
    return extent


def _define_shape(stage: Any, path: str, kind: str, data: dict[str, Any]) -> Any:
    _Gf, _Sdf, Usd, UsdGeom, _Vt = _pxr()
    schema = getattr(UsdGeom, kind, None)
    prim = schema.Define(stage, path).GetPrim() if schema is not None else stage.DefinePrim(path, kind)
    if data["axis"] is not None:
        prim.GetAttribute("axis").Set(data["axis"])
    for usd_attr, value in data["defaults"].items():
        prim.GetAttribute(usd_attr).Set(value)
    for time, values in data["dimension_samples"]:
        code = Usd.TimeCode(time)
        for usd_attr, value in values.items():
            prim.GetAttribute(usd_attr).Set(value, code)
    times = [Usd.TimeCode.Default(), *(Usd.TimeCode(time) for time, _values in data["dimension_samples"])]
    if data["extent"] is None:
        for code in times:
            _shape_extent(prim, code)
    else:
        low, high = data["extent"]
        for code in times:
            computed = UsdGeom.Boundable.ComputeExtentFromPlugins(UsdGeom.Boundable(prim), code)
            if computed is None or len(computed) != 2:
                raise ValueError(f"Failed to compute shape extent on {path} at {code}")
            if any(low[i] > float(computed[0][i]) + 1e-6 or high[i] < float(computed[1][i]) - 1e-6 for i in range(3)):
                raise ValueError("extent must enclose the shape")
        prim.GetAttribute("extent").Set(_vec3f_array(data["extent"]))
    return prim


def _define_mesh(stage: Any, path: str, data: dict[str, Any]) -> Any:
    _Gf, _Sdf, _Usd, UsdGeom, Vt = _pxr()
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(_vec3f_array(data["points"]))
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray(data["face_vertex_counts"]))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(data["face_vertex_indices"]))
    mesh.CreateExtentAttr(_vec3f_array(data["extent"]))
    _author_point_motion(mesh, data)
    if data["orientation"]:
        mesh.CreateOrientationAttr(getattr(UsdGeom.Tokens, data["orientation"]))
    if data["subdivision_scheme"]:
        mesh.CreateSubdivisionSchemeAttr(getattr(UsdGeom.Tokens, data["subdivision_scheme"]))
    if data["double_sided"] is not None:
        mesh.CreateDoubleSidedAttr(data["double_sided"])
    if data["normals"] is not None:
        mesh.CreateNormalsAttr(_vec3f_array(data["normals"]))
        mesh.SetNormalsInterpolation(getattr(UsdGeom.Tokens, data["normals_interpolation"]))
    api = UsdGeom.PrimvarsAPI(mesh.GetPrim())
    for primvar in data["primvars"]:
        authored = api.CreatePrimvar(
            primvar["name"], _sdf_type(primvar["type"] + "[]"), getattr(UsdGeom.Tokens, primvar["interpolation"])
        )
        authored.Set(_pack_array(primvar["type"], primvar["values"]))
        if primvar["indices"] is not None:
            authored.SetIndices(Vt.IntArray(primvar["indices"]))
    if data["subsets"]:
        from pxr import UsdShade
        binding = UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
        for subset in data["subsets"]:
            created = binding.CreateMaterialBindSubset(subset["name"], Vt.IntArray(subset["indices"]))
            if not created:
                raise RuntimeError(f"failed to define subset {subset['name']} on {path}")
        family = getattr(UsdGeom.Tokens, data["subset_family_type"])
        if not UsdGeom.Subset.SetFamilyType(mesh, UsdShade.Tokens.materialBind, family):
            raise RuntimeError(f"failed to set materialBind family on {path}")
        ok, reason = UsdGeom.Subset.ValidateFamily(mesh, UsdGeom.Tokens.face, UsdShade.Tokens.materialBind)
        if not ok:
            raise ValueError(reason or f"invalid face subsets on {path}")
    return mesh.GetPrim()


def _define_points(stage: Any, path: str, data: dict[str, Any]) -> Any:
    _Gf, _Sdf, _Usd, UsdGeom, Vt = _pxr()
    points = UsdGeom.Points.Define(stage, path)
    points.CreatePointsAttr(_vec3f_array(data["points"]))
    points.CreateExtentAttr(_vec3f_array(data["extent"]))
    _author_point_motion(points, data)
    _author_widths(points, data["widths"])
    if data["ids"] is not None:
        points.CreateIdsAttr(Vt.Int64Array(data["ids"]))
    return points.GetPrim()


def _define_curves(stage: Any, path: str, data: dict[str, Any]) -> Any:
    _Gf, _Sdf, _Usd, UsdGeom, Vt = _pxr()
    curves = UsdGeom.BasisCurves.Define(stage, path)
    curves.CreatePointsAttr(_vec3f_array(data["points"]))
    curves.CreateCurveVertexCountsAttr(Vt.IntArray(data["curve_vertex_counts"]))
    curves.CreateTypeAttr(data["curve_type"])
    if data["basis"] is not None:
        curves.CreateBasisAttr(data["basis"])
    curves.CreateWrapAttr(getattr(UsdGeom.Tokens, data["wrap"]))
    curves.CreateExtentAttr(_vec3f_array(data["extent"]))
    _author_point_motion(curves, data)
    _author_widths(curves, data["widths"])
    return curves.GetPrim()


def _define_camera(stage: Any, path: str, data: dict[str, Any]) -> Any:
    Gf, _Sdf, _Usd, UsdGeom, _Vt = _pxr()
    camera = UsdGeom.Camera.Define(stage, path)
    for key, method in (
        ("focal_length", "CreateFocalLengthAttr"),
        ("horizontal_aperture", "CreateHorizontalApertureAttr"),
        ("vertical_aperture", "CreateVerticalApertureAttr"),
        ("focus_distance", "CreateFocusDistanceAttr"),
        ("f_stop", "CreateFStopAttr"),
    ):
        if data[key] is not None:
            getattr(camera, method)(data[key])
    if data["clipping_range"] is not None:
        camera.CreateClippingRangeAttr(Gf.Vec2f(*data["clipping_range"]))
    if data["projection"]:
        camera.CreateProjectionAttr(getattr(UsdGeom.Tokens, data["projection"]))
    return camera.GetPrim()


def _define_light(stage: Any, path: str, kind: str, data: dict[str, Any], lux: Any) -> Any:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    if lux is not None:
        light = getattr(lux, kind).Define(stage, path)
        _author_radiometry(light, data)
        if kind == "SphereLight":
            if data["radius"] is not None:
                light.CreateRadiusAttr(data["radius"])
        elif kind == "DistantLight":
            if data["angle"] is not None:
                light.CreateAngleAttr(data["angle"])
        elif kind == "RectLight":
            light.CreateWidthAttr(data["width"])
            light.CreateHeightAttr(data["height"])
            light.CreateExtentAttr(_vec3f_array(data["extent"]))
        elif kind == "DiskLight":
            light.CreateRadiusAttr(data["radius"])
            light.CreateExtentAttr(_vec3f_array(data["extent"]))
        elif kind == "CylinderLight":
            light.CreateLengthAttr(data["length"])
            light.CreateRadiusAttr(data["radius"])
            if data["treat_as_line"] is not None:
                light.CreateTreatAsLineAttr(data["treat_as_line"])
            light.CreateExtentAttr(_vec3f_array(data["extent"]))
        elif kind in ("DomeLight", "DomeLight_1"):
            if data["texture_file"] is not None:
                light.CreateTextureFileAttr(Sdf.AssetPath(data["texture_file"]))
            if data["texture_format"] is not None:
                light.CreateTextureFormatAttr(data["texture_format"])
            if data["guide_radius"] is not None:
                light.CreateGuideRadiusAttr(data["guide_radius"])
            if kind == "DomeLight_1" and data["pole_axis"] is not None:
                light.CreatePoleAxisAttr(data["pole_axis"])
        return light.GetPrim()
    prim = stage.DefinePrim(path, kind)
    _put_attr(prim, "inputs:color", "color3f", data.get("color"), custom=False)
    _put_attr(prim, "inputs:intensity", "float", data.get("intensity"), custom=False)
    _put_attr(prim, "inputs:radius", "float", data.get("radius"), custom=False)
    _put_attr(prim, "inputs:length", "float", data.get("length"), custom=False)
    _put_attr(prim, "treatAsLine", "bool", data.get("treat_as_line"), custom=False)
    _put_attr(prim, "inputs:exposure", "float", data.get("exposure"), custom=False)
    _put_attr(prim, "inputs:angle", "float", data.get("angle"), custom=False)
    _put_attr(prim, "inputs:width", "float", data.get("width"), custom=False)
    _put_attr(prim, "inputs:height", "float", data.get("height"), custom=False)
    _put_attr(prim, "inputs:normalize", "bool", data.get("normalize"), custom=False)
    _put_attr(prim, "inputs:enableColorTemperature", "bool", data.get("enable_color_temperature"), custom=False)
    _put_attr(prim, "inputs:colorTemperature", "float", data.get("color_temperature"), custom=False)
    _put_attr(prim, "inputs:texture:file", "asset", data.get("texture_file"), custom=False)
    _put_attr(prim, "inputs:texture:format", "token", data.get("texture_format"), custom=False)
    _put_attr(prim, "guideRadius", "float", data.get("guide_radius"), custom=False)
    _put_attr(prim, "poleAxis", "token", data.get("pole_axis"), custom=False)
    _put_attr(prim, "extent", "float3[]", data.get("extent"), custom=False)
    return prim


def _author_radiometry(light: Any, data: dict[str, Any]) -> None:
    if data["intensity"] is not None:
        light.CreateIntensityAttr(data["intensity"])
    if data["color"] is not None:
        light.CreateColorAttr(_pack("color3f", data["color"]))
    if data.get("exposure") is not None:
        light.CreateExposureAttr(data["exposure"])
    if data.get("normalize") is not None:
        light.CreateNormalizeAttr(data["normalize"])
    if data.get("enable_color_temperature") is not None:
        light.CreateEnableColorTemperatureAttr(data["enable_color_temperature"])
    if data.get("color_temperature") is not None:
        light.CreateColorTemperatureAttr(data["color_temperature"])


def _author_point_motion(schema: Any, data: dict[str, Any]) -> None:
    if not data["point_samples"]:
        return
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    points = schema.GetPointsAttr()
    extent = schema.GetExtentAttr()
    for time, sample, box in data["point_samples"]:
        points.Set(_vec3f_array(sample), Usd.TimeCode(time))
        extent.Set(_vec3f_array(box), Usd.TimeCode(time))


def _author_widths(schema: Any, widths: tuple[str, list[float]] | None) -> None:
    if widths is None:
        return
    _Gf, _Sdf, _Usd, UsdGeom, Vt = _pxr()
    interpolation, values = widths
    schema.CreateWidthsAttr(Vt.FloatArray(values))
    schema.SetWidthsInterpolation(getattr(UsdGeom.Tokens, interpolation))


def _author_meta(prim: Any, item: dict[str, Any]) -> None:
    _Gf, _Sdf, _Usd, UsdGeom, _Vt = _pxr()
    if item["documentation"] is not None:
        prim.SetDocumentation(item["documentation"])
    if item["kind"] is not None:
        prim.SetMetadata("kind", item["kind"])
    if item["active"] is False:
        prim.SetActive(False)
    if not item["purpose"] and not item["visibility"]:
        return
    imageable = UsdGeom.Imageable(prim)
    if imageable:
        if item["purpose"]:
            imageable.CreatePurposeAttr(item["purpose"])
        if item["visibility"]:
            imageable.CreateVisibilityAttr(item["visibility"])
        return
    _put_attr(prim, "purpose", "token", item["purpose"], custom=False)
    _put_attr(prim, "visibility", "token", item["visibility"], custom=False)


def _author_xform(prim: Any, ops: list[dict[str, Any]], raw: bool) -> None:
    if not ops:
        return
    _Gf, _Sdf, _Usd, UsdGeom, _Vt = _pxr()
    if not raw and prim.IsA(UsdGeom.Xformable):
        xformable = UsdGeom.Xformable(prim)
        for op in ops:
            precision = (
                UsdGeom.XformOp.PrecisionDouble if op["precision"] == "double" else UsdGeom.XformOp.PrecisionFloat
            )
            created = getattr(xformable, op["adder"])(precision, op["suffix"])
            if not created:
                raise RuntimeError(f"failed to add {op['name']} on {prim.GetPath()}")
            _write_values(created.GetAttr(), op["type_name"], op["value"], op["samples"])
        return
    _Gf, _Sdf, _Usd, _UsdGeom, Vt = _pxr()
    for op in ops:
        attr = prim.CreateAttribute(op["name"], _sdf_type(op["type_name"]), False)
        _write_values(attr, op["type_name"], op["value"], op["samples"])
    order = prim.CreateAttribute("xformOpOrder", _sdf_type("token[]"), False)
    order.Set(Vt.TokenArray([op["name"] for op in ops]))


def _author_relationships(prim: Any, relationships: list[dict[str, Any]]) -> None:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    for rel in relationships:
        authored = prim.CreateRelationship(rel["name"], rel["custom"])
        authored.SetTargets([Sdf.Path(target) for target in rel["targets"]])


def _author_attributes(prim: Any, attributes: list[dict[str, Any]], *, allow_overrides: bool) -> None:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    for attr in attributes:
        variability = Sdf.VariabilityUniform if attr["variability"] == "uniform" else Sdf.VariabilityVarying
        value_type = _sdf_type(attr["type"])
        if prim.HasProperty(attr["name"]):
            current = prim.GetAttribute(attr["name"])
            if not (allow_overrides and current and attr["custom"] and current.IsCustom()
                    and current.GetTypeName() == value_type and current.GetVariability() == variability):
                raise ValueError(f"Property {attr['name']} conflicts with a schema field on {prim.GetPath()}")
        authored = prim.CreateAttribute(attr["name"], value_type, attr["custom"], variability)
        _write_values(authored, attr["type"], attr["value"], attr["samples"])


def _put_attr(prim: Any, name: str, type_name: str, value: Any, *, custom: bool) -> None:
    if value is None:
        return
    attr = prim.CreateAttribute(name, _sdf_type(type_name), custom)
    attr.Set(_pack_any(type_name, value))


def _write_values(attr: Any, type_name: str, value: Any, samples: list[tuple[float, Any]]) -> None:
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    if value is not None:
        attr.Set(_pack_any(type_name, value))
    for time, sample in samples:
        attr.Set(_pack_any(type_name, sample), Usd.TimeCode(time))


def _sdf_type(type_name: str) -> Any:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    array = type_name.endswith("[]")
    base = type_name[:-2] if array else type_name
    sdf_name = base[0].upper() + base[1:] + ("Array" if array else "")
    found = getattr(Sdf.ValueTypeNames, sdf_name, None)
    if found is None:
        raise ValueError(f"unsupported USD type {type_name}")
    return found


def _pack_any(type_name: str, value: Any) -> Any:
    if type_name.endswith("[]"):
        return _pack_array(type_name[:-2], value)
    return _pack(type_name, value)


def _pack(type_name: str, value: Any) -> Any:
    Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    if type_name in ("float", "double"):
        return float(value)
    if type_name == "int":
        return int(value)
    if type_name == "asset":
        return Sdf.AssetPath(value)
    if type_name in ("string", "token", "bool"):
        return value
    if type_name in ("float2", "texCoord2f"):
        return Gf.Vec2f(*value)
    if type_name in ("float3", "color3f", "point3f", "normal3f"):
        return Gf.Vec3f(*value)
    if type_name == "double3":
        return Gf.Vec3d(*value)
    if type_name == "quatf":
        return Gf.Quatf(value[0], Gf.Vec3f(value[1], value[2], value[3]))
    if type_name == "quatd":
        return Gf.Quatd(value[0], Gf.Vec3d(value[1], value[2], value[3]))
    if type_name == "matrix4d":
        return Gf.Matrix4d(*value)
    raise ValueError(f"unsupported USD type {type_name}")


def _pack_array(type_name: str, values: list[Any]) -> Any:
    Gf, _Sdf, _Usd, _UsdGeom, Vt = _pxr()
    if type_name == "float":
        return Vt.FloatArray([float(value) for value in values])
    if type_name == "double":
        return Vt.DoubleArray([float(value) for value in values])
    if type_name == "int":
        return Vt.IntArray([int(value) for value in values])
    if type_name == "token":
        return Vt.TokenArray(list(values))
    if type_name in ("float2", "texCoord2f"):
        return Vt.Vec2fArray([Gf.Vec2f(*value) for value in values])
    if type_name in ("float3", "color3f", "point3f", "normal3f"):
        return Vt.Vec3fArray([Gf.Vec3f(*value) for value in values])
    if type_name == "double3":
        return Vt.Vec3dArray([Gf.Vec3d(*value) for value in values])
    raise ValueError(f"unsupported USD array type {type_name}")


def _vec3f_array(points: list[list[float]]) -> Any:
    Gf, _Sdf, _Usd, _UsdGeom, Vt = _pxr()
    return Vt.Vec3fArray([Gf.Vec3f(*point) for point in points])


def _output_path(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("output_path must be a non-empty path")
    if not value.endswith((".usda", ".usdc")):
        raise ValueError("output_path must end with .usda or .usdc")
    path = os.path.abspath(value)
    if os.path.lexists(path):
        raise ValueError(f"output_path already exists: {path}")
    parent = os.path.dirname(path)
    if not os.path.isdir(parent):
        raise ValueError(f"parent directory does not exist: {parent}")
    return path


def _extent(prim: dict[str, Any], points: list[list[float]], radius: float | None = None) -> list[list[float]]:
    # Widths are diameters. A global radius is conservative for vertex,
    # constant and per-curve interpolation, including linear segments.
    if radius is None:
        radius = max(prim.get("widths", [0])) / 2
    lower = [min(axis) - radius for axis in zip(*points)]
    upper = [max(axis) + radius for axis in zip(*points)]
    if "extent" not in prim:
        return [lower, upper]
    if len(_list(prim["extent"], "extent")) != 2:
        raise ValueError("extent must be two points")
    low, high = (_vec(corner, 3, "extent") for corner in prim["extent"])
    if any(low[i] > lower[i] or high[i] < upper[i] for i in range(3)):
        raise ValueError("extent must enclose all points and maximum radius")
    return [low, high]


def _points(values: Any, label: str) -> list[list[float]]:
    return [_vec(value, 3, label) for value in _list(values, label)]


def _series(values: Any, dim: int, label: str) -> list[Any]:
    items = _list(values, label)
    if dim == 0:
        return [_num(item, label) for item in items]
    return [_vec(item, dim, label) for item in items]


def _matrix(value: Any, label: str) -> list[float]:
    if (
        isinstance(value, (list, tuple))
        and len(value) == 4
        and all(isinstance(row, (list, tuple)) and len(row) == 4 for row in value)
    ):
        flat = [item for row in value for item in row]
    elif isinstance(value, (list, tuple)) and len(value) == 16:
        flat = list(value)
    else:
        raise ValueError(f"{label} must be 16 numbers or a 4x4 matrix")
    return [_num(item, label) for item in flat]


def _mapping(value: Any, allowed: tuple[str, ...] | set[str], required: tuple[str, ...], label: str) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    extra = sorted(set(value) - set(allowed))
    if extra:
        raise ValueError(f"unexpected properties {extra} on {label}")
    missing = [key for key in required if key not in value]
    if missing:
        raise ValueError(f"{label} missing {missing}")


def _list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{label} must be a non-empty list")
    return value


def _choice(value: Any, allowed: tuple[str, ...], label: str) -> str:
    if value not in allowed:
        raise ValueError(f"{label} must be one of {list(allowed)}")
    return str(value)


def _optional_bool(prim: dict[str, Any], key: str) -> bool | None:
    if key not in prim:
        return None
    if not isinstance(prim[key], bool):
        raise ValueError(f"{key} must be a boolean")
    return prim[key]


def _optional_str(prim: dict[str, Any], key: str) -> str | None:
    if key not in prim:
        return None
    return _text(prim[key], key)


def _optional_positive(prim: dict[str, Any], key: str) -> float | None:
    if key not in prim:
        return None
    return _positive(prim[key], key)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _prim_path(value: Any, label: str) -> str:
    text = _text(value, label)
    if _PRIM_RE.match(text) is None:
        raise ValueError(f"{label} must be an absolute prim path")
    return text


def _prop_name(value: Any, label: str) -> str:
    text = _text(value, label)
    if _PROP_RE.match(text) is None:
        raise ValueError(f"{label} must be a property name")
    return text


def _ident(value: Any, label: str) -> str:
    text = _text(value, label)
    if _IDENT_RE.match(text) is None:
        raise ValueError(f"{label} must be an identifier")
    return text


def _num(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _positive(value: Any, label: str) -> float:
    number = _num(value, label)
    if number <= 0:
        raise ValueError(f"{label} must be > 0")
    return number


def _nonnegative(value: Any, label: str) -> float:
    number = _num(value, label)
    if number < 0:
        raise ValueError(f"{label} must be >= 0")
    return number


def _int(value: Any, label: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        if "face_vertex_counts" in label or minimum == 3:
            raise ValueError("face has fewer than 3 vertices")
        raise ValueError(f"{label} must be >= {minimum}")
    return value


def _vec(value: Any, width: int, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != width:
        raise ValueError(f"{label} must be {width} numbers")
    return [_num(item, label) for item in value]
