# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Boundary-loop holes.

A boundary edge is a polygon edge used by exactly one face. Loops are walked
by consuming those edges. Only closed loops are reported. ``kind`` is
``tiny`` when the loop has at most ``max_edges_tiny`` edges (default 8) and
``open_boundary`` otherwise. Loops are not invented for interior edges.
"""

from __future__ import annotations

import numpy as np


def _boundary_edges(loop_starts: np.ndarray, loop_totals: np.ndarray, loop_verts: np.ndarray):
    pairs: list[tuple[int, int]] = []
    for start, total in zip(loop_starts.tolist(), loop_totals.tolist()):
        count = int(total)
        origin = int(start)
        if count < 2:
            continue
        for offset in range(count):
            left = int(loop_verts[origin + offset])
            right = int(loop_verts[origin + ((offset + 1) % count)])
            if left == right:
                continue
            pairs.append((left, right) if left < right else (right, left))
    if not pairs:
        return []
    keys = np.asarray(pairs, dtype=np.int64)
    unique, counts = np.unique(keys, axis=0, return_counts=True)
    boundary = unique[counts == 1]
    return [(int(edge[0]), int(edge[1])) for edge in boundary]


def _walk_loops(edges: list[tuple[int, int]]) -> list[list[int]]:
    adjacency: dict[int, list[int]] = {}
    unused: set[tuple[int, int]] = set()
    for left, right in edges:
        unused.add((left, right))
        adjacency.setdefault(left, []).append(right)
        adjacency.setdefault(right, []).append(left)
    loops: list[list[int]] = []
    while unused:
        left, right = min(unused)
        unused.remove((left, right))
        start = left
        current = right
        loop = [start]
        closed = False
        guard = 0
        limit = len(edges) + 2
        while guard < limit:
            guard += 1
            loop.append(current)
            if current == start:
                closed = True
                loop.pop()
                break
            nxt = None
            for neighbor in adjacency.get(current, []):
                edge = (current, neighbor) if current < neighbor else (neighbor, current)
                if edge in unused:
                    nxt = neighbor
                    unused.remove(edge)
                    break
            if nxt is None:
                break
            current = nxt
        if closed and len(loop) >= 3:
            loops.append(loop)
    return loops


def hole_report(
    positions: np.ndarray,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
    loop_verts: np.ndarray,
    *,
    max_edges_tiny: int = 8,
) -> dict:
    """Walk boundary loops. ``positions`` are the coordinates used for the perimeter."""
    loops = _walk_loops(_boundary_edges(loop_starts, loop_totals, loop_verts))
    loops.sort(key=lambda loop: (min(loop), len(loop), loop))
    items = []
    for index, loop in enumerate(loops):
        points = positions[np.asarray(loop, dtype=np.int32)]
        if len(points) == 0:
            perimeter = 0.0
        else:
            rolled = np.roll(points, -1, axis=0)
            perimeter = float(np.linalg.norm(rolled - points, axis=1).sum())
        edges = int(len(loop))
        items.append(
            {
                "id": index,
                "edges": edges,
                "perimeter_m": perimeter,
                "kind": "tiny" if edges <= int(max_edges_tiny) else "open_boundary",
            }
        )
    return {"count": len(items), "items": items}
