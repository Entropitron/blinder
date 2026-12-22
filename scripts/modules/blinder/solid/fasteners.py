# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Watch screws, jewel bearings, and chatons, in millimeters."""

from __future__ import annotations

import math
from typing import Any

from . import build

_KINDS = ("slotted_screw", "jewel_bearing", "chaton")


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
    origin_mm: list[float] | None = None,
    rotation_deg: list[float] | None = None,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if kind not in _KINDS:
        raise ValueError("kind must be slotted_screw, jewel_bearing, or chaton")
    build.flag(auto_tessellate, "auto_tessellate")
    result_name = build.name(name)
    origin = build.xyz(origin_mm, "origin_mm", (0.0, 0.0, 0.0))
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
        )
    elif kind == "jewel_bearing":
        shape, meta = _jewel(
            outer_radius_mm=outer_radius_mm,
            bore_radius_mm=bore_radius_mm,
            height_mm=height_mm,
            oil_sink_radius_mm=oil_sink_radius_mm,
            oil_sink_depth_mm=oil_sink_depth_mm,
        )
    else:
        shape, meta = _chaton(
            outer_radius_mm=outer_radius_mm,
            inner_radius_mm=inner_radius_mm,
            height_mm=height_mm,
            flange_radius_mm=flange_radius_mm,
            flange_height_mm=flange_height_mm,
        )
    shape = build.place(shape, origin, rotation)
    shape = build.require_solid(shape, kind)
    recipe = {"kind": kind, **meta, "origin_mm": list(origin), "rotation_deg": list(rotation)}
    result = build.store_result(
        name=result_name,
        shape=shape,
        kind=kind,
        recipe=recipe,
        auto_tessellate=auto_tessellate,
        extra={"kind": kind, **meta},
    )
    from .assembly import attach_default_datums
    from . import store

    attach_default_datums(store.get(result_name))
    result["datums"] = {key: dict(value) for key, value in store.get(result_name).datums.items()}
    return result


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
):
    head_r = build.positive(head_radius_mm, "head_radius_mm")
    head_h = build.positive(head_height_mm, "head_height_mm")
    shank_r = build.positive(shank_radius_mm, "shank_radius_mm")
    shank_l = build.positive(shank_length_mm, "shank_length_mm")
    if shank_r >= head_r:
        raise ValueError("shank_radius_mm must be smaller than head_radius_mm")
    slot_w = build.positive(slot_width_mm, "slot_width_mm")
    slot_d = build.positive(slot_depth_mm, "slot_depth_mm")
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
    meta = {
        "head_radius_mm": head_r,
        "head_height_mm": head_h,
        "shank_radius_mm": shank_r,
        "shank_length_mm": shank_l,
        "slot_width_mm": slot_w,
        "slot_depth_mm": slot_d,
        "head_style": style,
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
