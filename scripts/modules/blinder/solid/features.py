# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""3D solid features from named sketches and solids, in millimeters.

Extrude, pocket, revolve, loft, sweep, and shell write a TopoDS_Shape into
the session store. Tessellation stays a separate step unless auto_tessellate
is set.
"""

from __future__ import annotations

import math
from typing import Any

from . import store

_OPERATIONS = ("extrude", "pocket", "revolve", "loft", "sweep", "shell")
_SPINES = ("spline", "helix", "spiral")
_MODES = ("frenet", "corrected_frenet", "fixed_binormal")
_PLANES = ("XY", "XZ", "YZ")


def feature(
    operation: str,
    *,
    name: str | None = None,
    sketch: str | None = None,
    sketches: list[str] | None = None,
    target: str | None = None,
    distance_mm: float | None = None,
    depth_mm: float | None = None,
    through_all: bool = False,
    symmetric: bool = False,
    draft_angle_deg: float | None = None,
    direction: list[float] | None = None,
    axis_origin: list[float] | None = None,
    axis_direction: list[float] | None = None,
    angle_deg: float | None = None,
    ruled: bool = False,
    solid: bool = True,
    spine: str | None = None,
    points: list[list[float]] | None = None,
    radius_mm: float | None = None,
    pitch_mm: float | None = None,
    turns: float | None = None,
    taper_radius_mm: float | None = None,
    inner_radius_mm: float | None = None,
    outer_radius_mm: float | None = None,
    plane: str | None = None,
    origin_mm: list[float] | None = None,
    thickness_mm: float | None = None,
    remove_faces: Any = None,
    mode: str | None = None,
    binormal: list[float] | None = None,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if operation not in _OPERATIONS:
        raise ValueError("operation must be extrude, pocket, revolve, loft, sweep, or shell")
    if not isinstance(through_all, bool):
        raise ValueError("through_all must be a boolean")
    if not isinstance(symmetric, bool):
        raise ValueError("symmetric must be a boolean")
    if not isinstance(ruled, bool):
        raise ValueError("ruled must be a boolean")
    if not isinstance(solid, bool):
        raise ValueError("solid must be a boolean")
    if not isinstance(auto_tessellate, bool):
        raise ValueError("auto_tessellate must be a boolean")

    if operation == "extrude":
        result_name = _name(name)
        shape, recipe = _extrude(
            sketch,
            distance_mm=distance_mm,
            symmetric=symmetric,
            draft_angle_deg=draft_angle_deg,
            direction=direction,
        )
    elif operation == "pocket":
        result_name = _name(name) if name is not None else _name(target)
        shape, recipe = _pocket(
            sketch,
            target,
            depth_mm=depth_mm,
            through_all=through_all,
            direction=direction,
        )
    elif operation == "revolve":
        result_name = _name(name)
        shape, recipe = _revolve(
            sketch,
            axis_origin=axis_origin,
            axis_direction=axis_direction,
            angle_deg=angle_deg,
        )
    elif operation == "loft":
        result_name = _name(name)
        shape, recipe = _loft(sketches, ruled=ruled, solid=solid)
    elif operation == "sweep":
        result_name = _name(name)
        shape, recipe = _sweep(
            sketch,
            spine=spine,
            points=points,
            radius_mm=radius_mm,
            pitch_mm=pitch_mm,
            turns=turns,
            taper_radius_mm=taper_radius_mm,
            inner_radius_mm=inner_radius_mm,
            outer_radius_mm=outer_radius_mm,
            plane=plane,
            origin_mm=origin_mm,
            axis_origin=axis_origin,
            axis_direction=axis_direction,
            mode=mode,
            binormal=binormal,
        )
    else:
        result_name = _name(name) if name is not None else _name(target)
        shape, recipe = _shell(target, thickness_mm=thickness_mm, remove_faces=remove_faces)

    shape = _require_solid(shape, operation)
    record = store.SolidRecord(name=result_name, shape=shape, kind=operation, recipe=recipe)
    store.put(record)
    result = store.inspect_record(record)
    result["operation"] = operation
    if auto_tessellate:
        from .meshing import tessellate_record

        result["mesh"] = tessellate_record(record, mesh_name=result_name)
    return result


def _extrude(
    sketch_name: str | None,
    *,
    distance_mm: float | None,
    symmetric: bool,
    draft_angle_deg: float | None,
    direction: list[float] | None,
) -> tuple[Any, dict[str, Any]]:
    record = store.get_sketch(_name(sketch_name))
    distance = _positive(distance_mm, "distance_mm")
    draft = 0.0 if draft_angle_deg is None else _finite(draft_angle_deg, "draft_angle_deg")
    if abs(draft) >= 80.0:
        raise ValueError("draft_angle_deg must be between -80 and 80")
    axis = _direction(direction, record.plane["normal"], "direction")
    start_shift = -0.5 * distance if symmetric else 0.0
    shape = _extrude_sketch(record, axis, distance, start_shift, draft)
    recipe = {
        "operation": "extrude",
        "sketch": record.name,
        "distance_mm": distance,
        "symmetric": symmetric,
        "draft_angle_deg": draft,
        "direction": list(axis),
    }
    return shape, recipe


def _pocket(
    sketch_name: str | None,
    target_name: str | None,
    *,
    depth_mm: float | None,
    through_all: bool,
    direction: list[float] | None,
) -> tuple[Any, dict[str, Any]]:
    profile = store.get_sketch(_name(sketch_name))
    target = store.get(_name(target_name))
    # A sketch on the top face cuts into the solid, opposite the plane normal.
    axis = _direction(direction, tuple(-item for item in profile.plane["normal"]), "direction")
    if through_all:
        if depth_mm is not None:
            raise ValueError("pocket accepts depth_mm or through_all, not both")
        depth, start_shift = _through_span(target.shape, profile.face, axis)
    else:
        depth = _positive(depth_mm, "depth_mm")
        # Start slightly behind the sketch so the cutter overlaps the solid.
        start_shift = -0.05
        depth = depth + 0.05
    cutter = _extrude_sketch(profile, axis, depth, start_shift, 0.0)
    shape = _cut(target.shape, cutter)
    recipe = {
        "operation": "pocket",
        "sketch": profile.name,
        "target": target.name,
        "depth_mm": None if through_all else float(depth_mm),
        "through_all": through_all,
        "direction": list(axis),
    }
    return shape, recipe


def _revolve(
    sketch_name: str | None,
    *,
    axis_origin: list[float] | None,
    axis_direction: list[float] | None,
    angle_deg: float | None,
) -> tuple[Any, dict[str, Any]]:
    from nanocct.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from nanocct.gp import gp_Ax1, gp_Dir, gp_Pnt

    record = store.get_sketch(_name(sketch_name))
    origin = _xyz(axis_origin, "axis_origin", (0.0, 0.0, 0.0))
    axis = _direction(axis_direction, None, "axis_direction")
    angle = 360.0 if angle_deg is None else _finite(angle_deg, "angle_deg")
    if abs(angle) <= 1e-9 or abs(angle) > 360.0:
        raise ValueError("angle_deg must be in (-360, 0) or (0, 360]")
    revol = BRepPrimAPI_MakeRevol(
        record.face,
        gp_Ax1(gp_Pnt(*origin), gp_Dir(*axis)),
        math.radians(angle),
        True,
    )
    if not revol.IsDone():
        raise ValueError("revolve failed")
    recipe = {
        "operation": "revolve",
        "sketch": record.name,
        "axis_origin": list(origin),
        "axis_direction": list(axis),
        "angle_deg": angle,
    }
    return revol.Shape(), recipe


def _loft(sketch_names: list[str] | None, *, ruled: bool, solid: bool) -> tuple[Any, dict[str, Any]]:
    from nanocct.BRepOffsetAPI import BRepOffsetAPI_ThruSections

    if not isinstance(sketch_names, list) or len(sketch_names) < 2:
        raise ValueError("loft requires sketches with at least two sketch names")
    records = [store.get_sketch(_name(item)) for item in sketch_names]
    builder = BRepOffsetAPI_ThruSections(bool(solid), bool(ruled), 1.0e-6)
    builder.CheckCompatibility(True)
    for record in records:
        if record.hole_wires:
            raise ValueError(f"loft sketch {record.name!r} must not contain holes")
        if len(record.outer_wires) != 1:
            raise ValueError(f"loft sketch {record.name!r} must have one outer wire")
        builder.AddWire(record.outer_wires[0])
    builder.Build()
    if not builder.IsDone():
        raise ValueError("loft failed")
    recipe = {
        "operation": "loft",
        "sketches": [record.name for record in records],
        "ruled": ruled,
        "solid": solid,
    }
    return builder.Shape(), recipe


def _sweep(
    sketch_name: str | None,
    *,
    spine: str | None,
    points: list[list[float]] | None,
    radius_mm: float | None,
    pitch_mm: float | None,
    turns: float | None,
    taper_radius_mm: float | None,
    inner_radius_mm: float | None,
    outer_radius_mm: float | None,
    plane: str | None,
    origin_mm: list[float] | None,
    axis_origin: list[float] | None,
    axis_direction: list[float] | None,
    mode: str | None,
    binormal: list[float] | None,
) -> tuple[Any, dict[str, Any]]:
    from nanocct.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from nanocct.gp import gp_Dir

    profile = store.get_sketch(_name(sketch_name))
    if profile.hole_wires:
        raise ValueError("sweep profile must not contain holes")
    if len(profile.outer_wires) != 1:
        raise ValueError("sweep profile must have one outer wire")
    if spine not in _SPINES:
        raise ValueError("spine must be spline, helix, or spiral")

    wire, start, tangent, default_binormal, spine_recipe = _spine_wire(
        spine,
        points=points,
        radius_mm=radius_mm,
        pitch_mm=pitch_mm,
        turns=turns,
        taper_radius_mm=taper_radius_mm,
        inner_radius_mm=inner_radius_mm,
        outer_radius_mm=outer_radius_mm,
        plane=plane,
        origin_mm=origin_mm,
        axis_origin=axis_origin,
        axis_direction=axis_direction,
    )
    sweep_mode = mode or ("fixed_binormal" if spine == "spiral" else "corrected_frenet")
    if sweep_mode not in _MODES:
        raise ValueError("mode must be frenet, corrected_frenet, or fixed_binormal")
    fixed = None
    if sweep_mode == "fixed_binormal" or binormal is not None:
        fixed = _direction(binormal, default_binormal, "binormal")
        sweep_mode = "fixed_binormal"

    placed = _place_profile(profile, start, tangent, fixed)
    builder = BRepOffsetAPI_MakePipeShell(wire)
    if sweep_mode == "frenet":
        builder.SetMode(True)
    elif sweep_mode == "corrected_frenet":
        builder.SetMode(False)
    else:
        builder.SetMode(gp_Dir(*fixed))
    builder.Add(placed, False, False)
    builder.Build()
    if not builder.IsDone():
        raise ValueError("sweep failed")
    if not builder.MakeSolid():
        raise ValueError("sweep profile did not close into a solid")
    recipe = {
        "operation": "sweep",
        "sketch": profile.name,
        "spine": spine,
        "mode": sweep_mode,
        "binormal": None if fixed is None else list(fixed),
        **spine_recipe,
    }
    return builder.Shape(), recipe


def _shell(
    target_name: str | None,
    *,
    thickness_mm: float | None,
    remove_faces: Any,
) -> tuple[Any, dict[str, Any]]:
    from nanocct.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
    from nanocct.GeomAbs import GeomAbs_Intersection
    from nanocct.NCollection import NCollection_List__TopoDS_Shape

    target = store.get(_name(target_name))
    thickness = _finite(thickness_mm, "thickness_mm")
    if thickness == 0.0:
        raise ValueError("thickness_mm must be non-zero")
    faces = store.indexed_shapes(target.shape, "face")
    selected = _select_faces(target, faces, remove_faces)
    closing = NCollection_List__TopoDS_Shape()
    for index in selected:
        closing.Append(faces[index])
    maker = BRepOffsetAPI_MakeThickSolid()
    maker.MakeThickSolidByJoin(
        target.shape,
        closing,
        float(thickness),
        1.0e-3,
        Join=GeomAbs_Intersection,
    )
    if not maker.IsDone():
        raise ValueError("shell failed")
    recipe = {
        "operation": "shell",
        "target": target.name,
        "thickness_mm": thickness,
        "remove_faces": selected,
    }
    return maker.Shape(), recipe


def _extrude_sketch(record: store.SketchRecord, axis, distance: float, start_shift: float, draft_deg: float) -> Any:
    faces = store.indexed_shapes(record.face, "face")
    if not faces:
        raise ValueError(f"sketch {record.name!r} has no face")
    solids = [
        _extrude_face(record, face, axis, distance, start_shift, draft_deg)
        for face in faces
    ]
    shape = solids[0]
    for extra in solids[1:]:
        shape = _fuse(shape, extra)
    return shape


def _extrude_face(record, face, axis, distance: float, start_shift: float, draft_deg: float) -> Any:
    from nanocct.BRepPrimAPI import BRepPrimAPI_MakePrism
    from nanocct.gp import gp_Vec

    placed = face if abs(start_shift) <= 1e-12 else _translate(face, axis, start_shift)
    if abs(draft_deg) <= 1e-12:
        prism = BRepPrimAPI_MakePrism(placed, gp_Vec(*(distance * item for item in axis)), True)
        if not prism.IsDone():
            raise ValueError("extrude failed")
        return prism.Shape()
    return _draft_extrude(record, placed, axis, distance, draft_deg)


def _draft_extrude(record, face, axis, distance: float, draft_deg: float) -> Any:
    from nanocct.TopoDS import Wire

    from .sketch import _offset_wire, _orient_wire

    if len(record.outer_wires) != 1 or len(store.indexed_shapes(face, "face")) != 1:
        raise ValueError("draft extrude requires a sketch with one outer profile")
    delta = distance * math.tan(math.radians(draft_deg))
    shift = _axis_shift(face, record.face, axis)
    start_frame = _frame_shifted(record.plane, axis, shift)
    end_frame = _frame_shifted(record.plane, axis, shift + distance)
    outer = record.outer_wires[0] if abs(shift) <= 1e-12 else Wire(_translate(record.outer_wires[0], axis, shift))
    holes = [
        wire if abs(shift) <= 1e-12 else Wire(_translate(wire, axis, shift))
        for wire in record.hole_wires
    ]
    end_outer = Wire(_orient_wire(_offset_wire(outer, delta, "intersection", end_frame), end_frame, clockwise=False))
    end_outer = Wire(_translate(end_outer, axis, distance))
    solid = _loft_wires(Wire(outer), end_outer)
    for hole in holes:
        # Positive draft enlarges the pad. The hole grows with it so the wall
        # keeps the same draft. Hole wires are clockwise, so the offset sign flips.
        end_hole = Wire(_orient_wire(_offset_wire(hole, -delta, "intersection", end_frame), end_frame, clockwise=True))
        cutter = _loft_wires(
            Wire(_translate(hole, axis, -0.05)),
            Wire(_translate(end_hole, axis, distance + 0.05)),
        )
        solid = _cut(solid, cutter)
    return solid


def _loft_wires(start_wire, end_wire) -> Any:
    from nanocct.BRepOffsetAPI import BRepOffsetAPI_ThruSections

    builder = BRepOffsetAPI_ThruSections(True, True, 1.0e-6)
    builder.AddWire(start_wire)
    builder.AddWire(end_wire)
    builder.Build()
    if not builder.IsDone():
        raise ValueError("draft extrude failed")
    return builder.Shape()


def _spine_wire(
    spine: str,
    *,
    points,
    radius_mm,
    pitch_mm,
    turns,
    taper_radius_mm,
    inner_radius_mm,
    outer_radius_mm,
    plane,
    origin_mm,
    axis_origin,
    axis_direction,
):
    if spine == "spline":
        samples = _point_list(points, "points", minimum=2)
        wire = _wire_from_points(samples)
        start = samples[0]
        tangent = _normalize(_sub(samples[1], samples[0]), "spline tangent")
        return wire, start, tangent, (0.0, 0.0, 1.0), {"points": [list(item) for item in samples]}

    turn_count = _positive(turns, "turns")
    origin = _xyz(origin_mm if origin_mm is not None else axis_origin, "origin_mm", (0.0, 0.0, 0.0))
    if spine == "helix":
        radius = _positive(radius_mm, "radius_mm")
        pitch = _finite(pitch_mm, "pitch_mm")
        if pitch == 0.0:
            raise ValueError("pitch_mm must be non-zero")
        end_radius = radius if taper_radius_mm is None else _positive(taper_radius_mm, "taper_radius_mm")
        axis = _direction(axis_direction, (0.0, 0.0, 1.0), "axis_direction")
        samples = _helix_points(origin, axis, radius, end_radius, pitch, turn_count)
        wire = _wire_from_points(samples)
        tangent = _normalize(_sub(samples[1], samples[0]), "helix tangent")
        return wire, samples[0], tangent, axis, {
            "radius_mm": radius,
            "taper_radius_mm": end_radius,
            "pitch_mm": pitch,
            "turns": turn_count,
            "origin_mm": list(origin),
            "axis_direction": list(axis),
        }

    inner = _positive(inner_radius_mm, "inner_radius_mm")
    outer = _positive(outer_radius_mm, "outer_radius_mm")
    if outer <= inner:
        raise ValueError("outer_radius_mm must be greater than inner_radius_mm")
    frame = _plane_frame(plane, origin)
    samples = _spiral_points(frame, inner, outer, turn_count)
    wire = _wire_from_points(samples)
    tangent = _normalize(_sub(samples[1], samples[0]), "spiral tangent")
    return wire, samples[0], tangent, tuple(frame["normal"]), {
        "inner_radius_mm": inner,
        "outer_radius_mm": outer,
        "turns": turn_count,
        "plane": frame["name"],
        "origin_mm": list(origin),
    }


def _helix_points(origin, axis, radius, end_radius, pitch, turns):
    x_dir, y_dir = _basis(axis)
    steps = max(24, int(math.ceil(turns * 32)))
    points = []
    for index in range(steps + 1):
        t = index / steps
        angle = 2.0 * math.pi * turns * t
        radial = radius + (end_radius - radius) * t
        rise = pitch * turns * t
        points.append((
            origin[0] + radial * (math.cos(angle) * x_dir[0] + math.sin(angle) * y_dir[0]) + rise * axis[0],
            origin[1] + radial * (math.cos(angle) * x_dir[1] + math.sin(angle) * y_dir[1]) + rise * axis[1],
            origin[2] + radial * (math.cos(angle) * x_dir[2] + math.sin(angle) * y_dir[2]) + rise * axis[2],
        ))
    return points


def _spiral_points(frame, inner, outer, turns):
    steps = max(48, int(math.ceil(turns * 48)))
    points = []
    origin = frame["origin_mm"]
    for index in range(steps + 1):
        t = index / steps
        angle = 2.0 * math.pi * turns * t
        radial = inner + (outer - inner) * t
        u = radial * math.cos(angle)
        v = radial * math.sin(angle)
        points.append((
            origin[0] + u * frame["x_dir"][0] + v * frame["y_dir"][0],
            origin[1] + u * frame["x_dir"][1] + v * frame["y_dir"][1],
            origin[2] + u * frame["x_dir"][2] + v * frame["y_dir"][2],
        ))
    return points


def _wire_from_points(points):
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from nanocct.GeomAPI import GeomAPI_Interpolate
    from nanocct.NCollection import NCollection_HArray1__gp_Pnt
    from nanocct.gp import gp_Pnt

    if len(points) == 2:
        edge = BRepBuilderAPI_MakeEdge(gp_Pnt(*points[0]), gp_Pnt(*points[1])).Edge()
        maker = BRepBuilderAPI_MakeWire(edge)
        if not maker.IsDone():
            raise ValueError("spline spine wire failed")
        return maker.Wire()
    array = NCollection_HArray1__gp_Pnt(1, len(points))
    for index, point in enumerate(points, start=1):
        array.SetValue(index, gp_Pnt(*point))
    fitted = GeomAPI_Interpolate(array, False, 1.0e-6)
    fitted.Perform()
    if not fitted.IsDone():
        raise ValueError("spine curve fit failed")
    edge = BRepBuilderAPI_MakeEdge(fitted.Curve()).Edge()
    maker = BRepBuilderAPI_MakeWire(edge)
    if not maker.IsDone():
        raise ValueError("spine wire failed")
    return maker.Wire()


def _place_profile(record, start, tangent, binormal):
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Transform
    from nanocct.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf

    if binormal is None:
        # Corrected Frenet still needs a stable profile. Align the sketch normal
        # with the spine tangent and keep the sketch X direction as close as possible.
        x_axis = _normalize(_reject(record.plane["x_dir"], tangent), "profile x")
    else:
        normal_b = _normalize(binormal, "binormal")
        if abs(_dot(normal_b, tangent)) > 0.98:
            raise ValueError("binormal must not be parallel to the spine tangent")
        x_axis = _normalize(_cross(normal_b, tangent), "profile x")
    source = gp_Ax3(
        gp_Pnt(*record.plane["origin_mm"]),
        gp_Dir(*record.plane["normal"]),
        gp_Dir(*record.plane["x_dir"]),
    )
    target = gp_Ax3(gp_Pnt(*start), gp_Dir(*tangent), gp_Dir(*x_axis))
    trsf = gp_Trsf()
    trsf.SetDisplacement(source, target)
    moved = BRepBuilderAPI_Transform(record.face, trsf, True)
    if not moved.IsDone():
        raise ValueError("sweep profile placement failed")
    wires = store.indexed_shapes(moved.Shape(), "wire")
    if len(wires) != 1:
        raise ValueError("sweep profile placement lost the profile wire")
    return wires[0]


def _select_faces(record, faces, remove_faces) -> list[int]:
    if remove_faces is None:
        return []
    items = remove_faces if isinstance(remove_faces, list) else [remove_faces]
    if not items:
        return []
    selected: list[int] = []
    descriptors = [
        store.face_descriptor(face, index, record.face_tags.get(index))
        for index, face in enumerate(faces)
    ]
    for item in items:
        if isinstance(item, bool):
            raise ValueError("remove_faces entries must be face indices or top/bottom")
        if isinstance(item, int):
            if item < 0 or item >= len(faces):
                raise ValueError(f"face index {item} is outside 0..{len(faces) - 1}")
            selected.append(item)
            continue
        if not isinstance(item, str):
            raise ValueError("remove_faces entries must be face indices or top/bottom")
        label = item.strip().lower()
        if label not in {"top", "bottom"}:
            raise ValueError("remove_faces names must be top or bottom")
        selected.append(_extreme_face(descriptors, label))
    # Keep order stable and unique.
    unique = []
    for index in selected:
        if index not in unique:
            unique.append(index)
    return unique


def _extreme_face(descriptors, label: str) -> int:
    want = 1.0 if label == "top" else -1.0
    best = None
    best_z = None
    for item in descriptors:
        normal = item.get("normal") or [0.0, 0.0, 0.0]
        if normal[2] * want < 0.7:
            continue
        z = item["centroid_mm"][2]
        if best is None or (z > best_z if label == "top" else z < best_z):
            best = item["index"]
            best_z = z
    if best is None:
        raise ValueError(f"no {label} face found")
    return best


def _through_span(shape, face, axis) -> tuple[float, float]:
    box = store._bbox(shape)
    corners = [
        (box[0], box[1], box[2]),
        (box[0], box[1], box[5]),
        (box[0], box[4], box[2]),
        (box[0], box[4], box[5]),
        (box[3], box[1], box[2]),
        (box[3], box[1], box[5]),
        (box[3], box[4], box[2]),
        (box[3], box[4], box[5]),
    ]
    projections = [_dot(corner, axis) for corner in corners]
    face_box = store._bbox(face)
    face_corners = [
        (face_box[0], face_box[1], face_box[2]),
        (face_box[3], face_box[4], face_box[5]),
    ]
    face_proj = [_dot(corner, axis) for corner in face_corners]
    start = min(face_proj) - 0.05
    end = max(projections) + 0.05
    depth = end - start
    if depth <= 0.1:
        raise ValueError("through_all pocket depth is empty")
    # _extrude_sketch applies start_shift along axis from the sketch face.
    sketch_proj = sum(face_proj) / len(face_proj)
    return depth, start - sketch_proj


def _require_solid(shape, operation: str) -> Any:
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
    if abs(float(props.Mass())) <= 1e-8:
        raise ValueError(f"{operation} produced a zero-volume solid")
    if float(props.Mass()) < 0.0:
        shape = shape.Reversed()
    if not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"{operation} produced an invalid solid")
    return shape


def _cut(base, tool) -> Any:
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Cut

    cut = BRepAlgoAPI_Cut(base, tool)
    if not cut.IsDone():
        raise ValueError("boolean cut failed")
    return cut.Shape()


def _fuse(base, tool) -> Any:
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Fuse

    fused = BRepAlgoAPI_Fuse(base, tool)
    if not fused.IsDone():
        raise ValueError("boolean fuse failed")
    return fused.Shape()


def _translate(shape, axis, distance: float) -> Any:
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Transform
    from nanocct.gp import gp_Trsf, gp_Vec

    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(*(distance * item for item in axis)))
    moved = BRepBuilderAPI_Transform(shape, trsf, True)
    if not moved.IsDone():
        raise ValueError("shape translation failed")
    return moved.Shape()


def _axis_shift(moved, original, axis) -> float:
    before = store._bbox(original)
    after = store._bbox(moved)
    start = (
        0.5 * (before[0] + before[3]),
        0.5 * (before[1] + before[4]),
        0.5 * (before[2] + before[5]),
    )
    end = (
        0.5 * (after[0] + after[3]),
        0.5 * (after[1] + after[4]),
        0.5 * (after[2] + after[5]),
    )
    return _dot(_sub(end, start), axis)


def _frame_shifted(frame, axis, distance: float) -> dict[str, Any]:
    origin = frame["origin_mm"]
    shifted = dict(frame)
    shifted["origin_mm"] = [
        origin[0] + distance * axis[0],
        origin[1] + distance * axis[1],
        origin[2] + distance * axis[2],
    ]
    return shifted


def _plane_frame(plane, origin) -> dict[str, Any]:
    label = "XY" if plane is None else plane
    if label not in _PLANES:
        raise ValueError("plane must be XY, XZ, or YZ")
    if label == "XY":
        normal, x_dir, y_dir = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    elif label == "XZ":
        normal, x_dir, y_dir = (0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    else:
        normal, x_dir, y_dir = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    return {"name": label, "origin_mm": list(origin), "normal": normal, "x_dir": x_dir, "y_dir": y_dir}


def _basis(axis):
    helper = (0.0, 0.0, 1.0) if abs(axis[2]) < 0.9 else (1.0, 0.0, 0.0)
    x_dir = _normalize(_cross(helper, axis), "axis basis")
    y_dir = _normalize(_cross(axis, x_dir), "axis basis")
    return x_dir, y_dir


def _point_list(value, label: str, *, minimum: int):
    if not isinstance(value, list) or len(value) < minimum:
        raise ValueError(f"{label} must contain at least {minimum} points")
    return [_xyz(item, f"{label}[{index}]", None) for index, item in enumerate(value)]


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


def _xyz(value: Any, label: str, default):
    if value is None:
        if default is None:
            raise ValueError(f"{label} is required")
        return default
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be [x, y, z]")
    return tuple(_finite(item, f"{label}[{index}]") for index, item in enumerate(value))


def _direction(value, default, label: str):
    if value is None:
        if default is None:
            raise ValueError(f"{label} is required")
        return _normalize(default, label)
    return _normalize(_xyz(value, label, None), label)


def _normalize(vector, label: str):
    length = math.sqrt(sum(item * item for item in vector))
    if length <= 1e-12:
        raise ValueError(f"{label} must be a non-zero vector")
    return tuple(item / length for item in vector)


def _reject(vector, normal):
    dot = _dot(vector, normal)
    rejected = tuple(a - dot * b for a, b in zip(vector, normal))
    if math.sqrt(sum(item * item for item in rejected)) <= 1e-8:
        helper = (0.0, 0.0, 1.0) if abs(normal[2]) < 0.9 else (1.0, 0.0, 0.0)
        rejected = _cross(helper, normal)
    return rejected


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
