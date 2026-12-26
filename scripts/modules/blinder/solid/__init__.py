# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Solid modeling (OpenCASCADE via nanocct).

Solids and sketches are created in millimeters. Solids tessellate into Scene IR meters.
"""

from __future__ import annotations

import math
from typing import Any

from .kernel import kernel_info
from . import store
# Import the sketch callable from the submodule. Binding the submodule itself
# would hide this function from production dispatch.
from .sketch import sketch
# Same dispatch rule as sketch: bind the callable, not the submodule.
from .features import feature
from .boolean import boolean
from .finish import finish
from .gears import gear
from .fasteners import fastener
from .patterns import pattern
from .assembly import mate, assembly_check
from .step_io import import_step, export_step
from .cad_io import import_iges, export_iges, import_brep, export_brep
from .drawings import drawing, bom, explode
from .constraints import solve as solve_constraints

__all__ = [
    "kernel_info",
    "create",
    "tessellate",
    "inspect",
    "sketch",
    "feature",
    "boolean",
    "finish",
    "gear",
    "fastener",
    "pattern",
    "mate",
    "assembly_check",
    "import_step",
    "export_step",
    "import_iges",
    "export_iges",
    "import_brep",
    "export_brep",
    "drawing",
    "bom",
    "explode",
    "solve_constraints",
    "clear",
    "snapshot",
    "restore",
]


def clear() -> None:
    store.clear()


def snapshot() -> dict[str, Any]:
    return store.snapshot()


def restore(snap: dict[str, Any]) -> None:
    store.restore(snap)


def _vec3(value: Any, name: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if value is None:
        return default
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must be [x, y, z]")
    coords = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(float(item)):
            raise ValueError(f"{name} must be three finite numbers")
        coords.append(float(item))
    return coords[0], coords[1], coords[2]


def _positive(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return number


def _place(shape: Any, origin_mm: tuple[float, float, float], rotation_deg: tuple[float, float, float]) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Transform
    from nanocct.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

    placed = shape
    axes = (
        (gp_Dir(1.0, 0.0, 0.0), rotation_deg[0]),
        (gp_Dir(0.0, 1.0, 0.0), rotation_deg[1]),
        (gp_Dir(0.0, 0.0, 1.0), rotation_deg[2]),
    )
    for direction, degrees in axes:
        if abs(degrees) <= 1e-12:
            continue
        trsf = gp_Trsf()
        trsf.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), direction), math.radians(degrees))
        placed = BRepBuilderAPI_Transform(placed, trsf, True).Shape()
    if any(abs(coord) > 1e-12 for coord in origin_mm):
        trsf = gp_Trsf()
        trsf.SetTranslation(gp_Vec(*origin_mm))
        placed = BRepBuilderAPI_Transform(placed, trsf, True).Shape()
    return placed


def _primitive(kind: str, params: dict[str, Any]) -> Any:
    import nanocct.BRepBuilderAPI as build
    import nanocct.BRepPrimAPI as prim
    import nanocct.gp as gp

    if kind == "box":
        size = params.get("size_mm")
        if not isinstance(size, (list, tuple)) or len(size) != 3:
            raise ValueError("box requires size_mm [x, y, z] in millimeters")
        dx, dy, dz = (_positive(size[0], "size_mm[0]"), _positive(size[1], "size_mm[1]"), _positive(size[2], "size_mm[2]"))
        return prim.BRepPrimAPI_MakeBox(dx, dy, dz).Shape()
    if kind == "cylinder":
        return prim.BRepPrimAPI_MakeCylinder(
            _positive(params.get("radius_mm"), "radius_mm"),
            _positive(params.get("height_mm"), "height_mm"),
        ).Shape()
    if kind == "cone":
        radius = _positive(params.get("radius_mm"), "radius_mm")
        radius2 = params.get("radius2_mm", 0.0)
        if isinstance(radius2, bool) or not isinstance(radius2, (int, float)) or float(radius2) < 0.0:
            raise ValueError("radius2_mm must be a finite number >= 0")
        return prim.BRepPrimAPI_MakeCone(radius, float(radius2), _positive(params.get("height_mm"), "height_mm")).Shape()
    if kind == "sphere":
        return prim.BRepPrimAPI_MakeSphere(_positive(params.get("radius_mm"), "radius_mm")).Shape()
    if kind == "torus":
        major = _positive(params.get("major_radius_mm"), "major_radius_mm")
        minor = _positive(params.get("minor_radius_mm"), "minor_radius_mm")
        if minor >= major:
            raise ValueError("minor_radius_mm must be smaller than major_radius_mm")
        return prim.BRepPrimAPI_MakeTorus(major, minor).Shape()
    if kind == "prism":
        sides = params.get("sides")
        if isinstance(sides, bool) or not isinstance(sides, int) or sides < 3:
            raise ValueError("prism requires sides as an integer >= 3")
        radius = _positive(params.get("radius_mm"), "radius_mm")
        height = _positive(params.get("height_mm"), "height_mm")
        polygon = build.BRepBuilderAPI_MakePolygon()
        for index in range(sides):
            angle = 2.0 * math.pi * index / sides
            polygon.Add(gp.gp_Pnt(radius * math.cos(angle), radius * math.sin(angle), 0.0))
        polygon.Close()
        face = build.BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face()
        return prim.BRepPrimAPI_MakePrism(face, gp.gp_Vec(0.0, 0.0, height)).Shape()
    raise ValueError("kind must be box, cylinder, cone, sphere, torus, or prism")


def create(
    name: str,
    kind: str,
    *,
    size_mm: list[float] | None = None,
    radius_mm: float | None = None,
    radius2_mm: float | None = None,
    height_mm: float | None = None,
    major_radius_mm: float | None = None,
    minor_radius_mm: float | None = None,
    sides: int | None = None,
    origin_mm: list[float] | None = None,
    rotation_deg: list[float] | None = None,
    material: str | None = None,
    tessellate: bool = False,
) -> dict[str, Any]:
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    if kind not in {"box", "cylinder", "cone", "sphere", "torus", "prism"}:
        raise ValueError("kind must be box, cylinder, cone, sphere, torus, or prism")
    if material is not None and (not isinstance(material, str) or not material):
        raise ValueError("material must be a non-empty string")
    if not isinstance(tessellate, bool):
        raise ValueError("tessellate must be a boolean")
    origin = _vec3(origin_mm, "origin_mm", (0.0, 0.0, 0.0))
    rotation = _vec3(rotation_deg, "rotation_deg", (0.0, 0.0, 0.0))
    recipe = {
        "kind": kind,
        "size_mm": size_mm,
        "radius_mm": radius_mm,
        "radius2_mm": radius2_mm,
        "height_mm": height_mm,
        "major_radius_mm": major_radius_mm,
        "minor_radius_mm": minor_radius_mm,
        "sides": sides,
        "origin_mm": list(origin),
        "rotation_deg": list(rotation),
        "material": material,
    }
    shape = _place(_primitive(kind, recipe), origin, rotation)
    record = store.SolidRecord(name=name, shape=shape, kind=kind, recipe=recipe)
    if material:
        for index in range(len(store.indexed_shapes(shape, "face"))):
            record.face_tags[index] = material
    store.put(record)
    result = store.inspect_record(record)
    result["created"] = True
    if tessellate:
        from .meshing import tessellate_record

        result["mesh"] = tessellate_record(record, mesh_name=name)
    return result


def tessellate(
    name: str,
    *,
    linear_deflection_mm: float = 0.1,
    angular_deflection_deg: float = 20.0,
    mesh_name: str | None = None,
    crease_angle_deg: float = 30.0,
    pivot: str = "store_origin",
    pivot_datum: str | None = None,
    share_mesh: bool = False,
    instance: bool = False,
) -> dict[str, Any]:
    from .meshing import tessellate_record

    record = store.get(name)
    return tessellate_record(
        record,
        mesh_name=mesh_name or name,
        linear_deflection_mm=linear_deflection_mm,
        angular_deflection_deg=angular_deflection_deg,
        crease_angle_deg=crease_angle_deg,
        pivot=pivot,
        pivot_datum=pivot_datum,
        share_mesh=share_mesh,
        instance=instance,
    )


def inspect(name: str | None = None) -> dict[str, Any]:
    if name is None:
        return {
            "solids": [store.inspect_record(store.get(item)) for item in store.names()],
            "count": len(store.names()),
        }
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    return store.inspect_record(store.get(name))
