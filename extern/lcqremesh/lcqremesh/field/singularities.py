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


def split_compound_singularities(field, weight=0.05):
    """Break vertices whose index is a full turn or more into unit cones.

    The MIQ parameterizer stores edge rotations mod 4, so an index of ±4 (a full
    turn, typical of a smooth field at a sphere's pole) is invisible to it and the
    map collapses. Moving that index onto separate neighboring vertices, one
    quarter turn each, is a set of ordinary valence-3 or valence-5 cones.
    Returns a new field; the input is left unchanged. A component whose index
    cannot be moved is left as it was.
    """
    from lcqremesh.field.repair import refit_angles
    from lcqremesh.mesh.topology import TriangleField

    index = field.index()
    # Ordinary cones are index ±1. Index ±2 and ±3 are left alone: only a full
    # turn (|index| >= 4) is invisible to the parameterizer's mod-4 matching.
    compound = np.flatnonzero(np.abs(index) >= 4)
    if len(compound) == 0:
        return field
    vertices, faces = field.vertices, field.faces
    neighbors = [set() for _ in range(len(vertices))]
    for a, b, c in faces:
        for i, j in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
            neighbors[i].add(j)
            neighbors[j].add(i)
    delta = np.zeros(len(vertices), dtype=np.int64)
    claimed = set()
    for vertex in compound:
        count = int(abs(index[vertex]))
        sign = 1 if index[vertex] > 0 else -1
        ring = sorted(neighbors[int(vertex)])
        if len(ring) < 3:
            continue
        origin = vertices[int(vertex)]
        basis = None
        for other in ring:
            edge = vertices[other] - origin
            if np.linalg.norm(edge) > 1e-8:
                basis = edge
                break
        if basis is None:
            continue
        normal = np.zeros(3)
        for face in faces:
            if int(vertex) in (int(face[0]), int(face[1]), int(face[2])):
                normal += np.cross(vertices[face[1]] - vertices[face[0]],
                                   vertices[face[2]] - vertices[face[0]])
        if np.linalg.norm(normal) < 1e-12:
            normal = np.array([0.0, 0.0, 1.0])
        normal /= np.linalg.norm(normal)
        tangent = basis - normal * np.dot(basis, normal)
        if np.linalg.norm(tangent) < 1e-12:
            tangent = np.array([1.0, 0.0, 0.0])
        tangent /= np.linalg.norm(tangent)
        bitangent = np.cross(normal, tangent)
        ordered = sorted(ring, key=lambda other: np.arctan2(
            np.dot(vertices[other] - origin, bitangent),
            np.dot(vertices[other] - origin, tangent)))
        step = len(ordered) / count
        chosen = []
        for i in range(count):
            for shift in range(len(ordered)):
                candidate = ordered[int(i * step + shift) % len(ordered)]
                if candidate not in claimed and candidate not in set(int(v) for v in compound):
                    chosen.append(candidate)
                    claimed.add(candidate)
                    break
        if len(chosen) != count:
            continue
        delta[int(vertex)] += int(index[vertex])
        for other in chosen:
            delta[other] -= sign
    if not np.any(delta):
        return field
    matching, _ = move_index(field, field.matching(), delta, log=None)
    theta = refit_angles(field, matching, field.theta, np.full(len(faces), weight))
    rebuilt = TriangleField(vertices, faces, field.directions(theta))
    # A refit that failed to place unit cones is worse than the field we had.
    rebuilt_index = rebuilt.index()
    if np.any(np.abs(rebuilt_index) >= 4):
        return field
    for name in ("_density_scale", "_sym_pairs", "_rosy_text"):
        if hasattr(field, name):
            setattr(rebuilt, name, getattr(field, name))
    return rebuilt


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
