# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Self-intersection pairs.

Exact mode builds ``mathutils.bvhtree.BVHTree`` from the fan triangles and
overlaps the tree with itself, the same overlap query ``spatial.py`` uses
between two meshes. Pairs with ``i >= j`` are dropped. When
``ignore_adjacent`` is true (the default), pairs that share a vertex are
dropped too, so a single closed cube reports no pairs.

Sampled mode keeps a deterministic evenly spaced subset of triangles whose
pair budget is about ``max_pairs``, then runs that same overlap on the
subset. ``exact`` is false. ``truncated`` is true when the subset dropped
triangles or the reported pairs hit ``max_pairs``.
"""

from __future__ import annotations

import math

import numpy as np


def _share_vertex(left: tuple[int, int, int], right: tuple[int, int, int]) -> bool:
    return (
        left[0] == right[0]
        or left[0] == right[1]
        or left[0] == right[2]
        or left[1] == right[0]
        or left[1] == right[1]
        or left[1] == right[2]
        or left[2] == right[0]
        or left[2] == right[1]
        or left[2] == right[2]
    )


def _sample_indices(triangle_count: int, max_pairs: int) -> np.ndarray:
    count = int(triangle_count)
    if count <= 0:
        return np.zeros(0, dtype=np.int32)
    if count == 1:
        return np.zeros(1, dtype=np.int32)
    budget = max(1, int(max_pairs))
    target = int(math.sqrt(2.0 * budget)) + 1
    target = max(2, min(count, target))
    if target >= count:
        return np.arange(count, dtype=np.int32)
    indices = np.rint(np.linspace(0, count - 1, target)).astype(np.int32)
    return np.unique(indices)


def _overlap(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    max_pairs: int,
    ignore_adjacent: bool,
    subset: np.ndarray | None,
) -> tuple[int, int, bool]:
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if subset is None:
        chosen = triangles
        origin = None
    else:
        if len(subset) == 0:
            return 0, 0, False
        chosen = triangles[subset]
        origin = subset
    if len(chosen) == 0:
        return 0, 0, False
    vertices = [Vector((float(point[0]), float(point[1]), float(point[2]))) for point in positions]
    polygons = [(int(tri[0]), int(tri[1]), int(tri[2])) for tri in chosen]
    tree = BVHTree.FromPolygons(vertices, polygons, all_triangles=True)
    overlaps = tree.overlap(tree) or []
    kept = 0
    faces: set[int] = set()
    truncated = False
    limit = int(max_pairs)
    for left, right in overlaps:
        if left >= right:
            continue
        if ignore_adjacent and _share_vertex(polygons[left], polygons[right]):
            continue
        if kept >= limit:
            truncated = True
            break
        kept += 1
        if origin is None:
            faces.add(int(left))
            faces.add(int(right))
        else:
            faces.add(int(origin[left]))
            faces.add(int(origin[right]))
    return kept, len(faces), truncated


def intersect_report(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    mode: str = "exact",
    max_pairs: int = 10000,
    ignore_adjacent: bool = True,
) -> dict:
    """Return ``{pairs, faces, scope, exact, truncated}``. ``scope`` is ``all``."""
    limit = int(max_pairs)
    if mode == "sampled":
        subset = _sample_indices(len(triangles), limit)
        pairs, faces, capped = _overlap(
            positions,
            triangles,
            max_pairs=limit,
            ignore_adjacent=ignore_adjacent,
            subset=subset,
        )
        truncated = bool(capped or len(subset) < len(triangles))
        exact = False
    else:
        pairs, faces, truncated = _overlap(
            positions,
            triangles,
            max_pairs=limit,
            ignore_adjacent=ignore_adjacent,
            subset=None,
        )
        exact = True
        truncated = bool(truncated)
    return {
        "pairs": int(pairs),
        "faces": int(faces),
        "scope": "all",
        "exact": exact,
        "truncated": truncated,
    }
