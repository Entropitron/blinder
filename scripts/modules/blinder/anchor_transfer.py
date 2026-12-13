# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Match a batch of surface observations to one evaluated LOD."""

import math

import numpy as np
from mathutils.bvhtree import BVHTree


def _one_patch(mesh, indices):
    """Adjacent triangles at a shared edge/vertex are one choice only on a continuous chart."""
    if len(indices) == 1:
        return True
    uv = mesh.uv_layers.active
    edges = {}
    faces = set()
    chart = {}
    neighbors = {i: set() for i in indices}
    for i in indices:
        tri = mesh.loop_triangles[i]
        corners = list(tri.vertices)
        key = tuple(sorted(corners))
        if key in faces:
            return False
        faces.add(key)
        if uv:
            for v, loop in zip(corners, tri.loops):
                value = tuple(uv.data[loop].uv)
                if chart.setdefault(v, value) != value:
                    return False
        for a, b in zip(corners, corners[1:] + corners[:1]):
            edge = (tri.material_index, min(a, b), max(a, b))
            if edge in edges:
                j, start = edges[edge]
                if j is None or start == a:
                    return False  # Non-manifold fan or inconsistent winding.
                neighbors[i].add(j)
                neighbors[j].add(i)
                edges[edge] = (None, None)
            else:
                edges[edge] = (i, a)
    pending = [indices[0]]
    seen = set()
    while pending:
        i = pending.pop()
        if i not in seen:
            seen.add(i)
            pending.extend(neighbors[i] - seen)
    return len(seen) == len(indices)


def match(obj, points, triangles, sources, max_distance, max_normal_degrees, ambiguity_distance):
    if not len(triangles):
        return [{"status": "lost", "reason": "empty target"} for _ in sources]
    tree = BVHTree.FromPolygons(points, triangles, all_triangles=True)

    def nearest(source):
        origin = source["location"]
        pos, _, index, distance = tree.find_nearest(origin)
        if index is None or distance > max_distance:
            return {"status": "lost", "reason": "no surface within distance limit"}
        # The BVH uses a strict squared float32 radius. Include exact ties
        # even when the nearest distance and ambiguity allowance are zero.
        radius = min(max_distance, distance + ambiguity_distance)
        search = max(1e-15, float(np.nextafter(np.float32(radius), np.float32(np.inf))))
        candidates = {index: (distance, pos)}
        for point, _, i, gap in tree.find_nearest_range(origin, search):
            if gap <= radius:
                candidates[i] = (gap, point)
        if len(candidates) > 256 or not _one_patch(obj.data, list(candidates)):
            return {"status": "ambiguous", "reason": "competing surfaces or chart boundary"}
        i = min(candidates, key=lambda k: (candidates[k][0], k))
        a, b, c = points[triangles[i]].astype(float)
        normal = np.cross(b - a, c - a)
        length = np.linalg.norm(normal)
        if not length > 0:
            return {"status": "lost", "reason": "degenerate target triangle"}
        normal /= length
        angle = math.degrees(2 * math.asin(min(1, math.dist(source["normal"], normal) / 2)))
        if angle > max_normal_degrees:
            return {"status": "lost", "reason": "closest surface exceeds normal limit", "normal_degrees": angle}
        return {"status": "ok", "triangle": i, "location": list(candidates[i][1]), "normal": normal.tolist()}

    return [nearest(source) for source in sources]
