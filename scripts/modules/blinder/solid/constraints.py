# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Deterministic 2D sketch constraints: coincident, horizontal/vertical, distance.

This is a small constructive solver, not a full variational CAD solver.
Points are identified by name. Coincident points share coordinates.
Horizontal sets equal V, vertical sets equal U. A driving distance moves the
second point along the current direction, or along +U when the points overlap.
"""

from __future__ import annotations

import math
from typing import Any

_KINDS = ("coincident", "horizontal", "vertical", "distance")


def solve(
    points: dict[str, list[float]] | list[dict[str, Any]],
    constraints: list[dict[str, Any]],
    *,
    iterations: int = 8,
) -> dict[str, Any]:
    table = _points(points)
    if not isinstance(constraints, list) or not constraints:
        raise ValueError("constraints must be a non-empty list")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
        raise ValueError("iterations must be an integer >= 1")
    parsed = [_constraint(item, index, table) for index, item in enumerate(constraints)]
    parent = {name: name for name in table}

    def find(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        if ra < rb:
            parent[rb] = ra
        else:
            parent[ra] = rb

    for item in parsed:
        if item["kind"] == "coincident":
            union(item["a"], item["b"])

    def sync() -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = {}
        for name in sorted(table):
            grouped.setdefault(find(name), []).append(name)
        for root, members in grouped.items():
            u = sum(table[name][0] for name in members) / len(members)
            v = sum(table[name][1] for name in members) / len(members)
            for name in members:
                table[name] = [u, v]
        return grouped

    groups = sync()

    for _ in range(iterations):
        for item in parsed:
            a = find(item["a"])
            b = find(item["b"])
            if item["kind"] == "horizontal":
                v = table[a][1]
                for name in groups.get(b, [b]):
                    table[name][1] = v
            elif item["kind"] == "vertical":
                u = table[a][0]
                for name in groups.get(b, [b]):
                    table[name][0] = u
            elif item["kind"] == "distance":
                _apply_distance(table, a, b, item["distance_mm"])
                for name in groups.get(b, [b]):
                    table[name] = list(table[b])
        groups = sync()

    residual = _residual(table, parsed, find)
    return {
        "points": {name: [float(table[name][0]), float(table[name][1])] for name in sorted(table)},
        "constraints": parsed,
        "residual_mm": residual,
        "solved": residual <= 1e-6,
    }


def _apply_distance(table, a: str, b: str, distance: float) -> None:
    au, av = table[a]
    bu, bv = table[b]
    du, dv = bu - au, bv - av
    length = math.hypot(du, dv)
    if length <= 1e-12:
        du, dv, length = 1.0, 0.0, 1.0
    scale = distance / length
    table[b] = [au + du * scale, av + dv * scale]


def _residual(table, constraints, find) -> float:
    worst = 0.0
    for item in constraints:
        a = table[find(item["a"])]
        b = table[find(item["b"])]
        if item["kind"] == "coincident":
            worst = max(worst, math.hypot(a[0] - b[0], a[1] - b[1]))
        elif item["kind"] == "horizontal":
            worst = max(worst, abs(a[1] - b[1]))
        elif item["kind"] == "vertical":
            worst = max(worst, abs(a[0] - b[0]))
        elif item["kind"] == "distance":
            worst = max(worst, abs(math.hypot(a[0] - b[0], a[1] - b[1]) - item["distance_mm"]))
    return worst


def _points(points) -> dict[str, list[float]]:
    table: dict[str, list[float]] = {}
    if isinstance(points, dict):
        items = points.items()
    elif isinstance(points, list):
        items = []
        for index, item in enumerate(points):
            if not isinstance(item, dict) or "id" not in item:
                raise ValueError(f"points[{index}] must be an object with id")
            coord = item.get("xy_mm") or item.get("point_mm")
            items.append((item["id"], coord))
    else:
        raise ValueError("points must be a dict or a list of point objects")
    for name, coord in items:
        if not isinstance(name, str) or not name:
            raise ValueError("point ids must be non-empty strings")
        if not isinstance(coord, (list, tuple)) or len(coord) != 2:
            raise ValueError(f"point {name!r} must be [u, v]")
        table[name] = [_finite(coord[0], f"{name}[0]"), _finite(coord[1], f"{name}[1]")]
    if not table:
        raise ValueError("points must not be empty")
    return table


def _constraint(item: Any, index: int, table: dict[str, list[float]]) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(f"constraints[{index}] must be an object")
    kind = item.get("kind")
    if kind not in _KINDS:
        raise ValueError("constraint kind must be coincident, horizontal, vertical, or distance")
    a = item.get("a")
    b = item.get("b")
    if a not in table or b not in table:
        raise ValueError(f"constraints[{index}] references an unknown point")
    parsed = {"kind": kind, "a": a, "b": b}
    if kind == "distance":
        parsed["distance_mm"] = _positive(item.get("distance_mm"), "distance_mm")
    return parsed


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _positive(value: Any, label: str) -> float:
    number = _finite(value, label)
    if number <= 0.0:
        raise ValueError(f"{label} must be > 0")
    return number
