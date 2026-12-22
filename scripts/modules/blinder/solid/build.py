# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared B-Rep builders for millimeter solid generators."""

from __future__ import annotations

import math
from typing import Any

from . import store


def name(value: str | None) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("name must be a non-empty string")
    return value


def finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def positive(value: Any, label: str) -> float:
    number = finite(value, label)
    if number <= 0.0:
        raise ValueError(f"{label} must be > 0")
    return number


def integer(value: Any, label: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def optional_positive(value: Any, label: str) -> float | None:
    if value is None:
        return None
    return positive(value, label)


def xyz(value: Any, label: str, default: tuple[float, float, float] | None):
    if value is None:
        if default is None:
            raise ValueError(f"{label} is required")
        return default
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be [x, y, z]")
    return tuple(finite(item, f"{label}[{index}]") for index, item in enumerate(value))


def direction(value: Any, default: tuple[float, float, float] | None, label: str):
    vector = xyz(value, label, default)
    length = math.sqrt(sum(item * item for item in vector))
    if length <= 1e-12:
        raise ValueError(f"{label} must be a non-zero vector")
    return tuple(item / length for item in vector)


def flag(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be a boolean")
    return value


def polygon_wire(points: list[tuple[float, float]], z: float = 0.0) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from nanocct.gp import gp_Pnt

    cleaned: list[tuple[float, float]] = []
    for point in points:
        if cleaned and math.hypot(point[0] - cleaned[-1][0], point[1] - cleaned[-1][1]) <= 1e-9:
            continue
        cleaned.append(point)
    if len(cleaned) >= 2 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) <= 1e-9:
        cleaned.pop()
    if len(cleaned) < 3:
        raise ValueError("profile needs at least three distinct points")
    maker = BRepBuilderAPI_MakePolygon()
    for x, y in cleaned:
        maker.Add(gp_Pnt(float(x), float(y), float(z)))
    maker.Close()
    if not maker.IsDone():
        raise ValueError("profile wire failed")
    return maker.Wire()


def circle_wire(radius: float, z: float = 0.0, center: tuple[float, float] = (0.0, 0.0)) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from nanocct.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt

    circle = gp_Circ(gp_Ax2(gp_Pnt(center[0], center[1], z), gp_Dir(0.0, 0.0, 1.0)), float(radius))
    edge = BRepBuilderAPI_MakeEdge(circle)
    if not edge.IsDone():
        raise ValueError("circle edge failed")
    wire = BRepBuilderAPI_MakeWire(edge.Edge())
    if not wire.IsDone():
        raise ValueError("circle wire failed")
    return wire.Wire()


def face_with_holes(outer: Any, holes: list[Any] | None = None) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from nanocct.ShapeFix import ShapeFix_Face
    from nanocct.TopoDS import Face
    from nanocct.gp import gp_Ax3, gp_Dir, gp_Pln, gp_Pnt

    plane = gp_Pln(gp_Ax3(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0), gp_Dir(1.0, 0.0, 0.0)))
    maker = BRepBuilderAPI_MakeFace(plane, outer, True)
    if not maker.IsDone():
        raise ValueError("profile did not make a planar face")
    for hole in holes or []:
        maker.Add(hole)
        if not maker.IsDone():
            raise ValueError("profile hole did not cut the planar face")
    fixer = ShapeFix_Face(maker.Face())
    fixer.Perform()
    fixed = fixer.Face()
    return Face(fixed) if fixed is not None else maker.Face()


def extrude(face: Any, thickness: float) -> Any:
    from nanocct.BRepPrimAPI import BRepPrimAPI_MakePrism
    from nanocct.gp import gp_Vec

    prism = BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, float(thickness)), True)
    if not prism.IsDone():
        raise ValueError("extrude failed")
    return prism.Shape()


def revolve_profile(points_rz: list[tuple[float, float]]) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from nanocct.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from nanocct.gp import gp_Ax1, gp_Dir, gp_Pnt

    maker = BRepBuilderAPI_MakePolygon()
    for radius, height in points_rz:
        if radius < -1e-9:
            raise ValueError("revolve profile radius must be >= 0")
        maker.Add(gp_Pnt(max(0.0, float(radius)), 0.0, float(height)))
    maker.Close()
    if not maker.IsDone():
        raise ValueError("revolve profile failed")
    face = BRepBuilderAPI_MakeFace(maker.Wire(), True)
    if not face.IsDone():
        raise ValueError("revolve face failed")
    revol = BRepPrimAPI_MakeRevol(face.Face(), gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 2.0 * math.pi, True)
    if not revol.IsDone():
        raise ValueError("revolve failed")
    return revol.Shape()


def cut(base: Any, tool: Any) -> Any:
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Cut

    maker = BRepAlgoAPI_Cut(base, tool)
    if not maker.IsDone():
        raise ValueError("boolean cut failed")
    return maker.Shape()


def fuse(base: Any, tool: Any) -> Any:
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Fuse

    maker = BRepAlgoAPI_Fuse(base, tool)
    if not maker.IsDone():
        raise ValueError("boolean fuse failed")
    return maker.Shape()


def box(size: tuple[float, float, float], origin: tuple[float, float, float]) -> Any:
    from nanocct.BRepPrimAPI import BRepPrimAPI_MakeBox

    solid = BRepPrimAPI_MakeBox(float(size[0]), float(size[1]), float(size[2]))
    # nanocct MakeBox reports IsDone false even when Shape() is valid.
    shape = solid.Shape()
    if shape is None or shape.IsNull():
        raise ValueError("box failed")
    if any(abs(item) > 1e-12 for item in origin):
        shape = translate(shape, origin)
    return shape


def cylinder(radius: float, height: float, origin: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> Any:
    from nanocct.BRepPrimAPI import BRepPrimAPI_MakeCylinder

    solid = BRepPrimAPI_MakeCylinder(float(radius), float(height))
    shape = solid.Shape()
    if shape is None or shape.IsNull():
        raise ValueError("cylinder failed")
    if any(abs(item) > 1e-12 for item in origin):
        shape = translate(shape, origin)
    return shape


def translate(shape: Any, delta: tuple[float, float, float]) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Transform
    from nanocct.gp import gp_Trsf, gp_Vec

    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(*delta))
    moved = BRepBuilderAPI_Transform(shape, trsf, True)
    if not moved.IsDone():
        raise ValueError("translation failed")
    return moved.Shape()


def rotate(shape: Any, origin: tuple[float, float, float], axis: tuple[float, float, float], angle_deg: float) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Transform
    from nanocct.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    if abs(angle_deg) <= 1e-12:
        return shape
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(*origin), gp_Dir(*axis)), math.radians(angle_deg))
    moved = BRepBuilderAPI_Transform(shape, trsf, True)
    if not moved.IsDone():
        raise ValueError("rotation failed")
    return moved.Shape()


def place(shape: Any, origin_mm: tuple[float, float, float], rotation_deg: tuple[float, float, float]) -> Any:
    placed = shape
    axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    for axis, degrees in zip(axes, rotation_deg):
        placed = rotate(placed, (0.0, 0.0, 0.0), axis, degrees)
    if any(abs(item) > 1e-12 for item in origin_mm):
        placed = translate(placed, origin_mm)
    return placed


def compound(shapes: list[Any]) -> Any:
    from nanocct.BRep import BRep_Builder
    from nanocct.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    result = TopoDS_Compound()
    builder.MakeCompound(result)
    for shape in shapes:
        builder.Add(result, shape)
    return result


def require_solid(shape: Any, operation: str, *, allow_compound: bool = False) -> Any:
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
    solids = store.indexed_shapes(shape, "solid")
    if not solids:
        raise ValueError(f"{operation} did not produce a solid")
    if not allow_compound and len(solids) != 1:
        raise ValueError(f"{operation} produced {len(solids)} solids")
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


def store_result(
    *,
    name: str,
    shape: Any,
    kind: str,
    recipe: dict[str, Any],
    auto_tessellate: bool,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record = store.SolidRecord(name=name, shape=shape, kind=kind, recipe=recipe)
    store.put(record)
    result = store.inspect_record(record)
    if extra:
        result.update(extra)
    if auto_tessellate:
        from .meshing import tessellate_record

        result["mesh"] = tessellate_record(record, mesh_name=name)
    return result


def arc_points(radius: float, start_deg: float, end_deg: float, samples: int) -> list[tuple[float, float]]:
    if samples < 1:
        samples = 1
    points = []
    for index in range(samples + 1):
        angle = math.radians(start_deg + (end_deg - start_deg) * index / samples)
        points.append((radius * math.cos(angle), radius * math.sin(angle)))
    return points


def polar(radius: float, angle_deg: float) -> tuple[float, float]:
    angle = math.radians(angle_deg)
    return radius * math.cos(angle), radius * math.sin(angle)
