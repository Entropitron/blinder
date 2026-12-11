# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UV island grouping and quality metrics shared by inspect, QA, and UV tools.

Texel density is `texture_size * sqrt(uv_area / world_area)`: texels per world
unit when the texture is square. Stretch is each face's `uv_area / world_area`
compared with the median face. Overlap counts UV triangles that intersect with
positive area and do not merely share an edge.
"""

from __future__ import annotations

import math
from typing import Any

import bmesh

_EPS = 1e-8
_UV_SHARE = 1e-5


def _signed_polygon_area(coords: list[tuple[float, float]]) -> float:
    n = len(coords)
    if n < 3:
        return 0.0
    area2 = 0.0
    u0, v0 = coords[0]
    for i in range(1, n - 1):
        u1, v1 = coords[i]
        u2, v2 = coords[i + 1]
        area2 += (u1 - u0) * (v2 - v0) - (v1 - v0) * (u2 - u0)
    return area2 * 0.5


def _loop_uv(loop: bmesh.types.BMLoop, layer) -> tuple[float, float]:
    uv = loop[layer].uv
    return (float(uv.x), float(uv.y))


def _uv_close(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return abs(a[0] - b[0]) <= _UV_SHARE and abs(a[1] - b[1]) <= _UV_SHARE


def _faces_share_uv_edge(face_a, face_b, layer) -> bool:
    for edge in face_a.edges:
        if face_b not in edge.link_faces:
            continue
        loops_a = [loop for loop in face_a.loops if loop.edge == edge]
        loops_b = [loop for loop in face_b.loops if loop.edge == edge]
        if len(loops_a) != 1 or len(loops_b) != 1:
            continue
        a0 = _loop_uv(loops_a[0], layer)
        a1 = _loop_uv(loops_a[0].link_loop_next, layer)
        b0 = _loop_uv(loops_b[0], layer)
        b1 = _loop_uv(loops_b[0].link_loop_next, layer)
        if (_uv_close(a0, b0) and _uv_close(a1, b1)) or (_uv_close(a0, b1) and _uv_close(a1, b0)):
            return True
    return False


def uv_islands(bm: bmesh.types.BMesh, layer) -> list[list[bmesh.types.BMFace]]:
    """Group faces that share a UV edge on `layer`."""
    pending = set(bm.faces)
    islands: list[list[bmesh.types.BMFace]] = []
    while pending:
        seed = pending.pop()
        stack = [seed]
        island = [seed]
        while stack:
            face = stack.pop()
            for edge in face.edges:
                for other in edge.link_faces:
                    if other not in pending:
                        continue
                    if _faces_share_uv_edge(face, other, layer):
                        pending.remove(other)
                        stack.append(other)
                        island.append(other)
        islands.append(island)
    return islands


def _fan_triangles(coords: list[tuple[float, float]]) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    if len(coords) < 3:
        return []
    origin = coords[0]
    return [(origin, coords[i], coords[i + 1]) for i in range(1, len(coords) - 1)]


def _tri_area(tri) -> float:
    (ax, ay), (bx, by), (cx, cy) = tri
    return abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) * 0.5


def _point_in_tri(px: float, py: float, tri) -> bool:
    (ax, ay), (bx, by), (cx, cy) = tri
    area = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    if abs(area) <= _EPS:
        return False
    w0 = ((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / area
    w1 = ((cx - bx) * (py - by) - (cy - by) * (px - bx)) / area
    w2 = ((ax - cx) * (py - cy) - (ay - cy) * (px - cx)) / area
    return w0 > 1e-6 and w1 > 1e-6 and w2 > 1e-6


def _segments_cross(a, b, c, d) -> bool:
    def cross(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1 = cross(c, d, a)
    d2 = cross(c, d, b)
    d3 = cross(a, b, c)
    d4 = cross(a, b, d)
    return d1 * d2 < -_EPS and d3 * d4 < -_EPS


def _triangles_overlap(tri_a, tri_b) -> bool:
    if _tri_area(tri_a) <= _EPS or _tri_area(tri_b) <= _EPS:
        return False
    for px, py in tri_a:
        if _point_in_tri(px, py, tri_b):
            return True
    for px, py in tri_b:
        if _point_in_tri(px, py, tri_a):
            return True
    edges_a = ((tri_a[0], tri_a[1]), (tri_a[1], tri_a[2]), (tri_a[2], tri_a[0]))
    edges_b = ((tri_b[0], tri_b[1]), (tri_b[1], tri_b[2]), (tri_b[2], tri_b[0]))
    return any(_segments_cross(a0, a1, b0, b1) for a0, a1 in edges_a for b0, b1 in edges_b)


def overlapping_uv_faces(faces: list[list[tuple[float, float]]]) -> int:
    """Count faces whose UV triangles intersect another face with positive area."""
    tris: list[tuple[int, tuple]] = []
    for face_index, coords in enumerate(faces):
        for tri in _fan_triangles(coords):
            if _tri_area(tri) > _EPS:
                tris.append((face_index, tri))
    cells: dict[tuple[int, int], list[int]] = {}
    for idx, (_face_index, tri) in enumerate(tris):
        xs = [point[0] for point in tri]
        ys = [point[1] for point in tri]
        for ix in range(math.floor(min(xs) / 0.1), math.floor(max(xs) / 0.1) + 1):
            for iy in range(math.floor(min(ys) / 0.1), math.floor(max(ys) / 0.1) + 1):
                cells.setdefault((ix, iy), []).append(idx)
    overlapping: set[int] = set()
    seen: set[tuple[int, int]] = set()
    for bucket in cells.values():
        for i in range(len(bucket)):
            for j in range(i + 1, len(bucket)):
                ia, ib = bucket[i], bucket[j]
                key = (ia, ib) if ia < ib else (ib, ia)
                if key in seen:
                    continue
                seen.add(key)
                face_a, tri_a = tris[ia]
                face_b, tri_b = tris[ib]
                if face_a == face_b:
                    continue
                if _triangles_overlap(tri_a, tri_b):
                    overlapping.add(face_a)
                    overlapping.add(face_b)
    return len(overlapping)


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def uv_quality(bm: bmesh.types.BMesh, layer, *, texture_size: float = 1.0) -> dict[str, Any]:
    """Overlap, stretch, and texel-density spread for the active UV layer."""
    size = float(texture_size)
    if size <= 0.0:
        raise ValueError(f"texture_size must be > 0, got {texture_size!r}")
    face_uv: dict[int, list[tuple[float, float]]] = {}
    face_world: dict[int, float] = {}
    stretch: list[float] = []
    densities: list[float] = []
    for face in bm.faces:
        coords = [_loop_uv(loop, layer) for loop in face.loops]
        uv_area = abs(_signed_polygon_area(coords))
        world = float(face.calc_area())
        face_uv[face.index] = coords
        face_world[face.index] = world
        if world > _EPS and uv_area > _EPS:
            ratio = uv_area / world
            stretch.append(ratio)
            densities.append(size * math.sqrt(ratio))

    overlapping: set[int] = set()
    tris: list[tuple[int, tuple]] = []
    for face in bm.faces:
        for tri in _fan_triangles(face_uv[face.index]):
            if _tri_area(tri) > _EPS:
                tris.append((face.index, tri))
    cells: dict[tuple[int, int], list[int]] = {}
    for idx, (face_index, tri) in enumerate(tris):
        xs = [p[0] for p in tri]
        ys = [p[1] for p in tri]
        if max(xs) - min(xs) > 4.0 or max(ys) - min(ys) > 4.0:
            continue
        for ix in range(math.floor(min(xs) / 0.1), math.floor(max(xs) / 0.1) + 1):
            for iy in range(math.floor(min(ys) / 0.1), math.floor(max(ys) / 0.1) + 1):
                cells.setdefault((ix, iy), []).append(idx)
    seen: set[tuple[int, int]] = set()
    faces_by_index = {face.index: face for face in bm.faces}
    for bucket in cells.values():
        for i in range(len(bucket)):
            for j in range(i + 1, len(bucket)):
                ia, ib = bucket[i], bucket[j]
                key = (ia, ib) if ia < ib else (ib, ia)
                if key in seen:
                    continue
                seen.add(key)
                face_a, tri_a = tris[ia]
                face_b, tri_b = tris[ib]
                if face_a == face_b:
                    continue
                if _faces_share_uv_edge(faces_by_index[face_a], faces_by_index[face_b], layer):
                    continue
                if _triangles_overlap(tri_a, tri_b):
                    overlapping.add(face_a)
                    overlapping.add(face_b)

    med_stretch = _median(stretch)
    med_density = _median(densities)
    p95 = _quantile(stretch, 0.95)
    spread = (max(densities) / min(densities)) if densities and min(densities) > _EPS else 1.0
    return {
        "overlapping_uv_faces": len(overlapping),
        "stretch": {
            "median": round(med_stretch, 6),
            "p95_over_median": round((p95 / med_stretch) if med_stretch > _EPS else 1.0, 6),
        },
        "texel_density": {
            "texture_size": size,
            "min": round(min(densities), 6) if densities else 0.0,
            "max": round(max(densities), 6) if densities else 0.0,
            "median": round(med_density, 6),
            "spread": round(spread, 6),
        },
    }


def scale_islands_to_density(
    bm: bmesh.types.BMesh,
    layer,
    density: float,
    *,
    texture_size: float = 1024.0,
) -> dict[str, Any]:
    """Scale each UV island so its texel density matches `density`."""
    target = float(density)
    size = float(texture_size)
    if target <= 0.0:
        raise ValueError(f"density must be > 0, got {density!r}")
    if size <= 0.0:
        raise ValueError(f"texture_size must be > 0, got {texture_size!r}")
    before = uv_quality(bm, layer, texture_size=size)
    scaled = 0
    for island in uv_islands(bm, layer):
        uv_area = 0.0
        world = 0.0
        coords: list[tuple[bmesh.types.BMLoop, float, float]] = []
        for face in island:
            loops = list(face.loops)
            face_uv = [_loop_uv(loop, layer) for loop in loops]
            uv_area += abs(_signed_polygon_area(face_uv))
            world += float(face.calc_area())
            coords.extend((loop, uv[0], uv[1]) for loop, uv in zip(loops, face_uv))
        if uv_area <= _EPS or world <= _EPS or not coords:
            continue
        current = size * math.sqrt(uv_area / world)
        factor = target / current
        cu = sum(item[1] for item in coords) / len(coords)
        cv = sum(item[2] for item in coords) / len(coords)
        for loop, u, v in coords:
            loop[layer].uv.x = cu + (u - cu) * factor
            loop[layer].uv.y = cv + (v - cv) * factor
        scaled += 1
    after = uv_quality(bm, layer, texture_size=size)
    return {"islands_scaled": scaled, "before": before["texel_density"], "after": after["texel_density"]}


def flip_negative_islands(bm: bmesh.types.BMesh, layer) -> int:
    """Mirror UV islands whose signed area is negative. Returns how many flipped."""
    flipped = 0
    for island in uv_islands(bm, layer):
        signed = 0.0
        coords: list[tuple[bmesh.types.BMLoop, float, float]] = []
        for face in island:
            face_uv = [_loop_uv(loop, layer) for loop in face.loops]
            signed += _signed_polygon_area(face_uv)
            coords.extend((loop, uv[0], uv[1]) for loop, uv in zip(face.loops, face_uv))
        if signed >= -_EPS or not coords:
            continue
        cu = sum(item[1] for item in coords) / len(coords)
        for loop, u, _v in coords:
            loop[layer].uv.x = (2.0 * cu) - u
        flipped += 1
    return flipped
