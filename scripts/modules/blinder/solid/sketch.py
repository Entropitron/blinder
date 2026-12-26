# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Planar 2D sketches in millimeters.

A sketch stores a plane, closed outer wires, optional hole wires, and the
planar face those wires bound. Profile coordinates are sketch-plane
millimeters. The stored wires are ready for extrude, pocket, revolve, loft,
and sweep.
"""

from __future__ import annotations

import math
import os
from typing import Any

from . import store

_JOIN = {"arc", "intersection"}


def sketch(
    action: str,
    *,
    name: str | None = None,
    plane: Any = None,
    origin_mm: list[float] | None = None,
    normal: list[float] | None = None,
    x_dir: list[float] | None = None,
    profile: dict[str, Any] | None = None,
    segments: list[dict[str, Any]] | None = None,
    holes: list[dict[str, Any]] | None = None,
    distance_mm: float | None = None,
    join: str = "arc",
    result_name: str | None = None,
    filepath: str | None = None,
    svg: str | None = None,
    scale: float | None = None,
    fit_width_mm: float | None = None,
    points: Any = None,
    constraints: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if action == "create":
        return _create(
            name,
            plane=plane,
            origin_mm=origin_mm,
            normal=normal,
            x_dir=x_dir,
            profile=profile,
            segments=segments,
            holes=holes,
        )
    if action == "offset":
        return _offset(name, distance_mm=distance_mm, join=join, result_name=result_name)
    if action == "from_svg":
        return _from_svg(
            name,
            plane=plane,
            origin_mm=origin_mm,
            normal=normal,
            x_dir=x_dir,
            filepath=filepath,
            svg=svg,
            scale=scale,
            fit_width_mm=fit_width_mm,
        )
    if action == "inspect":
        return _inspect(name)
    if action == "delete":
        return _delete(name)
    if action == "constrain":
        from .constraints import solve

        result = solve(points, constraints or [])
        result["constrained"] = True
        return result
    raise ValueError("action must be create, offset, from_svg, inspect, delete, or constrain")


def _create(
    name: str | None,
    *,
    plane: Any,
    origin_mm: list[float] | None,
    normal: list[float] | None,
    x_dir: list[float] | None,
    profile: dict[str, Any] | None,
    segments: list[dict[str, Any]] | None,
    holes: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    label = _name(name)
    frame = _frame(plane, origin_mm, normal, x_dir)
    if (profile is None) == (segments is None):
        raise ValueError("create requires exactly one of profile or segments")
    if profile is not None:
        outer = _profile_wire(frame, profile)
    else:
        outer = _segments_wire(frame, segments or [])
    hole_wires = [_profile_wire(frame, hole) for hole in (holes or [])]
    outer = _orient_wire(outer, frame, clockwise=False)
    hole_wires = [_orient_wire(wire, frame, clockwise=True) for wire in hole_wires]
    face = _face_from_wires(frame, outer, hole_wires)
    record = store.SketchRecord(
        name=label,
        plane=frame,
        face=face,
        outer_wires=[outer],
        hole_wires=hole_wires,
        recipe={"action": "create", "profile": profile, "segments": segments, "holes": holes or []},
    )
    store.put_sketch(record)
    result = inspect_record(record)
    result["created"] = True
    return result


def _offset(
    name: str | None,
    *,
    distance_mm: float | None,
    join: str,
    result_name: str | None,
) -> dict[str, Any]:
    source = store.get_sketch(_name(name))
    distance = _finite(distance_mm, "distance_mm")
    if distance == 0.0:
        raise ValueError("distance_mm must be non-zero")
    if join not in _JOIN:
        raise ValueError("join must be arc or intersection")
    target = source.name if result_name is None else _name(result_name)
    frame = source.plane
    outers = [_orient_wire(_offset_wire(wire, distance, join, frame), frame, clockwise=False) for wire in source.outer_wires]
    # Hole wires are clockwise, so the opposite offset keeps a hole shrinking
    # when the sketch grows outward.
    holes = [_orient_wire(_offset_wire(wire, -distance, join, frame), frame, clockwise=True) for wire in source.hole_wires]
    if len(outers) == 1:
        face = _face_from_wires(frame, outers[0], holes)
    else:
        face = _compound_faces(frame, outers, holes)
    record = store.SketchRecord(
        name=target,
        plane=frame,
        face=face,
        outer_wires=outers,
        hole_wires=holes,
        recipe={"action": "offset", "source": source.name, "distance_mm": distance, "join": join},
    )
    store.put_sketch(record)
    result = inspect_record(record)
    result["offset"] = True
    return result


def _from_svg(
    name: str | None,
    *,
    plane: Any,
    origin_mm: list[float] | None,
    normal: list[float] | None,
    x_dir: list[float] | None,
    filepath: str | None,
    svg: str | None,
    scale: float | None,
    fit_width_mm: float | None,
) -> dict[str, Any]:
    from ..svg_import import parse_svg

    label = _name(name)
    frame = _frame(plane, origin_mm, normal, x_dir)
    if (filepath is None) == (svg is None):
        raise ValueError("from_svg requires exactly one of filepath or svg")
    if filepath is not None:
        if not isinstance(filepath, str) or not filepath.strip():
            raise ValueError("filepath must be a non-empty file path")
        path = os.path.abspath(filepath)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"SVG file not found: {path!r}")
        text = open(path, encoding="utf-8").read()
    else:
        if not isinstance(svg, str) or not svg.strip():
            raise ValueError("svg must be a non-empty SVG document")
        text = svg
    contours = []
    for points, closed in parse_svg(text):
        if closed and len(points) >= 3:
            # SVG Y grows downward. Flip it so sketch +V matches the existing importer.
            contours.append([(float(x), -float(y)) for x, y in points])
    if not contours:
        raise ValueError("SVG has no closed profile")
    factor = _svg_scale(contours, scale, fit_width_mm)
    scaled = [[(x * factor, y * factor) for x, y in contour] for contour in contours]
    outer_uv, hole_uv = _nest_contours(scaled)
    if not outer_uv:
        raise ValueError("SVG has no outer profile")
    outers = [_orient_wire(_polyline_wire(frame, contour), frame, clockwise=False) for contour in outer_uv]
    holes = [_orient_wire(_polyline_wire(frame, contour), frame, clockwise=True) for contour in hole_uv]
    if len(outers) == 1:
        face = _face_from_wires(frame, outers[0], holes)
    else:
        face = _compound_faces(frame, outers, holes, outer_uv, hole_uv)
    record = store.SketchRecord(
        name=label,
        plane=frame,
        face=face,
        outer_wires=outers,
        hole_wires=holes,
        recipe={"action": "from_svg", "filepath": filepath, "scale": factor, "fit_width_mm": fit_width_mm},
    )
    store.put_sketch(record)
    result = inspect_record(record)
    result["created"] = True
    result["scale"] = factor
    return result


def _inspect(name: str | None) -> dict[str, Any]:
    if name is None:
        records = [inspect_record(store.get_sketch(item)) for item in store.sketch_names()]
        return {"sketches": records, "count": len(records)}
    return inspect_record(store.get_sketch(_name(name)))


def _delete(name: str | None) -> dict[str, Any]:
    label = _name(name)
    store.delete_sketch(label)
    return {"deleted": label, "count": len(store.sketch_names())}


def inspect_record(record: store.SketchRecord) -> dict[str, Any]:
    from nanocct.BRepCheck import BRepCheck_Analyzer
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps

    area = GProp_GProps()
    BRepGProp.SurfaceProperties_s(record.face, area)
    perimeter = 0.0
    for wire in [*record.outer_wires, *record.hole_wires]:
        props = GProp_GProps()
        BRepGProp.LinearProperties_s(wire, props)
        perimeter += abs(float(props.Mass()))
    faces = store.indexed_shapes(record.face, "face")
    valid = bool(faces) and all(BRepCheck_Analyzer(face).IsValid() for face in faces)
    return {
        "name": record.name,
        "plane": record.plane,
        "recipe": record.recipe,
        "valid": valid,
        "wire_count": len(record.outer_wires) + len(record.hole_wires),
        "outer_count": len(record.outer_wires),
        "hole_count": len(record.hole_wires),
        "area_mm2": abs(float(area.Mass())),
        "perimeter_mm": perimeter,
        "bbox_mm": store._bbox(record.face),
    }


def _compound_faces(frame, outer_wires, hole_wires, outer_uv=None, hole_uv=None):
    from nanocct.BRep import BRep_Builder
    from nanocct.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    assigned: list[list[Any]] = [[] for _ in outer_wires]
    if outer_uv is None or hole_uv is None:
        if hole_wires:
            raise ValueError("offset of a multi-outline sketch cannot reassign holes")
    else:
        for hole, contour in zip(hole_wires, hole_uv):
            assigned[_owner_outer(contour, outer_uv)].append(hole)
    for wire, owned in zip(outer_wires, assigned):
        builder.Add(compound, _face_from_wires(frame, wire, owned))
    return compound


def _owner_outer(hole_uv, outers) -> int:
    probe = hole_uv[0]
    best = None
    best_area = None
    for index, outer in enumerate(outers):
        if _point_in_contour(probe, outer):
            area = abs(_signed_area(outer))
            if best is None or area < best_area:
                best = index
                best_area = area
    if best is None:
        raise ValueError("hole contour is not inside an outer profile")
    return best


def _face_from_wires(frame: dict[str, Any], outer: Any, holes: list[Any]) -> Any:
    import nanocct.BRepBuilderAPI as build
    import nanocct.gp as gp
    from nanocct.ShapeFix import ShapeFix_Face
    from nanocct.TopoDS import Face

    plane = gp.gp_Pln(gp.gp_Ax3(
        gp.gp_Pnt(*frame["origin_mm"]),
        gp.gp_Dir(*frame["normal"]),
        gp.gp_Dir(*frame["x_dir"]),
    ))
    maker = build.BRepBuilderAPI_MakeFace(plane, outer, True)
    if not maker.IsDone():
        raise ValueError("sketch outer wire did not make a planar face")
    for hole in holes:
        maker.Add(hole)
        if not maker.IsDone():
            raise ValueError("sketch hole wire did not cut the planar face")
    fixer = ShapeFix_Face(maker.Face())
    fixer.Perform()
    fixed = fixer.Face()
    return Face(fixed) if fixed is not None else maker.Face()


def _profile_wire(frame: dict[str, Any], profile: dict[str, Any]) -> Any:
    if not isinstance(profile, dict):
        raise ValueError("profile must be an object")
    kind = profile.get("kind")
    if kind == "circle":
        center = _uv(profile.get("center_mm", [0.0, 0.0]), "center_mm")
        radius = _positive(profile.get("radius_mm"), "radius_mm")
        return _circle_wire(frame, center, radius)
    if kind == "rectangle":
        return _rectangle_wire(frame, profile)
    if kind == "slot":
        return _slot_wire(frame, profile)
    if kind == "regular_polygon":
        return _polyline_wire(frame, _regular_polygon_points(profile))
    if kind in {"polygon", "polyline"}:
        points = _uv_list(profile.get("points_mm"), "points_mm", minimum=3)
        if kind == "polyline" and profile.get("closed", True) is False:
            raise ValueError("a sketch profile polyline must be closed")
        return _polyline_wire(frame, points)
    if kind == "segments":
        return _segments_wire(frame, profile.get("segments") or [])
    raise ValueError(
        "profile kind must be circle, rectangle, slot, regular_polygon, polygon, polyline, or segments"
    )


def _segments_wire(frame: dict[str, Any], segments: list[dict[str, Any]]) -> Any:
    import nanocct.BRepBuilderAPI as build

    if not isinstance(segments, list) or not segments:
        raise ValueError("segments must be a non-empty array")
    maker = build.BRepBuilderAPI_MakeWire()
    cursor = None
    tangent = None
    start = None
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            raise ValueError(f"segments[{index}] must be an object")
        edges, cursor, tangent, start_point = _segment_edges(frame, segment, cursor, tangent)
        if start is None:
            start = start_point
        for edge in edges:
            maker.Add(edge)
            if not maker.IsDone():
                raise ValueError(f"segments[{index}] did not join the sketch wire")
    if start is None or cursor is None or not _near(start, cursor):
        raise ValueError("segments must close back to the first point")
    return maker.Wire()


def _segment_edges(frame, segment, cursor, tangent):
    kind = segment.get("kind")
    if kind == "line":
        start = _uv(segment["from_mm"], "from_mm") if "from_mm" in segment else cursor
        end = _uv(segment.get("to_mm"), "to_mm")
        if start is None:
            raise ValueError("line requires from_mm or a previous segment")
        return [_line_edge(frame, start, end)], end, _unit(end[0] - start[0], end[1] - start[1]), start
    if kind in {"polyline", "polygon"}:
        points = _uv_list(segment.get("points_mm"), "points_mm", minimum=2)
        if kind == "polygon" and not _near(points[0], points[-1]):
            points = [*points, points[0]]
        edges = [_line_edge(frame, points[i], points[i + 1]) for i in range(len(points) - 1)]
        prev, end = points[-2], points[-1]
        return edges, end, _unit(end[0] - prev[0], end[1] - prev[1]), points[0]
    if kind == "arc":
        start = _uv(segment["start_mm"], "start_mm") if "start_mm" in segment else cursor
        through = _uv(segment.get("through_mm"), "through_mm")
        end = _uv(segment.get("end_mm"), "end_mm")
        if start is None:
            raise ValueError("arc requires start_mm or a previous segment")
        edge, end_tangent = _arc_edge(frame, start, through, end)
        return [edge], end, end_tangent, start
    if kind == "tangent_arc":
        if cursor is None or tangent is None:
            raise ValueError("tangent_arc must follow a segment that sets a tangent")
        end = _uv(segment.get("end_mm"), "end_mm")
        edge, end_tangent = _tangent_arc_edge(
            frame,
            cursor,
            tangent,
            end,
            segment.get("radius_mm"),
            segment.get("clockwise"),
            segment.get("sweep"),
        )
        return [edge], end, end_tangent, cursor
    if kind == "spline":
        points = _uv_list(segment.get("points_mm"), "points_mm", minimum=2)
        if cursor is not None and not _near(points[0], cursor):
            points = [cursor, *points]
        closed = bool(segment.get("closed", False))
        edge, end, end_tangent = _spline_edge(frame, points, closed=closed)
        return [edge], end, end_tangent, points[0]
    if kind in {"circle", "rectangle", "slot", "regular_polygon"}:
        wire = _profile_wire(frame, segment)
        edges = store.indexed_shapes(wire, "edge")
        # A closed primitive used as a segment is already a contour.
        return edges, None, None, None
    raise ValueError(
        "segment kind must be line, polyline, polygon, arc, tangent_arc, spline, "
        "circle, rectangle, slot, or regular_polygon"
    )


def _rectangle_wire(frame, profile) -> Any:
    width = _positive(profile.get("width_mm"), "width_mm")
    height = _positive(profile.get("height_mm"), "height_mm")
    radius = profile.get("corner_radius_mm", 0.0) or 0.0
    radius = _finite(radius, "corner_radius_mm")
    if radius < 0.0:
        raise ValueError("corner_radius_mm must be >= 0")
    if radius * 2.0 > min(width, height) + 1e-9:
        raise ValueError("corner_radius_mm is too large for the rectangle")
    centered = profile.get("centered", True)
    if not isinstance(centered, bool):
        raise ValueError("centered must be a boolean")
    if centered:
        center = _uv(profile.get("center_mm", [0.0, 0.0]), "center_mm")
        x0, y0 = center[0] - width / 2.0, center[1] - height / 2.0
    else:
        corner = _uv(profile.get("corner_mm", [0.0, 0.0]), "corner_mm")
        x0, y0 = corner
    x1, y1 = x0 + width, y0 + height
    if radius <= 1e-9:
        return _polyline_wire(frame, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    import nanocct.BRepBuilderAPI as build

    r = radius
    pieces = [
        ("line", (x0 + r, y0), (x1 - r, y0)),
        ("arc", (x1 - r, y0), (x1 - r + r * math.sqrt(0.5), y0 + r - r * math.sqrt(0.5)), (x1, y0 + r)),
        ("line", (x1, y0 + r), (x1, y1 - r)),
        ("arc", (x1, y1 - r), (x1 - r + r * math.sqrt(0.5), y1 - r + r * math.sqrt(0.5)), (x1 - r, y1)),
        ("line", (x1 - r, y1), (x0 + r, y1)),
        ("arc", (x0 + r, y1), (x0 + r - r * math.sqrt(0.5), y1 - r + r * math.sqrt(0.5)), (x0, y1 - r)),
        ("line", (x0, y1 - r), (x0, y0 + r)),
        ("arc", (x0, y0 + r), (x0 + r - r * math.sqrt(0.5), y0 + r - r * math.sqrt(0.5)), (x0 + r, y0)),
    ]
    maker = build.BRepBuilderAPI_MakeWire()
    for piece in pieces:
        if piece[0] == "line":
            if _near(piece[1], piece[2]):
                continue
            maker.Add(_line_edge(frame, piece[1], piece[2]))
        else:
            edge, _tangent = _arc_edge(frame, piece[1], piece[2], piece[3])
            maker.Add(edge)
        if not maker.IsDone():
            raise ValueError("filleted rectangle did not make a wire")
    return maker.Wire()


def _slot_wire(frame, profile) -> Any:
    import nanocct.BRepBuilderAPI as build

    length = _positive(profile.get("length_mm"), "length_mm")
    width = _positive(profile.get("width_mm"), "width_mm")
    if length + 1e-9 < width:
        raise ValueError("slot length_mm must be at least width_mm")
    center = _uv(profile.get("center_mm", [0.0, 0.0]), "center_mm")
    axis = profile.get("axis", "x")
    if axis not in {"x", "y"}:
        raise ValueError("slot axis must be x or y")
    radius = width / 2.0
    half = (length - width) / 2.0
    if axis == "x":
        left = (center[0] - half, center[1])
        right = (center[0] + half, center[1])
        arcs = [
            ((right[0], right[1] - radius), (right[0] + radius, right[1]), (right[0], right[1] + radius)),
            ((left[0], left[1] + radius), (left[0] - radius, left[1]), (left[0], left[1] - radius)),
        ]
        lines = [
            ((right[0], right[1] + radius), (left[0], left[1] + radius)),
            ((left[0], left[1] - radius), (right[0], right[1] - radius)),
        ]
    else:
        bottom = (center[0], center[1] - half)
        top = (center[0], center[1] + half)
        arcs = [
            ((top[0] + radius, top[1]), (top[0], top[1] + radius), (top[0] - radius, top[1])),
            ((bottom[0] - radius, bottom[1]), (bottom[0], bottom[1] - radius), (bottom[0] + radius, bottom[1])),
        ]
        lines = [
            ((top[0] - radius, top[1]), (bottom[0] - radius, bottom[1])),
            ((bottom[0] + radius, bottom[1]), (top[0] + radius, top[1])),
        ]
    maker = build.BRepBuilderAPI_MakeWire()
    order = [arcs[0], ("line", lines[0]), arcs[1], ("line", lines[1])]
    for item in order:
        if item[0] == "line":
            maker.Add(_line_edge(frame, item[1][0], item[1][1]))
        else:
            edge, _tangent = _arc_edge(frame, item[0], item[1], item[2])
            maker.Add(edge)
        if not maker.IsDone():
            raise ValueError("slot did not make a wire")
    return maker.Wire()


def _circle_wire(frame, center, radius) -> Any:
    import nanocct.BRepBuilderAPI as build
    import nanocct.gp as gp

    axis = gp.gp_Ax2(_pnt(frame, center[0], center[1]), gp.gp_Dir(*frame["normal"]), gp.gp_Dir(*frame["x_dir"]))
    circle = gp.gp_Circ(axis, radius)
    edge = build.BRepBuilderAPI_MakeEdge(circle)
    if not edge.IsDone():
        raise ValueError("circle did not make an edge")
    wire = build.BRepBuilderAPI_MakeWire(edge.Edge())
    if not wire.IsDone():
        raise ValueError("circle did not make a wire")
    return wire.Wire()


def _polyline_wire(frame, points) -> Any:
    import nanocct.BRepBuilderAPI as build

    cleaned = _dedupe(points)
    if len(cleaned) < 3:
        raise ValueError("a closed sketch contour needs at least 3 points")
    maker = build.BRepBuilderAPI_MakePolygon()
    for u, v in cleaned:
        maker.Add(_pnt(frame, u, v))
    maker.Close()
    if not maker.IsDone():
        raise ValueError("sketch polygon did not make a wire")
    return maker.Wire()


def _line_edge(frame, start, end) -> Any:
    import nanocct.BRepBuilderAPI as build

    if _near(start, end):
        raise ValueError("line segment has zero length")
    edge = build.BRepBuilderAPI_MakeEdge(_pnt(frame, *start), _pnt(frame, *end))
    if not edge.IsDone():
        raise ValueError("line did not make an edge")
    return edge.Edge()


def _arc_edge(frame, start, through, end):
    import nanocct.BRepBuilderAPI as build
    import nanocct.GC as gc

    arc = gc.GC_MakeArcOfCircle(_pnt(frame, *start), _pnt(frame, *through), _pnt(frame, *end))
    if not arc.IsDone():
        raise ValueError("3-point arc did not make a curve")
    edge = build.BRepBuilderAPI_MakeEdge(arc.Value())
    if not edge.IsDone():
        raise ValueError("3-point arc did not make an edge")
    return edge.Edge(), _arc_end_tangent(start, through, end)


def _tangent_arc_edge(frame, start, tangent, end, radius, clockwise, sweep_hint=None):
    center, rad, a0, sweep, direction, end_tangent = _tangent_arc_solution(
        start, tangent, end, radius, clockwise, sweep_hint,
    )
    through_angle = a0 + direction * sweep / 2.0
    through = (center[0] + rad * math.cos(through_angle), center[1] + rad * math.sin(through_angle))
    edge, _ignored = _arc_edge(frame, start, through, end)
    return edge, end_tangent


def _tangent_arc_solution(start, tangent, end, radius, clockwise, sweep_hint=None):
    tx, ty = tangent
    candidates = []
    for side in (1.0, -1.0):
        nx, ny = -ty * side, tx * side
        denom = 2.0 * (nx * (start[0] - end[0]) + ny * (start[1] - end[1]))
        if abs(denom) <= 1e-12:
            continue
        dist2 = (start[0] - end[0]) ** 2 + (start[1] - end[1]) ** 2
        signed = -dist2 / denom
        if abs(signed) <= 1e-9:
            continue
        center = (start[0] + signed * nx, start[1] + signed * ny)
        rad = abs(signed)
        if radius is not None and abs(rad - float(radius)) > 1e-3 * max(1.0, abs(float(radius))):
            continue
        a0 = math.atan2(start[1] - center[1], start[0] - center[0])
        a1 = math.atan2(end[1] - center[1], end[0] - center[0])
        ccw_tangent = (-math.sin(a0), math.cos(a0))
        cw_tangent = (math.sin(a0), -math.cos(a0))
        if _dot(ccw_tangent, tangent) > 0.999:
            sweep = _ccw_span(a0, a1)
            direction = 1.0
            end_tangent = _unit(-math.sin(a0 + sweep), math.cos(a0 + sweep))
        elif _dot(cw_tangent, tangent) > 0.999:
            sweep = _ccw_span(a1, a0)
            direction = -1.0
            end_tangent = _unit(math.sin(a0 - sweep), -math.cos(a0 - sweep))
        else:
            continue
        if clockwise is True and direction > 0.0:
            continue
        if clockwise is False and direction < 0.0:
            continue
        hint = _sweep_hint(sweep_hint)
        if hint == "cw" and direction > 0.0:
            continue
        if hint == "ccw" and direction < 0.0:
            continue
        candidates.append((sweep, center, rad, a0, direction, end_tangent))
    if not candidates:
        raise ValueError("tangent_arc could not continue the previous tangent to end_mm")
    hint = _sweep_hint(sweep_hint)
    if hint == "long":
        candidates.sort(key=lambda item: item[0], reverse=True)
    else:
        candidates.sort(key=lambda item: item[0])
    sweep, center, rad, a0, direction, end_tangent = candidates[0]
    return center, rad, a0, sweep, direction, end_tangent


def _sweep_hint(value) -> str | None:
    if value is None:
        return None
    if value is True:
        return "cw"
    if value is False:
        return "ccw"
    if isinstance(value, str):
        token = value.strip().lower()
        if token in {"short", "shortest", "minor"}:
            return "short"
        if token in {"long", "longest", "major"}:
            return "long"
        if token in {"cw", "clockwise"}:
            return "cw"
        if token in {"ccw", "counterclockwise", "anticlockwise"}:
            return "ccw"
    raise ValueError("tangent_arc sweep must be short, long, clockwise, or counterclockwise")


def _spline_edge(frame, points, *, closed: bool):
    import nanocct.BRepBuilderAPI as build
    from nanocct.GeomAPI import GeomAPI_PointsToBSpline
    from nanocct.NCollection import NCollection_Array1__gp_Pnt

    poles = list(points)
    if closed and not _near(poles[0], poles[-1]):
        poles.append(poles[0])
    array = NCollection_Array1__gp_Pnt(1, len(poles))
    for index, (u, v) in enumerate(poles, start=1):
        array.SetValue(index, _pnt(frame, u, v))
    builder = GeomAPI_PointsToBSpline(array)
    if not builder.IsDone():
        raise ValueError("spline interpolation failed")
    curve = builder.Curve()
    edge = build.BRepBuilderAPI_MakeEdge(curve)
    if not edge.IsDone():
        raise ValueError("spline did not make an edge")
    end_point = curve.Value(float(curve.LastParameter()))
    prev = curve.Value(float(curve.LastParameter()) - 1e-4 * max(1.0, float(curve.LastParameter()) - float(curve.FirstParameter())))
    # End tangent in sketch UV, recovered from the plane frame.
    end_uv = _uv_of(frame, end_point)
    prev_uv = _uv_of(frame, prev)
    return edge.Edge(), end_uv, _unit(end_uv[0] - prev_uv[0], end_uv[1] - prev_uv[1])


def _orient_wire(wire: Any, frame: dict[str, Any], *, clockwise: bool) -> Any:
    from nanocct.TopoDS import Wire

    area = _wire_signed_area(wire, frame)
    is_clockwise = area < 0.0
    if is_clockwise != clockwise:
        return Wire(wire.Reversed())
    return wire


def _wire_signed_area(wire: Any, frame: dict[str, Any]) -> float:
    # Project wire vertices into sketch UV and use the shoelace area. Circles
    # have two vertices at the seam, so sample edge midpoints as well.
    from nanocct.BRepAdaptor import BRepAdaptor_Curve

    samples = []
    for edge in store.indexed_shapes(wire, "edge"):
        curve = BRepAdaptor_Curve(edge)
        first = float(curve.FirstParameter())
        last = float(curve.LastParameter())
        for step in range(8):
            point = curve.Value(first + (last - first) * step / 8.0)
            samples.append(_uv_of(frame, point))
    if len(samples) < 3:
        return 0.0
    return _signed_area(samples)


def _offset_wire(wire: Any, distance: float, join: str, frame: dict[str, Any]) -> Any:
    import nanocct.BRepOffsetAPI as offset
    import nanocct.GeomAbs as geom
    from nanocct.TopAbs import TopAbs_WIRE
    from nanocct.TopoDS import Wire

    kind = geom.GeomAbs_Arc if join == "arc" else geom.GeomAbs_Intersection
    maker = offset.BRepOffsetAPI_MakeOffset()
    maker.Init(kind)
    maker.AddWire(wire)
    maker.Perform(float(distance))
    if not maker.IsDone():
        raise ValueError(f"2D offset of {distance} mm failed")
    shape = maker.Shape()
    if shape.ShapeType() == TopAbs_WIRE:
        return Wire(shape)
    wires = store.indexed_shapes(shape, "wire")
    if not wires:
        raise ValueError("2D offset produced no wire")
    if len(wires) == 1:
        return wires[0]
    best = None
    best_area = -1.0
    for candidate in wires:
        area = abs(_wire_signed_area(candidate, frame))
        if area > best_area:
            best = candidate
            best_area = area
    if best is None or best_area <= 1e-6:
        raise ValueError("2D offset collapsed the sketch")
    return best


def _arc_end_tangent(start, through, end) -> tuple[float, float]:
    center, radius = _circle_through(start, through, end)
    a0 = math.atan2(start[1] - center[1], start[0] - center[0])
    amid = math.atan2(through[1] - center[1], through[0] - center[0])
    a1 = math.atan2(end[1] - center[1], end[0] - center[0])
    if _ccw_span(a0, amid) <= _ccw_span(a0, a1) + 1e-9:
        return _unit(-math.sin(a1), math.cos(a1))
    return _unit(math.sin(a1), -math.cos(a1))


def _circle_through(a, b, c):
    d = 2.0 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) <= 1e-12:
        raise ValueError("arc points are collinear")
    a2 = a[0] ** 2 + a[1] ** 2
    b2 = b[0] ** 2 + b[1] ** 2
    c2 = c[0] ** 2 + c[1] ** 2
    ux = (a2 * (b[1] - c[1]) + b2 * (c[1] - a[1]) + c2 * (a[1] - b[1])) / d
    uy = (a2 * (c[0] - b[0]) + b2 * (a[0] - c[0]) + c2 * (b[0] - a[0])) / d
    return (ux, uy), math.hypot(a[0] - ux, a[1] - uy)


def _regular_polygon_points(profile: dict[str, Any]) -> list[tuple[float, float]]:
    sides = profile.get("sides")
    if isinstance(sides, bool) or not isinstance(sides, int) or sides < 3:
        raise ValueError("regular_polygon requires sides as an integer >= 3")
    radius = _positive(profile.get("radius_mm"), "radius_mm")
    center = _uv(profile.get("center_mm", [0.0, 0.0]), "center_mm")
    rotation = _finite(profile.get("rotation_deg", 0.0) or 0.0, "rotation_deg")
    points = []
    for index in range(sides):
        angle = math.radians(rotation) + 2.0 * math.pi * index / sides
        points.append((center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle)))
    return points


def _frame(plane, origin_mm, normal, x_dir) -> dict[str, Any]:
    origin = _xyz(origin_mm, "origin_mm", (0.0, 0.0, 0.0))
    if isinstance(plane, dict):
        origin = _xyz(plane.get("origin_mm", list(origin)), "plane.origin_mm", origin)
        normal_v = _xyz(plane.get("normal"), "plane.normal", None)
        x_v = _xyz(plane.get("x_dir"), "plane.x_dir", None)
        label = "custom"
    elif plane in (None, "XY"):
        normal_v, x_v, label = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "XY"
    elif plane == "XZ":
        normal_v, x_v, label = (0.0, -1.0, 0.0), (1.0, 0.0, 0.0), "XZ"
    elif plane == "YZ":
        normal_v, x_v, label = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), "YZ"
    elif plane == "custom":
        normal_v = _xyz(normal, "normal", None)
        x_v = _xyz(x_dir, "x_dir", None)
        label = "custom"
    else:
        raise ValueError("plane must be XY, XZ, YZ, custom, or a plane object")
    if normal is not None and not isinstance(plane, dict) and plane in (None, "custom"):
        normal_v = _xyz(normal, "normal", None)
        label = "custom"
    if x_dir is not None and not isinstance(plane, dict) and plane in (None, "custom"):
        x_v = _xyz(x_dir, "x_dir", None)
        label = "custom"
    normal_u = _normalize(normal_v, "normal")
    x_u = _normalize(_reject(x_v, normal_u), "x_dir")
    y_u = _normalize(_cross(normal_u, x_u), "y_dir")
    return {
        "name": label,
        "origin_mm": list(origin),
        "normal": list(normal_u),
        "x_dir": list(x_u),
        "y_dir": list(y_u),
    }


def _pnt(frame, u, v):
    import nanocct.gp as gp

    origin = frame["origin_mm"]
    x_dir = frame["x_dir"]
    y_dir = frame["y_dir"]
    return gp.gp_Pnt(
        origin[0] + u * x_dir[0] + v * y_dir[0],
        origin[1] + u * x_dir[1] + v * y_dir[1],
        origin[2] + u * x_dir[2] + v * y_dir[2],
    )


def _uv_of(frame, point) -> tuple[float, float]:
    origin = frame["origin_mm"]
    delta = (float(point.X()) - origin[0], float(point.Y()) - origin[1], float(point.Z()) - origin[2])
    u = sum(a * b for a, b in zip(delta, frame["x_dir"]))
    v = sum(a * b for a, b in zip(delta, frame["y_dir"]))
    return u, v


def _svg_scale(contours, scale, fit_width_mm) -> float:
    if fit_width_mm is not None:
        width = _positive(fit_width_mm, "fit_width_mm")
        xs = [x for contour in contours for x, _y in contour]
        span = max(xs) - min(xs)
        if span <= 1e-9:
            raise ValueError("SVG profile has zero width")
        return width / span
    if scale is None:
        return 1.0
    factor = _finite(scale, "scale")
    if factor == 0.0:
        raise ValueError("scale must be non-zero")
    return factor


def _nest_contours(contours):
    ranked = sorted(contours, key=lambda item: abs(_signed_area(item)), reverse=True)
    outers = []
    holes = []
    for contour in ranked:
        probe = contour[0]
        if any(_point_in_contour(probe, outer) for outer in outers):
            holes.append(contour)
        else:
            outers.append(contour)
    return outers, holes


def _point_in_contour(point, contour) -> bool:
    x, y = point
    inside = False
    count = len(contour)
    for index in range(count):
        x1, y1 = contour[index]
        x2, y2 = contour[(index + 1) % count]
        if (y1 > y) != (y2 > y):
            at = (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-30) + x1
            if x < at:
                inside = not inside
    return inside


def _signed_area(points) -> float:
    total = 0.0
    count = len(points)
    for index, (x, y) in enumerate(points):
        nx, ny = points[(index + 1) % count]
        total += x * ny - nx * y
    return total * 0.5


def _dedupe(points):
    cleaned = []
    for point in points:
        item = (float(point[0]), float(point[1]))
        if not cleaned or not _near(cleaned[-1], item):
            cleaned.append(item)
    if len(cleaned) > 1 and _near(cleaned[0], cleaned[-1]):
        cleaned.pop()
    return cleaned


def _near(a, b, tol: float = 1e-6) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _ccw_span(start, end) -> float:
    span = (end - start) % (2.0 * math.pi)
    return span if span > 1e-12 else 2.0 * math.pi


def _unit(x, y) -> tuple[float, float]:
    length = math.hypot(x, y)
    if length <= 1e-12:
        raise ValueError("sketch segment has zero length")
    return x / length, y / length


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1]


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


def _uv(value: Any, label: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{label} must be [u, v] in millimeters")
    return _finite(value[0], f"{label}[0]"), _finite(value[1], f"{label}[1]")


def _uv_list(value: Any, label: str, *, minimum: int) -> list[tuple[float, float]]:
    if not isinstance(value, list) or len(value) < minimum:
        raise ValueError(f"{label} must contain at least {minimum} points")
    return [_uv(item, f"{label}[{index}]") for index, item in enumerate(value)]


def _xyz(value: Any, label: str, default):
    if value is None:
        if default is None:
            raise ValueError(f"{label} is required")
        return default
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be [x, y, z]")
    return tuple(_finite(item, f"{label}[{index}]") for index, item in enumerate(value))


def _normalize(vector, label):
    length = math.sqrt(sum(item * item for item in vector))
    if length <= 1e-12:
        raise ValueError(f"{label} must be a non-zero vector")
    return tuple(item / length for item in vector)


def _reject(vector, normal):
    dot = sum(a * b for a, b in zip(vector, normal))
    return tuple(a - dot * b for a, b in zip(vector, normal))


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )
