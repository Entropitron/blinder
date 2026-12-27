# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Watch screws, jewel bearings, chatons, and ISO metric hex fasteners, in millimeters.

Hex bolts, nuts, and washers are simple B-Rep solids. Cosmetic threads are
omitted; a helix sweep already exists as a solid feature if a thread is needed.
"""

from __future__ import annotations

import math
from typing import Any

from . import build

_KINDS = ("slotted_screw", "jewel_bearing", "chaton", "hex_bolt", "hex_nut", "washer")
_ORIGINS = ("seat", "tip")

# ISO 4014 / 4032 / 7089 nominal sizes. Across-flats s, head height k, nut
# thickness m, washer inner/outer/thickness. Threads are not modeled.
_ISO_METRIC = {
    "M3": {"d": 3.0, "s": 5.5, "k": 2.0, "nut_m": 2.4, "washer_id": 3.2, "washer_od": 7.0, "washer_h": 0.5},
    "M4": {"d": 4.0, "s": 7.0, "k": 2.8, "nut_m": 3.2, "washer_id": 4.3, "washer_od": 9.0, "washer_h": 0.8},
    "M5": {"d": 5.0, "s": 8.0, "k": 3.5, "nut_m": 4.7, "washer_id": 5.3, "washer_od": 10.0, "washer_h": 1.0},
    "M6": {"d": 6.0, "s": 10.0, "k": 4.0, "nut_m": 5.2, "washer_id": 6.4, "washer_od": 12.0, "washer_h": 1.6},
    "M8": {"d": 8.0, "s": 13.0, "k": 5.3, "nut_m": 6.8, "washer_id": 8.4, "washer_od": 16.0, "washer_h": 1.6},
    "M10": {"d": 10.0, "s": 16.0, "k": 6.4, "nut_m": 8.4, "washer_id": 10.5, "washer_od": 20.0, "washer_h": 2.0},
}


def fastener(
    kind: str,
    *,
    name: str | None = None,
    head_radius_mm: float | None = None,
    head_height_mm: float | None = None,
    shank_radius_mm: float | None = None,
    shank_length_mm: float | None = None,
    slot_width_mm: float | None = None,
    slot_depth_mm: float | None = None,
    head_chamfer_mm: float | None = None,
    head_style: str | None = None,
    tip_chamfer_mm: float | None = None,
    outer_radius_mm: float | None = None,
    bore_radius_mm: float | None = None,
    inner_radius_mm: float | None = None,
    height_mm: float | None = None,
    oil_sink_radius_mm: float | None = None,
    oil_sink_depth_mm: float | None = None,
    flange_radius_mm: float | None = None,
    flange_height_mm: float | None = None,
    size: str | None = None,
    length_mm: float | None = None,
    across_flats_mm: float | None = None,
    diameter_mm: float | None = None,
    thickness_mm: float | None = None,
    inner_diameter_mm: float | None = None,
    outer_diameter_mm: float | None = None,
    origin: str = "seat",
    origin_mm: list[float] | None = None,
    rotation_deg: list[float] | None = None,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if kind not in _KINDS:
        raise ValueError("kind must be slotted_screw, jewel_bearing, chaton, hex_bolt, hex_nut, or washer")
    if not isinstance(origin, str) or origin not in _ORIGINS:
        raise ValueError("origin must be 'seat' or 'tip'")
    build.flag(auto_tessellate, "auto_tessellate")
    result_name = build.name(name)
    placement_origin = build.xyz(origin_mm, "origin_mm", (0.0, 0.0, 0.0))
    rotation = build.xyz(rotation_deg, "rotation_deg", (0.0, 0.0, 0.0))
    if kind == "slotted_screw":
        shape, meta = _screw(
            head_radius_mm=head_radius_mm,
            head_height_mm=head_height_mm,
            shank_radius_mm=shank_radius_mm,
            shank_length_mm=shank_length_mm,
            slot_width_mm=slot_width_mm,
            slot_depth_mm=slot_depth_mm,
            head_chamfer_mm=head_chamfer_mm,
            head_style=head_style,
            tip_chamfer_mm=tip_chamfer_mm,
            origin=origin,
        )
    elif kind == "jewel_bearing":
        shape, meta = _jewel(
            outer_radius_mm=outer_radius_mm,
            bore_radius_mm=bore_radius_mm,
            height_mm=height_mm,
            oil_sink_radius_mm=oil_sink_radius_mm,
            oil_sink_depth_mm=oil_sink_depth_mm,
        )
    elif kind == "chaton":
        shape, meta = _chaton(
            outer_radius_mm=outer_radius_mm,
            inner_radius_mm=inner_radius_mm,
            height_mm=height_mm,
            flange_radius_mm=flange_radius_mm,
            flange_height_mm=flange_height_mm,
        )
    elif kind == "hex_bolt":
        shape, meta = _hex_bolt(
            size=size,
            length_mm=length_mm,
            diameter_mm=diameter_mm,
            across_flats_mm=across_flats_mm,
            head_height_mm=head_height_mm,
            origin=origin,
        )
    elif kind == "hex_nut":
        shape, meta = _hex_nut(
            size=size,
            diameter_mm=diameter_mm,
            across_flats_mm=across_flats_mm,
            thickness_mm=thickness_mm if thickness_mm is not None else height_mm,
        )
    else:
        shape, meta = _washer(
            size=size,
            inner_diameter_mm=inner_diameter_mm,
            outer_diameter_mm=outer_diameter_mm,
            thickness_mm=thickness_mm if thickness_mm is not None else height_mm,
        )
    shape = build.place(shape, placement_origin, rotation)
    shape = build.require_solid(shape, kind)
    recipe = {"kind": kind, **meta, "origin_mm": list(placement_origin), "rotation_deg": list(rotation)}
    result = build.store_result(
        name=result_name,
        shape=shape,
        kind=kind,
        recipe=recipe,
        auto_tessellate=auto_tessellate,
        extra={"kind": kind, **meta},
    )
    from .assembly import attach_default_datums, _place_datum, _persist_assembly
    from . import store

    record = store.get(result_name)
    attach_default_datums(record)
    _sync_headed_datums(record, kind, meta, placement_origin, rotation, _place_datum, _persist_assembly)
    result["datums"] = {key: dict(value) for key, value in record.datums.items()}
    return result


def _sync_headed_datums(record, kind: str, meta: dict[str, Any], origin_mm, rotation_deg, place_datum, persist) -> None:
    if kind == "hex_bolt":
        length = float(meta["length_mm"])
        head_h = float(meta["head_height_mm"])
        radius = 0.5 * float(meta["across_flats_mm"])
        origin_mode = meta.get("origin", "seat")
        if origin_mode == "seat":
            seat_z, top_z, bottom_z = 0.0, head_h, -length
        else:
            seat_z, top_z, bottom_z = length, length + head_h, 0.0
    elif kind == "slotted_screw":
        shank = float(meta["shank_length_mm"])
        head_h = float(meta["head_height_mm"])
        radius = float(meta["head_radius_mm"])
        origin_mode = meta.get("origin", "seat")
        if origin_mode == "seat":
            seat_z, top_z, bottom_z = 0.0, head_h, -shank
        else:
            seat_z, top_z, bottom_z = shank, shank + head_h, 0.0
    else:
        return
    local = {
        "axis": {"kind": "axis", "origin_mm": [0.0, 0.0, 0.0], "direction": [0.0, 0.0, 1.0]},
        "seat_plane": {"kind": "plane", "origin_mm": [0.0, 0.0, seat_z], "normal": [0.0, 0.0, -1.0]},
        "top_plane": {"kind": "plane", "origin_mm": [0.0, 0.0, top_z], "normal": [0.0, 0.0, 1.0]},
        "bottom_plane": {"kind": "plane", "origin_mm": [0.0, 0.0, bottom_z], "normal": [0.0, 0.0, -1.0]},
        "shoulder": {"kind": "shoulder", "origin_mm": [0.0, 0.0, seat_z], "normal": [0.0, 0.0, -1.0], "radius_mm": radius},
    }
    record.datums.update({key: place_datum(val, origin_mm, rotation_deg) for key, val in local.items()})
    persist()


def _screw(
    *,
    head_radius_mm,
    head_height_mm,
    shank_radius_mm,
    shank_length_mm,
    slot_width_mm,
    slot_depth_mm,
    head_chamfer_mm,
    head_style,
    tip_chamfer_mm,
    origin: str = "seat",
):
    head_r = build.positive(head_radius_mm, "head_radius_mm")
    head_h = build.positive(head_height_mm, "head_height_mm")
    shank_r = build.positive(shank_radius_mm, "shank_radius_mm")
    shank_l = build.positive(shank_length_mm, "shank_length_mm")
    if shank_r >= head_r:
        raise ValueError("shank_radius_mm must be smaller than head_radius_mm")
    slot_w = (
        0.25 * head_r if slot_width_mm is None
        else build.positive(slot_width_mm, "slot_width_mm")
    )
    slot_d = (
        0.45 * head_h if slot_depth_mm is None
        else build.positive(slot_depth_mm, "slot_depth_mm")
    )
    if slot_w >= 2.0 * head_r or slot_d >= head_h:
        raise ValueError("slot must fit inside the head")
    chamfer = 0.0 if head_chamfer_mm is None else build.finite(head_chamfer_mm, "head_chamfer_mm")
    if chamfer < 0.0 or chamfer >= min(head_r - shank_r, head_h):
        raise ValueError("head_chamfer_mm must fit on the head")
    tip = 0.0 if tip_chamfer_mm is None else build.finite(tip_chamfer_mm, "tip_chamfer_mm")
    if tip < 0.0 or tip >= min(shank_r, shank_l):
        raise ValueError("tip_chamfer_mm must fit on the shank")
    style = "flat" if head_style is None else head_style
    if style not in {"flat", "domed"}:
        raise ValueError("head_style must be flat or domed")

    # Profile in the XZ plane, revolved about Z. The shank sits below the head.
    profile = [(0.0, 0.0)]
    if tip > 0.0:
        profile.append((shank_r - tip, 0.0))
        profile.append((shank_r, tip))
    else:
        profile.append((shank_r, 0.0))
    profile.append((shank_r, shank_l))
    profile.append((head_r, shank_l))
    if style == "domed":
        for index in range(1, 7):
            angle = 0.5 * math.pi * index / 6.0
            profile.append((head_r * math.cos(angle), shank_l + head_h * math.sin(angle)))
    else:
        if chamfer > 0.0:
            profile.append((head_r, shank_l + head_h - chamfer))
            profile.append((head_r - chamfer, shank_l + head_h))
        else:
            profile.append((head_r, shank_l + head_h))
        profile.append((0.0, shank_l + head_h))
    if style == "domed":
        profile.append((0.0, shank_l + head_h))
    shape = build.revolve_profile(profile)
    slot = build.box(
        (2.0 * head_r + 0.2, slot_w, slot_d + 0.02),
        (-head_r - 0.1, -0.5 * slot_w, shank_l + head_h - slot_d),
    )
    shape = build.cut(shape, slot)
    if origin == "seat":
        shape = build.translate(shape, (0.0, 0.0, -shank_l))
    meta = {
        "head_radius_mm": head_r,
        "head_height_mm": head_h,
        "shank_radius_mm": shank_r,
        "shank_length_mm": shank_l,
        "slot_width_mm": slot_w,
        "slot_depth_mm": slot_d,
        "head_style": style,
        "origin": origin,
    }
    return shape, meta


def _jewel(*, outer_radius_mm, bore_radius_mm, height_mm, oil_sink_radius_mm, oil_sink_depth_mm):
    outer = build.positive(outer_radius_mm, "outer_radius_mm")
    bore = build.positive(bore_radius_mm, "bore_radius_mm")
    height = build.positive(height_mm, "height_mm")
    sink_r = build.positive(oil_sink_radius_mm, "oil_sink_radius_mm")
    sink_d = build.positive(oil_sink_depth_mm, "oil_sink_depth_mm")
    if not (bore < sink_r < outer):
        raise ValueError("oil sink radius must lie between the bore and the outer radius")
    if sink_d >= height:
        raise ValueError("oil_sink_depth_mm must be smaller than height_mm")
    # Closed section: outer wall, top land, oil-sink cone, bore, bottom.
    profile = [
        (bore, 0.0),
        (outer, 0.0),
        (outer, height),
        (sink_r, height),
        (bore, height - sink_d),
        (bore, 0.0),
    ]
    shape = build.revolve_profile(profile)
    meta = {
        "outer_radius_mm": outer,
        "bore_radius_mm": bore,
        "height_mm": height,
        "oil_sink_radius_mm": sink_r,
        "oil_sink_depth_mm": sink_d,
    }
    return shape, meta


def _chaton(*, outer_radius_mm, inner_radius_mm, height_mm, flange_radius_mm, flange_height_mm):
    outer = build.positive(outer_radius_mm, "outer_radius_mm")
    inner = build.positive(inner_radius_mm, "inner_radius_mm")
    height = build.positive(height_mm, "height_mm")
    flange_r = build.positive(flange_radius_mm, "flange_radius_mm")
    flange_h = build.positive(flange_height_mm, "flange_height_mm")
    if inner >= outer:
        raise ValueError("inner_radius_mm must be smaller than outer_radius_mm")
    if flange_r <= outer:
        raise ValueError("flange_radius_mm must be larger than outer_radius_mm")
    if flange_h >= height:
        raise ValueError("flange_height_mm must be smaller than height_mm")
    profile = [
        (inner, 0.0),
        (outer, 0.0),
        (outer, height - flange_h),
        (flange_r, height - flange_h),
        (flange_r, height),
        (inner, height),
        (inner, 0.0),
    ]
    shape = build.revolve_profile(profile)
    meta = {
        "outer_radius_mm": outer,
        "inner_radius_mm": inner,
        "height_mm": height,
        "flange_radius_mm": flange_r,
        "flange_height_mm": flange_h,
    }
    return shape, meta


def _iso(size: str | None) -> dict[str, float] | None:
    if size is None:
        return None
    if not isinstance(size, str) or size.upper() not in _ISO_METRIC:
        known = ", ".join(_ISO_METRIC)
        raise ValueError(f"size must be one of {known}")
    return dict(_ISO_METRIC[size.upper()])


def _hex_prism(across_flats: float, height: float, z0: float = 0.0) -> Any:
    radius = across_flats / math.sqrt(3.0)
    points = [build.polar(radius, 30.0 + 60.0 * index) for index in range(6)]
    wire = build.polygon_wire(points, 0.0)
    face = build.face_with_holes(wire)
    shape = build.extrude(face, height)
    if abs(z0) > 1e-12:
        shape = build.translate(shape, (0.0, 0.0, z0))
    return shape


def _hex_bolt(*, size, length_mm, diameter_mm, across_flats_mm, head_height_mm, origin: str = "seat"):
    spec = _iso(size)
    diameter = spec["d"] if diameter_mm is None and spec else build.positive(diameter_mm, "diameter_mm")
    across = spec["s"] if across_flats_mm is None and spec else build.positive(across_flats_mm, "across_flats_mm")
    head_h = spec["k"] if head_height_mm is None and spec else build.positive(head_height_mm, "head_height_mm")
    length = build.positive(length_mm, "length_mm")
    if diameter >= across:
        raise ValueError("diameter_mm must be smaller than across_flats_mm")
    if origin == "seat":
        shank = build.cylinder(0.5 * diameter, length, (0.0, 0.0, -length))
        head = _hex_prism(across, head_h, 0.0)
    else:
        shank = build.cylinder(0.5 * diameter, length)
        head = _hex_prism(across, head_h, length)
    shape = build.fuse(shank, head)
    meta = {
        "size": None if size is None else size.upper(),
        "diameter_mm": diameter,
        "across_flats_mm": across,
        "head_height_mm": head_h,
        "length_mm": length,
        "threaded": False,
        "origin": origin,
    }
    return shape, meta


def _hex_nut(*, size, diameter_mm, across_flats_mm, thickness_mm):
    spec = _iso(size)
    diameter = spec["d"] if diameter_mm is None and spec else build.positive(diameter_mm, "diameter_mm")
    across = spec["s"] if across_flats_mm is None and spec else build.positive(across_flats_mm, "across_flats_mm")
    thickness = spec["nut_m"] if thickness_mm is None and spec else build.positive(thickness_mm, "thickness_mm")
    if diameter >= across:
        raise ValueError("diameter_mm must be smaller than across_flats_mm")
    body = _hex_prism(across, thickness)
    hole = build.cylinder(0.5 * diameter, thickness + 0.2, (0.0, 0.0, -0.1))
    shape = build.cut(body, hole)
    meta = {
        "size": None if size is None else size.upper(),
        "diameter_mm": diameter,
        "across_flats_mm": across,
        "thickness_mm": thickness,
        "threaded": False,
    }
    return shape, meta


def _washer(*, size, inner_diameter_mm, outer_diameter_mm, thickness_mm):
    spec = _iso(size)
    inner = spec["washer_id"] if inner_diameter_mm is None and spec else build.positive(inner_diameter_mm, "inner_diameter_mm")
    outer = spec["washer_od"] if outer_diameter_mm is None and spec else build.positive(outer_diameter_mm, "outer_diameter_mm")
    thickness = spec["washer_h"] if thickness_mm is None and spec else build.positive(thickness_mm, "thickness_mm")
    if inner >= outer:
        raise ValueError("inner_diameter_mm must be smaller than outer_diameter_mm")
    body = build.cylinder(0.5 * outer, thickness)
    hole = build.cylinder(0.5 * inner, thickness + 0.2, (0.0, 0.0, -0.1))
    shape = build.cut(body, hole)
    meta = {
        "size": None if size is None else size.upper(),
        "inner_diameter_mm": inner,
        "outer_diameter_mm": outer,
        "thickness_mm": thickness,
    }
    return shape, meta
