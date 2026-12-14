# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UV island grouping and quality metrics shared by inspect, QA, and UV tools.

Texel density is `texture_size * sqrt(uv_area / world_area)`: texels per world
unit when the texture is square. Stretch is each face's `uv_area / world_area`
compared with the median face. Overlap counts UV triangles that intersect with
positive area and do not merely share an edge.

`uv_quality` partitions that overlap test by `(uv_layer, material_index)`.
Faces that only meet because two materials reuse `[0, 1]` are cross-material
overlaps, not errors, unless `cross_material` is set. Coincident or mirrored
copies are `exact_stack_faces`. With `allow_exact_uv_stacks` (the default)
those copies stay out of the legacy `overlapping_uv_faces` count, which then
means unintentional overlaps inside one material atlas.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

import bmesh

_EPS = 1e-8
_UV_SHARE = 1e-5
_UNIT_EPS = 1e-4
_ZERO_UV_AREA = 1e-10
_OFFENDING_LIMIT = 64
_COVERAGE_RES = 64
_TILED_NAME = re.compile(
    r"^(?:uv(?:map)?[1-9]\d*|detail|detailmap|tile|tiled|trim|trimsheet)$",
    re.IGNORECASE,
)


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


def uv_islands(
    bm: bmesh.types.BMesh,
    layer,
    *,
    material_index: int | None = None,
    face_indices: set[int] | None = None,
) -> list[list[bmesh.types.BMFace]]:
    """Group faces that share a UV edge on `layer`.

    `material_index` and `face_indices` restrict the walk so islands do not
    cross material slots or an explicit face scope. Island order follows the
    lowest face index in each group.
    """
    bm.faces.ensure_lookup_table()
    pending: set[bmesh.types.BMFace] = set()
    for face in bm.faces:
        if material_index is not None and int(face.material_index) != int(material_index):
            continue
        if face_indices is not None and face.index not in face_indices:
            continue
        pending.add(face)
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
    islands.sort(key=lambda group: min(face.index for face in group))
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


def _stretch_density(records: list[dict[str, Any]], texture_size: float) -> tuple[dict[str, float], dict[str, float]]:
    stretch: list[float] = []
    densities: list[float] = []
    for rec in records:
        uv_area = float(rec["area"])
        world = float(rec["world"])
        if world > _EPS and uv_area > _EPS:
            ratio = uv_area / world
            stretch.append(ratio)
            densities.append(texture_size * math.sqrt(ratio))
    med_stretch = _median(stretch)
    med_density = _median(densities)
    p95 = _quantile(stretch, 0.95)
    spread = (max(densities) / min(densities)) if densities and min(densities) > _EPS else 1.0
    stretch_report = {
        "median": round(med_stretch, 6),
        "p95_over_median": round((p95 / med_stretch) if med_stretch > _EPS else 1.0, 6),
    }
    density_report = {
        "texture_size": texture_size,
        "min": round(min(densities), 6) if densities else 0.0,
        "max": round(max(densities), 6) if densities else 0.0,
        "median": round(med_density, 6),
        "spread": round(spread, 6),
    }
    return stretch_report, density_report


def _quantize_signature(coords: list[tuple[float, float]], tolerance: float) -> tuple[tuple[int, int], ...]:
    inv = 1.0 / tolerance
    quantized = [(int(round(u * inv)), int(round(v * inv))) for u, v in coords]
    return tuple(sorted(quantized))


def _mirror_signatures(coords: list[tuple[float, float]], tolerance: float) -> tuple[tuple[tuple[int, int], ...], ...]:
    if not coords:
        return ()
    us = [u for u, _v in coords]
    vs = [v for _u, v in coords]
    mid_u = (min(us) + max(us)) * 0.5
    mid_v = (min(vs) + max(vs)) * 0.5
    variants = (
        [(mid_u * 2.0 - u, v) for u, v in coords],
        [(u, mid_v * 2.0 - v) for u, v in coords],
        [(mid_u * 2.0 - u, mid_v * 2.0 - v) for u, v in coords],
    )
    own = _quantize_signature(coords, tolerance)
    found = []
    seen = {own}
    for variant in variants:
        sig = _quantize_signature(variant, tolerance)
        if sig not in seen:
            seen.add(sig)
            found.append(sig)
    return tuple(found)


def _point_in_poly(x: float, y: float, coords: list[tuple[float, float]]) -> bool:
    n = len(coords)
    if n < 3:
        return False
    for i in range(n):
        x0, y0 = coords[i]
        x1, y1 = coords[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length <= _EPS:
            if math.hypot(x - x0, y - y0) <= 1e-7:
                return True
            continue
        t = ((x - x0) * dx + (y - y0) * dy) / (length * length)
        t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
        if math.hypot(x - (x0 + t * dx), y - (y0 + t * dy)) <= 1e-7:
            return True
    inside = False
    j = n - 1
    for i in range(n):
        yi = coords[i][1]
        yj = coords[j][1]
        if (yi > y) != (yj > y):
            xi = coords[i][0]
            xj = coords[j][0]
            denom = yj - yi
            if abs(denom) > _EPS and x < (xj - xi) * (y - yi) / denom + xi:
                inside = not inside
        j = i
    return inside


def _covers_unit_square(coords: list[tuple[float, float]]) -> bool:
    if len(coords) < 3:
        return False
    corners = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.5))
    return all(_point_in_poly(x, y, coords) for x, y in corners)


def _coverage_pct(polys: list[list[tuple[float, float]]]) -> float:
    """Percent of the unit square covered by the union of UV polygons clipped to [0, 1]."""
    if not polys:
        return 0.0
    for coords in polys:
        if _covers_unit_square(coords):
            return 100.0
    res = _COVERAGE_RES
    grid = bytearray(res * res)
    filled = 0
    full = res * res
    for coords in polys:
        if filled >= full:
            break
        if len(coords) < 3:
            continue
        xs = [u for u, _v in coords]
        ys = [v for _u, v in coords]
        min_u = max(0.0, min(xs))
        max_u = min(1.0, max(xs))
        min_v = max(0.0, min(ys))
        max_v = min(1.0, max(ys))
        if max_u <= min_u or max_v <= min_v:
            continue
        i0 = max(0, int(math.floor(min_u * res)))
        i1 = min(res - 1, int(math.floor(max_u * res)))
        j0 = max(0, int(math.floor(min_v * res)))
        j1 = min(res - 1, int(math.floor(max_v * res)))
        if max_u >= 1.0:
            i1 = res - 1
        if max_v >= 1.0:
            j1 = res - 1
        for j in range(j0, j1 + 1):
            cy = (j + 0.5) / res
            row = j * res
            for i in range(i0, i1 + 1):
                idx = row + i
                if grid[idx]:
                    continue
                if _point_in_poly((i + 0.5) / res, cy, coords):
                    grid[idx] = 1
                    filled += 1
    return round(100.0 * filled / full, 4)


def _clip_halfplane(poly, ax, ay, bx, by, inside_positive: bool):
    def cross(px, py):
        return (bx - ax) * (py - ay) - (by - ay) * (px - ax)

    def is_in(px, py):
        value = cross(px, py)
        return value >= -1e-14 if inside_positive else value <= 1e-14

    def intersect(p, q):
        c1 = cross(p[0], p[1])
        c2 = cross(q[0], q[1])
        denom = c1 - c2
        if abs(denom) < 1e-18:
            return p
        t = c1 / denom
        return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)

    if not poly:
        return []
    output = []
    prev = poly[-1]
    prev_in = is_in(prev[0], prev[1])
    for cur in poly:
        cur_in = is_in(cur[0], cur[1])
        if cur_in:
            if not prev_in:
                output.append(intersect(prev, cur))
            output.append(cur)
        elif prev_in:
            output.append(intersect(prev, cur))
        prev = cur
        prev_in = cur_in
    return output


def _tri_intersection_area(tri_a, tri_b) -> float:
    signed = _signed_polygon_area(list(tri_b))
    inside_positive = signed >= 0.0
    poly = list(tri_a)
    for i in range(3):
        ax, ay = tri_b[i]
        bx, by = tri_b[(i + 1) % 3]
        poly = _clip_halfplane(poly, ax, ay, bx, by, inside_positive)
        if len(poly) < 3:
            return 0.0
    return abs(_signed_polygon_area(poly))


def _bounds_of(coords_list: list[list[tuple[float, float]]]) -> tuple[dict[str, float] | None, bool]:
    min_u = float("inf")
    min_v = float("inf")
    max_u = float("-inf")
    max_v = float("-inf")
    for coords in coords_list:
        for u, v in coords:
            if u < min_u:
                min_u = u
            if v < min_v:
                min_v = v
            if u > max_u:
                max_u = u
            if v > max_v:
                max_v = v
    if min_u == float("inf"):
        return None, False
    outside = min_u < -_UNIT_EPS or min_v < -_UNIT_EPS or max_u > 1.0 + _UNIT_EPS or max_v > 1.0 + _UNIT_EPS
    return {
        "min_u": round(min_u, 6),
        "min_v": round(min_v, 6),
        "max_u": round(max_u, 6),
        "max_v": round(max_v, 6),
    }, outside


def _bound_indices(values: set[int] | list[int], limit: int | None) -> tuple[list[int], bool]:
    ordered = sorted(values)
    if limit is None or len(ordered) <= limit:
        return ordered, False
    return ordered[:limit], True


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "none", "null", ""}
    return bool(value)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        text = value.decode() if isinstance(value, bytes) else value
        return [text]
    try:
        return list(value)
    except TypeError:
        return [value]


def _id_get(mesh, key: str):
    try:
        if key not in mesh.keys():
            return None
        return mesh[key]
    except Exception:
        return None


def mesh_uv_policy(mesh) -> dict[str, Any]:
    """Read mesh custom properties that adjust UV stack and tiled-layer policy."""
    stacked = []
    for item in _as_list(_id_get(mesh, "blinder_stacked_materials")):
        if isinstance(item, str) and item.strip():
            stacked.append(item)
        elif isinstance(item, bool):
            continue
        elif isinstance(item, int):
            stacked.append(int(item))
        elif isinstance(item, float) and item.is_integer():
            stacked.append(int(item))
    tiled = []
    for item in _as_list(_id_get(mesh, "blinder_tiled_uv_layers")):
        if isinstance(item, str) and item.strip():
            tiled.append(item)
        elif isinstance(item, bool):
            continue
        elif isinstance(item, int):
            tiled.append(int(item))
    allow_raw = _id_get(mesh, "blinder_allow_exact_uv_stacks")
    return {
        "allow_exact_uv_stacks": None if allow_raw is None else _as_bool(allow_raw, True),
        "stacked_materials": stacked,
        "tiled_uv_layers": tiled,
    }


def _stacks_allowed(index: int, name: str | None, *, allow_exact_uv_stacks: bool, stacked_materials) -> bool:
    for item in stacked_materials or []:
        if item == index or item == name or (isinstance(item, str) and item == str(index)):
            return True
    return bool(allow_exact_uv_stacks)


def _is_stack_pair(sig_a, mirrors_a, sig_b, mirrors_b) -> bool:
    if sig_a == sig_b:
        return True
    if sig_b in mirrors_a or sig_a in mirrors_b:
        return True
    return False


def _rep_overlap_pairs(reps: list[dict[str, Any]]) -> set[tuple[int, int]]:
    tris = []
    for rep_index, rep in enumerate(reps):
        for tri in rep["tris"]:
            xs, ys = zip(*tri)
            tris.append((min(xs), min(ys), max(xs), max(ys), rep_index, tri))
    if not tris:
        return set()
    root = _uv_tree(tris)
    pairs: set[tuple[int, int]] = set()
    seen_rep: set[tuple[int, int]] = set()
    for x0, y0, x1, y1, rep_index, tri in tris:
        stack = [root]
        while stack:
            left, bottom, right, top, bucket, children = stack.pop()
            if left >= x1 or bottom >= y1 or right <= x0 or top <= y0:
                continue
            stack.extend(children)
            for a, b, c, d, other, candidate in bucket:
                if other == rep_index or not (a < x1 and b < y1 and c > x0 and d > y0):
                    continue
                key = (rep_index, other) if rep_index < other else (other, rep_index)
                if key in seen_rep:
                    continue
                if _triangles_overlap(tri, candidate):
                    seen_rep.add(key)
                    pairs.add(key)
    return pairs


def classify_uv_layer(
    name: str,
    index: int,
    *,
    out_of_unit: bool,
    bounds: dict[str, float] | None,
    tiled_uv_layers=None,
) -> dict[str, Any]:
    """Mark primary atlas layers versus tiled or secondary UV sets.

    Only atlas layers are required to stay in `[0, 1]`. A later layer is tiled
    when its name looks like a detail set (`UV1`, `detail`, `trim`) or its
    coordinates run well past the unit square, and when `tiled_uv_layers`
    names it explicitly.
    """
    tokens = set()
    for item in tiled_uv_layers or []:
        if isinstance(item, bool):
            continue
        tokens.add(item if isinstance(item, str) else str(item))
    explicit = name in tokens or str(index) in tokens
    name_tiled = bool(_TILED_NAME.match(name or ""))
    big = False
    if isinstance(bounds, dict):
        big = (
            float(bounds.get("max_u", 0.0)) > 1.5
            or float(bounds.get("max_v", 0.0)) > 1.5
            or float(bounds.get("min_u", 0.0)) < -0.5
            or float(bounds.get("min_v", 0.0)) < -0.5
        )
    tiled = bool(explicit or (index > 0 and (name_tiled or big)) or (index == 0 and name_tiled and big))
    if index == 0 and not tiled:
        role = "atlas"
    elif tiled:
        role = "tiled"
    else:
        role = "secondary"
    return {
        "role": role,
        "tiled": role == "tiled",
        "unit_square_enforced": role == "atlas",
        "out_of_unit_square": bool(out_of_unit),
    }


def _material_key(index: int, names: list[str | None] | None, used: set[str]) -> tuple[str, str | None]:
    name = None
    if names and 0 <= index < len(names) and names[index]:
        name = str(names[index])
    key = name if name else str(index)
    if key in used:
        key = f"{key}#{index}"
    used.add(key)
    return key, name


def uv_quality(
    bm: bmesh.types.BMesh,
    layer,
    *,
    texture_size: float = 1.0,
    cross_material: bool = False,
    allow_exact_uv_stacks: bool = True,
    stacked_materials=None,
    stack_tolerance: float = 1e-4,
    material_names: list[str | None] | None = None,
    offending_limit: int | None = _OFFENDING_LIMIT,
    tiled: bool = False,
    uv_layer: str | None = None,
) -> dict[str, Any]:
    """Per-material overlap, coverage, stretch, and texel density for one UV layer.

    Legacy keys `overlapping_uv_faces`, `stretch`, and `texel_density` stay at
    the top level. `overlapping_uv_faces` counts unintentional overlaps inside
    each material. Exact stacks are omitted while `allow_exact_uv_stacks` is
    true (or the material is listed in `stacked_materials`). Cross-material
    hits are reported on `cross_material_overlap_faces` and are included in
    the legacy count only when `cross_material` is true.
    """
    if not isinstance(cross_material, bool):
        raise TypeError("cross_material must be a boolean")
    if not isinstance(allow_exact_uv_stacks, bool):
        raise TypeError("allow_exact_uv_stacks must be a boolean")
    if not isinstance(tiled, bool):
        raise TypeError("tiled must be a boolean")
    size = float(texture_size)
    if size <= 0.0 or not math.isfinite(size):
        raise ValueError(f"texture_size must be > 0, got {texture_size!r}")
    tolerance = float(stack_tolerance)
    if tolerance <= 0.0 or not math.isfinite(tolerance):
        raise ValueError(f"stack_tolerance must be > 0, got {stack_tolerance!r}")
    if offending_limit is not None and (isinstance(offending_limit, bool) or not isinstance(offending_limit, int) or offending_limit < 0):
        raise ValueError("offending_limit must be a non-negative integer or None")

    bm.faces.ensure_lookup_table()
    records: list[dict[str, Any]] = []
    by_mat: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for face in bm.faces:
        coords = [_loop_uv(loop, layer) for loop in face.loops]
        area = abs(_signed_polygon_area(coords))
        rec = {
            "index": int(face.index),
            "material": int(face.material_index),
            "coords": coords,
            "area": area,
            "world": float(face.calc_area()),
        }
        if area > _EPS:
            rec["sig"] = _quantize_signature(coords, tolerance)
            rec["mirrors"] = _mirror_signatures(coords, tolerance)
            rec["tris"] = [tri for tri in _fan_triangles(coords) if _tri_area(tri) > _EPS]
        records.append(rec)
        by_mat[rec["material"]].append(rec)

    reps: list[dict[str, Any]] = []
    for mat_index, group in by_mat.items():
        grouped: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
        for rec in group:
            if rec["area"] <= _EPS or not rec.get("tris"):
                continue
            grouped[rec["sig"]].append(rec)
        for sig, members in grouped.items():
            reps.append(
                {
                    "material": mat_index,
                    "sig": sig,
                    "mirrors": members[0]["mirrors"],
                    "members": [member["index"] for member in members],
                    "tris": members[0]["tris"],
                }
            )

    unintentional: dict[int, set[int]] = defaultdict(set)
    cross_faces: dict[int, set[int]] = defaultdict(set)
    overlap_area: dict[int, float] = defaultdict(float)
    for left, right in _rep_overlap_pairs(reps):
        a = reps[left]
        b = reps[right]
        if a["material"] == b["material"]:
            if _is_stack_pair(a["sig"], a["mirrors"], b["sig"], b["mirrors"]):
                continue
            unintentional[a["material"]].update(a["members"])
            unintentional[a["material"]].update(b["members"])
            area = 0.0
            for tri_a in a["tris"]:
                for tri_b in b["tris"]:
                    area += _tri_intersection_area(tri_a, tri_b)
            overlap_area[a["material"]] += area
        else:
            cross_faces[a["material"]].update(a["members"])
            cross_faces[b["material"]].update(b["members"])

    exact_by_mat: dict[int, set[int]] = defaultdict(set)
    for mat_index, group in by_mat.items():
        grouped = defaultdict(list)
        for rec in group:
            if rec["area"] <= _EPS:
                continue
            grouped[rec["sig"]].append(rec)
        for members in grouped.values():
            if len(members) >= 2:
                exact_by_mat[mat_index].update(member["index"] for member in members)
        for sig, members in grouped.items():
            for rec in members:
                for mirror_sig in rec["mirrors"]:
                    twins = grouped.get(mirror_sig)
                    if not twins:
                        continue
                    for twin in twins:
                        if twin["index"] != rec["index"]:
                            exact_by_mat[mat_index].add(rec["index"])
                            exact_by_mat[mat_index].add(twin["index"])

    stretch, density = _stretch_density(records, size)
    all_coords = [rec["coords"] for rec in records if rec["coords"]]
    bounds, outside = _bounds_of(all_coords)
    zero_area = sum(1 for rec in records if rec["area"] < _ZERO_UV_AREA)

    used_keys: set[str] = set()
    by_material: dict[str, dict[str, Any]] = {}
    total_overlap = 0
    total_exact: set[int] = set()
    total_unintentional: set[int] = set()
    total_cross: set[int] = set()
    for mat_index in sorted(by_mat):
        group = by_mat[mat_index]
        key, mat_name = _material_key(mat_index, material_names, used_keys)
        allowed = _stacks_allowed(
            mat_index,
            mat_name,
            allow_exact_uv_stacks=allow_exact_uv_stacks,
            stacked_materials=stacked_materials,
        )
        exact = set(exact_by_mat.get(mat_index, ()))
        accidental = set(unintentional.get(mat_index, ()))
        crossed = set(cross_faces.get(mat_index, ()))
        error_faces = set(accidental)
        if not allowed:
            error_faces |= exact
        if cross_material:
            error_faces |= crossed
        islands = uv_islands(bm, layer, material_index=mat_index)
        island_ids = []
        for island_index, island in enumerate(islands):
            if any(face.index in error_faces for face in island):
                island_ids.append(island_index)
        offending, truncated = _bound_indices(error_faces, offending_limit)
        island_list, islands_truncated = _bound_indices(set(island_ids), offending_limit)
        mat_stretch, mat_density = _stretch_density(group, size)
        mat_coords = [rec["coords"] for rec in group if rec["coords"]]
        _mat_bounds, mat_outside = _bounds_of(mat_coords)
        entry = {
            "material": mat_name,
            "material_index": mat_index,
            "face_count": len(group),
            "island_count": len(islands),
            "uv_coverage_pct": _coverage_pct(mat_coords),
            "overlapping_uv_faces": len(error_faces),
            "exact_stack_faces": len(exact),
            "unintentional_overlap_faces": len(accidental),
            "cross_material_overlap_faces": len(crossed),
            "offending_faces": offending,
            "offending_faces_truncated": bool(truncated or islands_truncated),
            "offending_islands": island_list,
            "overlap_area": round(float(overlap_area.get(mat_index, 0.0)), 6),
            "stretch": mat_stretch,
            "texel_density": mat_density,
            "out_of_unit_square": mat_outside,
            "tiled": tiled,
            "stacks_allowed": allowed,
        }
        by_material[key] = entry
        total_overlap += len(error_faces)
        total_exact |= exact
        total_unintentional |= accidental
        total_cross |= crossed

    return {
        "overlapping_uv_faces": total_overlap,
        "exact_stack_faces": len(total_exact),
        "unintentional_overlap_faces": len(total_unintentional),
        "cross_material_overlap_faces": len(total_cross),
        "allow_exact_uv_stacks": allow_exact_uv_stacks,
        "cross_material": cross_material,
        "uv_coverage_pct": _coverage_pct(all_coords),
        "stretch": stretch,
        "texel_density": density,
        "zero_area_uv_faces": zero_area,
        "out_of_unit_square": outside,
        "bounds": bounds,
        "tiled": tiled,
        "uv_layer": uv_layer,
        "by_material": by_material,
    }


def scale_islands_to_density(
    bm: bmesh.types.BMesh,
    layer,
    density: float,
    *,
    texture_size: float = 1024.0,
    face_indices: set[int] | None = None,
    report_quality: bool = True,
) -> dict[str, Any]:
    """Scale each UV island so its texel density matches `density`.

    `face_indices` limits the islands that move. Other loops stay put.
    """
    target = float(density)
    size = float(texture_size)
    if target <= 0.0:
        raise ValueError(f"density must be > 0, got {density!r}")
    if size <= 0.0:
        raise ValueError(f"texture_size must be > 0, got {texture_size!r}")
    before = uv_quality(bm, layer, texture_size=size) if report_quality else None
    scaled = 0
    allowed = None if face_indices is None else set(face_indices)
    for island in uv_islands(bm, layer, face_indices=allowed):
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
    after = uv_quality(bm, layer, texture_size=size) if report_quality else None
    return {
        "islands_scaled": scaled,
        "before": None if before is None else before["texel_density"],
        "after": None if after is None else after["texel_density"],
    }


def _island_points(island, layer) -> list[tuple[float, float]]:
    points = []
    for face in island:
        for loop in face.loops:
            points.append(_loop_uv(loop, layer))
    return points


def _island_bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    if not points:
        return None
    us = [u for u, _v in points]
    vs = [v for _u, v in points]
    min_u, max_u = min(us), max(us)
    min_v, max_v = min(vs), max(vs)
    if max_u - min_u <= _EPS and max_v - min_v <= _EPS:
        return None
    return min_u, min_v, max_u, max_v


def _cluster_stack_islands(islands, layer, tolerance: float, keep_stacks: bool) -> list[list]:
    if not keep_stacks or len(islands) < 2:
        return [[island] for island in islands]
    signatures = []
    mirrors = []
    for island in islands:
        points = _island_points(island, layer)
        signatures.append(_quantize_signature(points, tolerance))
        mirrors.append(set(_mirror_signatures(points, tolerance)))
    parent = list(range(len(islands)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        ra, rb = find(left), find(right)
        if ra != rb:
            parent[rb] = ra

    by_sig: dict[tuple, list[int]] = defaultdict(list)
    for index, sig in enumerate(signatures):
        by_sig[sig].append(index)
        for mirror in mirrors[index]:
            for other in by_sig.get(mirror, ()):
                union(index, other)
        for other in by_sig[sig]:
            union(index, other)
    groups: dict[int, list] = defaultdict(list)
    for index, island in enumerate(islands):
        groups[find(index)].append(island)
    return list(groups.values())


def _shelf_pack(sizes: list[tuple[float, float]], margin: float) -> tuple[list[tuple[float, float]], float]:
    gap = max(0.0, float(margin))
    order = sorted(range(len(sizes)), key=lambda index: sizes[index][1], reverse=True)
    x = gap
    y = gap
    row_h = 0.0
    right = gap
    placed: dict[int, tuple[float, float]] = {}
    for index in order:
        width, height = sizes[index]
        if x > gap and x + width + gap > 1.0:
            y += row_h + gap
            x = gap
            row_h = 0.0
        placed[index] = (x, y)
        x += width + gap
        row_h = max(row_h, height)
        right = max(right, x)
    total_w = max(right, gap)
    total_h = y + row_h + gap
    fit = 1.0
    if total_w > 1.0:
        fit = min(fit, 1.0 / total_w)
    if total_h > 1.0:
        fit = min(fit, 1.0 / total_h)
    return [placed[index] for index in range(len(sizes))], fit


def repack_faces(
    bm: bmesh.types.BMesh,
    layer,
    face_indices: set[int] | None = None,
    *,
    margin: float = 0.01,
    keep_stacks: bool = False,
    stack_tolerance: float = 1e-4,
) -> dict[str, Any]:
    """Pack the UV islands touching `face_indices` into `[0, 1]` without moving anything else.

    `keep_stacks` gives coincident or mirrored islands the same destination so
    intentional stacks stay stacked. Other UV layers are not written.
    """
    gap = float(margin)
    if gap < 0.0 or gap > 1.0 or not math.isfinite(gap):
        raise ValueError(f"margin must be in [0, 1], got {margin!r}")
    tolerance = float(stack_tolerance)
    if tolerance <= 0.0 or not math.isfinite(tolerance):
        raise ValueError(f"stack_tolerance must be > 0, got {stack_tolerance!r}")
    allowed = None if face_indices is None else set(face_indices)
    islands = uv_islands(bm, layer, face_indices=allowed)
    packed_islands = []
    for island in islands:
        if _island_bbox(_island_points(island, layer)) is not None:
            packed_islands.append(island)
    clusters = _cluster_stack_islands(packed_islands, layer, tolerance, keep_stacks)
    sizes = []
    boxes = []
    for cluster in clusters:
        box = _island_bbox(_island_points(cluster[0], layer))
        if box is None:
            sizes.append((0.0, 0.0))
            boxes.append(None)
            continue
        sizes.append((max(box[2] - box[0], _EPS), max(box[3] - box[1], _EPS)))
        boxes.append(box)
    origins, fit = _shelf_pack(sizes, gap) if clusters else ([], 1.0)
    moved = 0
    for cluster, origin, box in zip(clusters, origins, boxes):
        if box is None:
            continue
        dest_x, dest_y = origin
        for island in cluster:
            island_box = _island_bbox(_island_points(island, layer))
            if island_box is None:
                continue
            min_u, min_v, _max_u, _max_v = island_box
            for face in island:
                for loop in face.loops:
                    u, v = _loop_uv(loop, layer)
                    loop[layer].uv.x = fit * (dest_x + (u - min_u))
                    loop[layer].uv.y = fit * (dest_y + (v - min_v))
                    moved += 1
    return {"islands_packed": len(clusters), "loops_moved": moved, "faces_moved": sum(len(island) for island in packed_islands)}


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
