# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bounded level routing against the same continuous proxies used for clearance."""

import heapq
import math

from . import world, world_clearance


_MAX_NODES = 65536
_MAX_PAIRS = 4_000_000


def _axis(lo, hi, start, goal, spacing):
    # Insert the endpoints rather than snapping the actor through a thin wall.
    steps = (hi - lo) / spacing
    if not 0 < steps <= _MAX_NODES or not (lo <= start <= hi and lo <= goal <= hi):
        raise ValueError("Expected ordered bounds around both endpoints and at most 65536 grid points")
    points = {lo, hi, start, goal}
    for i in range(1, math.ceil(steps)):
        value = lo + i * spacing
        if value < hi and min(abs(start - value), abs(goal - value)) > 1e-9:
            points.add(value)
    return sorted(points)


def plan(world_dir, start, goal, size, bounds, spacing):
    """A* on an eight-neighbor lattice, followed by continuously swept shortcuts."""
    if not world._point3(size) or min(size) < 1e-6:
        raise ValueError("Expected full XYZ dimensions of at least one micrometre")
    if not world._point3(start) or not world._point3(goal) or start[1] != goal[1]:
        raise ValueError("Start and goal must be finite points at the same height")
    if not world._finite_number(spacing) or spacing < 1e-6:
        raise ValueError("Grid spacing must be at least one micrometre")
    if len(bounds) != 2 or any(len(row) != 2 or not all(map(world._finite_number, row)) for row in bounds):
        raise ValueError("Expected finite XZ bounds")
    (x0, z0), (x1, z1) = bounds
    xs = _axis(x0, x1, start[0], goal[0], spacing)
    zs = _axis(z0, z1, start[2], goal[2], spacing)
    if len(xs) * len(zs) > _MAX_NODES:
        raise ValueError("Route exceeds 65536 grid points; increase spacing or narrow bounds")
    half = tuple(v / 2 for v in size)
    y = start[1] + half[1]
    window = [[x0 - half[0], start[1], z0 - half[2]], [x1 + half[0], start[1] + size[1], z1 + half[2]]]
    if not all(map(world._point3, window)):
        raise ValueError("Route exceeds finite coordinate range")
    proxies = []
    count = missing = 0
    for _, cell, item, boxes in world_clearance._instances(world_dir):
        count += len(boxes)
        missing += not boxes
        if cell is not None and not world._overlaps(window, cell):
            continue
        for _, center, extents, yaw in world_clearance._proxies(item, boxes):
            if abs(y - center[1]) >= half[1] + extents[1]:
                continue
            c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
            u = half[0] + c * extents[0] + s * extents[2]
            w = half[2] + s * extents[0] + c * extents[2]
            left, right = center[0] - u, center[0] + u
            back, front = center[2] - w, center[2] + w
            if left <= x1 and right >= x0 and back <= z1 and front >= z0:
                proxies.append((left, right, back, front, center, extents, yaw))
                if len(proxies) > _MAX_NODES:
                    raise ValueError("Too many nearby collision boxes; narrow route bounds")

    def position(node):
        return xs[node[0]], y, zs[node[1]]

    remaining = _MAX_PAIRS

    def clear(a, b):
        nonlocal remaining
        remaining -= len(proxies)
        if remaining < 0:
            raise ValueError("Route exceeds collision test budget; increase spacing or narrow bounds")
        p, q = position(a), position(b)
        xmin, xmax = sorted((p[0], q[0]))
        zmin, zmax = sorted((p[2], q[2]))
        for left, right, back, front, center, extents, yaw in proxies:
            if xmax < left or xmin > right or zmax < back or zmin > front:
                continue
            if world_clearance._interval(p, q, half, center, extents, yaw) is not None:
                return False
        return True

    expanded = 0

    def result(path, reason=None):
        feet = [[xs[i], start[1], zs[j]] for i, j in path]
        return {"found": bool(path), "feet": feet, "reason": reason, "expanded": expanded,
                "length_m": sum(math.dist(a, b) for a, b in zip(feet, feet[1:])),
                "collision_boxes": count, "instances_without_boxes": missing}

    source = xs.index(start[0]), zs.index(start[2])
    target = xs.index(goal[0]), zs.index(goal[2])
    if clear(source, target):
        return result([source, target])
    if not clear(source, source):
        return result([], "start_blocked")
    if not clear(target, target):
        return result([], "goal_blocked")

    parent = {}
    costs = {source: 0.0}
    queue = [(0.0, 0.0, source)]
    while queue:
        _, cost, node = heapq.heappop(queue)
        if cost > costs[node]:
            continue
        expanded += 1
        if node == target:
            break
        i, j = node
        for x in range(max(0, i - 1), min(len(xs), i + 2)):
            for z in range(max(0, j - 1), min(len(zs), j + 2)):
                neighbor = x, z
                candidate = cost + math.dist(position(node), position(neighbor))
                if candidate >= costs.get(neighbor, math.inf) or not clear(node, neighbor):
                    continue
                costs[neighbor] = candidate
                parent[neighbor] = node
                estimate = candidate + math.dist(position(neighbor), position(target))
                heapq.heappush(queue, (estimate, candidate, neighbor))
    else:
        return result([], "no_grid_route")

    path = [target]
    while path[-1] != source:
        path.append(parent[path[-1]])
    path.reverse()
    # Extend a leg until its shortcut is blocked. Every remaining grid edge
    # already passed the continuous test, including the diagonals.
    route = [source]
    for i in range(2, len(path)):
        if not clear(route[-1], path[i]):
            route.append(path[i - 1])
    route.append(target)
    if len(route) > 256:
        raise ValueError("Route exceeds 256 waypoints; plan shorter legs")
    return result(route)
