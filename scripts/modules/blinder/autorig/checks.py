# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Weight-sum, influence, and island checks for a skin."""

from __future__ import annotations

import math
from typing import Any


def summarize_weights(
    rows: list[dict[str, float]],
    *,
    max_influences: int = 4,
    edges: list[tuple[int, int]] | None = None,
    min_weight: float = 1e-8,
) -> dict[str, Any]:
    """Summarize per-vertex bone weights.

    ``rows[i]`` maps bone name to a positive weight. Empty rows are zero-weight
    vertices. ``islands`` counts bones whose influence (weight >= 0.01) has more
    than one connected component on ``edges``.
    """
    sum_error_max = 0.0
    over = 0
    zero = 0
    influences_max = 0
    hist: dict[int, int] = {}
    for row in rows:
        positive = {name: float(weight) for name, weight in row.items() if float(weight) > min_weight}
        count = len(positive)
        influences_max = max(influences_max, count)
        hist[count] = hist.get(count, 0) + 1
        if count == 0:
            zero += 1
            sum_error_max = max(sum_error_max, 1.0)
            continue
        total = math.fsum(positive.values())
        sum_error_max = max(sum_error_max, abs(total - 1.0))
        if count > max_influences:
            over += 1
    width = max(hist) if hist else 0
    histogram = [hist.get(index, 0) for index in range(width + 1)]
    return {
        "sum_error_max": float(sum_error_max),
        "over_influenced": int(over),
        "zero_weight_verts": int(zero),
        "islands": int(_islands(rows, edges or [])),
        "influences_max": int(influences_max),
        "influences_hist": histogram,
        "vertex_count": len(rows),
        "max_influences": int(max_influences),
    }


def verdict_for(summary: dict[str, Any]) -> tuple[str, list[str], list[dict[str, str]]]:
    failed: list[str] = []
    warnings: list[dict[str, str]] = []
    if summary["sum_error_max"] > 1e-4:
        failed.append(f"weights sum_error_max {summary['sum_error_max']:.6g} > 1e-4")
    if summary["zero_weight_verts"]:
        failed.append(f"weights zero_weight_verts {summary['zero_weight_verts']}")
    if summary["over_influenced"]:
        failed.append(f"weights over_influenced {summary['over_influenced']}")
        warnings.append({
            "code": "GLTF_INFLUENCE_LIMIT",
            "message": (
                f"{summary['over_influenced']} vertices exceed {summary['max_influences']} influences. "
                "glTF JOINTS_0/WEIGHTS_0 keep 4 unless export_all_influences is set."
            ),
        })
    verdict = "fail" if failed else "ok"
    return verdict, failed, warnings


def vertex_weight_rows(obj: Any, bone_names: set[str] | None = None) -> list[dict[str, float]]:
    """Read deform weights from the vertex groups ``blinder_rig`` writes.

    ``obj`` is a mesh object: groups live on the object and vertices on ``obj.data``.
    """
    mesh = obj.data
    groups = obj.vertex_groups
    rows: list[dict[str, float]] = []
    for vert in mesh.vertices:
        row: dict[str, float] = {}
        for item in vert.groups:
            name = groups[item.group].name
            if bone_names is not None and name not in bone_names:
                continue
            weight = float(item.weight)
            if weight > 0.0:
                row[name] = weight
        rows.append(row)
    return rows


def mesh_edges(mesh: Any) -> list[tuple[int, int]]:
    return [(int(edge.vertices[0]), int(edge.vertices[1])) for edge in mesh.edges]


def _islands(rows: list[dict[str, float]], edges: list[tuple[int, int]]) -> int:
    if not rows or not edges:
        return 0
    names: set[str] = set()
    for row in rows:
        names.update(row)
    extra = 0
    count = len(rows)
    for name in names:
        active = [index for index, row in enumerate(rows) if float(row.get(name, 0.0)) >= 0.01]
        if len(active) < 2:
            continue
        member = [-1] * count
        for slot, index in enumerate(active):
            member[index] = slot
        parent = list(range(len(active)))

        def find(item: int) -> int:
            while parent[item] != item:
                parent[item] = parent[parent[item]]
                item = parent[item]
            return item

        for a, b in edges:
            if a < 0 or b < 0 or a >= count or b >= count:
                continue
            left = member[a]
            right = member[b]
            if left < 0 or right < 0:
                continue
            ra, rb = find(left), find(right)
            if ra != rb:
                parent[rb] = ra
        roots = {find(index) for index in range(len(active))}
        if len(roots) > 1:
            extra += 1
    return extra


def _self_check() -> None:
    rows = [
        {"root": 1.0},
        {"root": 0.25, "pelvis": 0.75},
        {},
        {"a": 0.2, "b": 0.2, "c": 0.2, "d": 0.2, "e": 0.2},
    ]
    summary = summarize_weights(rows, max_influences=4, edges=[(0, 1)])
    if summary["zero_weight_verts"] != 1:
        raise SystemExit(summary)
    if summary["over_influenced"] != 1 or summary["influences_max"] != 5:
        raise SystemExit(summary)
    if abs(summary["sum_error_max"] - 1.0) > 1e-12:
        raise SystemExit(summary)
    verdict, failed, warnings = verdict_for(summary)
    if verdict != "fail" or not failed or warnings[0]["code"] != "GLTF_INFLUENCE_LIMIT":
        raise SystemExit((verdict, failed, warnings))
    good = summarize_weights([{"root": 0.5, "pelvis": 0.5}, {"root": 1.0}], max_influences=4)
    if verdict_for(good)[0] != "ok" or good["sum_error_max"] > 1e-12 or good["zero_weight_verts"] != 0:
        raise SystemExit(good)
    split = [{"limb": 1.0}, {}, {"limb": 1.0}]
    if _islands(split, [(0, 1), (1, 2)]) != 1:
        raise SystemExit("a zero-weight bridge does not join influence islands")
    if _islands(split, [(0, 2)]) != 0:
        raise SystemExit("direct edge is one island")
    if _islands([{"limb": 1.0}, {"limb": 1.0}], []) != 0:
        raise SystemExit("no edges means islands are not claimed")
    disconnected = [{"limb": 1.0}, {"other": 1.0}, {"limb": 1.0}]
    if _islands(disconnected, [(0, 1)]) != 1:
        raise SystemExit("separated limb weights should be one extra island")
    print("checks ok")


if __name__ == "__main__":
    _self_check()
