# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Self-intersection pairs and a local fix.

Exact mode builds ``mathutils.bvhtree.BVHTree`` from the fan triangles and
overlaps the tree with itself, the same overlap query ``spatial.py`` uses
between two meshes. Pairs with ``i >= j`` are dropped. When
``ignore_adjacent`` is true (the default), pairs that share a vertex are
dropped too, so a single closed cube reports no pairs.

Sampled mode keeps a deterministic evenly spaced subset of triangles whose
pair budget is about ``max_pairs``, then runs that same overlap on the
subset. ``exact`` is false. ``truncated`` is true when the subset dropped
triangles or the reported pairs hit ``max_pairs``.

``fix_local`` resolves intersections between face-connected shells. Shells
that do not appear in an intersection pair are copied through with their
original object-space coordinates. Intersecting shells are replaced by a
Boolean union of those shells only (exact, then manifold, then float). The
union is triangulated by an ear clip that keeps every triangle inside its
face. A fan of an L-shaped cut face covers the missing corner, and the pair
test counts those triangles. A vertex that lands in the middle of an edge it
does not belong to is welded into that edge. An edge crossing is split only
when that keeps a closed manifold and removes the crossing.
That is a local stitch along the overlap, not a voxel remesh of the whole mesh.
Positions going in are object-space. Pair tests and volumes use world space,
so the reported volume change is in cubic metres.
"""

from __future__ import annotations

import math

import numpy as np


def _share_vertex(left: tuple[int, int, int], right: tuple[int, int, int]) -> bool:
    return (
        left[0] == right[0]
        or left[0] == right[1]
        or left[0] == right[2]
        or left[1] == right[0]
        or left[1] == right[1]
        or left[1] == right[2]
        or left[2] == right[0]
        or left[2] == right[1]
        or left[2] == right[2]
    )


def _sample_indices(triangle_count: int, max_pairs: int) -> np.ndarray:
    count = int(triangle_count)
    if count <= 0:
        return np.zeros(0, dtype=np.int32)
    if count == 1:
        return np.zeros(1, dtype=np.int32)
    budget = max(1, int(max_pairs))
    target = int(math.sqrt(2.0 * budget)) + 1
    target = max(2, min(count, target))
    if target >= count:
        return np.arange(count, dtype=np.int32)
    indices = np.rint(np.linspace(0, count - 1, target)).astype(np.int32)
    return np.unique(indices)


def _overlap(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    max_pairs: int,
    ignore_adjacent: bool,
    subset: np.ndarray | None,
    collect: list | None = None,
) -> tuple[int, int, bool]:
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if subset is None:
        chosen = triangles
        origin = None
    else:
        if len(subset) == 0:
            return 0, 0, False
        chosen = triangles[subset]
        origin = subset
    if len(chosen) == 0:
        return 0, 0, False
    vertices = [Vector((float(point[0]), float(point[1]), float(point[2]))) for point in positions]
    polygons = [(int(tri[0]), int(tri[1]), int(tri[2])) for tri in chosen]
    tree = BVHTree.FromPolygons(vertices, polygons, all_triangles=True)
    overlaps = tree.overlap(tree) or []
    kept = 0
    faces: set[int] = set()
    truncated = False
    limit = int(max_pairs)
    for left, right in overlaps:
        if left >= right:
            continue
        if ignore_adjacent and _share_vertex(polygons[left], polygons[right]):
            continue
        if kept >= limit:
            truncated = True
            break
        kept += 1
        if origin is None:
            pair = (int(left), int(right))
        else:
            pair = (int(origin[left]), int(origin[right]))
        faces.add(pair[0])
        faces.add(pair[1])
        if collect is not None:
            collect.append(pair)
    return kept, len(faces), truncated


def intersect_report(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    mode: str = "exact",
    max_pairs: int = 10000,
    ignore_adjacent: bool = True,
) -> dict:
    """Return ``{pairs, faces, scope, exact, truncated}``. ``scope`` is ``all``."""
    limit = int(max_pairs)
    if mode == "sampled":
        subset = _sample_indices(len(triangles), limit)
        pairs, faces, capped = _overlap(
            positions,
            triangles,
            max_pairs=limit,
            ignore_adjacent=ignore_adjacent,
            subset=subset,
        )
        truncated = bool(capped or len(subset) < len(triangles))
        exact = False
    else:
        pairs, faces, truncated = _overlap(
            positions,
            triangles,
            max_pairs=limit,
            ignore_adjacent=ignore_adjacent,
            subset=None,
        )
        exact = True
        truncated = bool(truncated)
    return {
        "pairs": int(pairs),
        "faces": int(faces),
        "scope": "all",
        "exact": exact,
        "truncated": truncated,
    }


class SelfXError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _to_space(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """Apply a 4x4 matrix. ``matrix @ point`` matches ``(homo @ matrix.T)``."""
    coords = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if len(coords) == 0:
        return coords.reshape(0, 3)
    transform = np.asarray(matrix, dtype=np.float64)
    if transform.shape != (4, 4) or np.allclose(transform, np.eye(4), atol=1e-12, rtol=0.0):
        return np.array(coords, dtype=np.float64, copy=True)
    homo = np.concatenate([coords, np.ones((len(coords), 1), dtype=np.float64)], axis=1)
    return (homo @ transform.T)[:, :3]


def _loops_from_faces(faces: list[tuple[int, ...]]):
    starts: list[int] = []
    totals: list[int] = []
    verts: list[int] = []
    cursor = 0
    for face in faces:
        starts.append(cursor)
        count = len(face)
        totals.append(count)
        verts.extend(int(index) for index in face)
        cursor += count
    return (
        np.asarray(starts, dtype=np.int32),
        np.asarray(totals, dtype=np.int32),
        np.asarray(verts, dtype=np.int32),
    )


def _triangle_owners(totals: np.ndarray) -> np.ndarray:
    owners: list[int] = []
    for face, total in enumerate(totals.tolist()):
        count = int(total)
        if count >= 3:
            owners.extend([face] * (count - 2))
    if not owners:
        return np.zeros(0, dtype=np.int32)
    return np.asarray(owners, dtype=np.int32)


def _extract(positions: np.ndarray, faces: list[tuple[int, ...]], chosen: list[int]):
    remap: dict[int, int] = {}
    used: list[int] = []
    out_faces: list[tuple[int, ...]] = []
    for index in chosen:
        face = faces[index]
        rewritten = []
        for vert in face:
            key = int(vert)
            if key not in remap:
                remap[key] = len(used)
                used.append(key)
            rewritten.append(remap[key])
        if len(rewritten) >= 3:
            out_faces.append(tuple(rewritten))
    if not used:
        return np.zeros((0, 3), dtype=np.float64), []
    return np.asarray(positions[np.asarray(used, dtype=np.int64)], dtype=np.float64), out_faces


def _read_object_mesh(obj):
    mesh = obj.data
    mesh.update()
    count = len(mesh.vertices)
    positions = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", positions.ravel())
    faces: list[tuple[int, ...]] = []
    face_count = len(mesh.polygons)
    if face_count:
        starts = np.empty(face_count, dtype=np.int32)
        totals = np.empty(face_count, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", starts)
        mesh.polygons.foreach_get("loop_total", totals)
        loops = np.empty(len(mesh.loops), dtype=np.int32)
        if len(mesh.loops):
            mesh.loops.foreach_get("vertex_index", loops)
        for start, total in zip(starts.tolist(), totals.tolist()):
            faces.append(tuple(int(index) for index in loops[int(start):int(start) + int(total)]))
    return positions, faces


def _purge_objects(objects) -> None:
    import blinder

    for obj in objects:
        mesh = obj.data
        blinder.data.objects.remove(obj, do_unlink=True)
        if mesh is not None and getattr(mesh, "users", 1) == 0:
            blinder.data.meshes.remove(mesh)


def _outward(positions: np.ndarray, faces: list[tuple[int, ...]]) -> list[tuple[int, ...]]:
    from ..sculpt.mesh import fan_triangles, signed_volume

    if not faces:
        return faces
    starts, totals, loops = _loops_from_faces(faces)
    triangles = fan_triangles(starts, totals, loops)
    if signed_volume(positions, triangles) < 0.0:
        return [tuple(reversed(face)) for face in faces]
    return faces


def _split_tjunctions(bm, tol: float = 1e-6) -> None:
    """Weld a vertex that lies on an edge into that edge.

    Exact Boolean output of two boxes leaves each intersection vertex in the
    middle of an edge that does not include it. The triangles overlap along
    that segment and do not share the vertex, so the pair test counts them.
    The split adds a vertex on the edge, then a weld within ``tol`` metres
    makes the triangles share the existing vertex.
    """
    import bmesh

    tol2 = tol * tol
    for _unused in range(64):
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        verts = [vert for vert in bm.verts if vert.is_valid]
        split = False
        for edge in list(bm.edges):
            if not edge.is_valid:
                continue
            start = edge.verts[0]
            end = edge.verts[1]
            span = end.co - start.co
            length2 = float(span.length_squared)
            if length2 <= tol2:
                continue
            length = length2 ** 0.5
            target = None
            factor = 0.0
            for vert in verts:
                if not vert.is_valid or vert == start or vert == end:
                    continue
                offset = vert.co - start.co
                place = float(span.dot(offset) / length2)
                if place <= 0.0 or place >= 1.0:
                    continue
                along = place * length
                if along <= tol or (length - along) <= tol:
                    continue
                closest = start.co + span * place
                if float((vert.co - closest).length_squared) > tol2:
                    continue
                target = vert
                factor = place
                break
            if target is None:
                continue
            _near, created = bmesh.utils.edge_split(edge, start, factor)
            created.co = target.co.copy()
            split = True
            break
        if not split:
            break
    if bm.verts:
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=tol)
    wide = [face for face in bm.faces if face.is_valid and len(face.verts) > 3]
    if wide:
        bmesh.ops.triangulate(bm, faces=wide, quad_method="BEAUTY", ngon_method="EAR_CLIP")
    if bm.edges:
        bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=tol)


def _segment_factor(start, end, point, tol: float):
    """Return the open-segment parameter of ``point`` on ``start`` to ``end``."""
    span = end - start
    length2 = float(span.length_squared)
    if length2 <= tol * tol:
        return None
    factor = float(span.dot(point - start) / length2)
    if factor <= 0.0 or factor >= 1.0:
        return None
    length = length2 ** 0.5
    if factor * length <= tol or (1.0 - factor) * length <= tol:
        return None
    closest = start + span * factor
    if float((closest - point).length) > tol:
        return None
    return factor


def _point_inside_triangle(point, a, b, c, tol: float) -> bool:
    """True when ``point`` is in the triangle and within ``tol`` of its plane."""
    normal = (b - a).cross(c - a)
    area = float(normal.length)
    if area <= tol:
        return False
    if abs(float((point - a).dot(normal))) / area > tol:
        return False
    edge_ab = b - a
    edge_ac = c - a
    offset = point - a
    dot00 = float(edge_ab.dot(edge_ab))
    dot01 = float(edge_ab.dot(edge_ac))
    dot02 = float(edge_ab.dot(offset))
    dot11 = float(edge_ac.dot(edge_ac))
    dot12 = float(edge_ac.dot(offset))
    denom = dot00 * dot11 - dot01 * dot01
    if abs(denom) <= tol * tol:
        return False
    inv = 1.0 / denom
    along_b = (dot11 * dot02 - dot01 * dot12) * inv
    along_c = (dot00 * dot12 - dot01 * dot02) * inv
    return along_b > tol and along_c > tol and along_b + along_c < 1.0 - tol


def _bm_snapshot(bm):
    bm.verts.index_update()
    coords = [(float(vert.co.x), float(vert.co.y), float(vert.co.z)) for vert in bm.verts]
    faces = [tuple(int(vert.index) for vert in face.verts) for face in bm.faces if face.is_valid]
    return coords, faces


def _bm_restore(bm, snapshot) -> None:
    import bmesh

    coords, faces = snapshot
    if bm.verts:
        bmesh.ops.delete(bm, geom=list(bm.verts), context="VERTS")
    verts = [bm.verts.new(point) for point in coords]
    bm.verts.ensure_lookup_table()
    for face in faces:
        try:
            bm.faces.new([verts[index] for index in face])
        except (ValueError, IndexError):
            continue


def _link_counts(bm) -> tuple[int, int]:
    nonmanifold = sum(1 for edge in bm.edges if edge.is_valid and len(edge.link_faces) > 2)
    boundary = sum(1 for edge in bm.edges if edge.is_valid and len(edge.link_faces) == 1)
    return nonmanifold, boundary


def _bm_volume(bm) -> float:
    from ..sculpt.mesh import fan_triangles, signed_volume

    if not bm.faces:
        return 0.0
    bm.verts.index_update()
    count = len(bm.verts)
    positions = np.zeros((count, 3), dtype=np.float64)
    for vert in bm.verts:
        positions[int(vert.index)] = (float(vert.co.x), float(vert.co.y), float(vert.co.z))
    faces = [tuple(int(vert.index) for vert in face.verts) for face in bm.faces if face.is_valid]
    starts, totals, loops = _loops_from_faces(faces)
    triangles = fan_triangles(starts, totals, loops)
    return float(signed_volume(positions, triangles))


def _bm_pairs(bm) -> int:
    if not bm.faces:
        return 0
    bm.verts.index_update()
    count = len(bm.verts)
    positions = np.zeros((count, 3), dtype=np.float64)
    for vert in bm.verts:
        positions[int(vert.index)] = (float(vert.co.x), float(vert.co.y), float(vert.co.z))
    faces = [tuple(int(vert.index) for vert in face.verts) for face in bm.faces if face.is_valid]
    _triangles, _volume, pairs = _measure(positions, faces)
    return int(pairs)


def _split_crossings(bm, tol: float = 1e-7) -> None:
    """Split crossing edges when that removes a pair and keeps the solid.

    The pair test ignores triangles that share a vertex. Two edges that cross
    are split and the new vertices are welded. A result that keeps the pair,
    opens a boundary, adds a non-manifold edge, or moves the volume by more
    than 1e-4 m³ is restored, and that crossing is not tried again.
    """
    import bmesh
    from mathutils.geometry import intersect_line_line

    base_volume = _bm_volume(bm)
    base_links = _link_counts(bm)
    skipped: set[tuple] = set()

    def locate():
        bm.verts.index_update()
        faces = [face for face in bm.faces if face.is_valid and len(face.verts) == 3]
        for index, face_a in enumerate(faces):
            for face_b in faces[index + 1:]:
                if not face_a.is_valid or not face_b.is_valid:
                    continue
                if any(vert in face_b.verts for vert in face_a.verts):
                    continue
                for edge in face_a.edges:
                    if not edge.is_valid:
                        continue
                    start = edge.verts[0]
                    end = edge.verts[1]
                    for other in face_b.edges:
                        if not other.is_valid or other == edge:
                            continue
                        pair = intersect_line_line(start.co, end.co, other.verts[0].co, other.verts[1].co)
                        if pair is None:
                            continue
                        left, right = pair
                        if float((left - right).length) > tol:
                            continue
                        factor_a = _segment_factor(start.co, end.co, left, tol)
                        factor_b = _segment_factor(other.verts[0].co, other.verts[1].co, right, tol)
                        if factor_a is None or factor_b is None:
                            continue
                        key = tuple(sorted((
                            tuple(sorted((int(start.index), int(end.index)))),
                            tuple(sorted((int(other.verts[0].index), int(other.verts[1].index)))),
                        )))
                        if key in skipped:
                            continue
                        return key, edge, start, factor_a, other, other.verts[0], factor_b
        return None

    def acceptable() -> bool:
        links = _link_counts(bm)
        if links[0] > base_links[0] or links[1] > base_links[1]:
            return False
        return abs(_bm_volume(bm) - base_volume) <= 1e-4

    for _unused in range(16):
        found = locate()
        if found is None:
            break
        key, edge, origin, factor, other, other_origin, other_factor = found
        pairs_before = _bm_pairs(bm)
        snapshot = _bm_snapshot(bm)
        try:
            _near, created = bmesh.utils.edge_split(edge, origin, factor)
            _far, created_other = bmesh.utils.edge_split(other, other_origin, other_factor)
            midpoint = (created.co + created_other.co) * 0.5
            created.co = midpoint
            created_other.co = midpoint
            bmesh.ops.remove_doubles(bm, verts=[created, created_other], dist=max(tol, 1e-6))
            wide = [face for face in bm.faces if face.is_valid and len(face.verts) > 3]
            if wide:
                bmesh.ops.triangulate(bm, faces=wide, quad_method="BEAUTY", ngon_method="EAR_CLIP")
            kept = acceptable() and _bm_pairs(bm) < pairs_before
        except (ValueError, RuntimeError, IndexError, TypeError):
            kept = False
        if not kept:
            _bm_restore(bm, snapshot)
            skipped.add(key)


def _vec_sub(left, right):
    return (left[0] - right[0], left[1] - right[1], left[2] - right[2])


def _vec_dot(left, right) -> float:
    return left[0] * right[0] + left[1] * right[1] + left[2] * right[2]


def _vec_cross(left, right):
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _vec_length(value) -> float:
    return math.sqrt(_vec_dot(value, value))


def _newell_normal(points):
    normal = [0.0, 0.0, 0.0]
    count = len(points)
    for index, point in enumerate(points):
        nxt = points[(index + 1) % count]
        normal[0] += (point[1] - nxt[1]) * (point[2] + nxt[2])
        normal[1] += (point[2] - nxt[2]) * (point[0] + nxt[0])
        normal[2] += (point[0] - nxt[0]) * (point[1] + nxt[1])
    return (normal[0], normal[1], normal[2])


def _tuple_in_triangle(point, a, b, c) -> bool:
    """True when ``point`` is strictly inside the triangle."""
    normal = _vec_cross(_vec_sub(b, a), _vec_sub(c, a))
    area = _vec_length(normal)
    if area <= 1e-12:
        return False
    if abs(_vec_dot(_vec_sub(point, a), normal)) / area > 1e-8:
        return False
    edge_ab = _vec_sub(b, a)
    edge_ac = _vec_sub(c, a)
    offset = _vec_sub(point, a)
    dot00 = _vec_dot(edge_ab, edge_ab)
    dot01 = _vec_dot(edge_ab, edge_ac)
    dot02 = _vec_dot(edge_ab, offset)
    dot11 = _vec_dot(edge_ac, edge_ac)
    dot12 = _vec_dot(edge_ac, offset)
    denom = dot00 * dot11 - dot01 * dot01
    if abs(denom) <= 1e-18:
        return False
    inv = 1.0 / denom
    along_b = (dot11 * dot02 - dot01 * dot12) * inv
    along_c = (dot00 * dot12 - dot01 * dot02) * inv
    return along_b > 1e-9 and along_c > 1e-9 and along_b + along_c < 1.0 - 1e-9


def _ear_clip_polygon(points: list[tuple[float, float, float]]):
    """Triangles of a simple polygon, or None when the clip leaves the face.

    The covered area has to match the polygon. A fan of a concave face is
    larger than the face, and those extra triangles cross the neighboring
    shell.
    """
    count = len(points)
    if count < 3:
        return None
    if count == 3:
        return [(0, 1, 2)]
    normal = _newell_normal(points)
    polygon_area = 0.5 * _vec_length(normal)
    if polygon_area <= 1e-12:
        return None
    indices = list(range(count))
    triangles: list[tuple[int, int, int]] = []
    guard = 0
    while len(indices) > 3 and guard < count * count:
        guard += 1
        clipped = False
        size = len(indices)
        for slot in range(size):
            first = indices[(slot - 1) % size]
            middle = indices[slot]
            last = indices[(slot + 1) % size]
            span = _vec_cross(
                _vec_sub(points[middle], points[first]),
                _vec_sub(points[last], points[first]),
            )
            if _vec_dot(span, normal) <= 1e-12:
                continue
            if any(
                _tuple_in_triangle(points[other], points[first], points[middle], points[last])
                for other in indices
                if other not in (first, middle, last)
            ):
                continue
            triangles.append((first, middle, last))
            del indices[slot]
            clipped = True
            break
        if not clipped:
            return None
    if len(indices) != 3:
        return None
    triangles.append((indices[0], indices[1], indices[2]))
    covered = 0.0
    for first, middle, last in triangles:
        covered += 0.5 * _vec_length(
            _vec_cross(
                _vec_sub(points[middle], points[first]),
                _vec_sub(points[last], points[first]),
            )
        )
    if abs(covered - polygon_area) > max(1e-8, 1e-6 * polygon_area):
        return None
    return triangles


def _ear_clip_mesh(positions: np.ndarray, faces: list[tuple[int, ...]]):
    """Replace each simple n-gon with triangles that cover that face only."""
    source = np.asarray(positions, dtype=np.float64)
    clipped: list[tuple[int, ...]] = []
    for face in faces:
        loop = tuple(int(index) for index in face)
        if len(loop) < 3 or len(set(loop)) != len(loop):
            return None
        if any(index < 0 or index >= len(source) for index in loop):
            return None
        if len(loop) == 3:
            clipped.append(loop)
            continue
        points = [tuple(float(value) for value in source[index]) for index in loop]
        triangles = _ear_clip_polygon(points)
        if not triangles:
            return None
        for first, middle, last in triangles:
            clipped.append((loop[first], loop[middle], loop[last]))
    return clipped


def _triangulate(positions: np.ndarray, faces: list[tuple[int, ...]]):
    """Replace n-gons with triangles that stay inside the polygon.

    A Boolean union of two overlapping boxes keeps each cut face as one
    L-shaped n-gon. Fanning that n-gon from its first vertex covers the
    bite, and the pair test counts those triangles. The ear clip here keeps
    each triangle inside its face. Vertices that land on another edge are
    welded into that edge afterwards.
    """
    import bmesh

    if not faces:
        return positions, faces
    clipped = _ear_clip_mesh(positions, faces)
    if clipped is not None:
        faces = clipped
    source = np.asarray(positions, dtype=np.float64)
    bm = bmesh.new()
    try:
        bm_verts = [
            bm.verts.new((float(point[0]), float(point[1]), float(point[2])))
            for point in source
        ]
        bm.verts.ensure_lookup_table()
        for face in faces:
            try:
                bm.faces.new([bm_verts[int(index)] for index in face])
            except (ValueError, IndexError):
                continue
        if not bm.faces:
            return positions, faces
        wide = [face for face in bm.faces if len(face.verts) > 3]
        if wide:
            bmesh.ops.triangulate(
                bm,
                faces=wide,
                quad_method="BEAUTY",
                ngon_method="EAR_CLIP",
            )
        _split_tjunctions(bm)
        _split_crossings(bm)
        bm.verts.index_update()
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        count = len(bm.verts)
        coords = np.zeros((count, 3), dtype=np.float64)
        for vert in bm.verts:
            index = int(vert.index)
            coords[index, 0] = float(vert.co.x)
            coords[index, 1] = float(vert.co.y)
            coords[index, 2] = float(vert.co.z)
        out_faces: list[tuple[int, ...]] = []
        for face in bm.faces:
            if not face.is_valid:
                continue
            loop = tuple(int(vert.index) for vert in face.verts)
            if len(loop) >= 3 and len(set(loop)) == len(loop):
                out_faces.append(loop)
        if not out_faces:
            return positions, faces
        return coords, out_faces
    finally:
        bm.free()


def _boolean_union(parts: list[tuple[np.ndarray, list[tuple[int, ...]]]]):
    """Union ``parts`` (world-space positions) and return world-space geometry.

    Each attempt builds fresh objects. A failed solver does not leave those
    objects, their meshes, or a Boolean modifier behind. Shells with a negative
    signed volume are flipped first so the union keeps the outside.

    The exact solver can return the right solid with triangles that still
    cross. The first solver whose triangulated result has no intersection
    pairs is the one returned. If none is clean, the fewest pairs wins.
    """
    import blinder

    from ..api import apply_modifier

    parts = [(positions, _outward(positions, faces)) for positions, faces in parts]
    errors: list[str] = []
    best: tuple | None = None
    for solver in ("EXACT", "MANIFOLD", "FLOAT"):
        objects = []
        try:
            for index, (positions, faces) in enumerate(parts):
                mesh = blinder.data.meshes.new(f"_blinder_selfx_{solver}_{index}")
                mesh.from_pydata(
                    np.asarray(positions, dtype=np.float64).tolist(),
                    [],
                    [tuple(int(vert) for vert in face) for face in faces],
                )
                mesh.validate(verbose=False)
                mesh.update()
                obj = blinder.data.objects.new(mesh.name, mesh)
                blinder.context.scene.collection.objects.link(obj)
                objects.append(obj)
            target = objects[0]
            for cutter in objects[1:]:
                mod = target.modifiers.new(name="BlinderRepairSelfX", type="BOOLEAN")
                mod_name = mod.name
                try:
                    mod.operation = "UNION"
                    mod.solver = solver
                    mod.operand_type = "OBJECT"
                    mod.object = cutter
                    mod.use_self = False
                    if solver == "EXACT" and hasattr(mod, "use_hole_tolerant"):
                        mod.use_hole_tolerant = False
                    apply_modifier(target, mod_name)
                finally:
                    # modifier_apply drops the modifier. Touching the RNA
                    # pointer after that raises. The saved name is safe.
                    if mod_name in target.modifiers:
                        target.modifiers.remove(target.modifiers[mod_name])
            positions, faces = _read_object_mesh(target)
            positions, faces = _triangulate(positions, faces)
            _triangles, _volume, pairs = _measure(positions, faces)
            if best is None or pairs < best[0]:
                best = (pairs, positions, faces, solver)
            if pairs == 0:
                return positions, faces, solver
        except Exception as exc:
            errors.append(f"{solver}: {exc}")
        finally:
            _purge_objects(objects)
    if best is not None:
        _pairs, positions, faces, solver = best
        return positions, faces, solver
    raise SelfXError(
        "DEPENDENCY_MISSING",
        "No Boolean solver could union the intersecting shells. Tried EXACT, MANIFOLD, FLOAT.",
        {"errors": errors},
    )


def _measure(positions: np.ndarray, faces: list[tuple[int, ...]]):
    from ..sculpt.mesh import fan_triangles, signed_volume

    if len(positions) == 0 or not faces:
        empty = np.zeros((0, 3), dtype=np.int32)
        return empty, 0.0, 0
    starts, totals, loops = _loops_from_faces(faces)
    triangles = fan_triangles(starts, totals, loops)
    volume = float(signed_volume(positions, triangles))
    found: list[tuple[int, int]] = []
    _overlap(
        positions,
        triangles,
        max_pairs=1000000,
        ignore_adjacent=True,
        subset=None,
        collect=found,
    )
    return triangles, volume, len(found)


def fix_local(positions: np.ndarray, faces: list[tuple[int, ...]], matrix_world: np.ndarray) -> dict:
    """Resolve intersecting shells. Untouched shells keep their coordinates.

    ``positions`` are object-space. The returned positions are object-space too.
    ``volume_*`` and the pair counts are measured in world space.
    """
    from ..sculpt.mesh import fan_triangles

    from .components import face_component_ids

    local = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    matrix = np.asarray(matrix_world, dtype=np.float64)
    if matrix.shape != (4, 4):
        raise SelfXError("INVALID_PARAM", "The object matrix is not 4x4.", {})
    try:
        inverse = np.linalg.inv(matrix)
    except np.linalg.LinAlgError as exc:
        raise SelfXError("INVALID_MESH", "The object matrix cannot be inverted.", {}) from exc
    world = _to_space(local, matrix)
    starts, totals, loops = _loops_from_faces(faces)
    triangles = fan_triangles(starts, totals, loops) if faces else np.zeros((0, 3), dtype=np.int32)
    owners = _triangle_owners(totals)
    found: list[tuple[int, int]] = []
    _overlap(
        world,
        triangles,
        max_pairs=1000000,
        ignore_adjacent=True,
        subset=None,
        collect=found,
    )
    _triangles, volume_before, pairs_before = _measure(world, faces)
    report = {
        "method": "local_retriangulate",
        "solver": None,
        "pairs_before": int(pairs_before),
        "pairs_after": int(pairs_before),
        "intersections_fixed": 0,
        "volume_before_m3": float(volume_before),
        "volume_after_m3": float(volume_before),
        "volume_delta_m3": 0.0,
        "volume_delta_pct": 0.0,
        "components_rebuilt": 0,
        "components_kept": 0,
        "truncated": False,
    }
    if not found:
        return local, list(faces), report

    components = face_component_ids(len(local), starts, totals, loops)
    involved: set[int] = set()
    for left, right in found:
        if left < len(owners):
            involved.add(int(components[int(owners[left])]))
        if right < len(owners):
            involved.add(int(components[int(owners[right])]))
    involved.discard(-1)
    kept_indices = [index for index in range(len(faces)) if int(components[index]) not in involved]
    kept_ids = {int(components[index]) for index in kept_indices}
    parts = []
    for cid in sorted(involved):
        chosen = [index for index in range(len(faces)) if int(components[index]) == cid]
        parts.append(_extract(world, faces, chosen))
    if len(parts) < 2:
        report["components_kept"] = len(kept_ids) + len(involved)
        report["warning"] = {
            "code": "SELF_INTERSECTION_REMAINS",
            "message": "The intersecting triangles are one shell. A local union needs two shells; the mesh was left unchanged.",
        }
        return local, list(faces), report

    union_world, union_faces, solver = _boolean_union(parts)
    union_local = _to_space(union_world, inverse)
    kept_positions, kept_faces = _extract(local, faces, kept_indices)
    if len(kept_positions) and len(union_local):
        combined = np.vstack([kept_positions, union_local])
    elif len(union_local):
        combined = union_local
    else:
        combined = kept_positions
    offset = len(kept_positions)
    combined_faces = list(kept_faces)
    combined_faces.extend(tuple(int(vert) + offset for vert in face) for face in union_faces)
    _after_tris, volume_after, pairs_after = _measure(_to_space(combined, matrix), combined_faces)
    delta = float(volume_after - volume_before)
    if volume_before != 0.0:
        delta_pct = 100.0 * delta / float(volume_before)
    else:
        delta_pct = 0.0
    report.update(
        {
            "solver": solver,
            "pairs_after": int(pairs_after),
            "intersections_fixed": int(pairs_before - pairs_after),
            "volume_after_m3": float(volume_after),
            "volume_delta_m3": delta,
            "volume_delta_pct": float(delta_pct),
            "components_rebuilt": len(involved),
            "components_kept": len(kept_ids),
        }
    )
    if pairs_after > 0:
        report["warning"] = {
            "code": "SELF_INTERSECTION_REMAINS",
            "message": (
                f"Local union left {pairs_after} intersection pairs. "
                "voxel_resolve is later and was not used."
            ),
            "details": {"pairs_after": int(pairs_after)},
        }
    return combined, combined_faces, report
