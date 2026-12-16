# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bounded edge-graph distance for sculpt regions.

Distance is Dijkstra on the mesh edge graph. Each step adds the Euclidean
length of that edge. The search stops at ``radius``, so a vertex farther
than ``radius`` along the graph stays unreachable.

A missing edge is a wall. Two mesh islands separated by a gap have no edge
between them, so a geodesic ball stays on the seed's island. A Euclidean
ball of the same radius can include vertices on the other island.
"""

from __future__ import annotations

import heapq

import numpy as np


def bounded_distances(adjacency: list[list[tuple[int, float]]], seeds: list[int], radius: float) -> np.ndarray:
    """Graph distance from ``seeds``, or infinity past ``radius``.

    ``adjacency[i]`` is ``(neighbor, edge_length)`` pairs. ``radius`` is metres.
    The closed ball includes a vertex whose distance is ``radius`` (plus a
    1e-9 m tolerance so an edge that lands on the boundary is kept).
    """
    count = len(adjacency)
    distance = np.full(count, np.inf, dtype=np.float64)
    if count == 0 or not seeds:
        return distance
    limit = max(float(radius), 0.0) + 1e-9
    heap: list[tuple[float, int]] = []
    for seed in seeds:
        index = int(seed)
        if index < 0 or index >= count:
            continue
        if distance[index] > 0.0:
            distance[index] = 0.0
            heap.append((0.0, index))
    heapq.heapify(heap)
    while heap:
        current, index = heapq.heappop(heap)
        if current > distance[index] or current > limit:
            continue
        for neighbor, edge in adjacency[index]:
            nxt = current + float(edge)
            if nxt <= limit and nxt < distance[neighbor]:
                distance[neighbor] = nxt
                heapq.heappush(heap, (nxt, neighbor))
    return distance
