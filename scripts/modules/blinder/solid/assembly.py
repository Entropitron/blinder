# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Named datums, rigid mates, and B-Rep clearance checks, in millimeters."""

from __future__ import annotations

import json
import math
from typing import Any

from . import build, store

_ASSEMBLY_PROP = "blinder_solid_assembly"
_MATE_KINDS = ("define", "coaxial", "flush", "pitch_tangent")
_DATUM_KINDS = ("axis", "plane", "shoulder")
_AXIS_NAMES = ("pitch_axis", "axis", "shoulder")
_PLANE_NAMES = ("seat_plane", "top_plane", "bottom_plane", "shoulder")


def mate(
    kind: str,
    *,
    name: str | None = None,
    datum: str | None = None,
    datum_kind: str | None = None,
    origin_mm: list[float] | None = None,
    direction: list[float] | None = None,
    normal: list[float] | None = None,
    radius_mm: float | None = None,
    target: str | None = None,
    moving_datum: str | None = None,
    target_datum: str | None = None,
    flip: bool = False,
    axial_offset_mm: float | None = None,
    spin_deg: float | None = None,
    offset_mm: float | None = None,
    angle_deg: float | None = None,
    radial_clearance_mm: float | None = None,
    phase_offset_deg: float | None = None,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if kind not in _MATE_KINDS:
        raise ValueError("kind must be define, coaxial, flush, or pitch_tangent")
    build.flag(flip, "flip")
    build.flag(auto_tessellate, "auto_tessellate")
    solid_name = build.name(name)
    if kind == "define":
        return _define(
            solid_name,
            datum=datum,
            datum_kind=datum_kind,
            origin_mm=origin_mm,
            direction=direction,
            normal=normal,
            radius_mm=radius_mm,
        )
    if kind == "coaxial":
        return _coaxial(
            solid_name,
            target=target,
            moving_datum=moving_datum,
            target_datum=target_datum,
            flip=flip,
            axial_offset_mm=0.0 if axial_offset_mm is None else build.finite(axial_offset_mm, "axial_offset_mm"),
            spin_deg=0.0 if spin_deg is None else build.finite(spin_deg, "spin_deg"),
            auto_tessellate=auto_tessellate,
        )
    if kind == "flush":
        return _flush(
            solid_name,
            target=target,
            moving_datum=moving_datum,
            target_datum=target_datum,
            flip=flip,
            offset_mm=0.0 if offset_mm is None else build.finite(offset_mm, "offset_mm"),
            auto_tessellate=auto_tessellate,
        )
    return _pitch_tangent(
        solid_name,
        target=target,
        moving_datum=moving_datum,
        target_datum=target_datum,
        flip=flip,
        angle_deg=0.0 if angle_deg is None else build.finite(angle_deg, "angle_deg"),
        radial_clearance_mm=0.0 if radial_clearance_mm is None else build.finite(radial_clearance_mm, "radial_clearance_mm"),
        axial_offset_mm=0.0 if axial_offset_mm is None else build.finite(axial_offset_mm, "axial_offset_mm"),
        phase_offset_deg=phase_offset_deg,
        auto_tessellate=auto_tessellate,
    )


def assembly_check(
    names: list[str] | None = None,
    *,
    ignore_pairs: list[list[str]] | None = None,
    contact_tolerance_mm: float | None = None,
    min_clearance_mm: float | None = None,
) -> dict[str, Any]:
    selected = store.names() if names is None else [_require_name(item) for item in names]
    if len(selected) != len(set(selected)):
        raise ValueError("names must not repeat a solid")
    for item in selected:
        store.get(item)
    ignored = _ignore_set(ignore_pairs)
    tolerance = 1e-4 if contact_tolerance_mm is None else build.finite(contact_tolerance_mm, "contact_tolerance_mm")
    if tolerance < 0.0:
        raise ValueError("contact_tolerance_mm must be >= 0")
    clearance = None if min_clearance_mm is None else build.finite(min_clearance_mm, "min_clearance_mm")
    if clearance is not None and clearance < 0.0:
        raise ValueError("min_clearance_mm must be >= 0")

    pair_distances: list[dict[str, Any]] = []
    penetrations: list[dict[str, Any]] = []
    clearance_violations: list[dict[str, Any]] = []
    for index, name_a in enumerate(selected):
        for name_b in selected[index + 1:]:
            if _pair_key(name_a, name_b) in ignored:
                continue
            shape_a = store.get(name_a).shape
            shape_b = store.get(name_b).shape
            distance = _min_distance(shape_a, shape_b)
            overlap = 0.0
            if distance <= tolerance and _bboxes_overlap(shape_a, shape_b, tolerance):
                overlap = _overlap_volume(shape_a, shape_b)
            row = {
                "a": name_a,
                "b": name_b,
                "min_distance_mm": distance,
                "overlap_volume_mm3": overlap,
            }
            pair_distances.append(row)
            if overlap > 1e-8:
                penetrations.append({
                    "a": name_a,
                    "b": name_b,
                    "overlap_volume_mm3": overlap,
                    "min_distance_mm": distance,
                })
            elif clearance is not None and distance + 1e-9 < clearance:
                clearance_violations.append({
                    "a": name_a,
                    "b": name_b,
                    "min_distance_mm": distance,
                    "min_clearance_mm": clearance,
                })

    mate_status = [_mate_status(item, tolerance) for item in store.mates()]
    socket_pairs = _socket_pairs()
    mates_ok = all(item["satisfied"] for item in mate_status)
    passed = not penetrations and not clearance_violations and mates_ok
    return {
        "passed": passed,
        "penetrations": penetrations,
        "clearance_violations": clearance_violations,
        "pair_distances": pair_distances,
        "mate_status": mate_status,
        "socket_pairs": socket_pairs,
        "contact_tolerance_mm": tolerance,
        "min_clearance_mm": clearance,
        "checked": selected,
    }


def attach_default_datums(record: store.SolidRecord) -> None:
    """Write generator datums in the solid's current millimeter frame."""
    recipe = record.recipe
    origin = tuple(recipe.get("origin_mm") or (0.0, 0.0, 0.0))
    rotation = tuple(recipe.get("rotation_deg") or (0.0, 0.0, 0.0))
    local: dict[str, dict[str, Any]] = {}
    kind = record.kind
    if kind in {"involute", "cycloidal", "escape_wheel", "pallet_fork"}:
        thickness = float(recipe.get("thickness_mm") or 0.0)
        pitch = recipe.get("pitch_radius_mm")
        axis = _axis((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        if isinstance(pitch, (int, float)):
            axis["pitch_radius_mm"] = float(pitch)
            if isinstance(recipe.get("teeth"), int):
                axis["teeth"] = int(recipe["teeth"])
            axis["tooth_phase_deg"] = float(rotation[2])
        local["pitch_axis"] = axis
        local["axis"] = _axis((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        local["top_plane"] = _plane((0.0, 0.0, thickness), (0.0, 0.0, 1.0))
        local["bottom_plane"] = _plane((0.0, 0.0, 0.0), (0.0, 0.0, -1.0))
    elif kind == "jewel_bearing":
        height = float(recipe["height_mm"])
        outer = float(recipe["outer_radius_mm"])
        local["axis"] = _axis((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        local["seat_plane"] = _plane((0.0, 0.0, 0.0), (0.0, 0.0, -1.0))
        local["top_plane"] = _plane((0.0, 0.0, height), (0.0, 0.0, 1.0))
        local["bottom_plane"] = _plane((0.0, 0.0, 0.0), (0.0, 0.0, -1.0))
        # Top shoulder seats a jewel flush in a plate bore.
        local["shoulder"] = _shoulder((0.0, 0.0, height), (0.0, 0.0, 1.0), outer)
    elif kind == "chaton":
        height = float(recipe["height_mm"])
        radius = float(recipe.get("flange_radius_mm") or recipe["outer_radius_mm"])
        local["axis"] = _axis((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        local["seat_plane"] = _plane((0.0, 0.0, 0.0), (0.0, 0.0, -1.0))
        local["top_plane"] = _plane((0.0, 0.0, height), (0.0, 0.0, 1.0))
        local["shoulder"] = _shoulder((0.0, 0.0, 0.0), (0.0, 0.0, -1.0), radius)
    elif kind == "slotted_screw":
        shank = float(recipe["shank_length_mm"])
        head = float(recipe["head_radius_mm"])
        local["axis"] = _axis((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        local["seat_plane"] = _plane((0.0, 0.0, shank), (0.0, 0.0, -1.0))
        local["shoulder"] = _shoulder((0.0, 0.0, shank), (0.0, 0.0, -1.0), head)
    elif kind in {"hex_bolt", "hex_nut", "washer"}:
        if kind == "hex_bolt":
            height = float(recipe["length_mm"]) + float(recipe["head_height_mm"])
            radius = 0.5 * float(recipe["across_flats_mm"])
        elif kind == "hex_nut":
            height = float(recipe["thickness_mm"])
            radius = 0.5 * float(recipe["across_flats_mm"])
        else:
            height = float(recipe["thickness_mm"])
            radius = 0.5 * float(recipe["outer_diameter_mm"])
        local["axis"] = _axis((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        local["seat_plane"] = _plane((0.0, 0.0, 0.0), (0.0, 0.0, -1.0))
        local["top_plane"] = _plane((0.0, 0.0, height), (0.0, 0.0, 1.0))
        local["bottom_plane"] = _plane((0.0, 0.0, 0.0), (0.0, 0.0, -1.0))
        local["shoulder"] = _shoulder((0.0, 0.0, 0.0), (0.0, 0.0, -1.0), radius)
    if not local:
        return
    placed = {key: _place_datum(value, origin, rotation) for key, value in local.items()}
    record.datums.update(placed)
    _persist_assembly()


def assembly_graph() -> dict[str, Any]:
    return {
        "units": "mm",
        "datums": {
            name: {key: dict(value) for key, value in store.get(name).datums.items()}
            for name in store.names()
        },
        "mates": store.mates(),
        "socket_pairs": _socket_pairs(),
    }


def _define(
    name: str,
    *,
    datum: str | None,
    datum_kind: str | None,
    origin_mm: list[float] | None,
    direction: list[float] | None,
    normal: list[float] | None,
    radius_mm: float | None,
) -> dict[str, Any]:
    if not isinstance(datum, str) or not datum:
        raise ValueError("define requires a datum name")
    if datum_kind not in _DATUM_KINDS:
        raise ValueError("datum_kind must be axis, plane, or shoulder")
    origin = build.xyz(origin_mm, "origin_mm", None)
    if datum_kind == "axis":
        payload = _axis(origin, build.direction(direction, None, "direction"))
    elif datum_kind == "plane":
        payload = _plane(origin, build.direction(normal, None, "normal"))
    else:
        payload = _shoulder(
            origin,
            build.direction(normal if normal is not None else direction, None, "normal"),
            build.positive(radius_mm, "radius_mm"),
        )
    store.set_datum(name, datum, payload)
    _persist_assembly()
    record = store.get(name)
    result = store.inspect_record(record)
    result["datum"] = datum
    result["defined"] = True
    return result


def _coaxial(
    name: str,
    *,
    target: str | None,
    moving_datum: str | None,
    target_datum: str | None,
    flip: bool,
    axial_offset_mm: float,
    spin_deg: float,
    auto_tessellate: bool,
) -> dict[str, Any]:
    target_name = build.name(target)
    if target_name == name:
        raise ValueError("a solid cannot mate to itself")
    moving = store.get(name)
    host = store.get(target_name)
    moving_name, moving_axis = _resolve_axis(moving, moving_datum)
    target_axis_name, host_axis = _resolve_axis(host, target_datum)
    desired = _vec(host_axis["direction"])
    if flip:
        desired = _neg(desired)
    elif _dot(_vec(moving_axis["direction"]), desired) < 0.0:
        # Keep the smaller rotation when the stored axis senses oppose.
        desired = _neg(desired)
    shape, datums = _align_direction(
        moving.shape, moving.datums, _point(moving_axis["origin_mm"]), _vec(moving_axis["direction"]), desired,
    )
    moved_axis = datums[moving_name]
    origin = _point(moved_axis["origin_mm"])
    host_origin = _point(host_axis["origin_mm"])
    axis_dir = _unit(desired)
    projected = _add(host_origin, _scale(axis_dir, _dot(_sub(origin, host_origin), axis_dir)))
    delta = _add(_sub(projected, origin), _scale(axis_dir, axial_offset_mm))
    shape, datums = _translate_state(shape, datums, delta)
    if abs(spin_deg) > 1e-12:
        spin_origin = _add(projected, _scale(axis_dir, axial_offset_mm))
        shape, datums = _rotate_state(shape, datums, spin_origin, axis_dir, spin_deg)
    placed_axis = datums[moving_name]
    placed_dir = _unit(_axis_direction(placed_axis))
    axial_mm = _dot(_sub(_point(placed_axis["origin_mm"]), host_origin), placed_dir)
    return _commit_mate(
        moving,
        shape,
        datums,
        {
            "kind": "coaxial",
            "name": name,
            "target": target_name,
            "moving_datum": moving_name,
            "target_datum": target_axis_name,
            "flip": flip,
            "axial_offset_mm": axial_offset_mm,
            "axial_mm": axial_mm,
            "spin_deg": spin_deg,
        },
        auto_tessellate,
    )


def _flush(
    name: str,
    *,
    target: str | None,
    moving_datum: str | None,
    target_datum: str | None,
    flip: bool,
    offset_mm: float,
    auto_tessellate: bool,
) -> dict[str, Any]:
    target_name = build.name(target)
    if target_name == name:
        raise ValueError("a solid cannot mate to itself")
    moving = store.get(name)
    host = store.get(target_name)
    moving_name, moving_plane = _resolve_plane(moving, moving_datum)
    target_plane_name, host_plane = _resolve_plane(host, target_datum)
    host_normal = _unit(_vec(host_plane["normal"]))
    desired = host_normal if flip else _neg(host_normal)
    shape, datums = _align_direction(
        moving.shape,
        moving.datums,
        _point(moving_plane["origin_mm"]),
        _vec(moving_plane["normal"]),
        desired,
    )
    moved = datums[moving_name]
    origin = _point(moved["origin_mm"])
    host_origin = _point(host_plane["origin_mm"])
    # Seat the moving plane on the target plane, then separate along the target normal.
    current = _dot(_sub(origin, host_origin), host_normal)
    shape, datums = _translate_state(shape, datums, _scale(host_normal, offset_mm - current))
    return _commit_mate(
        moving,
        shape,
        datums,
        {
            "kind": "flush",
            "name": name,
            "target": target_name,
            "moving_datum": moving_name,
            "target_datum": target_plane_name,
            "flip": flip,
            "offset_mm": offset_mm,
        },
        auto_tessellate,
    )


def _pitch_tangent(
    name: str,
    *,
    target: str | None,
    moving_datum: str | None,
    target_datum: str | None,
    flip: bool,
    angle_deg: float,
    radial_clearance_mm: float,
    axial_offset_mm: float,
    phase_offset_deg: float | None,
    auto_tessellate: bool,
) -> dict[str, Any]:
    target_name = build.name(target)
    if target_name == name:
        raise ValueError("a solid cannot mate to itself")
    moving = store.get(name)
    host = store.get(target_name)
    moving_name, moving_axis = _resolve_axis(moving, moving_datum or "pitch_axis")
    target_axis_name, host_axis = _resolve_axis(host, target_datum or "pitch_axis")
    moving_radius = _pitch_radius(moving, moving_axis)
    host_radius = _pitch_radius(host, host_axis)
    distance = moving_radius + host_radius + radial_clearance_mm
    if distance <= 0.0:
        raise ValueError("pitch center distance must be > 0")
    desired = _vec(host_axis["direction"])
    if flip:
        desired = _neg(desired)
    shape, datums = _align_direction(
        moving.shape, moving.datums, _point(moving_axis["origin_mm"]), _vec(moving_axis["direction"]), desired,
    )
    axis_dir = _unit(desired)
    host_origin = _point(host_axis["origin_mm"])
    radial = _radial_direction(axis_dir, angle_deg)
    placed = _add(_add(host_origin, _scale(axis_dir, axial_offset_mm)), _scale(radial, distance))
    current = _point(datums[moving_name]["origin_mm"])
    shape, datums = _translate_state(shape, datums, _sub(placed, current))
    teeth = _tooth_count(moving, moving_axis)
    if phase_offset_deg is None:
        if teeth is None:
            raise ValueError("pitch_tangent needs phase_offset_deg or a tooth count on the moving gear")
        phase = _mesh_phase_deg(teeth, angle_deg)
    else:
        phase = build.finite(phase_offset_deg, "phase_offset_deg")
    current_phase = float(moving_axis.get("tooth_phase_deg") or 0.0)
    spin = phase - current_phase
    if abs(spin) > 1e-12:
        shape, datums = _rotate_state(shape, datums, placed, axis_dir, spin)
    if moving_name in datums:
        datums[moving_name]["tooth_phase_deg"] = phase
    return _commit_mate(
        moving,
        shape,
        datums,
        {
            "kind": "pitch_tangent",
            "name": name,
            "target": target_name,
            "moving_datum": moving_name,
            "target_datum": target_axis_name,
            "flip": flip,
            "angle_deg": angle_deg,
            "radial_clearance_mm": radial_clearance_mm,
            "axial_offset_mm": axial_offset_mm,
            "phase_offset_deg": phase,
            "center_distance_mm": distance,
            "pitch_radius_mm": moving_radius,
            "target_pitch_radius_mm": host_radius,
        },
        auto_tessellate,
    )


def _commit_mate(
    record: store.SolidRecord,
    shape: Any,
    datums: dict[str, dict[str, Any]],
    mate_record: dict[str, Any],
    auto_tessellate: bool,
) -> dict[str, Any]:
    shape = build.require_solid(shape, mate_record["kind"], allow_compound=record.kind == "compound")
    record.shape = shape
    record.datums = datums
    store.put(record)
    store.add_mate(mate_record)
    _refresh_coaxial_stations(record.name)
    mesh = _sync_mesh(record, mate_record["target"], auto_tessellate)
    _persist_assembly()
    result = store.inspect_record(record)
    result["mate"] = dict(mate_record)
    result["mated"] = True
    if mesh is not None:
        result["mesh"] = mesh
    return result


def _sync_mesh(record: store.SolidRecord, target: str, auto_tessellate: bool) -> dict[str, Any] | None:
    import blinder

    existing = blinder.data.objects.get(record.name)
    if existing is None and not auto_tessellate:
        _mark_socket(record.name, target)
        return None
    from .meshing import tessellate_record

    mesh = tessellate_record(record, mesh_name=record.name)
    _mark_socket(record.name, target)
    return mesh


def _mark_socket(name: str, target: str) -> None:
    import blinder

    obj = blinder.data.objects.get(name)
    if obj is None:
        return
    obj["blinder_socket_parent"] = target
    host = blinder.data.objects.get(target)
    if host is not None and "blinder_socket_parent" not in host:
        host["blinder_socket_role"] = "host"


def _persist_assembly() -> None:
    try:
        import blinder
    except ImportError:
        return
    scene = getattr(blinder.context, "scene", None)
    if scene is None:
        return
    scene[_ASSEMBLY_PROP] = json.dumps(assembly_graph())


def _mate_status(mate_record: dict[str, Any], tolerance: float) -> dict[str, Any]:
    status = dict(mate_record)
    try:
        moving = store.get(mate_record["name"])
        host = store.get(mate_record["target"])
    except ValueError as exc:
        status["satisfied"] = False
        status["reason"] = str(exc)
        return status
    kind = mate_record["kind"]
    if kind == "coaxial":
        moving_axis = moving.datums.get(mate_record["moving_datum"])
        host_axis = host.datums.get(mate_record["target_datum"])
        expected_axial = mate_record.get("axial_mm")
        if expected_axial is None:
            # Legacy mates stored only the placement delta. Bind the station
            # that is present now so a later axial slide cannot stay satisfied.
            expected_axial = _axial_station(moving_axis, host_axis)
            mate_record["axial_mm"] = expected_axial
        ok, detail = _coaxial_ok(
            moving_axis,
            host_axis,
            float(expected_axial),
            tolerance,
            flip=bool(mate_record.get("flip")),
        )
    elif kind == "flush":
        moving_plane = moving.datums.get(mate_record["moving_datum"])
        host_plane = host.datums.get(mate_record["target_datum"])
        ok, detail = _flush_ok(
            moving_plane, host_plane, bool(mate_record.get("flip")), float(mate_record.get("offset_mm") or 0.0), tolerance,
        )
    elif kind == "pitch_tangent":
        moving_axis = moving.datums.get(mate_record["moving_datum"])
        host_axis = host.datums.get(mate_record["target_datum"])
        ok, detail = _pitch_ok(moving_axis, host_axis, float(mate_record["center_distance_mm"]), tolerance)
    else:
        ok, detail = False, {"reason": f"unknown mate kind {kind}"}
    status["satisfied"] = ok
    status.update(detail)
    return status


def _axial_station(moving_axis, host_axis) -> float:
    moving_dir = _unit(_axis_direction(moving_axis))
    origin = _point(moving_axis["origin_mm"])
    host_origin = _point(host_axis["origin_mm"])
    return _dot(_sub(origin, host_origin), moving_dir)


def _refresh_coaxial_stations(moved: str) -> None:
    """Keep recorded coaxial stations current after a later mate moves a part."""
    updated = []
    for mate in store.mates():
        item = dict(mate)
        if item.get("kind") == "coaxial" and moved in {item.get("name"), item.get("target")}:
            try:
                moving = store.get(item["name"])
                host = store.get(item["target"])
            except ValueError:
                updated.append(item)
                continue
            moving_axis = moving.datums.get(item.get("moving_datum"))
            host_axis = host.datums.get(item.get("target_datum"))
            if moving_axis and host_axis:
                item["axial_mm"] = _axial_station(moving_axis, host_axis)
        updated.append(item)
    store.replace_mates(updated)


def _coaxial_ok(
    moving_axis,
    host_axis,
    expected_axial_mm: float,
    tolerance: float,
    *,
    flip: bool = False,
) -> tuple[bool, dict[str, Any]]:
    if not moving_axis or not host_axis:
        return False, {"reason": "missing axis datum"}
    moving_dir = _unit(_axis_direction(moving_axis))
    host_dir = _unit(_axis_direction(host_axis))
    parallel = abs(abs(_dot(moving_dir, host_dir)) - 1.0) <= 1e-6
    origin = _point(moving_axis["origin_mm"])
    host_origin = _point(host_axis["origin_mm"])
    radial = _radial_error(origin, host_origin, host_dir)
    axial = _axial_station(moving_axis, host_axis)
    detail = {
        "radial_error_mm": radial,
        "axial_mm": axial,
        "expected_axial_mm": expected_axial_mm,
        "parallel": parallel,
        "flip": flip,
    }
    axial_ok = abs(axial - expected_axial_mm) <= max(tolerance, 1e-4)
    ok = parallel and radial <= tolerance and axial_ok
    if not ok:
        detail["reason"] = "axial offset mismatch" if parallel and radial <= tolerance else "coaxial mate is not aligned"
    return ok, detail


def _flush_ok(moving_plane, host_plane, flip: bool, offset_mm: float, tolerance: float) -> tuple[bool, dict[str, Any]]:
    if not moving_plane or not host_plane:
        return False, {"reason": "missing plane datum"}
    moving_n = _unit(_plane_normal(moving_plane))
    host_n = _unit(_plane_normal(host_plane))
    expected = host_n if flip else _neg(host_n)
    aligned = _dot(moving_n, expected) >= 1.0 - 1e-6
    separation = _dot(_sub(_point(moving_plane["origin_mm"]), _point(host_plane["origin_mm"])), host_n)
    detail = {"separation_mm": separation, "aligned": aligned}
    return aligned and abs(separation - offset_mm) <= max(tolerance, 1e-4), detail


def _pitch_ok(moving_axis, host_axis, distance: float, tolerance: float) -> tuple[bool, dict[str, Any]]:
    if not moving_axis or not host_axis:
        return False, {"reason": "missing pitch axis"}
    moving_dir = _unit(_axis_direction(moving_axis))
    host_dir = _unit(_axis_direction(host_axis))
    parallel = abs(abs(_dot(moving_dir, host_dir)) - 1.0) <= 1e-6
    delta = _sub(_point(moving_axis["origin_mm"]), _point(host_axis["origin_mm"]))
    axial = _dot(delta, host_dir)
    radial = math.sqrt(max(0.0, _dot(delta, delta) - axial * axial))
    detail = {"center_distance_mm": radial, "parallel": parallel}
    return parallel and abs(radial - distance) <= max(tolerance, 1e-4), detail


def _resolve_axis(record: store.SolidRecord, datum_name: str | None) -> tuple[str, dict[str, Any]]:
    if datum_name:
        datum = record.datums.get(datum_name)
        if datum is None:
            raise ValueError(f"solid {record.name!r} has no datum {datum_name!r}")
        if datum.get("kind") not in {"axis", "shoulder"}:
            raise ValueError(f"datum {datum_name!r} is not an axis or shoulder")
        return datum_name, datum
    for candidate in _AXIS_NAMES:
        datum = record.datums.get(candidate)
        if datum and datum.get("kind") in {"axis", "shoulder"}:
            return candidate, datum
    raise ValueError(f"solid {record.name!r} has no axis or shoulder datum")


def _resolve_plane(record: store.SolidRecord, datum_name: str | None) -> tuple[str, dict[str, Any]]:
    if datum_name:
        datum = record.datums.get(datum_name)
        if datum is None:
            raise ValueError(f"solid {record.name!r} has no datum {datum_name!r}")
        if datum.get("kind") not in {"plane", "shoulder"}:
            raise ValueError(f"datum {datum_name!r} is not a plane or shoulder")
        return datum_name, datum
    for candidate in _PLANE_NAMES:
        datum = record.datums.get(candidate)
        if datum and datum.get("kind") in {"plane", "shoulder"}:
            return candidate, datum
    raise ValueError(f"solid {record.name!r} has no plane or shoulder datum")


def _pitch_radius(record: store.SolidRecord, datum: dict[str, Any]) -> float:
    for source in (datum.get("pitch_radius_mm"), record.recipe.get("pitch_radius_mm")):
        if isinstance(source, (int, float)) and float(source) > 0.0:
            return float(source)
    raise ValueError(f"solid {record.name!r} has no pitch_radius_mm")


def _tooth_count(record: store.SolidRecord, datum: dict[str, Any]) -> int | None:
    for source in (datum.get("teeth"), record.recipe.get("teeth")):
        if isinstance(source, int) and source >= 3:
            return source
    return None


def _mesh_phase_deg(teeth: int, angle_deg: float) -> float:
    pitch = 360.0 / int(teeth)
    # Same rule as gears.meshing_phase_offset_deg, rotated to the placement angle.
    base = (180.0 - 0.5 * pitch) % pitch
    return (angle_deg + base) % 360.0


def _align_direction(shape, datums, origin, current, desired):
    current_u = _unit(current)
    desired_u = _unit(desired)
    dot = max(-1.0, min(1.0, _dot(current_u, desired_u)))
    if dot >= 1.0 - 1e-12:
        return shape, {key: dict(value) for key, value in datums.items()}
    if dot <= -1.0 + 1e-12:
        axis = _perpendicular(current_u)
        angle = 180.0
    else:
        axis = _unit(_cross(current_u, desired_u))
        angle = math.degrees(math.acos(dot))
    return _rotate_state(shape, datums, origin, axis, angle)


def _rotate_state(shape, datums, origin, axis, angle_deg):
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Transform
    from nanocct.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(*origin), gp_Dir(*_unit(axis))), math.radians(angle_deg))
    moved = BRepBuilderAPI_Transform(shape, trsf, True)
    if not moved.IsDone():
        raise ValueError("mate rotation failed")
    return moved.Shape(), _transform_datums(datums, trsf)


def _translate_state(shape, datums, delta):
    if all(abs(item) <= 1e-15 for item in delta):
        return shape, {key: dict(value) for key, value in datums.items()}
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_Transform
    from nanocct.gp import gp_Trsf, gp_Vec

    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(*delta))
    moved = BRepBuilderAPI_Transform(shape, trsf, True)
    if not moved.IsDone():
        raise ValueError("mate translation failed")
    return moved.Shape(), _transform_datums(datums, trsf)


def _transform_datums(datums: dict[str, dict[str, Any]], trsf: Any) -> dict[str, dict[str, Any]]:
    from nanocct.gp import gp_Pnt, gp_Vec

    updated = {}
    for key, datum in datums.items():
        item = dict(datum)
        origin = gp_Pnt(*_point(item["origin_mm"])).Transformed(trsf)
        item["origin_mm"] = [float(origin.X()), float(origin.Y()), float(origin.Z())]
        if "direction" in item:
            vector = gp_Vec(*_vec(item["direction"]))
            vector.Transform(trsf)
            item["direction"] = _list(_unit((vector.X(), vector.Y(), vector.Z())))
        if "normal" in item:
            vector = gp_Vec(*_vec(item["normal"]))
            vector.Transform(trsf)
            item["normal"] = _list(_unit((vector.X(), vector.Y(), vector.Z())))
        updated[key] = item
    return updated


def _place_datum(datum: dict[str, Any], origin, rotation) -> dict[str, Any]:
    item = dict(datum)
    point = _point(item["origin_mm"])
    direction = _vec(item["direction"]) if "direction" in item else None
    normal = _vec(item["normal"]) if "normal" in item else None
    axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    for axis, degrees in zip(axes, rotation):
        if abs(degrees) <= 1e-12:
            continue
        point = _rotate_point(point, (0.0, 0.0, 0.0), axis, degrees)
        if direction is not None:
            direction = _rotate_point(direction, (0.0, 0.0, 0.0), axis, degrees)
        if normal is not None:
            normal = _rotate_point(normal, (0.0, 0.0, 0.0), axis, degrees)
    point = _add(point, origin)
    item["origin_mm"] = _list(point)
    if direction is not None:
        item["direction"] = _list(_unit(direction))
    if normal is not None:
        item["normal"] = _list(_unit(normal))
    return item


def _min_distance(shape_a: Any, shape_b: Any) -> float:
    from nanocct.BRepExtrema import BRepExtrema_DistShapeShape

    dist = BRepExtrema_DistShapeShape(shape_a, shape_b)
    if not dist.IsDone():
        raise ValueError("minimum distance query failed")
    return float(dist.Value())


def _overlap_volume(shape_a: Any, shape_b: Any) -> float:
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Common
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps
    from nanocct.NCollection import NCollection_List__TopoDS_Shape

    arguments = NCollection_List__TopoDS_Shape()
    arguments.Append(shape_a)
    tools = NCollection_List__TopoDS_Shape()
    tools.Append(shape_b)
    maker = BRepAlgoAPI_Common()
    maker.SetArguments(arguments)
    maker.SetTools(tools)
    maker.Build()
    if not maker.IsDone():
        return 0.0
    shape = maker.Shape()
    if shape is None or shape.IsNull():
        return 0.0
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return abs(float(props.Mass()))


def _bboxes_overlap(shape_a: Any, shape_b: Any, tolerance: float) -> bool:
    a = store._bbox(shape_a)
    b = store._bbox(shape_b)
    return not (
        a[3] < b[0] - tolerance or b[3] < a[0] - tolerance
        or a[4] < b[1] - tolerance or b[4] < a[1] - tolerance
        or a[5] < b[2] - tolerance or b[5] < a[2] - tolerance
    )


def _socket_pairs() -> list[list[str]]:
    pairs: list[list[str]] = []
    seen: set[tuple[str, str]] = set()
    try:
        import blinder
    except ImportError:
        blinder = None
    if blinder is not None:
        for obj in blinder.data.objects:
            parent = obj.get("blinder_socket_parent")
            if isinstance(parent, str) and parent and parent != obj.name:
                key = _pair_key(parent, obj.name)
                if key not in seen:
                    seen.add(key)
                    pairs.append([parent, obj.name])
    for mate_record in store.mates():
        key = _pair_key(mate_record["target"], mate_record["name"])
        if key not in seen:
            seen.add(key)
            pairs.append([mate_record["target"], mate_record["name"]])
    return pairs


def _ignore_set(ignore_pairs: list[list[str]] | None) -> set[tuple[str, str]]:
    ignored: set[tuple[str, str]] = set()
    if ignore_pairs is None:
        return ignored
    if not isinstance(ignore_pairs, list):
        raise ValueError("ignore_pairs must be a list of name pairs")
    for index, pair in enumerate(ignore_pairs):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"ignore_pairs[{index}] must be [a, b]")
        ignored.add(_pair_key(_require_name(pair[0]), _require_name(pair[1])))
    return ignored


def _require_name(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("solid names must be non-empty strings")
    return value


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def _axis(origin, direction) -> dict[str, Any]:
    return {"kind": "axis", "origin_mm": _list(origin), "direction": _list(_unit(direction))}


def _plane(origin, normal) -> dict[str, Any]:
    return {"kind": "plane", "origin_mm": _list(origin), "normal": _list(_unit(normal))}


def _shoulder(origin, normal, radius_mm: float) -> dict[str, Any]:
    unit = _list(_unit(normal))
    return {
        "kind": "shoulder",
        "origin_mm": _list(origin),
        "normal": unit,
        "direction": unit,
        "radius_mm": float(radius_mm),
    }


def _axis_direction(datum: dict[str, Any]):
    if "direction" in datum:
        return _vec(datum["direction"])
    return _vec(datum["normal"])


def _plane_normal(datum: dict[str, Any]):
    if "normal" in datum:
        return _vec(datum["normal"])
    return _vec(datum["direction"])


def _radial_direction(axis, angle_deg: float):
    axis_u = _unit(axis)
    helper = (1.0, 0.0, 0.0) if abs(axis_u[0]) < 0.9 else (0.0, 1.0, 0.0)
    radial = _unit(_cross(axis_u, helper))
    # cross(axis, helper) for +Z and +X helper is +Y. Rotate so angle 0 is +X when axis is +Z.
    if abs(axis_u[2]) > 0.9 and axis_u[2] > 0.0:
        radial = (1.0, 0.0, 0.0)
    return _rotate_point(radial, (0.0, 0.0, 0.0), axis_u, angle_deg)


def _radial_error(point, origin, direction) -> float:
    delta = _sub(point, origin)
    axial = _scale(direction, _dot(delta, direction))
    radial = _sub(delta, axial)
    return math.sqrt(_dot(radial, radial))


def _rotate_point(point, origin, axis, angle_deg: float):
    angle = math.radians(angle_deg)
    axis_u = _unit(axis)
    relative = _sub(point, origin)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    cross = _cross(axis_u, relative)
    dot = _dot(axis_u, relative)
    rotated = _add(
        _add(_scale(relative, cos_a), _scale(cross, sin_a)),
        _scale(axis_u, dot * (1.0 - cos_a)),
    )
    return _add(origin, rotated)


def _perpendicular(vector):
    helper = (1.0, 0.0, 0.0) if abs(vector[0]) < 0.9 else (0.0, 1.0, 0.0)
    return _unit(_cross(vector, helper))


def _point(value) -> tuple[float, float, float]:
    return float(value[0]), float(value[1]), float(value[2])


def _vec(value) -> tuple[float, float, float]:
    return float(value[0]), float(value[1]), float(value[2])


def _list(value) -> list[float]:
    return [float(value[0]), float(value[1]), float(value[2])]


def _unit(value):
    length = math.sqrt(_dot(value, value))
    if length <= 1e-15:
        raise ValueError("datum direction must be a non-zero vector")
    return value[0] / length, value[1] / length, value[2] / length


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _add(a, b):
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def _sub(a, b):
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _scale(a, factor: float):
    return a[0] * factor, a[1] * factor, a[2] * factor


def _neg(a):
    return -a[0], -a[1], -a[2]
