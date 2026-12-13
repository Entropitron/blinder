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


def _triangles_overlap(tri_a, tri_b) -> bool:
    # Separating axes for two non-degenerate triangles. Signed edge distances
    # relative to the opposite corner also handle coincident, mirrored UVs.
    for tri, other in ((tri_a, tri_b), (tri_b, tri_a)):
        for i in range(3):
            ax, ay = tri[i - 2]
            bx, by = tri[i - 1]
            cx, cy = tri[i]
            dx, dy = bx - ax, by - ay
            sign = 1 if dx * (cy - ay) > dy * (cx - ax) else -1
            if all(sign * (dx * (y - ay) - dy * (x - ax)) <= 1e-14 for x, y in other):
                return False
    return True


def _uv_tree(items):
    """Median-split bounds tree. Memory is proportional to triangles, not pairs or UV extent."""
    xmin = min(t[0] for t in items)
    ymin = min(t[1] for t in items)
    xmax = max(t[2] for t in items)
    ymax = max(t[3] for t in items)
    if len(items) <= 8:
        return xmin, ymin, xmax, ymax, items, ()
    axis = 0 if xmax - xmin >= ymax - ymin else 1
    items.sort(key=lambda t: t[axis] + t[axis + 2])
    mid = len(items) // 2
    return xmin, ymin, xmax, ymax, (), (_uv_tree(items[:mid]), _uv_tree(items[mid:]))


def overlapping_uv_faces(faces: list[list[tuple[float, float]]]) -> int:
    """Count faces whose UV triangles intersect another face with positive area."""
    tris = []
    for face_index, coords in enumerate(faces):
        for tri in _fan_triangles(coords):
            if _tri_area(tri) > _EPS:
                xs, ys = zip(*tri)
                tris.append((min(xs), min(ys), max(xs), max(ys), face_index, tri))
    if not tris:
        return 0
    root = _uv_tree(tris)
    overlapping: set[int] = set()
    for x0, y0, x1, y1, face, tri in tris:
        if face in overlapping:
            continue
        stack = [root]
        while stack:
            left, bottom, right, top, bucket, children = stack.pop()
            if left >= x1 or bottom >= y1 or right <= x0 or top <= y0:
                continue
            stack.extend(children)
            for a, b, c, d, other, candidate in bucket:
                if other != face and a < x1 and b < y1 and c > x0 and d > y0 and _triangles_overlap(tri, candidate):
                    overlapping.update((face, other))
                    stack.clear()
                    break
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
    face_uv = []
    stretch: list[float] = []
    densities: list[float] = []
    for face in bm.faces:
        coords = [_loop_uv(loop, layer) for loop in face.loops]
        uv_area = abs(_signed_polygon_area(coords))
        world = float(face.calc_area())
        face_uv.append(coords)
        if world > _EPS and uv_area > _EPS:
            ratio = uv_area / world
            stretch.append(ratio)
            densities.append(size * math.sqrt(ratio))

    med_stretch = _median(stretch)
    med_density = _median(densities)
    p95 = _quantile(stretch, 0.95)
    spread = (max(densities) / min(densities)) if densities and min(densities) > _EPS else 1.0
    return {
        "overlapping_uv_faces": overlapping_uv_faces(face_uv),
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
