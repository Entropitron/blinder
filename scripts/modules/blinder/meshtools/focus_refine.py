# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local all-quad refinement for one region of a quad mesh.

One level splits each chosen face into four quads when the ring around the
region pairs up, and into nine quads otherwise. The faces that touched that
region along a single edge become the transition ring. An even ring is rebuilt
in adjacent pairs: two pentagons become three quads (a 2:1 step). Any other
ring splits each boundary edge in three, and each of those faces becomes two
quads (a 3:1 step). A second level repeats the step on the interior of the
patch, so the transition does not spread into the rest of the mesh. The result
stays all quads, with two faces on every edge.

New vertices are shrinkwrapped onto the source and then smoothed lightly, so a
projection into a crease is pulled back onto the nearby surface. Original
vertices are not moved.
"""

from __future__ import annotations

from typing import Callable


class FocusRefineError(Exception):
    """The region could not be refined without an n-gon or a T-junction."""


def loop_parts(loop: list, is_new: Callable) -> dict:
    """Split one transition face loop into the inner run and the outer corners.

    ``loop`` is the face vertices in order. ``is_new`` is true for vertices
    inserted on the edge that meets the refined region. The run is that
    consecutive chain. ``inner_before`` and ``inner_after`` are the original
    endpoints of that edge. ``outers`` are the remaining original vertices, in
    loop order, which is the unsplit outer path.
    """
    count = len(loop)
    if count < 5:
        raise FocusRefineError("transition face was not split")
    start = None
    for index, vert in enumerate(loop):
        if is_new(vert) and not is_new(loop[(index - 1) % count]):
            start = index
            break
    if start is None:
        raise FocusRefineError("transition face has no split edge")
    run = []
    index = start
    while is_new(loop[index]):
        run.append(loop[index])
        index = (index + 1) % count
        if len(run) > count:
            raise FocusRefineError("transition face is only new vertices")
    inner_after = loop[index]
    inner_before = loop[(start - 1) % count]
    outer = []
    cursor = index
    while loop[cursor] != inner_before:
        outer.append(loop[cursor])
        cursor = (cursor + 1) % count
        if len(outer) > count:
            raise FocusRefineError("transition loop did not close")
    if not outer or outer[0] != inner_after:
        raise FocusRefineError("transition outer path is missing")
    outers = outer[1:]
    if len(outers) < 2:
        raise FocusRefineError("transition face has no outer edge")
    return {
        "run": run,
        "inner_before": inner_before,
        "inner_after": inner_after,
        "outers": outers,
    }


def quads_2_to_1(first: dict, second: dict) -> list[list]:
    """Three quads that replace two adjacent 2:1 pentagons.

    The two faces share one side edge: an inner endpoint and an outer corner.
    """
    if len(first["run"]) != 1 or len(second["run"]) != 1:
        raise FocusRefineError("a 2:1 face must contain one new vertex")
    if len(first["outers"]) != 2 or len(second["outers"]) != 2:
        raise FocusRefineError("a 2:1 face must keep one outer edge")
    shared_inner = None
    if first["inner_before"] == second["inner_after"] or first["inner_before"] == second["inner_before"]:
        shared_inner = first["inner_before"]
        first_outer = first["outers"][-1]
    elif first["inner_after"] == second["inner_before"] or first["inner_after"] == second["inner_after"]:
        shared_inner = first["inner_after"]
        first_outer = first["outers"][0]
    else:
        raise FocusRefineError("2:1 pair does not share an inner corner")
    if first_outer not in second["outers"]:
        raise FocusRefineError("2:1 pair does not share an outer corner")
    mid_a = first["run"][0]
    mid_b = second["run"][0]
    outer_far = first["outers"][0] if first_outer == first["outers"][-1] else first["outers"][-1]
    inner_far = first["inner_after"] if shared_inner == first["inner_before"] else first["inner_before"]
    second_far_outer = second["outers"][0] if second["outers"][-1] == first_outer else second["outers"][-1]
    second_far_inner = (
        second["inner_before"] if second["inner_after"] == shared_inner else second["inner_after"]
    )
    return [
        [outer_far, first_outer, mid_a, inner_far],
        [first_outer, mid_b, shared_inner, mid_a],
        [first_outer, second_far_outer, second_far_inner, mid_b],
    ]


def quads_3_to_1(parts: dict) -> list[list]:
    """Two quads that replace one face whose boundary edge was split in three."""
    if len(parts["run"]) != 2:
        raise FocusRefineError("a 3:1 face must contain two new vertices")
    if len(parts["outers"]) != 2:
        raise FocusRefineError("a 3:1 face must keep one outer edge")
    outer_a, outer_b = parts["outers"]
    first, second = parts["run"]
    return [
        [outer_a, outer_b, parts["inner_before"], first],
        [outer_a, first, second, parts["inner_after"]],
    ]


def _face_loops(face) -> list:
    loop = face.loops[0]
    start = loop
    verts = []
    while True:
        verts.append(loop.vert)
        loop = loop.link_loop_next
        if loop == start:
            return verts


def _edge_between(first, second):
    for edge in first.link_edges:
        if second in edge.verts:
            return edge
    raise FocusRefineError("quad corner has no edge")


def _split_evenly(edge, segments: int) -> list:
    """Insert ``segments - 1`` vertices, ordered from ``edge.verts[0]`` toward ``edge.verts[1]``."""
    import bmesh

    start = edge.verts[0]
    end = edge.verts[1]
    created = []
    current = edge
    origin = start
    for index in range(1, segments):
        factor = 1.0 / (segments - index + 1)
        _new_edge, new_vert = bmesh.utils.edge_split(current, origin, factor)
        created.append(new_vert)
        origin = new_vert
        current = None
        for linked in new_vert.link_edges:
            if end in linked.verts:
                current = linked
                break
        if current is None:
            raise FocusRefineError("split edge lost its far endpoint")
    return created


def _oriented(points: list, start) -> list:
    return list(points) if points and _closer_to_start(points, start) else list(reversed(points))


def _closer_to_start(points: list, start) -> bool:
    """True when ``points`` runs away from ``start`` rather than toward it.

    After the split, the first inserted vertex lies on the edge that still
    touches ``start`` when the stored order matches ``edge.verts[0]``.
    """
    if not points:
        return True
    first = points[0]
    for edge in first.link_edges:
        if start in edge.verts:
            return True
    return False


def _grow_simple_ring(selected: set):
    """Add any outside face that the region touches along more than one edge.

    The transition patterns cover a face that meets the region on one edge.
    Growing keeps that true. A quad region's boundary count stays even.
    """
    selected = set(selected)
    while True:
        counts: dict = {}
        for face in selected:
            for edge in face.edges:
                if len(edge.link_faces) < 2:
                    continue
                for other in edge.link_faces:
                    if other not in selected:
                        counts[other] = counts.get(other, 0) + 1
        extra = [face for face, count in counts.items() if count != 1]
        if not extra:
            return selected
        selected.update(extra)


def _ring_faces(selected: set) -> list:
    counts: dict = {}
    for face in selected:
        for edge in face.edges:
            if len(edge.link_faces) < 2:
                continue
            for other in edge.link_faces:
                if other not in selected:
                    counts[other] = counts.get(other, 0) + 1
    return [face for face, count in counts.items() if count == 1]


def _ring_neighbors(face, ring_set: set) -> list:
    found = []
    for edge in face.edges:
        for other in edge.link_faces:
            if other is not face and other in ring_set and other not in found:
                found.append(other)
    return found


def _components(ring: list) -> list:
    ring_set = set(ring)
    seen = set()
    groups = []
    for face in ring:
        if face in seen:
            continue
        stack = [face]
        seen.add(face)
        group = []
        while stack:
            current = stack.pop()
            group.append(current)
            for other in _ring_neighbors(current, ring_set):
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        groups.append(group)
    return groups


def _as_path(group: list):
    """Order a ring component from one end, or None when it is not a path."""
    ring_set = set(group)
    linked = {face: _ring_neighbors(face, ring_set) for face in group}
    if len(group) == 1:
        return group
    ends = [face for face, nbrs in linked.items() if len(nbrs) == 1]
    if len(ends) != 2:
        return None
    start = ends[0]
    path = [start]
    prev = None
    current = start
    while True:
        nxt = [face for face in linked[current] if face is not prev]
        if not nxt:
            break
        prev = current
        current = nxt[0]
        path.append(current)
    if len(path) != len(group):
        return None
    return path


def _pairable(selected: set) -> bool:
    """True when every transition side has an even number of faces."""
    grown = _grow_simple_ring(set(selected))
    for group in _components(_ring_faces(grown)):
        path = _as_path(group)
        if path is None or len(path) % 2:
            return False
    return True


def _choose_segments(selected, ratio: int | None) -> int:
    even = _pairable(set(selected))
    if ratio == 3:
        return 3
    if ratio == 2:
        if not even:
            raise FocusRefineError("2:1 transition needs an even ring")
        return 2
    return 2 if even else 3


def _strict_interior(faces: list) -> list:
    """Grid faces that do not touch the transition ring."""
    group = set(faces)
    kept = []
    for face in faces:
        outside = False
        for edge in face.edges:
            for other in edge.link_faces:
                if other not in group:
                    outside = True
                    break
            if outside:
                break
        if not outside and len(face.verts) == 4:
            kept.append(face)
    return kept


def _record_quads(selected: set) -> list[tuple]:
    recorded = []
    for face in selected:
        corners = _face_loops(face)
        if len(corners) != 4:
            raise FocusRefineError("focus refinement only subdivides quads")
        edges = [_edge_between(corners[index], corners[(index + 1) % 4]) for index in range(4)]
        recorded.append((corners, edges, face))
    return recorded


def _grid(bm, corners: list, edges: list, cache: dict, segments: int, created: list):
    grid = [[None for _ in range(segments + 1)] for _ in range(segments + 1)]
    grid[0][0] = corners[0]
    grid[segments][0] = corners[1]
    grid[segments][segments] = corners[2]
    grid[0][segments] = corners[3]
    rails = (
        ((0, 0), (segments, 0), corners[0], edges[0]),
        ((segments, 0), (segments, segments), corners[1], edges[1]),
        ((segments, segments), (0, segments), corners[2], edges[2]),
        ((0, segments), (0, 0), corners[3], edges[3]),
    )
    for (u0, v0), (u1, v1), start, edge in rails:
        points = _oriented(cache[edge], start)
        if len(points) != segments - 1:
            raise FocusRefineError("edge split count does not match the subdivision")
        for step, vert in enumerate(points, start=1):
            span_u = u1 - u0
            span_v = v1 - v0
            grid[u0 + span_u * step // segments][v0 + span_v * step // segments] = vert
    c0, c1, c2, c3 = (vert.co.copy() for vert in corners)
    for u in range(1, segments):
        for v in range(1, segments):
            fu = u / segments
            fv = v / segments
            co = (
                (1.0 - fu) * (1.0 - fv) * c0
                + fu * (1.0 - fv) * c1
                + fu * fv * c2
                + (1.0 - fu) * fv * c3
            )
            vert = bm.verts.new(co)
            grid[u][v] = vert
            created.append(vert)
    faces = []
    for u in range(segments):
        for v in range(segments):
            faces.append(bm.faces.new((
                grid[u][v],
                grid[u + 1][v],
                grid[u + 1][v + 1],
                grid[u][v + 1],
            )))
    return faces


def _delete_faces(bm, faces: list) -> None:
    import bmesh

    bmesh.ops.delete(bm, geom=list(faces), context="FACES_ONLY")
    loose = [edge for edge in bm.edges if not edge.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="EDGES")


def _align(verts: list, normal) -> list:
    if len(verts) != 4:
        return verts
    a, b, c, _d = verts
    crossed = (b.co - a.co).cross(c.co - a.co)
    if crossed.dot(normal) < 0.0:
        return [verts[0], verts[3], verts[2], verts[1]]
    return verts


def _refine_once(bm, selected: list, segments: int, split_verts: set) -> list:
    selected_set = _grow_simple_ring(set(selected))
    if len(selected_set) == len(bm.faces):
        recorded = _record_quads(selected_set)
        edges = list({edge for _corners, face_edges, _face in recorded for edge in face_edges})
        cache = {edge: _split_evenly(edge, segments) for edge in edges}
        for points in cache.values():
            split_verts.update(points)
        inner = []
        old = []
        made = []
        for corners, face_edges, face in recorded:
            inner.extend(_grid(bm, corners, face_edges, cache, segments, made))
            old.append(face)
        split_verts.update(made)
        _delete_faces(bm, old)
        return inner

    recorded = _record_quads(selected_set)
    edges = list({edge for _corners, face_edges, _face in recorded for edge in face_edges})
    cache = {}
    for edge in edges:
        cache[edge] = _split_evenly(edge, segments)
        split_verts.update(cache[edge])
    inner = []
    old_selected = []
    made = []
    for corners, face_edges, face in recorded:
        inner.extend(_grid(bm, corners, face_edges, cache, segments, made))
        old_selected.append(face)
    split_verts.update(made)
    normals = {}
    ring = []
    for face in bm.faces:
        if face in selected_set:
            continue
        if len(_face_loops(face)) != 4:
            normals[face] = face.normal.copy()
            ring.append(face)
    _delete_faces(bm, old_selected)
    # Deleting the selected faces does not change the ring faces' identity.
    if segments == 2:
        _replace_pairs(bm, ring, normals, split_verts)
    elif segments == 3:
        _replace_triples(bm, ring, normals, split_verts)
    else:
        raise FocusRefineError(f"unsupported step {segments}")
    return inner


def _replace_pairs(bm, ring: list, normals: dict, split_verts: set) -> None:
    built = []
    removing = []
    is_new = lambda vert, marks=split_verts: vert in marks
    for group in _components(ring):
        path = _as_path(group)
        if path is None or len(path) % 2:
            raise FocusRefineError("2:1 ring is not an even path")
        for index in range(0, len(path), 2):
            first, second = path[index], path[index + 1]
            part_a = loop_parts(_face_loops(first), is_new)
            part_b = loop_parts(_face_loops(second), is_new)
            normal = normals.get(first) or first.normal
            for quad in quads_2_to_1(part_a, part_b):
                built.append(_align(quad, normal))
            removing.extend((first, second))
    _delete_faces(bm, removing)
    for quad in built:
        bm.faces.new(tuple(quad))


def _replace_triples(bm, ring: list, normals: dict, split_verts: set) -> None:
    built = []
    for face in ring:
        is_new = lambda vert, marks=split_verts: vert in marks
        parts = loop_parts(_face_loops(face), is_new)
        normal = normals.get(face) or face.normal
        for quad in quads_3_to_1(parts):
            built.append(_align(quad, normal))
    _delete_faces(bm, list(ring))
    for quad in built:
        bm.faces.new(tuple(quad))


def _validate(bm) -> None:
    for face in bm.faces:
        if len(face.verts) != 4:
            raise FocusRefineError(f"refinement left a {len(face.verts)}-gon")
    for edge in bm.edges:
        linked = len(edge.link_faces)
        if linked != 2:
            raise FocusRefineError(f"refinement left an edge with {linked} faces")
    for vert in bm.verts:
        if not vert.is_manifold or not vert.link_edges:
            raise FocusRefineError("refinement left a non-manifold vertex")


def _surface_tree(obj):
    import numpy as np
    from mathutils.bvhtree import BVHTree

    mesh = obj.data
    mesh.update()
    mesh.calc_loop_triangles()
    count = len(mesh.vertices)
    coords = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", coords.ravel())
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    hom = np.ones((count, 4), dtype=np.float64)
    hom[:, :3] = coords
    world = hom @ matrix.T
    triangles = [
        (int(tri.vertices[0]), int(tri.vertices[1]), int(tri.vertices[2]))
        for tri in mesh.loop_triangles
    ]
    if not triangles:
        raise FocusRefineError("focus projection needs a mesh with faces")
    points = [tuple(float(value) for value in row) for row in world[:, :3]]
    tree = BVHTree.FromPolygons(points, triangles, all_triangles=True)
    return tree, matrix


def _project(verts: list, tree, matrix) -> None:
    import numpy as np
    from mathutils import Vector

    inverse = np.linalg.inv(np.array(matrix, dtype=np.float64))
    for vert in verts:
        local = np.array((vert.co.x, vert.co.y, vert.co.z, 1.0), dtype=np.float64)
        world = local @ np.array(matrix, dtype=np.float64).T
        found = tree.find_nearest(Vector((float(world[0]), float(world[1]), float(world[2]))))
        if found is None or found[0] is None:
            continue
        location = found[0]
        lifted = np.array((location.x, location.y, location.z, 1.0), dtype=np.float64)
        back = lifted @ inverse.T
        vert.co = Vector((float(back[0]), float(back[1]), float(back[2])))


def _smooth(verts: list, iterations: int = 2, factor: float = 0.35) -> None:
    from mathutils import Vector

    for _iteration in range(iterations):
        targets = {}
        for vert in verts:
            neighbors = [edge.other_vert(vert).co.copy() for edge in vert.link_edges]
            if not neighbors:
                continue
            average = sum(neighbors, Vector()) / len(neighbors)
            targets[vert] = vert.co.lerp(average, factor)
        for vert, target in targets.items():
            vert.co = target


def refine_mesh(obj, face_indices: list[int], *, levels: int = 1, ratio: int | None = None, source=None) -> dict:
    """Subdivide ``face_indices`` and step the surrounding ring down.

    ``ratio`` 2 is a 2:1 step and requires an even ring. ``ratio`` 3 is a 3:1
    step and fits any region. ``ratio`` None uses 2:1 when the ring pairs and
    3:1 otherwise. ``levels`` repeats the step on the interior of the patch.
    ``source`` receives the new vertices by shrinkwrap. The original vertices
    stay where they are.
    """
    import bmesh

    if ratio not in (None, 2, 3):
        raise FocusRefineError(f"ratio must be 2, 3, or omitted, got {ratio}")
    if levels < 1:
        raise FocusRefineError("levels must be at least 1")
    if not face_indices:
        raise FocusRefineError("focus region is empty")
    tree = None
    if source is not None:
        tree, _matrix = _surface_tree(source)
    bm = bmesh.new()
    patterns: list[str] = []
    split_verts: set = set()
    try:
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        if any(index < 0 or index >= len(bm.faces) for index in face_indices):
            raise FocusRefineError("focus face index is outside the mesh")
        selected = [bm.faces[index] for index in face_indices]
        for index in range(levels):
            segments = _choose_segments(selected, ratio)
            patterns.append("3:1" if segments == 3 else "2:1")
            fresh: set = set()
            selected = _refine_once(bm, selected, segments, fresh)
            split_verts.update(fresh)
            if not selected:
                raise FocusRefineError("refinement removed the focus faces")
            if index + 1 < levels:
                selected = _strict_interior(selected)
                if not selected:
                    raise FocusRefineError("focus region has no interior face for the next level")
        if tree is not None and split_verts:
            _project(list(split_verts), tree, source.matrix_world)
            _smooth(list(split_verts))
            _project(list(split_verts), tree, source.matrix_world)
        import bmesh as bmesh_mod

        bmesh_mod.ops.recalc_face_normals(bm, faces=list(bm.faces))
        _validate(bm)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()
    pattern = patterns[0] if len(set(patterns)) == 1 else "+".join(patterns)
    return {
        "applied": True,
        "pattern": pattern,
        "levels": int(levels),
        "passes": int(levels),
        "faces": int(len(obj.data.polygons)),
        "new_vertices": int(len(split_verts)),
        "region_faces": int(len(face_indices)),
    }


def _vertex_weights(source, names: list[str]) -> tuple[list[str], "object"]:
    import numpy as np
    from ..sculpt.fields import attribute_name

    count = len(source.data.vertices)
    weights = np.zeros(count, dtype=np.float64)
    resolved = []
    for name in names:
        group = source.vertex_groups.get(name) if source.vertex_groups else None
        if group is not None:
            column = np.zeros(count, dtype=np.float64)
            for index in range(count):
                try:
                    column[index] = float(group.weight(index))
                except RuntimeError:
                    column[index] = 0.0
            weights = np.maximum(weights, column)
            resolved.append(name)
            continue
        attribute = attribute_name(name)
        attr = source.data.attributes.get(attribute)
        if attr is not None and attr.domain == "POINT" and attr.data_type == "FLOAT" and len(attr.data) == count:
            column = np.empty(count, dtype=np.float32)
            if count:
                attr.data.foreach_get("value", column)
            weights = np.maximum(weights, column.astype(np.float64))
            resolved.append(name)
    missing = [name for name in names if name not in resolved]
    return missing, weights


def mask_face_indices(result, source, names: list[str], *, minimum: float = 0.5) -> tuple[list[str], list[int]]:
    """Faces of ``result`` whose corners land on a masked source vertex.

    A corner samples the nearest source vertex. A face is in the region when
    every corner is at or above ``minimum``.
    """
    import numpy as np
    from mathutils.kdtree import KDTree

    missing, weights = _vertex_weights(source, names)
    if missing or not len(source.data.vertices):
        return missing, []
    count = len(source.data.vertices)
    coords = np.empty((count, 3), dtype=np.float64)
    source.data.vertices.foreach_get("co", coords.ravel())
    matrix = np.array(source.matrix_world, dtype=np.float64)
    hom = np.ones((count, 4), dtype=np.float64)
    hom[:, :3] = coords
    world = (hom @ matrix.T)[:, :3]
    tree = KDTree(count)
    for index, point in enumerate(world):
        tree.insert(point, index)
    tree.balance()
    result_count = len(result.data.vertices)
    result_co = np.empty((result_count, 3), dtype=np.float64)
    if result_count:
        result.data.vertices.foreach_get("co", result_co.ravel())
    result_matrix = np.array(result.matrix_world, dtype=np.float64)
    result_h = np.ones((result_count, 4), dtype=np.float64)
    result_h[:, :3] = result_co
    result_world = (result_h @ result_matrix.T)[:, :3]
    sampled = np.zeros(result_count, dtype=np.float64)
    for index, point in enumerate(result_world):
        _co, source_index, _dist = tree.find(point)
        if source_index is None:
            continue
        sampled[index] = float(weights[int(source_index)])
    chosen = []
    mesh = result.data
    for poly in mesh.polygons:
        corners = [int(index) for index in poly.vertices]
        if corners and all(sampled[index] >= minimum for index in corners):
            chosen.append(int(poly.index))
    return [], chosen


def worst_face_indices(result, source, *, radius: float) -> list[int]:
    """Faces around the farthest result vertex, limited to a local patch."""
    import numpy as np

    tree, matrix = _surface_tree(source)
    count = len(result.data.vertices)
    if count == 0 or radius <= 0.0:
        return []
    coords = np.empty((count, 3), dtype=np.float64)
    result.data.vertices.foreach_get("co", coords.ravel())
    result_matrix = np.array(result.matrix_world, dtype=np.float64)
    hom = np.ones((count, 4), dtype=np.float64)
    hom[:, :3] = coords
    world = (hom @ result_matrix.T)[:, :3]
    from mathutils import Vector

    distances = np.empty(count, dtype=np.float64)
    for index, point in enumerate(world):
        found = tree.find_nearest(Vector((float(point[0]), float(point[1]), float(point[2]))))
        distances[index] = float(found[3]) if found is not None and found[0] is not None else 0.0
    worst = int(np.argmax(distances))
    cutoff = max(float(np.quantile(distances, 0.95)), float(distances[worst]) * 0.5)
    center = world[worst]
    span = float(radius) * 0.2
    chosen_verts = {
        index
        for index, dist in enumerate(distances)
        if dist >= cutoff and float(np.linalg.norm(world[index] - center)) <= span
    }
    if worst not in chosen_verts:
        chosen_verts.add(worst)
    faces = []
    for poly in result.data.polygons:
        corners = [int(index) for index in poly.vertices]
        if len(corners) == 4 and any(index in chosen_verts for index in corners):
            faces.append(int(poly.index))
    if len(faces) > max(1, len(result.data.polygons) // 5):
        faces = [
            int(poly.index)
            for poly in result.data.polygons
            if worst in [int(index) for index in poly.vertices] and len(poly.vertices) == 4
        ]
    return faces
