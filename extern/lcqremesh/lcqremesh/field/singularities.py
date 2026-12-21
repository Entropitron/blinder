#!/usr/bin/env python3
"""Move a cross field's singularities by changing its matching, not its directions.

A cross field's index lives in its per-edge branch matching, so raising the
matching on a half-edge and lowering it on its twin moves a quarter turn of index
from one end of that edge to the other; along a path it moves index between two
vertices and leaves the ones between alone. Dipole cancellation and rim
clearance (`repair`) are made this way, and the directions are then refitted to
the new matching.
"""
from __future__ import annotations

import collections
import heapq

import numpy as np

def _interior_edge_graph(field):
    """Vertex adjacency over edges with a face on both sides, with the half-edge."""
    graph = collections.defaultdict(list)
    faces = field.faces
    for h, opposite in enumerate(field.opposite):
        if opposite < 0:
            continue
        f, k = h // 3, h % 3
        a, b = int(faces[f, k]), int(faces[f, (k + 1) % 3])
        length = float(np.linalg.norm(field.vertices[a] - field.vertices[b]))
        graph[a].append((b, length, h))
    return graph


def _shortest_path(graph, start, goals):
    """Dijkstra from one vertex to the nearest of `goals`; returns the half-edges."""
    seen = {}
    order = 0
    queue = [(0.0, order, start, None)]
    while queue:
        cost, _, at, came = heapq.heappop(queue)
        if at in seen:
            continue
        seen[at] = came
        if at in goals and at != start:
            path, node = [], at
            while seen[node] is not None:
                halfedge, previous = seen[node]
                path.append(halfedge)
                node = previous
            return at, path[::-1]
        for other, length, halfedge in graph[at]:
            if other not in seen:
                order += 1
                heapq.heappush(queue, (cost + length, order, other, (halfedge, at)))
    return None, None


def _interior_components(graph, vertices):
    """Connected-component id per vertex in vertices over the interior edge graph."""
    comp = {}
    cid = 0
    for v in vertices:
        if v in comp:
            continue
        queue = collections.deque([v])
        comp[v] = cid
        while queue:
            u = queue.popleft()
            for nxt, _, _ in graph[u]:
                if nxt not in comp:
                    comp[nxt] = cid
                    queue.append(nxt)
        cid += 1
    return comp


def move_index(field, matching, delta, log=print):
    """Adjust matching so each vertex index changes by -delta[v], within each interior component."""
    matching = np.array(matching, dtype=np.int64)
    graph = _interior_edge_graph(field)
    surplus_all = collections.Counter()
    for v in np.flatnonzero(delta):
        surplus_all[int(v)] = int(delta[v])
    if not surplus_all:
        return matching, []
    comp_of = _interior_components(graph, sorted(surplus_all))
    by_comp = collections.defaultdict(collections.Counter)
    for v, d in surplus_all.items():
        by_comp[comp_of[v]][v] = d
    moves = []
    for cid in sorted(by_comp):
        surplus = by_comp[cid]
        net = sum(surplus.values())
        if net != 0:
            if log is not None:
                log(f"move_index: interior component {cid} has uncanceled index {net} "
                    f"({len(surplus)} vertices); leaving singularities in place")
            continue
        while surplus:
            start = max(surplus, key=lambda v: abs(surplus[v]))
            step = 1 if surplus[start] > 0 else -1
            goals = {v for v, d in surplus.items() if d * step < 0}
            target, path = _shortest_path(graph, start, goals)
            if target is None:
                if log is not None:
                    log(f"move_index: interior component {cid} vertex {start} unreachable; leaving remaining in place")
                break
            for halfedge in path:
                twin = int(field.opposite[halfedge])
                matching[halfedge] += step
                matching[twin] -= step
            moves.append({"from": start, "to": target, "quarters": step, "edges": len(path)})
            for v in (start, target):
                surplus[v] -= step if v == start else -step
                if surplus[v] == 0:
                    del surplus[v]
    return matching, moves
