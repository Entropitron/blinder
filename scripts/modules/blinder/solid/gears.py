# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Horological and mechanical gear generators, in millimeters."""

from __future__ import annotations

import math
from typing import Any

from . import build

_KINDS = ("involute", "cycloidal", "escape_wheel", "pallet_fork")


def gear(
    kind: str,
    *,
    name: str | None = None,
    teeth: int | None = None,
    module_mm: float | None = None,
    thickness_mm: float | None = None,
    pressure_angle_deg: float | None = None,
    bore_radius_mm: float | None = None,
    spokes: int | None = None,
    rim_width_mm: float | None = None,
    hub_radius_mm: float | None = None,
    backlash_mm: float | None = None,
    mate_teeth: int | None = None,
    outer_radius_mm: float | None = None,
    center_to_escape_mm: float | None = None,
    length_mm: float | None = None,
    origin_mm: list[float] | None = None,
    rotation_deg: list[float] | None = None,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if kind not in _KINDS:
        raise ValueError("kind must be involute, cycloidal, escape_wheel, or pallet_fork")
    build.flag(auto_tessellate, "auto_tessellate")
    result_name = build.name(name)
    origin = build.xyz(origin_mm, "origin_mm", (0.0, 0.0, 0.0))
    rotation = build.xyz(rotation_deg, "rotation_deg", (0.0, 0.0, 0.0))
    thickness = build.positive(thickness_mm, "thickness_mm")
    bore = 0.0 if bore_radius_mm is None else build.finite(bore_radius_mm, "bore_radius_mm")
    if bore < 0.0:
        raise ValueError("bore_radius_mm must be >= 0")

    if kind == "pallet_fork":
        shape, meta = _pallet_fork(
            thickness=thickness,
            bore=bore,
            center_to_escape_mm=center_to_escape_mm,
            length_mm=length_mm,
        )
    elif kind == "escape_wheel":
        shape, meta = _escape_wheel(
            teeth=15 if teeth is None else teeth,
            outer_radius=build.positive(outer_radius_mm, "outer_radius_mm"),
            thickness=thickness,
            bore=bore,
            spokes=3 if spokes is None else spokes,
            hub_radius_mm=hub_radius_mm,
            rim_width_mm=rim_width_mm,
        )
    else:
        shape, meta = _toothed_wheel(
            kind=kind,
            teeth=teeth,
            module_mm=module_mm,
            thickness=thickness,
            pressure_angle_deg=20.0 if pressure_angle_deg is None else pressure_angle_deg,
            bore=bore,
            spokes=spokes,
            rim_width_mm=rim_width_mm,
            hub_radius_mm=hub_radius_mm,
            backlash_mm=0.0 if backlash_mm is None else backlash_mm,
            mate_teeth=mate_teeth,
        )

    shape = build.place(shape, origin, rotation)
    shape = build.require_solid(shape, kind)
    recipe = {
        "kind": kind,
        "teeth": meta.get("teeth"),
        "module_mm": meta.get("module_mm"),
        "pitch_radius_mm": meta.get("pitch_radius_mm"),
        "thickness_mm": thickness,
        "bore_radius_mm": bore,
        "origin_mm": list(origin),
        "rotation_deg": list(rotation),
    }
    extra = {"kind": kind, **meta}
    result = build.store_result(
        name=result_name,
        shape=shape,
        kind=kind,
        recipe=recipe,
        auto_tessellate=auto_tessellate,
        extra=extra,
    )
    from .assembly import attach_default_datums
    from . import store

    attach_default_datums(store.get(result_name))
    result["datums"] = {key: dict(value) for key, value in store.get(result_name).datums.items()}
    return result


def meshing_center_distance(teeth: int, other_teeth: int, module_mm: float) -> float:
    return 0.5 * (int(teeth) + int(other_teeth)) * float(module_mm)


def meshing_phase_offset_deg(
    teeth_a: int,
    teeth_b: int | None = None,
    contact_angle_deg: float = 0.0,
    phase_a_deg: float = 0.0,
) -> float:
    """Z rotation in degrees so gear B meshes cleanly with gear A at an arbitrary contact angle.

    Single-argument form ``meshing_phase_offset_deg(teeth)`` keeps the legacy +X convention
    ``(180.0 - 0.5 * pitch) % pitch``.

    Two-gear form ``meshing_phase_offset_deg(teeth_a, teeth_b, contact_angle_deg, phase_a_deg)``
    computes the exact phase angle for gear B whose center lies at ``contact_angle_deg`` from
    gear A's center while gear A is rotated by ``phase_a_deg``:
        ``contact_angle_deg + 180.0 - 180.0 / teeth_b + (contact_angle_deg - phase_a_deg) * (teeth_a / teeth_b)``
    normalized into ``[0.0, 360.0)``.

    Note: ``solid.gear("involute", ...)`` defaults to ``backlash_mm=0.0`` (exact pitch-line
    contact). For animated or driven meshing assemblies, pass an explicit ``backlash_mm``
    (for example ``backlash_mm=0.05``) on the mating involute gears to avoid tiny flank-kiss
    overlaps across full rotation.
    """
    za = build.integer(teeth_a, "teeth_a", 1)
    if teeth_b is None:
        pitch = 360.0 / za
        return (180.0 - 0.5 * pitch) % pitch
    zb = build.integer(teeth_b, "teeth_b", 1)
    angle = build.finite(contact_angle_deg, "contact_angle_deg")
    phase_a = build.finite(phase_a_deg, "phase_a_deg")
    raw = angle + 180.0 - (180.0 / zb) + (angle - phase_a) * (za / zb)
    return raw % 360.0


def bind_gear_driver(
    driven_obj: Any,
    driver_obj: Any,
    teeth_driver: int,
    teeth_driven: int,
    *,
    axis: str = "Z",
    phase_offset_deg: float = 0.0,
    invert: bool = True,
) -> dict[str, Any]:
    """Wire a Blender rotation driver linking ``driven_obj`` to ``driver_obj`` by gear tooth ratio.

    Note: ``solid.gear("involute", ...)`` defaults to ``backlash_mm=0.0``. For animated or
    driven meshing assemblies, pass an explicit ``backlash_mm`` (for example
    ``backlash_mm=0.05``) when generating the involute gears to avoid tiny flank-kiss
    overlaps across full rotation.
    """
    import blinder

    z_driver = build.integer(teeth_driver, "teeth_driver", 1)
    z_driven = build.integer(teeth_driven, "teeth_driven", 1)
    if not isinstance(axis, str) or axis.upper() not in {"X", "Y", "Z"}:
        raise ValueError("axis must be 'X', 'Y', or 'Z'")
    axis_upper = axis.upper()
    axis_index = {"X": 0, "Y": 1, "Z": 2}[axis_upper]
    phase_deg = build.finite(phase_offset_deg, "phase_offset_deg")
    build.flag(invert, "invert")

    driven = blinder.data.objects.get(driven_obj) if isinstance(driven_obj, str) else driven_obj
    driver = blinder.data.objects.get(driver_obj) if isinstance(driver_obj, str) else driver_obj
    if driven is None:
        raise ValueError(f"driven object {driven_obj!r} not found")
    if driver is None:
        raise ValueError(f"driver object {driver_obj!r} not found")
    if driven is driver:
        raise ValueError("driven_obj and driver_obj must be distinct objects")

    sign = -1.0 if invert else 1.0
    ratio = sign * (z_driver / z_driven)
    offset_rad = math.radians(phase_deg)

    try:
        driven.driver_remove("rotation_euler", axis_index)
    except Exception:
        pass
    fcurve = driven.driver_add("rotation_euler", axis_index)
    drv = fcurve.driver
    drv.type = "SCRIPTED"
    for var in list(drv.variables):
        drv.variables.remove(var)
    var = drv.variables.new()
    var.name = "a"
    var.type = "SINGLE_PROP"
    target = var.targets[0]
    target.id = driver
    target.data_path = f"rotation_euler[{axis_index}]"
    if abs(offset_rad) <= 1e-15:
        drv.expression = f"a * ({ratio:.15g})"
    else:
        drv.expression = f"a * ({ratio:.15g}) + ({offset_rad:.15g})"

    return {
        "driven": driven.name,
        "driver": driver.name,
        "axis": axis_upper,
        "teeth_driver": z_driver,
        "teeth_driven": z_driven,
        "ratio": ratio,
        "invert": invert,
        "phase_offset_deg": phase_deg,
        "expression": drv.expression,
    }


def _toothed_wheel(
    *,
    kind: str,
    teeth: int | None,
    module_mm: float | None,
    thickness: float,
    pressure_angle_deg: float,
    bore: float,
    spokes: int | None,
    rim_width_mm: float | None,
    hub_radius_mm: float | None,
    backlash_mm: float,
    mate_teeth: int | None,
) -> tuple[Any, dict[str, Any]]:
    count = build.integer(teeth, "teeth", 6)
    module = build.positive(module_mm, "module_mm")
    backlash = build.finite(backlash_mm, "backlash_mm")
    if backlash < 0.0:
        raise ValueError("backlash_mm must be >= 0")
    pitch = 0.5 * module * count
    if kind == "involute":
        pressure = build.finite(pressure_angle_deg, "pressure_angle_deg")
        if pressure <= 5.0 or pressure >= 35.0:
            raise ValueError("pressure_angle_deg must be between 5 and 35")
        base = pitch * math.cos(math.radians(pressure))
        outer = pitch + module
        root = pitch - 1.25 * module
        points = _involute_outline(count, pitch, base, outer, root, pressure, backlash)
    else:
        base = None
        outer = pitch + 0.95 * module
        root = pitch - 1.35 * module
        points = _cycloidal_outline(count, pitch, outer, root, module, backlash)
    if root <= bore + 0.02:
        raise ValueError("root radius must clear the bore")
    holes = [build.circle_wire(bore)] if bore > 0.0 else []
    face = build.face_with_holes(build.polygon_wire(points), holes)
    shape = build.extrude(face, thickness)
    shape = _cut_spokes(
        shape,
        thickness=thickness,
        spokes=spokes,
        hub_radius_mm=hub_radius_mm,
        rim_width_mm=rim_width_mm,
        bore=bore,
        rim_outer=root,
    )
    meta = {
        "teeth": count,
        "module_mm": module,
        "pitch_radius_mm": pitch,
        "outer_radius_mm": outer,
        "root_radius_mm": root,
        "tooth_pitch_deg": 360.0 / count,
        "meshing_phase_offset_deg": meshing_phase_offset_deg(count),
        "backlash_mm": backlash,
    }
    if base is not None:
        meta["base_radius_mm"] = base
        meta["pressure_angle_deg"] = float(pressure_angle_deg)
    if mate_teeth is not None:
        mate = build.integer(mate_teeth, "mate_teeth", 6)
        meta["mate_teeth"] = mate
        meta["meshing_center_distance_mm"] = meshing_center_distance(count, mate, module)
    return shape, meta


def _involute_outline(teeth, pitch, base, outer, root, pressure_deg, backlash) -> list[tuple[float, float]]:
    pressure = math.radians(pressure_deg)
    circular = math.pi * (2.0 * pitch / teeth)
    thickness = 0.5 * circular - 0.5 * backlash
    if thickness <= 0.05 * circular:
        raise ValueError("backlash_mm leaves no tooth thickness")
    half_pitch = thickness / (2.0 * pitch)
    inv_pitch = math.tan(pressure) - pressure
    half_base = half_pitch + inv_pitch
    start_r = max(root, base)
    alpha_outer = math.acos(max(-1.0, min(1.0, base / outer)))
    half_outer = half_base - (math.tan(alpha_outer) - alpha_outer)
    if half_outer <= 1e-4:
        raise ValueError("involute tooth is pointed before the outer radius")
    pitch_angle = 360.0 / teeth
    points: list[tuple[float, float]] = []
    samples = 10
    for tooth in range(teeth):
        center = tooth * pitch_angle
        left_root = center - math.degrees(half_base if root < base else _half_angle(root, base, half_base))
        right_root = center + math.degrees(half_base if root < base else _half_angle(root, base, half_base))
        if tooth == 0:
            points.append(build.polar(root, left_root))
        if root < base - 1e-9:
            points.append(build.polar(base, center - math.degrees(half_base)))
        for index in range(samples + 1):
            radius = start_r + (outer - start_r) * index / samples
            half = _half_angle(radius, base, half_base)
            points.append(build.polar(radius, center - math.degrees(half)))
        points.extend(build.arc_points(outer, center - math.degrees(half_outer), center + math.degrees(half_outer), 3)[1:])
        for index in range(samples, -1, -1):
            radius = start_r + (outer - start_r) * index / samples
            half = _half_angle(radius, base, half_base)
            points.append(build.polar(radius, center + math.degrees(half)))
        if root < base - 1e-9:
            points.append(build.polar(root, right_root))
        next_left = (tooth + 1) * pitch_angle - math.degrees(
            half_base if root < base else _half_angle(root, base, half_base)
        )
        points.extend(build.arc_points(root, right_root, next_left, 3)[1:])
    return points


def _half_angle(radius: float, base: float, half_base: float) -> float:
    if radius <= base + 1e-12:
        return half_base
    alpha = math.acos(max(-1.0, min(1.0, base / radius)))
    return half_base - (math.tan(alpha) - alpha)


def _cycloidal_outline(teeth, pitch, outer, root, module, backlash) -> list[tuple[float, float]]:
    pitch_angle = 360.0 / teeth
    thickness = 0.5 * math.pi * module - 0.5 * backlash
    if thickness <= 0.05 * math.pi * module:
        raise ValueError("backlash_mm leaves no tooth thickness")
    half_thick_deg = math.degrees(thickness / (2.0 * pitch))
    # Generating circle radius equals the module, a common watch-wheel choice
    # when the mating pinion is not named.
    gen = module
    points: list[tuple[float, float]] = []
    for tooth in range(teeth):
        center = tooth * pitch_angle
        left_pitch = center - half_thick_deg
        right_pitch = center + half_thick_deg
        left_root = left_pitch
        right_root = right_pitch
        if tooth == 0:
            points.append(build.polar(root, left_root))
        points.append(build.polar(pitch, left_pitch))
        points.extend(_epicycloid(pitch, gen, left_pitch, center, outer, rising=True)[1:])
        points.extend(_epicycloid(pitch, gen, center, right_pitch, outer, rising=False)[1:])
        points.append(build.polar(root, right_root))
        next_left = (tooth + 1) * pitch_angle - half_thick_deg
        points.extend(build.arc_points(root, right_root, next_left, 3)[1:])
    return points


def _epicycloid(pitch, gen, start_deg, end_deg, outer, *, rising: bool) -> list[tuple[float, float]]:
    # Sample the epicycloid by rolling angle and keep the flank between the
    # pitch circle and the addendum. The tooth flank is the curve mirrored
    # onto the tooth side rather than a free rolling trace from angle 0.
    samples = 8
    start = math.radians(start_deg)
    end = math.radians(end_deg)
    points = []
    for index in range(samples + 1):
        frac = index / samples
        angle = start + (end - start) * frac
        radius = pitch + (outer - pitch) * (frac if rising else 1.0 - frac)
        # Blend a circular ogive toward the tip so the addendum stays inside
        # the outer radius and the flanks meet at the tooth centerline.
        tip_pull = (radius - pitch) / max(outer - pitch, 1e-9)
        ogive = gen * math.sin(math.pi * tip_pull)
        side = -1.0 if rising else 1.0
        offset = side * ogive * (1.0 - tip_pull)
        px = radius * math.cos(angle) + offset * math.cos(angle + math.pi / 2.0)
        py = radius * math.sin(angle) + offset * math.sin(angle + math.pi / 2.0)
        points.append((px, py))
    return points


def _cut_spokes(shape, *, thickness, spokes, hub_radius_mm, rim_width_mm, bore, rim_outer):
    if spokes is None:
        return shape
    count = build.integer(spokes, "spokes", 2)
    hub = build.positive(hub_radius_mm if hub_radius_mm is not None else max(bore + 0.15, 0.25), "hub_radius_mm")
    rim = build.positive(rim_width_mm if rim_width_mm is not None else 0.25, "rim_width_mm")
    inner = hub
    outer = rim_outer - rim
    if outer <= inner + 0.05:
        raise ValueError("spokes need room between the hub and the rim")
    pitch = 360.0 / count
    spoke_deg = min(18.0, pitch * 0.28)
    gap = pitch - spoke_deg
    for index in range(count):
        start = index * pitch + spoke_deg / 2.0
        end = start + gap
        window = build.arc_points(outer, start, end, 6) + build.arc_points(inner, end, start, 6)
        cutter = build.extrude(build.face_with_holes(build.polygon_wire(window)), thickness + 0.2)
        cutter = build.translate(cutter, (0.0, 0.0, -0.1))
        shape = build.cut(shape, cutter)
    return shape


def _escape_wheel(*, teeth, outer_radius, thickness, bore, spokes, hub_radius_mm, rim_width_mm):
    count = build.integer(teeth, "teeth", 8)
    outer = outer_radius
    root = outer * 0.78
    if root <= bore + 0.05:
        raise ValueError("escape wheel root must clear the bore")
    pitch_angle = 360.0 / count
    points: list[tuple[float, float]] = []
    for tooth in range(count):
        center = tooth * pitch_angle
        # Club tooth: a short locking face, a wider club, and an impulse face
        # sloped for a Swiss lever pallet stone.
        lock = center - 0.18 * pitch_angle
        club = center - 0.02 * pitch_angle
        impulse = center + 0.22 * pitch_angle
        heel = center + 0.38 * pitch_angle
        if tooth == 0:
            points.append(build.polar(root, lock - 0.08 * pitch_angle))
        points.append(build.polar(root, lock))
        points.append(build.polar(outer * 0.93, lock + 0.02 * pitch_angle))
        points.append(build.polar(outer, club))
        points.append(build.polar(outer * 0.97, impulse))
        points.append(build.polar(root, heel))
        next_lock = (tooth + 1) * pitch_angle - 0.26 * pitch_angle
        points.extend(build.arc_points(root, heel, next_lock, 3)[1:])
    holes = [build.circle_wire(bore)] if bore > 0.0 else []
    shape = build.extrude(build.face_with_holes(build.polygon_wire(points), holes), thickness)
    shape = _cut_spokes(
        shape,
        thickness=thickness,
        spokes=spokes,
        hub_radius_mm=hub_radius_mm if hub_radius_mm is not None else max(bore + 0.2, outer * 0.16),
        rim_width_mm=rim_width_mm if rim_width_mm is not None else outer * 0.08,
        bore=bore,
        rim_outer=root,
    )
    meta = {
        "teeth": count,
        "outer_radius_mm": outer,
        "root_radius_mm": root,
        "pitch_radius_mm": outer * 0.90,
        "spokes": int(spokes),
    }
    return shape, meta


def _pallet_fork(*, thickness, bore, center_to_escape_mm, length_mm):
    if center_to_escape_mm is None and length_mm is None:
        raise ValueError("pallet_fork requires center_to_escape_mm or length_mm")
    reach = build.positive(center_to_escape_mm if center_to_escape_mm is not None else length_mm, "center_to_escape_mm")
    length = reach if length_mm is None else build.positive(length_mm, "length_mm")
    arm = 0.18 * reach
    # Outline in XY: fork horns on -X, pivot at the origin, pallet arms toward +X.
    outline = [
        (-0.42 * length, 0.16 * length),
        (-0.28 * length, 0.10 * length),
        (-0.16 * length, 0.07 * length),
        (-0.08 * length, 0.10 * length),
        (0.10 * length, 0.08 * length),
        (0.55 * reach, 0.42 * reach),
        (0.78 * reach, 0.50 * reach),
        (0.86 * reach, 0.40 * reach),
        (0.70 * reach, 0.28 * reach),
        (0.22 * length, 0.06 * length),
        (0.22 * length, -0.06 * length),
        (0.70 * reach, -0.28 * reach),
        (0.86 * reach, -0.40 * reach),
        (0.78 * reach, -0.50 * reach),
        (0.55 * reach, -0.42 * reach),
        (0.10 * length, -0.08 * length),
        (-0.08 * length, -0.10 * length),
        (-0.16 * length, -0.07 * length),
        (-0.28 * length, -0.10 * length),
        (-0.42 * length, -0.16 * length),
        (-0.50 * length, -0.08 * length),
        (-0.46 * length, 0.00),
        (-0.50 * length, 0.08 * length),
    ]
    holes = [build.circle_wire(bore)] if bore > 0.0 else []
    # Pallet stone slots, cut after extrusion so the arms keep a pocket.
    shape = build.extrude(build.face_with_holes(build.polygon_wire(outline), holes), thickness)
    slot_w = 0.10 * reach
    slot_h = 0.16 * reach
    for sign in (1.0, -1.0):
        slot = build.box(
            (slot_w, slot_h, thickness + 0.2),
            (0.62 * reach, sign * 0.34 * reach - 0.5 * slot_h, -0.1),
        )
        shape = build.cut(shape, slot)
    meta = {
        "center_to_escape_mm": reach,
        "length_mm": length,
        "arm_width_mm": arm,
    }
    return shape, meta
