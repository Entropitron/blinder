# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fillet and chamfer selected edges of a named solid, in millimeters."""

from __future__ import annotations

import math
from typing import Any

from . import store

_OPERATIONS = ("fillet", "chamfer")
_SELECTORS = (
    "all",
    "top",
    "bottom",
    "vertical",
    "horizontal",
    "outer",
    "inner",
    "concave",
    "convex",
    "indices",
)


def finish(
    operation: str,
    *,
    name: str | None = None,
    output_name: str | None = None,
    selector: str = "all",
    indices: list[int] | None = None,
    radius_mm: float | None = None,
    distance_mm: float | None = None,
    distance1_mm: float | None = None,
    distance2_mm: float | None = None,
    angle_deg: float | None = None,
    axis: list[float] | None = None,
    face: Any = None,
    min_length_mm: float | None = None,
    max_length_mm: float | None = None,
    z_range_mm: list[float] | None = None,
    tolerance_mm: float | None = None,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if operation not in _OPERATIONS:
        raise ValueError("operation must be fillet or chamfer")
    if not isinstance(auto_tessellate, bool):
        raise ValueError("auto_tessellate must be a boolean")
    record = store.get(_name(name))
    tol = 0.01 if tolerance_mm is None else _positive(tolerance_mm, "tolerance_mm")
    matched = select_edges(
        record,
        selector=selector,
        indices=indices,
        axis=axis,
        face=face,
        min_length_mm=min_length_mm,
        max_length_mm=max_length_mm,
        z_range_mm=z_range_mm,
        tolerance_mm=tol,
    )
    if not matched:
        raise ValueError(f"selector {selector!r} matched no edges")
    if operation == "fillet":
        shape = _fillet(record.shape, matched, radius_mm)
        recipe = {"operation": "fillet", "radius_mm": float(radius_mm), "selector": selector}
    else:
        shape = _chamfer(
            record,
            matched,
            distance_mm=distance_mm,
            distance1_mm=distance1_mm,
            distance2_mm=distance2_mm,
            angle_deg=angle_deg,
        )
        recipe = {
            "operation": "chamfer",
            "selector": selector,
            "distance_mm": distance_mm,
            "distance1_mm": distance1_mm,
            "distance2_mm": distance2_mm,
            "angle_deg": angle_deg,
        }
    shape = _require_solid(shape, operation)
    result_name = record.name if output_name is None else _name(output_name)
    stored = store.SolidRecord(name=result_name, shape=shape, kind=operation, recipe=recipe)
    store.put(stored)
    result = store.inspect_record(stored)
    result["operation"] = operation
    result["matched_edges"] = len(matched)
    result["edge_indices"] = [item["index"] for item in matched]
    if auto_tessellate:
        from .meshing import tessellate_record

        result["mesh"] = tessellate_record(stored, mesh_name=result_name)
    return result


def select_edges(
    record: store.SolidRecord,
    *,
    selector: str,
    indices: list[int] | None,
    axis: list[float] | None,
    face: Any,
    min_length_mm: float | None,
    max_length_mm: float | None,
    z_range_mm: list[float] | None,
    tolerance_mm: float,
) -> list[dict[str, Any]]:
    if selector not in _SELECTORS:
        raise ValueError(
            "selector must be all, top, bottom, vertical, horizontal, outer, inner, concave, convex, or indices"
        )
    rows = _edge_rows(record)
    direction = _direction(axis, (0.0, 0.0, 1.0))
    chosen = []
    for row in rows:
        if not _matches(record, row, selector, indices, direction, face, tolerance_mm):
            continue
        if min_length_mm is not None and row["length_mm"] + 1e-9 < _finite(min_length_mm, "min_length_mm"):
            continue
        if max_length_mm is not None and row["length_mm"] - 1e-9 > _finite(max_length_mm, "max_length_mm"):
            continue
        if z_range_mm is not None:
            low, high = _range(z_range_mm)
            z = row["midpoint_mm"][2]
            if z < low - tolerance_mm or z > high + tolerance_mm:
                continue
        chosen.append(row)
    return chosen


def _matches(record, row, selector, indices, axis, face, tol) -> bool:
    if selector == "all":
        return True
    if selector == "indices":
        if not isinstance(indices, list) or not indices:
            raise ValueError("indices selector requires a non-empty indices list")
        return row["index"] in set(indices)
    if selector in {"top", "bottom"}:
        return _on_cap(record, row, selector, tol)
    if selector == "vertical":
        return row["direction"] is not None and abs(_dot(row["direction"], axis)) >= 0.98
    if selector == "horizontal":
        return row["direction"] is not None and abs(_dot(row["direction"], axis)) <= 0.02
    if selector in {"outer", "inner"}:
        return _rim(record, row, selector, face, tol)
    kind = _convexity(record.shape, row)
    if selector == "convex":
        return kind == "convex"
    return kind == "concave"


def _edge_rows(record: store.SolidRecord) -> list[dict[str, Any]]:
    from nanocct.BRepAdaptor import BRepAdaptor_Curve

    faces = store.indexed_shapes(record.shape, "face")
    rows = []
    for index, (edge, adjacent) in enumerate(store.edge_faces(record.shape)):
        descriptor = store.edge_descriptor(edge, index, adjacent, faces)
        curve = BRepAdaptor_Curve(edge)
        first = curve.Value(float(curve.FirstParameter()))
        last = curve.Value(float(curve.LastParameter()))
        direction = _normalize_or_none((
            float(last.X()) - float(first.X()),
            float(last.Y()) - float(first.Y()),
            float(last.Z()) - float(first.Z()),
        ))
        # A closed circle has coincident ends. Use the tangent at the midpoint.
        if direction is None:
            tangent = curve.DN(0.5 * (float(curve.FirstParameter()) + float(curve.LastParameter())), 1)
            direction = _normalize_or_none((float(tangent.X()), float(tangent.Y()), float(tangent.Z())))
        rows.append({
            **descriptor,
            "edge": edge,
            "adjacent": adjacent,
            "direction": direction,
        })
    return rows


def _on_cap(record, row, selector: str, tol: float) -> bool:
    box = store._bbox(record.shape)
    target = box[5] if selector == "top" else box[2]
    if abs(row["midpoint_mm"][2] - target) > tol:
        return False
    for face in row["adjacent"]:
        normal = store.face_normal(face, *store._face_uv_mid(face))
        if selector == "top" and normal[2] >= 0.7:
            return True
        if selector == "bottom" and normal[2] <= -0.7:
            return True
    return False


def _rim(record, row, selector: str, face, tol: float) -> bool:
    cap = "top" if face is None else face
    if isinstance(cap, str):
        if cap not in {"top", "bottom"}:
            raise ValueError("face must be top, bottom, or a face index")
        if not _on_cap(record, row, cap, tol):
            return False
        host = _cap_face(record, cap, tol)
    elif isinstance(cap, int) and not isinstance(cap, bool):
        faces = store.indexed_shapes(record.shape, "face")
        if cap < 0 or cap >= len(faces):
            raise ValueError(f"face index {cap} is outside 0..{len(faces) - 1}")
        host = faces[cap]
        if not any(item.IsSame(host) for item in row["adjacent"]):
            return False
    else:
        raise ValueError("face must be top, bottom, or a face index")
    wires = store.indexed_shapes(host, "wire")
    if not wires:
        return False
    outer = max(wires, key=lambda wire: abs(_wire_length(wire)))
    on_outer = any(edge.IsSame(row["edge"]) for edge in store.indexed_shapes(outer, "edge"))
    return on_outer if selector == "outer" else (not on_outer)


def _cap_face(record, selector: str, tol: float):
    faces = store.indexed_shapes(record.shape, "face")
    best = None
    best_z = None
    for face in faces:
        normal = store.face_normal(face, *store._face_uv_mid(face))
        if selector == "top" and normal[2] < 0.7:
            continue
        if selector == "bottom" and normal[2] > -0.7:
            continue
        z = store.face_descriptor(face, 0, None)["centroid_mm"][2]
        if best is None or (z > best_z if selector == "top" else z < best_z):
            best = face
            best_z = z
    if best is None:
        raise ValueError(f"no {selector} face found")
    del tol
    return best


def _wire_length(wire) -> float:
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.LinearProperties_s(wire, props)
    return float(props.Mass())


def _convexity(shape, row) -> str:
    from nanocct.BRepAdaptor import BRepAdaptor_Curve
    from nanocct.BRepClass3d import BRepClass3d_SolidClassifier
    from nanocct.TopAbs import TopAbs_IN, TopAbs_ON
    from nanocct.gp import gp_Pnt

    distinct = []
    for face in row["adjacent"]:
        if not any(face.IsSame(other) for other in distinct):
            distinct.append(face)
    # A cylinder seam shares one face with itself. It is not a concave or convex corner.
    if len(distinct) < 2 or row["direction"] is None:
        return "smooth"
    if row.get("dihedral_deg") is not None and row["dihedral_deg"] < 1.0:
        return "smooth"
    curve = BRepAdaptor_Curve(row["edge"])
    mid_param = 0.5 * (float(curve.FirstParameter()) + float(curve.LastParameter()))
    mid = curve.Value(mid_param)
    tangent = row["direction"]
    radius = max(0.02, min(0.2, row["length_mm"] * 0.05))
    inside = 0
    samples = 12
    helper = (0.0, 0.0, 1.0) if abs(tangent[2]) < 0.9 else (1.0, 0.0, 0.0)
    radial = _normalize(_cross(tangent, helper))
    binormal = _normalize(_cross(tangent, radial))
    classifier = BRepClass3d_SolidClassifier(shape)
    for step in range(samples):
        angle = 2.0 * math.pi * step / samples
        point = gp_Pnt(
            float(mid.X()) + radius * (math.cos(angle) * radial[0] + math.sin(angle) * binormal[0]),
            float(mid.Y()) + radius * (math.cos(angle) * radial[1] + math.sin(angle) * binormal[1]),
            float(mid.Z()) + radius * (math.cos(angle) * radial[2] + math.sin(angle) * binormal[2]),
        )
        classifier.Perform(point, 1.0e-6)
        if classifier.State() in (TopAbs_IN, TopAbs_ON):
            inside += 1
    return "concave" if inside > samples / 2 else "convex"


def _fillet(shape, matched, radius_mm) -> Any:
    from nanocct.BRepFilletAPI import BRepFilletAPI_MakeFillet

    radius = _positive(radius_mm, "radius_mm")
    maker = BRepFilletAPI_MakeFillet(shape)
    for row in matched:
        maker.Add(radius, row["edge"])
    maker.Build()
    if not maker.IsDone():
        raise ValueError("fillet failed")
    return maker.Shape()


def _chamfer(record, matched, *, distance_mm, distance1_mm, distance2_mm, angle_deg) -> Any:
    from nanocct.BRepFilletAPI import BRepFilletAPI_MakeChamfer

    maker = BRepFilletAPI_MakeChamfer(record.shape)
    asymmetric = distance1_mm is not None or distance2_mm is not None
    angled = angle_deg is not None
    if asymmetric and angled:
        raise ValueError("chamfer accepts distance1_mm/distance2_mm or angle_deg, not both")
    if angled:
        distance = _positive(distance_mm, "distance_mm")
        angle = math.radians(_finite(angle_deg, "angle_deg"))
        if abs(angle) <= 1e-6 or abs(angle) >= math.pi / 2.0:
            raise ValueError("angle_deg must be between 0 and 90")
        for row in matched:
            maker.AddDA(distance, angle, row["edge"], _chamfer_face(row))
    elif asymmetric:
        first = _positive(distance1_mm, "distance1_mm")
        second = _positive(distance2_mm, "distance2_mm")
        for row in matched:
            maker.Add(first, second, row["edge"], _chamfer_face(row))
    else:
        distance = _positive(distance_mm, "distance_mm")
        for row in matched:
            maker.Add(distance, row["edge"])
    maker.Build()
    if not maker.IsDone():
        raise ValueError("chamfer failed")
    return maker.Shape()


def _chamfer_face(row):
    if not row["adjacent"]:
        raise ValueError(f"edge {row['index']} has no adjacent face")
    # Prefer the upward face so a top-edge anglage measures the distance on the top.
    best = row["adjacent"][0]
    best_z = store.face_normal(best, *store._face_uv_mid(best))[2]
    for face in row["adjacent"][1:]:
        normal_z = store.face_normal(face, *store._face_uv_mid(face))[2]
        if normal_z > best_z:
            best = face
            best_z = normal_z
    return best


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
    if float(props.Mass()) <= 1e-8:
        raise ValueError(f"{operation} produced a zero-volume solid")
    if not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"{operation} produced an invalid solid")
    return shape


def _name(name: str | None) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    return name


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _positive(value: Any, label: str) -> float:
    number = _finite(value, label)
    if number <= 0.0:
        raise ValueError(f"{label} must be > 0")
    return number


def _range(value: Any) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("z_range_mm must be [z_min, z_max]")
    low = _finite(value[0], "z_range_mm[0]")
    high = _finite(value[1], "z_range_mm[1]")
    if high < low:
        raise ValueError("z_range_mm max must be >= min")
    return low, high


def _direction(value, default):
    if value is None:
        return default
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("axis must be [x, y, z]")
    return _normalize(tuple(_finite(item, "axis") for item in value))


def _normalize(vector):
    length = math.sqrt(sum(item * item for item in vector))
    if length <= 1e-12:
        raise ValueError("axis must be a non-zero vector")
    return tuple(item / length for item in vector)


def _normalize_or_none(vector):
    length = math.sqrt(sum(item * item for item in vector))
    if length <= 1e-9:
        return None
    return tuple(item / length for item in vector)


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )
