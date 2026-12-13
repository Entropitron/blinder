# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Continuous clearance against published static world proxies, independent of render LOD."""

import math


def _interval(start, end, half, center, extents, yaw):
    """Intersect the open time intervals of overlap on all separating axes.

    With both boxes upright the only distinct axes are vertical, world X/Z
    and local X/Z. Clip the motion against their projected sums of half-widths.
    No stepping: even a thin shelf entirely between waypoints can block a leg.
    """
    c, s = math.cos(yaw), math.sin(yaw)
    a, b = abs(c), abs(s)
    x, y, z = (p - q for p, q in zip(start, center))
    dx, dy, dz = (q - p for p, q in zip(start, end))
    u, v, w = half
    h, k, depth = extents
    enter, leave = 0.0, 1.0
    for origin, velocity, radius in (
        (y, dy, v + k),
        (x, dx, u + h*a + depth*b),
        (z, dz, w + h*b + depth*a),
        (x*c - z*s, dx*c - dz*s, h + u*a + w*b),
        (x*s + z*c, dx*s + dz*c, depth + u*b + w*a),
    ):
        if not all(map(math.isfinite, (origin, velocity, radius))):
            raise ValueError("World clearance exceeds finite coordinate range")
        # Ignore face contacts, in particular walking directly on a floor.
        radius -= 1e-9
        if velocity == 0:
            if abs(origin) >= radius:
                return None
            continue
        first, last = (-radius - origin) / velocity, (radius - origin) / velocity
        enter = max(enter, min(first, last))
        leave = min(leave, max(first, last))
        if leave <= enter:
            return None
    return enter, leave


def _instances(world_dir):
    """Validate every cell, including those outside the query window."""
    from . import world

    root, manifest = world._load_manifest(world_dir)
    for entry in manifest["cells"]:
        data = world._published_bounds(root, entry, include_payload=True)
        if data is None:
            raise ValueError(f"Stale cell {entry['key']}; rebuild before checking clearance")
        payload = data["payload"]
        for item in payload["instances"]:
            boxes = payload["prototypes"][item["prototype"]].get("collision_boxes", ())
            yield entry["key"], None if data["resident"] else data["bounds"], item, boxes


def _proxies(item, boxes):
    from . import world

    yaw = math.radians(item.get("yaw_degrees", 0))
    scale = item.get("scale", 1)
    for box in boxes:
        center = world._place(*box["center"], item)
        extents = tuple(scale * v / 2 for v in box["size"])
        yield box["id"], center, extents, yaw


def check(world_dir, feet, size):
    """Sweep an axis-aligned actor between successive bottom-center points."""
    from . import world

    if not world._point3(size) or min(size) < 1e-6:
        raise ValueError("Expected full XYZ dimensions of at least one micrometre")
    if not 2 <= len(feet) <= 256 or not all(map(world._point3, feet)):
        raise ValueError("Expected 2–256 finite foot positions")
    half = tuple(value / 2 for value in size)
    centers = [(x, y + half[1], z) for x, y, z in feet]
    segments = list(zip(centers, centers[1:]))
    envelopes = [([min(a, b) - r for a, b, r in zip(start, end, half)],
                  [max(a, b) + r for a, b, r in zip(start, end, half)]) for start, end in segments]
    blockers = [None] * (len(feet) - 1)
    tested = unmodeled = 0
    previous = None
    for key, bounds, item, boxes in _instances(world_dir):
        tested += len(boxes)
        unmodeled += not boxes
        if key != previous:
            reached = [i for i, box in enumerate(envelopes) if bounds is None or world._overlaps(box, bounds)]
            previous = key
        if not reached:
            continue
        for name, center, extents, yaw in _proxies(item, boxes):
            for i in reached:
                start, end = segments[i]
                contact = _interval(start, end, half, center, extents, yaw)
                if contact is None:
                    continue
                t, leave = contact
                if blockers[i] is None or t < blockers[i]["enter"]:
                    blockers[i] = {
                        "segment": i, "instance": item["id"], "box": name, "cell": key,
                        "enter": t, "exit": leave,
                        "feet": [a + t * (b - a) for a, b in zip(feet[i], feet[i + 1])],
                    }
    return {
        "clear_of_boxes": not any(blockers), "collision_boxes": tested, "instances_without_boxes": unmodeled,
        "first_hit_per_segment": [hit for hit in blockers if hit],
    }
