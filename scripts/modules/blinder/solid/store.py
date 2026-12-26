# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""In-session B-Rep solid and sketch store.

Geometry is stored in millimeters. Face and edge indices follow OCCT's
indexed topological map, and each index carries geometric descriptors so a
later tool can select a face or edge without relying on the index alone.
Sketches keep the planar face and wires that later solid features consume.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

MM_TO_M = 0.001


@dataclass
class SolidRecord:
    name: str
    shape: Any
    kind: str
    recipe: dict[str, Any]
    face_tags: dict[int, str] = field(default_factory=dict)
    datums: dict[str, dict[str, Any]] = field(default_factory=dict)
    color: list[float] | None = None
    layer: str | None = None


@dataclass
class SketchRecord:
    name: str
    plane: dict[str, Any]
    face: Any
    outer_wires: list[Any]
    hole_wires: list[Any]
    recipe: dict[str, Any]


_SOLIDS: dict[str, SolidRecord] = {}
_SKETCHES: dict[str, SketchRecord] = {}
_MATES: list[dict[str, Any]] = []


def clear() -> None:
    """Drop every solid, sketch, and mate in this session."""
    _SOLIDS.clear()
    _SKETCHES.clear()
    _MATES.clear()


def _copy_shape(shape: Any) -> Any:
    """Return an independent OCCT handle. Fail closed if the copy cannot be made.

    ``TopoDS_Shape`` is a value-like handle. Returning the original on copy
    failure would alias the live TShape into a snapshot, so a later edit
    would leak into restore. ``BRepBuilderAPI_Copy`` must succeed.
    """
    if shape is None:
        return None
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Copy

    try:
        copier = BRepBuilderAPI_Copy(shape, True)
        copied = copier.Shape()
    except Exception as exc:
        raise ValueError("BRepBuilderAPI_Copy failed to produce an independent shape") from exc
    if copied is None or copied.IsNull():
        raise ValueError("BRepBuilderAPI_Copy failed to produce an independent shape")
    return copied


def _copy_solid(record: SolidRecord) -> SolidRecord:
    return SolidRecord(
        name=record.name,
        shape=_copy_shape(record.shape),
        kind=record.kind,
        recipe=copy.deepcopy(record.recipe),
        face_tags=dict(record.face_tags),
        datums={key: copy.deepcopy(value) for key, value in record.datums.items()},
        color=None if record.color is None else list(record.color),
        layer=record.layer,
    )


def _copy_sketch(record: SketchRecord) -> SketchRecord:
    return SketchRecord(
        name=record.name,
        plane=copy.deepcopy(record.plane),
        face=_copy_shape(record.face),
        outer_wires=[_copy_shape(wire) for wire in record.outer_wires],
        hole_wires=[_copy_shape(wire) for wire in record.hole_wires],
        recipe=copy.deepcopy(record.recipe),
    )


def snapshot() -> dict[str, Any]:
    """Copy solids, sketches, and mates so a later in-place edit cannot leak in.

    ``set_datum``, ``set_face_tag``, and mate mutate the live ``SolidRecord``
    and then ``put`` the same object. The snapshot therefore stores copied
    records, not aliases of the objects currently in ``_SOLIDS``.
    """
    return {
        "solids": {name: _copy_solid(record) for name, record in _SOLIDS.items()},
        "sketches": {name: _copy_sketch(record) for name, record in _SKETCHES.items()},
        "mates": [copy.deepcopy(item) for item in _MATES],
    }


def restore(snap: dict[str, Any]) -> None:
    """Replace the live store with a snapshot from ``snapshot()``."""
    if not isinstance(snap, dict):
        raise ValueError("solid snapshot must be a dict")
    solids = snap.get("solids") or {}
    sketches = snap.get("sketches") or {}
    mates = snap.get("mates") or []
    if not isinstance(solids, dict) or not isinstance(sketches, dict) or not isinstance(mates, list):
        raise ValueError("solid snapshot is missing solids, sketches, or mates")
    _SOLIDS.clear()
    _SKETCHES.clear()
    _MATES.clear()
    for name, record in solids.items():
        copied = _copy_solid(record)
        copied.name = name
        _SOLIDS[name] = copied
    for name, record in sketches.items():
        copied = _copy_sketch(record)
        copied.name = name
        _SKETCHES[name] = copied
    for item in mates:
        _MATES.append(copy.deepcopy(item))


def mates() -> list[dict[str, Any]]:
    return [dict(item) for item in _MATES]


def add_mate(record: dict[str, Any]) -> None:
    _MATES.append(dict(record))


def replace_mates(records: list[dict[str, Any]]) -> None:
    _MATES[:] = [dict(item) for item in records]


def set_datum(name: str, datum_name: str, datum: dict[str, Any]) -> dict[str, Any]:
    record = get(name)
    if not isinstance(datum_name, str) or not datum_name:
        raise ValueError("datum name must be a non-empty string")
    record.datums[datum_name] = dict(datum)
    return record.datums[datum_name]


def names() -> list[str]:
    return sorted(_SOLIDS)


def get(name: str) -> SolidRecord:
    record = _SOLIDS.get(name)
    if record is None:
        known = ", ".join(names()) or "none"
        raise ValueError(f"solid {name!r} is not in the store (have {known})")
    return record


def put(record: SolidRecord) -> SolidRecord:
    _SOLIDS[record.name] = record
    return record


def delete(name: str) -> None:
    get(name)
    del _SOLIDS[name]


def sketch_names() -> list[str]:
    return sorted(_SKETCHES)


def get_sketch(name: str) -> SketchRecord:
    record = _SKETCHES.get(name)
    if record is None:
        known = ", ".join(sketch_names()) or "none"
        raise ValueError(f"sketch {name!r} is not in the store (have {known})")
    return record


def put_sketch(record: SketchRecord) -> SketchRecord:
    _SKETCHES[record.name] = record
    return record


def delete_sketch(name: str) -> None:
    get_sketch(name)
    del _SKETCHES[name]


def set_color(name: str, color: list[float] | tuple[float, float, float]) -> list[float]:
    record = get(name)
    if not isinstance(color, (list, tuple)) or len(color) != 3:
        raise ValueError("color must be [r, g, b] in 0..1")
    rgb = []
    for index, item in enumerate(color):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"color[{index}] must be a number")
        value = float(item)
        if value < 0.0 or value > 1.0:
            raise ValueError("color channels must be in 0..1")
        rgb.append(value)
    record.color = rgb
    return list(rgb)


def set_layer(name: str, layer: str) -> str:
    record = get(name)
    if not isinstance(layer, str) or not layer:
        raise ValueError("layer must be a non-empty string")
    record.layer = layer
    return layer


def set_face_tag(name: str, face_index: int, tag: str) -> None:
    record = get(name)
    faces = indexed_shapes(record.shape, "face")
    if face_index < 0 or face_index >= len(faces):
        raise ValueError(f"face_index {face_index} is outside 0..{len(faces) - 1}")
    if not isinstance(tag, str) or not tag:
        raise ValueError("tag must be a non-empty string")
    record.face_tags[int(face_index)] = tag


def _maps():
    from nanocct.NCollection import (
        NCollection_IndexedDataMap__TopoDS_Shape__NCollection_List__TopoDS_Shape__TopTools_ShapeMapHasher,
        NCollection_IndexedMap__TopoDS_Shape__TopTools_ShapeMapHasher,
    )

    return (
        NCollection_IndexedMap__TopoDS_Shape__TopTools_ShapeMapHasher,
        NCollection_IndexedDataMap__TopoDS_Shape__NCollection_List__TopoDS_Shape__TopTools_ShapeMapHasher,
    )


def indexed_shapes(shape: Any, kind: str) -> list[Any]:
    from nanocct.TopAbs import (
        TopAbs_EDGE,
        TopAbs_FACE,
        TopAbs_SHELL,
        TopAbs_SOLID,
        TopAbs_VERTEX,
        TopAbs_WIRE,
    )
    from nanocct.TopExp import TopExp
    from nanocct.TopoDS import Edge, Face, Shell, Solid, Vertex, Wire

    kinds = {
        "face": (TopAbs_FACE, Face),
        "edge": (TopAbs_EDGE, Edge),
        "wire": (TopAbs_WIRE, Wire),
        "vertex": (TopAbs_VERTEX, Vertex),
        "solid": (TopAbs_SOLID, Solid),
        "shell": (TopAbs_SHELL, Shell),
    }
    enum, caster = kinds[kind]
    Map, _ = _maps()
    mapped = Map()
    TopExp.MapShapes_s(shape, enum, mapped)
    return [caster(mapped.FindKey(index)) for index in range(1, mapped.Extent() + 1)]


def edge_faces(shape: Any) -> list[tuple[Any, list[Any]]]:
    from nanocct.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from nanocct.TopExp import TopExp
    from nanocct.TopoDS import Edge, Face

    _, Data = _maps()
    mapped = Data()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, mapped)
    rows = []
    for index in range(1, mapped.Extent() + 1):
        edge = Edge(mapped.FindKey(index))
        faces = []
        ancestors = mapped.FindFromIndex(index)
        # nanocct list iterators start only after Initialize. Without it More()
        # is false and every edge looks as if it had no adjacent face.
        iterator = ancestors.Iterator()
        iterator.Initialize(ancestors)
        while iterator.More():
            faces.append(Face(iterator.Value()))
            iterator.Next()
        rows.append((edge, faces))
    return rows


def _xyz(point: Any) -> list[float]:
    return [float(point.X()), float(point.Y()), float(point.Z())]


def _surface_name(face: Any) -> str:
    from nanocct.BRepAdaptor import BRepAdaptor_Surface
    from nanocct.GeomAbs import (
        GeomAbs_BSplineSurface,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )

    kind = BRepAdaptor_Surface(face).GetType()
    names = {
        GeomAbs_Plane: "plane",
        GeomAbs_Cylinder: "cylinder",
        GeomAbs_Cone: "cone",
        GeomAbs_Sphere: "sphere",
        GeomAbs_Torus: "torus",
        GeomAbs_BSplineSurface: "bspline",
    }
    return names.get(kind, "other")


def _curve_name(edge: Any) -> str:
    from nanocct.BRepAdaptor import BRepAdaptor_Curve
    from nanocct.GeomAbs import GeomAbs_BSplineCurve, GeomAbs_Circle, GeomAbs_Line

    curve = BRepAdaptor_Curve(edge)
    kind = curve.GetType()
    if kind == GeomAbs_Line:
        return "line"
    if kind == GeomAbs_Circle:
        span = abs(float(curve.LastParameter()) - float(curve.FirstParameter()))
        return "circle" if span >= (2.0 * math.pi - 1e-6) else "arc"
    if kind == GeomAbs_BSplineCurve:
        return "bspline"
    return "other"


def face_normal(face: Any, u: float, v: float) -> list[float]:
    from nanocct.BRepAdaptor import BRepAdaptor_Surface
    from nanocct.BRepLProp import BRepLProp_SLProps
    from nanocct.TopAbs import TopAbs_REVERSED

    surface = BRepAdaptor_Surface(face)
    props = BRepLProp_SLProps(surface, float(u), float(v), 1, 1e-7)
    if not props.IsNormalDefined():
        return [0.0, 0.0, 1.0]
    normal = props.Normal()
    direction = [float(normal.X()), float(normal.Y()), float(normal.Z())]
    if face.Orientation() == TopAbs_REVERSED:
        direction = [-direction[0], -direction[1], -direction[2]]
    return direction


def _face_uv_mid(face: Any) -> tuple[float, float]:
    from nanocct.BRepAdaptor import BRepAdaptor_Surface

    surface = BRepAdaptor_Surface(face)
    u = 0.5 * (float(surface.FirstUParameter()) + float(surface.LastUParameter()))
    v = 0.5 * (float(surface.FirstVParameter()) + float(surface.LastVParameter()))
    return u, v


def _bbox(shape: Any) -> list[float]:
    from nanocct.BRepBndLib import BRepBndLib
    from nanocct.Bnd import Bnd_Box

    box = Bnd_Box()
    # Tessellation attaches a mesh whose gap can inflate the box. Solid bounds
    # stay on the B-Rep geometry.
    BRepBndLib.Add_s(shape, box, False)
    limits = box.Get()
    return [
        float(limits.Xmin), float(limits.Ymin), float(limits.Zmin),
        float(limits.Xmax), float(limits.Ymax), float(limits.Zmax),
    ]


def _edge_uv(edge: Any, face: Any) -> tuple[float, float] | None:
    from nanocct.BRep import BRep_Tool

    try:
        curve, first, last = BRep_Tool.CurveOnSurface_s(edge, face)
    except Exception:
        return None
    if curve is None:
        return None
    point = curve.Value(0.5 * (float(first) + float(last)))
    return float(point.X()), float(point.Y())


def dihedral_deg(edge: Any, faces: list[Any]) -> float | None:
    if len(faces) < 2:
        return None
    normals = []
    for face in faces[:2]:
        uv = _edge_uv(edge, face)
        if uv is None:
            uv = _face_uv_mid(face)
        normals.append(face_normal(face, uv[0], uv[1]))
    dot = sum(a * b for a, b in zip(normals[0], normals[1]))
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(math.acos(dot))


def face_descriptor(face: Any, index: int, tag: str | None) -> dict[str, Any]:
    from nanocct.BRepAdaptor import BRepAdaptor_Surface
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    u, v = _face_uv_mid(face)
    surface = BRepAdaptor_Surface(face)
    kind = _surface_name(face)
    descriptor: dict[str, Any] = {
        "index": index,
        "type": kind,
        "area_mm2": float(props.Mass()),
        "centroid_mm": _xyz(props.CentreOfMass()),
        "bbox_mm": _bbox(face),
        "tag": tag,
    }
    if kind == "plane":
        descriptor["normal"] = face_normal(face, u, v)
    elif kind in {"cylinder", "cone", "torus"}:
        if kind == "cylinder":
            axis = surface.Cylinder().Axis()
        elif kind == "cone":
            axis = surface.Cone().Axis()
        else:
            axis = surface.Torus().Axis()
        direction = axis.Direction()
        descriptor["axis"] = [float(direction.X()), float(direction.Y()), float(direction.Z())]
        descriptor["normal"] = face_normal(face, u, v)
    else:
        descriptor["normal"] = face_normal(face, u, v)
    return descriptor


def face_ids_for(adjacent: list[Any], faces: list[Any]) -> list[int]:
    """Map adjacent faces onto the solid's face index list.

    nanocct TShape wrappers do not keep a stable Python identity, so IsSame is
    the reliable match.
    """
    ids = []
    for face in adjacent:
        found = -1
        for index, candidate in enumerate(faces):
            if candidate.IsSame(face):
                found = index
                break
        ids.append(found)
    return ids


def edge_descriptor(edge: Any, index: int, adjacent: list[Any], faces: list[Any]) -> dict[str, Any]:
    from nanocct.BRepAdaptor import BRepAdaptor_Curve
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.LinearProperties_s(edge, props)
    curve = BRepAdaptor_Curve(edge)
    mid = curve.Value(0.5 * (float(curve.FirstParameter()) + float(curve.LastParameter())))
    return {
        "index": index,
        "type": _curve_name(edge),
        "length_mm": float(props.Mass()),
        "midpoint_mm": _xyz(mid),
        "dihedral_deg": dihedral_deg(edge, adjacent),
        "faces": face_ids_for(adjacent, faces),
    }


def inspect_record(record: SolidRecord) -> dict[str, Any]:
    from nanocct.BRepCheck import BRepCheck_Analyzer
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps

    shape = record.shape
    volume = GProp_GProps()
    area = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, volume)
    BRepGProp.SurfaceProperties_s(shape, area)
    faces = indexed_shapes(shape, "face")
    edges = edge_faces(shape)
    vertices = indexed_shapes(shape, "vertex")
    solids = indexed_shapes(shape, "solid")
    edge_rows = [
        edge_descriptor(edge, index, adjacent, faces)
        for index, (edge, adjacent) in enumerate(edges)
    ]
    by_type: dict[str, int] = {}
    for row in edge_rows:
        by_type[row["type"]] = by_type.get(row["type"], 0) + 1
    return {
        "name": record.name,
        "kind": record.kind,
        "recipe": record.recipe,
        "valid": bool(BRepCheck_Analyzer(shape).IsValid()),
        "volume_mm3": float(volume.Mass()),
        "area_mm2": float(area.Mass()),
        "bbox_mm": _bbox(shape),
        "counts": {
            "faces": len(faces),
            "edges": len(edges),
            "vertices": len(vertices),
            "solids": len(solids),
        },
        "edge_summary": {
            "count": len(edge_rows),
            "by_type": by_type,
        },
        "faces": [
            face_descriptor(face, index, record.face_tags.get(index))
            for index, face in enumerate(faces)
        ],
        "edges": edge_rows,
        "datums": {key: dict(value) for key, value in record.datums.items()},
        "color": None if record.color is None else list(record.color),
        "layer": record.layer,
    }
