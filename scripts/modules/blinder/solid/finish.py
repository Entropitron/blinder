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
    "outer_perimeter",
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
    skip_failed_edges: bool = False,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if operation not in _OPERATIONS:
        raise ValueError("operation must be fillet or chamfer")
    if not isinstance(auto_tessellate, bool):
        raise ValueError("auto_tessellate must be a boolean")
    if not isinstance(skip_failed_edges, bool):
        raise ValueError("skip_failed_edges must be a boolean")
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
    skipped_edges: list[int] = []
    failed_reasons: dict[int, str] = {}
    if operation == "fillet":
        shape, applied_edges, skipped_edges, failed_reasons = _run_fillet(
            record.shape,
            matched,
            radius_mm,
            skip_failed_edges=skip_failed_edges,
        )
        recipe = {
            "operation": "fillet",
            "radius_mm": float(radius_mm),
            "selector": selector,
            "skip_failed_edges": skip_failed_edges,
        }
    else:
        shape, applied_edges, skipped_edges, failed_reasons = _run_chamfer(
            record,
            matched,
            distance_mm=distance_mm,
            distance1_mm=distance1_mm,
            distance2_mm=distance2_mm,
            angle_deg=angle_deg,
            skip_failed_edges=skip_failed_edges,
        )
        recipe = {
            "operation": "chamfer",
            "selector": selector,
            "distance_mm": distance_mm,
            "distance1_mm": distance1_mm,
            "distance2_mm": distance2_mm,
            "angle_deg": angle_deg,
            "skip_failed_edges": skip_failed_edges,
        }
    shape = _require_solid(shape, operation, check_mesh=bool(applied_edges))
    if not applied_edges:
        shape = store._copy_shape(record.shape)
    result_name = record.name if output_name is None else _name(output_name)
    stored = store.SolidRecord(name=result_name, shape=shape, kind=operation, recipe=recipe)
    store.put(stored)
    result = store.inspect_record(stored)
    result["operation"] = operation
    result["matched_edges"] = len(matched)
    result["edge_indices"] = [item["index"] for item in matched]
    result["applied_edges"] = applied_edges
    result["applied_count"] = len(applied_edges)
    result["skipped_edges"] = skipped_edges
    result["skipped_count"] = len(skipped_edges)
    result["watertight"] = True
    if failed_reasons:
        result["failed_reasons"] = {str(k): v for k, v in failed_reasons.items()}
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
            "selector must be all, top, bottom, vertical, horizontal, outer, outer_perimeter, inner, concave, convex, or indices"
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
    if selector == "outer_perimeter":
        return _outer_perimeter(record, row, face, tol)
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


def _outer_wire(face):
    try:
        from nanocct.BRepTools import BRepTools

        wire = BRepTools.OuterWire_s(face)
        if wire is not None and not wire.IsNull():
            return wire
    except Exception:
        pass
    wires = store.indexed_shapes(face, "wire")
    if not wires:
        return None
    return max(wires, key=lambda wire: abs(_wire_length(wire)))


def _distinct_adjacent(row) -> list[Any]:
    distinct = []
    for item in row["adjacent"]:
        if not any(item.IsSame(other) for other in distinct):
            distinct.append(item)
    return distinct


def _outer_perimeter(record, row, face, tol: float) -> bool:
    # Skip seam/smooth edges (e.g. cylinder seam where one face meets itself).
    if len(_distinct_adjacent(row)) < 2:
        return False
    if row.get("dihedral_deg") is not None and row["dihedral_deg"] < 1.0:
        return False
    if face is not None:
        return _rim(record, row, "outer", face, tol)
    # Without an explicit face, select outer boundary loops on top/bottom cap faces
    # while never touching internal boolean bore/hole rims or bore seam edges.
    box = store._bbox(record.shape)
    z_mid = row["midpoint_mm"][2]
    caps: list[str] = []
    if abs(z_mid - box[5]) <= tol:
        caps.append("top")
    if abs(z_mid - box[2]) <= tol:
        caps.append("bottom")
    if not caps:
        return False
    for cap in caps:
        if not _on_cap(record, row, cap, tol):
            continue
        host = _cap_face(record, cap, tol)
        outer = _outer_wire(host)
        if outer is not None and any(edge.IsSame(row["edge"]) for edge in store.indexed_shapes(outer, "edge")):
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
    outer = _outer_wire(host)
    if outer is None:
        return False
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


def _occt_fillet_diagnostics(maker, matched) -> tuple[list[int], str]:
    reasons: list[str] = []
    faulty_contours: set[int] = set()
    try:
        nb_faulty = int(maker.NbFaultyContours())
        for idx in range(1, nb_faulty + 1):
            ic = int(maker.FaultyContour(idx))
            faulty_contours.add(ic)
            try:
                status = maker.StripeStatus(ic)
                reasons.append(f"contour {ic}: {status}")
            except Exception:
                reasons.append(f"contour {ic} failed")
    except Exception:
        pass
    try:
        nb_verts = int(maker.NbFaultyVertices())
        if nb_verts > 0:
            reasons.append(f"{nb_verts} faulty vertex/vertices")
    except Exception:
        pass
    failing_indices: list[int] = []
    if faulty_contours:
        for row in matched:
            try:
                ic = int(maker.Contour(row["edge"]))
                if ic in faulty_contours:
                    failing_indices.append(row["index"])
            except Exception:
                pass
    return failing_indices, "; ".join(reasons)


def _try_fillet_once(shape, rows, radius: float, *, check_mesh: bool = False) -> tuple[Any | None, list[int], str]:
    from nanocct.BRepFilletAPI import BRepFilletAPI_MakeFillet

    maker = BRepFilletAPI_MakeFillet(shape)
    for row in rows:
        maker.Add(radius, row["edge"])
    try:
        maker.Build()
    except Exception as exc:
        return None, [row["index"] for row in rows], f"OCCT exception: {exc}"
    if not maker.IsDone():
        failing, diag = _occt_fillet_diagnostics(maker, rows)
        reason = diag or "OCCT BRepFilletAPI_MakeFillet.IsDone() returned False (radius may exceed adjacent face/edge bounds)"
        return None, failing, reason
    try:
        result_shape = _require_solid(maker.Shape(), "fillet", check_mesh=check_mesh)
    except Exception as exc:
        return None, [row["index"] for row in rows], str(exc)
    return result_shape, [], ""


def _try_chamfer_once(
    shape,
    rows,
    *,
    mode: str,
    d1: float,
    d2: float,
    angle: float,
    check_mesh: bool = False,
) -> tuple[Any | None, list[int], str]:
    from nanocct.BRepFilletAPI import BRepFilletAPI_MakeChamfer

    maker = BRepFilletAPI_MakeChamfer(shape)
    try:
        if mode == "angled":
            for row in rows:
                maker.AddDA(d1, angle, row["edge"], _chamfer_face(row))
        elif mode == "asymmetric":
            for row in rows:
                maker.Add(d1, d2, row["edge"], _chamfer_face(row))
        else:
            for row in rows:
                maker.Add(d1, row["edge"])
        maker.Build()
    except Exception as exc:
        return None, [row["index"] for row in rows], f"OCCT exception: {exc}"
    if not maker.IsDone():
        reason = (
            "OCCT BRepFilletAPI_MakeChamfer.IsDone() returned False "
            "(distance may exceed adjacent face/edge bounds or encounter a seam/smooth edge)"
        )
        return None, [], reason
    try:
        result_shape = _require_solid(maker.Shape(), "chamfer", check_mesh=check_mesh)
    except Exception as exc:
        return None, [row["index"] for row in rows], str(exc)
    return result_shape, [], ""


def _find_matching_row(current_rows: list[dict[str, Any]], target_row: dict[str, Any], tol: float = 0.05):
    tx, ty, tz = target_row["midpoint_mm"]
    tlen = target_row["length_mm"]
    best = None
    best_dist = tol
    for cand in current_rows:
        cx, cy, cz = cand["midpoint_mm"]
        dist = math.sqrt((cx - tx) ** 2 + (cy - ty) ** 2 + (cz - tz) ** 2)
        if dist <= best_dist and abs(cand["length_mm"] - tlen) <= max(0.05, tlen * 0.1):
            best_dist = dist
            best = cand
    return best


def _format_failure(operation: str, total: int, failing_indices: list[int], reason: str, failed_reasons: dict[int, str]) -> str:
    if failing_indices:
        idx_str = ", ".join(str(i) for i in failing_indices[:16])
        if len(failing_indices) > 16:
            idx_str += f", ... (+{len(failing_indices) - 16} more)"
        detail = reason
        if not detail and failed_reasons:
            first_key = failing_indices[0]
            detail = failed_reasons.get(first_key, "")
        return f"{operation} failed on {len(failing_indices)}/{total} edge(s) [{idx_str}]: {detail}"
    return f"{operation} failed on {total} edge(s): {reason}"


def _run_fillet(shape, matched, radius_mm, *, skip_failed_edges: bool) -> tuple[Any, list[int], list[int], dict[int, str]]:
    radius = _positive(radius_mm, "radius_mm")
    result_shape, failing, reason = _try_fillet_once(shape, matched, radius, check_mesh=True)
    if result_shape is not None:
        return result_shape, [row["index"] for row in matched], [], {}

    # Probe individual edges to surface exact failing indices and OCCT reasons.
    passing_rows = []
    skipped: list[int] = []
    failed_reasons: dict[int, str] = {}
    for row in matched:
        single_shape, _, single_reason = _try_fillet_once(shape, [row], radius)
        if single_shape is not None:
            passing_rows.append(row)
        else:
            skipped.append(row["index"])
            failed_reasons[row["index"]] = single_reason or reason

    if not skip_failed_edges:
        report_indices = skipped or failing or [row["index"] for row in matched]
        raise ValueError(_format_failure("fillet", len(matched), report_indices, reason, failed_reasons))

    if not passing_rows:
        return shape, [], skipped, failed_reasons

    # Try applying all individually-valid edges together first.
    batch_shape, _, _ = _try_fillet_once(shape, passing_rows, radius, check_mesh=True)
    if batch_shape is not None:
        return batch_shape, [row["index"] for row in passing_rows], skipped, failed_reasons

    # Fallback: apply valid edges sequentially against the evolving shape.
    current = shape
    applied: list[int] = []
    for row in passing_rows:
        temp_rec = store.SolidRecord(name="_tmp", shape=current, kind="fillet", recipe={})
        cand = _find_matching_row(_edge_rows(temp_rec), row)
        if cand is None:
            skipped.append(row["index"])
            failed_reasons[row["index"]] = "edge consumed or altered by prior fillet"
            continue
        next_shape, _, step_reason = _try_fillet_once(current, [cand], radius)
        if next_shape is not None:
            current = next_shape
            applied.append(row["index"])
        else:
            skipped.append(row["index"])
            failed_reasons[row["index"]] = step_reason or reason
    if not applied:
        return shape, [], skipped, failed_reasons
    return current, applied, skipped, failed_reasons


def _run_chamfer(
    record,
    matched,
    *,
    distance_mm,
    distance1_mm,
    distance2_mm,
    angle_deg,
    skip_failed_edges: bool,
) -> tuple[Any, list[int], list[int], dict[int, str]]:
    asymmetric = distance1_mm is not None or distance2_mm is not None
    angled = angle_deg is not None
    if asymmetric and angled:
        raise ValueError("chamfer accepts distance1_mm/distance2_mm or angle_deg, not both")
    d1 = 0.0
    d2 = 0.0
    angle = 0.0
    if angled:
        mode = "angled"
        d1 = _positive(distance_mm, "distance_mm")
        angle = math.radians(_finite(angle_deg, "angle_deg"))
        if abs(angle) <= 1e-6 or abs(angle) >= math.pi / 2.0:
            raise ValueError("angle_deg must be between 0 and 90")
    elif asymmetric:
        mode = "asymmetric"
        d1 = _positive(distance1_mm, "distance1_mm")
        d2 = _positive(distance2_mm, "distance2_mm")
    else:
        mode = "symmetric"
        d1 = _positive(distance_mm, "distance_mm")

    result_shape, failing, reason = _try_chamfer_once(
        record.shape, matched, mode=mode, d1=d1, d2=d2, angle=angle, check_mesh=True
    )
    if result_shape is not None:
        return result_shape, [row["index"] for row in matched], [], {}

    passing_rows = []
    skipped: list[int] = []
    failed_reasons: dict[int, str] = {}
    for row in matched:
        single_shape, _, single_reason = _try_chamfer_once(
            record.shape, [row], mode=mode, d1=d1, d2=d2, angle=angle
        )
        if single_shape is not None:
            passing_rows.append(row)
        else:
            skipped.append(row["index"])
            failed_reasons[row["index"]] = single_reason or reason

    if not skip_failed_edges:
        report_indices = skipped or failing or [row["index"] for row in matched]
        raise ValueError(_format_failure("chamfer", len(matched), report_indices, reason, failed_reasons))

    if not passing_rows:
        return record.shape, [], skipped, failed_reasons

    batch_shape, _, _ = _try_chamfer_once(
        record.shape, passing_rows, mode=mode, d1=d1, d2=d2, angle=angle, check_mesh=True
    )
    if batch_shape is not None:
        return batch_shape, [row["index"] for row in passing_rows], skipped, failed_reasons

    current = record.shape
    applied: list[int] = []
    for row in passing_rows:
        temp_rec = store.SolidRecord(name="_tmp", shape=current, kind="chamfer", recipe={})
        cand = _find_matching_row(_edge_rows(temp_rec), row)
        if cand is None:
            skipped.append(row["index"])
            failed_reasons[row["index"]] = "edge consumed or altered by prior chamfer"
            continue
        next_shape, _, step_reason = _try_chamfer_once(current, [cand], mode=mode, d1=d1, d2=d2, angle=angle)
        if next_shape is not None:
            current = next_shape
            applied.append(row["index"])
        else:
            skipped.append(row["index"])
            failed_reasons[row["index"]] = step_reason or reason
    if not applied:
        return record.shape, [], skipped, failed_reasons
    return current, applied, skipped, failed_reasons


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


def _brep_watertight_diagnostics(shape: Any) -> tuple[int, int, int]:
    from nanocct.BRep import BRep_Tool

    boundary = 0
    non_manifold = 0
    for edge, faces in store.edge_faces(shape):
        if BRep_Tool.Degenerated_s(edge):
            continue
        count = len(faces)
        if count < 2:
            boundary += 1
        elif count > 2:
            non_manifold += 1
    open_shells = sum(1 for shell in store.indexed_shapes(shape, "shell") if not shell.Closed())
    return boundary, non_manifold, open_shells


def _mesh_watertight_diagnostics(shape: Any) -> tuple[int, int]:
    from nanocct.BRep import BRep_Tool
    from nanocct.BRepMesh import BRepMesh_IncrementalMesh
    from nanocct.TopAbs import TopAbs_REVERSED
    from nanocct.TopLoc import TopLoc_Location

    mesher = BRepMesh_IncrementalMesh(shape, 0.1, False, math.radians(20.0), True)
    mesher.Perform()
    if not mesher.IsDone():
        return 1, 0

    weld: dict[tuple[int, int, int], int] = {}
    next_vid = 0
    edge_uses: dict[tuple[int, int], int] = {}
    seen_tris: set[tuple[int, int, int]] = set()
    for face in store.indexed_shapes(shape, "face"):
        location = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, location)
        if tri is None:
            return 1, 0
        reversed_face = face.Orientation() == TopAbs_REVERSED
        identity = location.IsIdentity()
        trsf = None if identity else location.Transformation()
        local_to_global: dict[int, int] = {}
        for idx in range(1, tri.NbNodes() + 1):
            pt = tri.Node(idx)
            if not identity:
                pt = pt.Transformed(trsf)
            key = (
                int(round(float(pt.X()) * 1_000_000.0)),
                int(round(float(pt.Y()) * 1_000_000.0)),
                int(round(float(pt.Z()) * 1_000_000.0)),
            )
            vid = weld.get(key)
            if vid is None:
                vid = next_vid
                weld[key] = vid
                next_vid += 1
            local_to_global[idx] = vid
        for tidx in range(1, tri.NbTriangles() + 1):
            t = tri.Triangle(tidx)
            i1, i2, i3 = int(t.Value(1)), int(t.Value(2)), int(t.Value(3))
            if reversed_face:
                i2, i3 = i3, i2
            v1, v2, v3 = local_to_global[i1], local_to_global[i2], local_to_global[i3]
            if v1 == v2 or v2 == v3 or v3 == v1:
                continue
            tkey = tuple(sorted((v1, v2, v3)))
            if tkey in seen_tris:
                continue
            seen_tris.add(tkey)
            for a, b in ((v1, v2), (v2, v3), (v3, v1)):
                ekey = (a, b) if a < b else (b, a)
                edge_uses[ekey] = edge_uses.get(ekey, 0) + 1

    if not edge_uses:
        return 1, 0
    boundary = sum(1 for c in edge_uses.values() if c < 2)
    non_manifold = sum(1 for c in edge_uses.values() if c > 2)
    return boundary, non_manifold


def _require_solid(shape: Any, operation: str, *, check_mesh: bool = False) -> Any:
    from nanocct.BRepCheck import BRepCheck_Analyzer
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps
    from nanocct.ShapeFix import ShapeFix_Shape

    if shape is None or shape.IsNull():
        raise ValueError(f"{operation} produced an empty shape")
    orig_boundary, orig_non_manifold, orig_open_shells = _brep_watertight_diagnostics(shape)
    if not BRepCheck_Analyzer(shape).IsValid():
        fixer = ShapeFix_Shape(shape)
        fixer.Perform()
        shape = fixer.Shape()
    if not store.indexed_shapes(shape, "solid"):
        if orig_boundary > 0 or orig_non_manifold > 0 or orig_open_shells > 0:
            raise ValueError(
                f"{operation} produced a non-watertight solid "
                f"({orig_boundary} boundary edge(s), {orig_non_manifold} non-manifold edge(s), "
                f"{orig_open_shells} open shell(s))"
            )
        raise ValueError(f"{operation} did not produce a solid")
    boundary, non_manifold, open_shells = _brep_watertight_diagnostics(shape)
    if boundary > 0 or non_manifold > 0 or open_shells > 0:
        fixer = ShapeFix_Shape(shape)
        fixer.Perform()
        fixed = fixer.Shape()
        if fixed is not None and not fixed.IsNull():
            b2, nm2, os2 = _brep_watertight_diagnostics(fixed)
            if b2 == 0 and nm2 == 0 and os2 == 0 and BRepCheck_Analyzer(fixed).IsValid():
                shape = fixed
                boundary = non_manifold = open_shells = 0
        if boundary > 0 or non_manifold > 0 or open_shells > 0:
            raise ValueError(
                f"{operation} produced a non-watertight solid "
                f"({boundary} boundary edge(s), {non_manifold} non-manifold edge(s), "
                f"{open_shells} open shell(s))"
            )
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    if float(props.Mass()) <= 1e-8:
        raise ValueError(f"{operation} produced a zero-volume solid")
    if not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"{operation} produced an invalid solid")
    if check_mesh:
        mesh_boundary, mesh_non_manifold = _mesh_watertight_diagnostics(shape)
        if mesh_boundary > 0 or mesh_non_manifold > 0:
            raise ValueError(
                f"{operation} produced a non-watertight tessellation "
                f"({mesh_boundary} boundary edge(s), {mesh_non_manifold} non-manifold edge(s))"
            )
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
