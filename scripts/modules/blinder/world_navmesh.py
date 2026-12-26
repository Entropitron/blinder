# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Walkable triangle graph from world collision proxies.

This helper does not generate a Recast navmesh and does not drive a player.
It takes authored Y-up collision boxes, emits the upward face of each box as
two triangles, and connects faces whose edges meet within ``snap_m``.
"""

from __future__ import annotations

from typing import Any


def _top_face(box: dict[str, Any], origin, yaw_degrees: float, scale: float):
    import math

    cx, cy, cz = (float(value) for value in box["center"])
    sx, sy, sz = (float(value) for value in box["size"])
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    local = [(-hx, hy, -hz), (hx, hy, -hz), (hx, hy, hz), (-hx, hy, hz)]
    yaw = math.radians(float(yaw_degrees))
    cosine, sine = math.cos(yaw), math.sin(yaw)
    world = []
    for x, y, z in local:
        px, py, pz = x * scale, y * scale, z * scale
        rx = cosine * px + sine * pz
        rz = -sine * px + cosine * pz
        world.append((
            float(origin[0]) + cx * scale + rx,
            float(origin[1]) + cy * scale + py,
            float(origin[2]) + cz * scale + rz,
        ))
    return world


def build_from_collision_proxies(instances: list[dict[str, Any]], *, snap_m: float = 0.05) -> dict[str, Any]:
    """Return vertices, triangles, and adjacency for walkable box tops."""
    if snap_m < 0:
        raise ValueError("snap_m must be non-negative")
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    owners: list[str] = []
    for item in instances:
        boxes = item.get("collision_boxes") or item.get("boxes") or []
        origin = item.get("position") or [0, 0, 0]
        yaw = float(item.get("yaw_degrees") or 0)
        scale = float(item.get("scale") or 1)
        for box in boxes:
            corners = _top_face(box, origin, yaw, scale)
            base = len(vertices)
            vertices.extend(corners)
            triangles.append((base, base + 1, base + 2))
            triangles.append((base, base + 2, base + 3))
            owners.extend([str(item.get("id") or box.get("id") or len(owners))] * 2)
    adjacency = [[] for _ in triangles]
    for i, left in enumerate(triangles):
        left_edges = {(min(left[a], left[(a + 1) % 3]), max(left[a], left[(a + 1) % 3])) for a in range(3)}
        for j in range(i + 1, len(triangles)):
            right = triangles[j]
            shared = 0
            for a in range(3):
                for b in range(3):
                    pa, pb = vertices[left[a]], vertices[left[(a + 1) % 3]]
                    qa, qb = vertices[right[b]], vertices[right[(b + 1) % 3]]
                    if (_near(pa, qa, snap_m) and _near(pb, qb, snap_m)) or (_near(pa, qb, snap_m) and _near(pb, qa, snap_m)):
                        shared += 1
            if shared or left_edges & {(min(right[a], right[(a + 1) % 3]), max(right[a], right[(a + 1) % 3])) for a in range(3)}:
                adjacency[i].append(j)
                adjacency[j].append(i)
    return {
        "vertices": vertices,
        "triangles": triangles,
        "adjacency": adjacency,
        "owners": owners,
        "snap_m": snap_m,
        "walkable": len(triangles),
    }


def _near(a, b, snap_m: float) -> bool:
    return sum((float(a[i]) - float(b[i])) ** 2 for i in range(3)) <= snap_m * snap_m


def path(graph: dict[str, Any], start: int, goal: int) -> list[int]:
    """Breadth-first walk across adjacent triangles. Empty when disconnected."""
    adjacency = graph["adjacency"]
    if not (0 <= start < len(adjacency) and 0 <= goal < len(adjacency)):
        raise ValueError("Triangle index is outside the navmesh")
    previous = {start: None}
    queue = [start]
    while queue:
        current = queue.pop(0)
        if current == goal:
            break
        for neighbor in adjacency[current]:
            if neighbor not in previous:
                previous[neighbor] = current
                queue.append(neighbor)
    if goal not in previous:
        return []
    route = []
    cursor = goal
    while cursor is not None:
        route.append(cursor)
        cursor = previous[cursor]
    route.reverse()
    return route
