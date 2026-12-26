# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Polar and linear solid patterns, in millimeters."""

from __future__ import annotations

from typing import Any

from . import build, store

_KINDS = ("polar", "circular", "linear")


def pattern(
    kind: str,
    *,
    name: str | None = None,
    source: str | None = None,
    count: int | None = None,
    axis_origin: list[float] | None = None,
    axis_direction: list[float] | None = None,
    total_angle_deg: float | None = None,
    include_end: bool = False,
    direction: list[float] | None = None,
    spacing_mm: float | None = None,
    direction2: list[float] | None = None,
    spacing2_mm: float | None = None,
    count2: int | None = None,
    fuse: bool = False,
    auto_tessellate: bool = False,
) -> dict[str, Any]:
    if kind not in _KINDS:
        raise ValueError("kind must be polar, circular, or linear")
    canonical_kind = "polar" if kind == "circular" else kind
    build.flag(include_end, "include_end")
    build.flag(fuse, "fuse")
    build.flag(auto_tessellate, "auto_tessellate")
    result_name = build.name(name)
    seed = store.get(build.name(source))
    copies = (
        _polar_copies(seed.shape, count, axis_origin, axis_direction, total_angle_deg, include_end)
        if canonical_kind == "polar"
        else _linear_copies(seed.shape, count, direction, spacing_mm, direction2, spacing2_mm, count2)
    )
    numbered = []
    if fuse:
        shape = copies[0]
        for extra in copies[1:]:
            shape = build.fuse(shape, extra)
        shape = build.require_solid(shape, canonical_kind, allow_compound=True)
    else:
        shape = build.require_solid(build.compound(copies), canonical_kind, allow_compound=True)
        for index, copy in enumerate(copies, start=1):
            copy_name = f"{result_name}_{index}"
            store.put(
                store.SolidRecord(
                    name=copy_name,
                    shape=copy,
                    kind=canonical_kind,
                    recipe={"source": seed.name, "index": index, "pattern_group": result_name},
                )
            )
            numbered.append(copy_name)
    member_names = list(numbered) if numbered else [result_name]
    recipe = {
        "kind": canonical_kind,
        "source": seed.name,
        "count": len(copies),
        "fuse": fuse,
        "names": member_names,
    }
    extra = {
        "kind": canonical_kind,
        "source": seed.name,
        "instances": len(copies),
        "fuse": fuse,
        "numbered": numbered,
        "names": member_names,
        "source_volume_mm3": store.inspect_record(seed)["volume_mm3"],
    }
    return build.store_result(
        name=result_name,
        shape=shape,
        kind=canonical_kind,
        recipe=recipe,
        auto_tessellate=auto_tessellate,
        extra=extra,
    )


def _polar_copies(shape, count, axis_origin, axis_direction, total_angle_deg, include_end):
    total = build.integer(count, "count", 1)
    origin = build.xyz(axis_origin, "axis_origin", (0.0, 0.0, 0.0))
    axis = build.direction(axis_direction, (0.0, 0.0, 1.0), "axis_direction")
    sweep = 360.0 if total_angle_deg is None else build.finite(total_angle_deg, "total_angle_deg")
    if abs(sweep) <= 1e-9:
        raise ValueError("total_angle_deg must be non-zero")
    if include_end:
        step = 0.0 if total == 1 else sweep / (total - 1)
    else:
        step = sweep / total
    copies = []
    for index in range(total):
        copies.append(build.rotate(shape, origin, axis, step * index))
    return copies


def _linear_copies(shape, count, direction, spacing_mm, direction2, spacing2_mm, count2):
    total = build.integer(count, "count", 1)
    axis = build.direction(direction, (1.0, 0.0, 0.0), "direction")
    spacing = build.positive(spacing_mm, "spacing_mm")
    rows = 1 if count2 is None else build.integer(count2, "count2", 1)
    if rows > 1:
        axis2 = build.direction(direction2, None, "direction2")
        spacing2 = build.positive(spacing2_mm, "spacing2_mm")
    else:
        axis2 = (0.0, 1.0, 0.0)
        spacing2 = 0.0
        if direction2 is not None or spacing2_mm is not None:
            raise ValueError("direction2 and spacing2_mm require count2")
    copies = []
    for row in range(rows):
        for column in range(total):
            delta = tuple(axis[i] * spacing * column + axis2[i] * spacing2 * row for i in range(3))
            copies.append(shape if all(abs(item) <= 1e-12 for item in delta) else build.translate(shape, delta))
    return copies
