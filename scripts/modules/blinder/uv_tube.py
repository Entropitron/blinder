# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tube unwrap with a rotation-minimizing frame.

Default U is angle times the station radius and default V is arc length along
the centerline, both in world metres, then scaled so texel density is
`texture_size * sqrt(uv_area / world_area)`. U is centered on zero: angle zero
is the seam side the caller names. When ``pattern_repeat`` is set, U is in
repeats and V is arc length divided by that repeat, so one UV unit is one
repeat. In that mode V is one value per vertex. Past an open end of the
centerline, arc length continues along the end tangent. The closed ends of a
tube are unwrapped as caps: V continues past the rim by the inward distance,
so the rim meets the wall. With the option off, arc length still continues
past an open end, and a zero-span end face takes its V extent from the wall
radius. The seam sits on the side the caller names. Nested shells
follow the outer shell. A folded lip is cut at the turnaround from either
end. A closed tube with two capped ends is walked from one cap to the other.
A closed loop with no ends, such as a torus, raises ``ValueError``.
A branch, or a region that is not tube-like, raises ``ValueError``.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .uv_metric import _ensure_uv_layer, _mesh_arrays, _require_positive, _uv_array, _world_vertices

_EPS = 1e-12
_LAYOUT_UNSET = object()

DESCRIPTION = (
    "Unwrap a tubular mesh or face region along a centerline. "
    "The frame is rotation-minimizing (parallel transport). "
    "U is angle times the station radius and V is arc length, both in world metres "
    "at metric texel density. U is centered on zero, with angle zero on the seam side. "
    "seam is a world direction naming the seam side. "
    "centerline is optional; omitted, the centerline is extracted from the region. "
    "Nested shells, joined or separate, follow the outer shell. "
    "A folded lip that runs back down the inside is cut at the turnaround, "
    "whether the walk starts at the lip or at the root. "
    "A closed tube with two capped ends is walked from one cap to the other. "
    "A closed loop with no ends, such as a torus, returns an error. "
    "A branch or junction, or a region that is not tube-like, returns an error. "
    "pattern_repeat is optional, in world metres, and off by default. "
    "When set, U is in repeats, centered on zero, and spans one whole number of "
    "repeats chosen from the median circumference, so a tiled pattern meets at the seam. "
    "V is then arc length divided by pattern_repeat, so one UV unit is one repeat "
    "and a square pattern needs no extra scale. Density varies with taper. "
    "When pattern_repeat is off, V stays arc length at metric density, continued past an open centerline end. "
    "When pattern_repeat is set, V is one value per vertex, including past an open centerline end and on a closed end cap. "
    "Zero or negative sizes are rejected."
)


def _as_vec3(name: str, value: Any) -> np.ndarray:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must be three numbers")
    vec = np.array([float(value[0]), float(value[1]), float(value[2])], dtype=np.float64)
    if not np.all(np.isfinite(vec)):
        raise ValueError(f"{name} must be finite")
    return vec


def _normalize(vec: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vec))
    if length <= _EPS:
        raise ValueError("direction is degenerate")
    return vec / length


def mesh_world(obj) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    local, loop_verts, loop_start, loop_total = _mesh_arrays(obj.data)
    return _world_vertices(obj, local), loop_verts, loop_start, loop_total


def face_vertices(loop_verts, loop_start, loop_total, face_index: int) -> np.ndarray:
    start = int(loop_start[face_index])
    count = int(loop_total[face_index])
    return loop_verts[start : start + count]


def region_faces(face_count: int, faces: Iterable[int] | None) -> np.ndarray:
    if faces is None:
        return np.arange(face_count, dtype=np.int32)
    chosen = []
    seen = set()
    for item in faces:
        if isinstance(item, bool) or not isinstance(item, (int, np.integer)):
            raise ValueError("faces must be integer face indices")
        index = int(item)
        if index < 0 or index >= face_count:
            raise ValueError(f"face index {index} is outside the mesh")
        if index not in seen:
            seen.add(index)
            chosen.append(index)
    if not chosen:
        raise ValueError("faces must name at least one face")
    return np.asarray(chosen, dtype=np.int32)


def _region_graph(loop_verts, loop_start, loop_total, faces: np.ndarray, vert_count: int):
    used = np.zeros(vert_count, dtype=bool)
    adjacency: list[set[int]] = [set() for _ in range(vert_count)]
    edge_faces: dict[tuple[int, int], int] = {}
    for face_index in faces:
        verts = face_vertices(loop_verts, loop_start, loop_total, int(face_index))
        count = len(verts)
        if count < 3:
            continue
        for offset in range(count):
            a = int(verts[offset])
            b = int(verts[(offset + 1) % count])
            used[a] = True
            used[b] = True
            adjacency[a].add(b)
            adjacency[b].add(a)
            key = (a, b) if a < b else (b, a)
            edge_faces[key] = edge_faces.get(key, 0) + 1
    boundary = [key for key, count in edge_faces.items() if count == 1]
    return used, adjacency, boundary


def _boundary_loops(boundary: list[tuple[int, int]]) -> list[list[int]]:
    adj: dict[int, list[int]] = {}
    for a, b in boundary:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    unused = set(adj)
    loops: list[list[int]] = []
    while unused:
        start = unused.pop()
        loop = [start]
        prev = None
        current = start
        guard = 0
        while guard < len(adj) + 2:
            guard += 1
            nxts = [item for item in adj[current] if item != prev]
            if not nxts:
                break
            nxt = nxts[0]
            if nxt == start:
                break
            if nxt in loop:
                break
            loop.append(nxt)
            unused.discard(nxt)
            prev, current = current, nxt
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def _centroid(points: np.ndarray) -> np.ndarray:
    return points.mean(axis=0)


def _face_components(loop_verts, loop_start, loop_total, faces: np.ndarray) -> list[np.ndarray]:
    """Split a face region into edge-connected components."""
    parent = {int(face): int(face) for face in faces}

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    edge_face: dict[tuple[int, int], int] = {}
    for face_index in faces:
        face_index = int(face_index)
        verts = face_vertices(loop_verts, loop_start, loop_total, face_index)
        count = len(verts)
        for offset in range(count):
            a = int(verts[offset])
            b = int(verts[(offset + 1) % count])
            key = (a, b) if a < b else (b, a)
            other = edge_face.get(key)
            if other is None:
                edge_face[key] = face_index
            else:
                ra, rb = find(face_index), find(other)
                if ra != rb:
                    parent[rb] = ra
    groups: dict[int, list[int]] = {}
    for face_index in faces:
        groups.setdefault(find(int(face_index)), []).append(int(face_index))
    return [np.asarray(group, dtype=np.int32) for group in groups.values()]


def _loop_radius(world: np.ndarray, loop: list[int]) -> float:
    points = world[np.asarray(loop, dtype=np.int32)]
    center = points.mean(axis=0)
    return float(np.median(np.linalg.norm(points - center, axis=1)))


def _component_shell(world, loop_verts, loop_start, loop_total, faces, vert_count) -> dict[str, Any]:
    used, adjacency, boundary = _region_graph(loop_verts, loop_start, loop_total, faces, vert_count)
    loops = _boundary_loops(boundary)
    indices = np.flatnonzero(used)
    radius = 0.0
    if loops:
        radius = float(np.median([_loop_radius(world, loop) for loop in loops]))
    elif indices.size:
        points = world[indices]
        radius = float(np.median(np.linalg.norm(points - points.mean(axis=0), axis=1)))
    return {
        "faces": faces,
        "used": used,
        "adjacency": adjacency,
        "loops": loops,
        "indices": indices,
        "radius": radius,
    }


def _shells_are_nested(world: np.ndarray, line: np.ndarray, outer_radius: float, inner: dict[str, Any]) -> bool:
    """True when the smaller shell lies inside the outer centerline."""
    if inner["indices"].size < 8 or outer_radius <= _EPS:
        return False
    if float(inner["radius"]) >= outer_radius * 0.98:
        return False
    _s, _closest, _tangent, dist = _closest_on_polyline_many(world[inner["indices"]], line)
    return float(np.median(dist)) < outer_radius * 0.92


def _face_normal(world, loop_verts, loop_start, loop_total, face_index: int) -> np.ndarray:
    """Newell normal. A bent quad's first triangle can point the wrong way."""
    verts = face_vertices(loop_verts, loop_start, loop_total, face_index)
    points = world[verts]
    normal = np.zeros(3, dtype=np.float64)
    for index in range(len(points)):
        current = points[index]
        nxt = points[(index + 1) % len(points)]
        normal[0] += (current[1] - nxt[1]) * (current[2] + nxt[2])
        normal[1] += (current[2] - nxt[2]) * (current[0] + nxt[0])
        normal[2] += (current[0] - nxt[0]) * (current[1] + nxt[1])
    length = float(np.linalg.norm(normal))
    if length <= _EPS:
        return np.zeros(3)
    return normal / length


def _face_area(world, loop_verts, loop_start, loop_total, face_index: int) -> float:
    verts = face_vertices(loop_verts, loop_start, loop_total, face_index)
    points = world[verts]
    area = 0.0
    for offset in range(1, len(points) - 1):
        area += 0.5 * float(np.linalg.norm(np.cross(points[offset] - points[0], points[offset + 1] - points[0])))
    return area


def _outer_sheet_faces(world, loop_verts, loop_start, loop_total, faces: np.ndarray) -> np.ndarray | None:
    """Outer wall of a joined hollow tube.

    Faces stay in one sheet while neighboring normals agree. End annuli meet the
    walls at a sharp angle, so each wall is its own sheet. The outer wall is the
    sheet with the larger area. A single-wall tube is one sheet and is left alone.
    """
    faces = np.asarray(faces, dtype=np.int32)
    if faces.size < 16:
        return None
    normals = {
        int(face): _face_normal(world, loop_verts, loop_start, loop_total, int(face))
        for face in faces
    }
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for face in faces:
        face = int(face)
        verts = face_vertices(loop_verts, loop_start, loop_total, face)
        for offset in range(len(verts)):
            a = int(verts[offset])
            b = int(verts[(offset + 1) % len(verts)])
            key = (a, b) if a < b else (b, a)
            edge_faces.setdefault(key, []).append(face)
    unused = {int(face) for face in faces}
    sheets: list[tuple[float, list[int]]] = []
    while unused:
        seed = unused.pop()
        sheet = [seed]
        stack = [seed]
        while stack:
            current = stack.pop()
            verts = face_vertices(loop_verts, loop_start, loop_total, current)
            for offset in range(len(verts)):
                a = int(verts[offset])
                b = int(verts[(offset + 1) % len(verts)])
                key = (a, b) if a < b else (b, a)
                for other in edge_faces.get(key, []):
                    if other not in unused:
                        continue
                    # Absolute agreement keeps a wall together when a bent quad flips,
                    # and still stops at an end annulus, whose normal is perpendicular.
                    if abs(float(np.dot(normals[current], normals[other]))) < 0.35:
                        continue
                    unused.remove(other)
                    sheet.append(other)
                    stack.append(other)
        area = sum(_face_area(world, loop_verts, loop_start, loop_total, face) for face in sheet)
        sheets.append((area, sheet))
    if len(sheets) < 2:
        return None
    sheets.sort(key=lambda item: item[0], reverse=True)
    outer_area, outer = sheets[0]
    inner_area, inner = sheets[1]
    # The second wall must be a real shell, not a small cap or a fold.
    if len(outer) < 8 or len(inner) < 8:
        return None
    if inner_area < outer_area * 0.2 or len(outer) > int(faces.size * 0.85):
        return None
    return np.asarray(sorted(outer), dtype=np.int32)


def _polyline_span(line: np.ndarray) -> float:
    if len(line) < 2:
        return 0.0
    return float(np.sum(np.linalg.norm(np.diff(line, axis=0), axis=1)))


def _near_count(points: np.ndarray, reference: np.ndarray, radius: float) -> int:
    near = 0
    limit = radius * 1.35
    for point in points:
        if float(np.min(np.linalg.norm(reference - point, axis=1))) <= limit:
            near += 1
    return near


def _cut_turnaround(line: np.ndarray, radius: float) -> tuple[np.ndarray, bool]:
    """Drop the short fold at a lip, whether it sits before or after the long run.

    The walk can start at either open end. A short prefix that doubles back is
    the inner lip when the walk starts inside; a short tail is the same fold
    when the walk starts at the root. The long outer run is kept.
    """
    if len(line) < 6 or radius <= _EPS:
        return line, False
    deltas = np.diff(line, axis=0)
    lengths = np.linalg.norm(deltas, axis=1)
    for index in range(1, len(deltas)):
        if lengths[index - 1] <= _EPS or lengths[index] <= _EPS:
            continue
        previous = deltas[index - 1] / lengths[index - 1]
        current = deltas[index] / lengths[index]
        if float(np.dot(previous, current)) > -0.15:
            continue
        prefix = line[: index + 1]
        tail = line[index + 1 :]
        if len(tail) < 2 or len(prefix) < 2:
            continue
        prefix_len = _polyline_span(prefix)
        tail_len = _polyline_span(line[index:])
        # Tail fold: the walk reached the lip and then ran back down the inside.
        if tail_len < prefix_len:
            near = _near_count(tail, prefix, radius)
            if near >= max(2, int(math.ceil(0.7 * len(tail)))):
                return prefix, True
        # Prefix fold: the walk started inside the lip and then ran out to the root.
        if prefix_len < tail_len:
            near = _near_count(prefix, line[index:], radius)
            if near >= max(2, int(math.ceil(0.7 * len(prefix)))):
                return line[index:], True
    return line, False


def extract_centerline(
    world: np.ndarray,
    loop_verts,
    loop_start,
    loop_total,
    faces: np.ndarray,
    layout: Any = _LAYOUT_UNSET,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Walk a tube from one end, or around a closed tube, and return centerline samples.

    Nested shells, joined or disconnected, follow the outer shell. A folded lip
    that runs back down the inside is cut at the turnaround, from either end.
    A closed tube with two capped ends is walked from one cap to the other.
    A closed loop with no ends, such as a torus, is rejected.
    A branch or junction is rejected.
    """
    faces = np.asarray(faces, dtype=np.int32)
    components = _face_components(loop_verts, loop_start, loop_total, faces)
    shells = [
        _component_shell(world, loop_verts, loop_start, loop_total, component, len(world))
        for component in components
    ]
    shells = [shell for shell in shells if shell["indices"].size >= 8]
    if not shells:
        raise ValueError("region is not tube-like: too few vertices")

    for shell in shells:
        ends = len(shell["loops"])
        if ends in (0, 2, 4):
            continue
        if ends >= 3:
            raise ValueError(
                f"region is not tube-like: branch or junction, found {ends} open ends"
            )
        raise ValueError(
            f"region is not tube-like: expected 0 or 2 open ends, found {ends}"
        )

    shells.sort(key=lambda shell: shell["radius"], reverse=True)
    outer = shells[0]
    joined_hollow = False
    # A capped layout is only returned when the region is one closed shell with
    # no separated outer sheet, so that search does not need to run again.
    sheet_known_absent = isinstance(layout, dict)
    if len(shells) == 1 and len(outer["loops"]) in (0, 4) and not sheet_known_absent:
        sheet = _outer_sheet_faces(world, loop_verts, loop_start, loop_total, outer["faces"])
        if sheet is not None:
            outer = _component_shell(world, loop_verts, loop_start, loop_total, sheet, len(world))
            joined_hollow = True
            shells = [outer]
    walk = outer
    walk_used = outer["used"]
    loops = outer["loops"]
    if joined_hollow and len(loops) == 4:
        ranked = sorted(loops, key=lambda loop: _loop_radius(world, loop), reverse=True)
        loops = ranked[:2]

    points = world[outer["indices"]]
    span = float(np.linalg.norm(points.max(axis=0) - points.min(axis=0)))
    if span <= _EPS:
        raise ValueError("region is not tube-like: degenerate bounds")

    if len(loops) == 2:
        rings = _rings_from_seeds(loops[0], walk["adjacency"], walk_used)
        closed = False
    elif len(outer["loops"]) == 0:
        if joined_hollow and len(loops) == 2:
            rings = _rings_from_seeds(loops[0], walk["adjacency"], walk_used)
            closed = False
        else:
            if layout is _LAYOUT_UNSET:
                capped = _capped_tube_layout(
                    world, loop_verts, loop_start, loop_total, outer
                )
            else:
                capped = layout
            if capped is None:
                raise ValueError("region is not tube-like: closed loop has no ends")
            rings = capped["rings"]
            closed = True
    else:
        raise ValueError(
            f"region is not tube-like: expected 0 or 2 open ends, found {len(outer['loops'])}"
        )
    samples = []
    ring_radii = []
    for ring in rings:
        if len(ring) < 3:
            continue
        ring_points = world[np.asarray(ring, dtype=np.int32)]
        center = _centroid(ring_points)
        samples.append(center)
        ring_radii.append(float(np.median(np.linalg.norm(ring_points - center, axis=1))))
    if len(samples) < 2:
        raise ValueError("region is not tube-like: centerline could not be extracted")
    line = np.asarray(samples, dtype=np.float64)
    kept = [line[0]]
    kept_radii = [ring_radii[0]]
    for sample, radius in zip(line[1:], ring_radii[1:]):
        if float(np.linalg.norm(sample - kept[-1])) > span * 1e-4:
            kept.append(sample)
            kept_radii.append(radius)
    line = np.asarray(kept, dtype=np.float64)
    if len(line) < 2:
        raise ValueError("region is not tube-like: centerline is too short")
    median_radius = float(np.median(kept_radii)) if kept_radii else 0.0
    line, cut = _cut_turnaround(line, median_radius)
    if len(line) < 2:
        raise ValueError("region is not tube-like: centerline is too short")
    nested = 2 if joined_hollow else 1
    if len(shells) > 1:
        for inner in shells[1:]:
            if not _shells_are_nested(world, line, median_radius, inner):
                raise ValueError(
                    "region is not tube-like: separate shells are not nested"
                )
            nested += 1
    check = world[np.flatnonzero(walk_used)]
    _assert_tube_like(check, line)
    return line, {
        "samples": int(len(line)),
        "closed": closed,
        "ends": len(outer["loops"]),
        "shells": nested,
        "turnaround_cut": cut,
        "extracted": True,
    }


def _rings_from_seeds(seeds: list[int], adjacency: list[set[int]], used: np.ndarray) -> list[list[int]]:
    """Group region vertices into rings by graph distance from the start loop."""
    dist = {int(seed): 0 for seed in seeds}
    queue = [int(seed) for seed in seeds]
    head = 0
    while head < len(queue):
        current = queue[head]
        head += 1
        for nxt in adjacency[current]:
            if not used[nxt] or nxt in dist:
                continue
            dist[nxt] = dist[current] + 1
            queue.append(nxt)
    if not dist:
        return []
    rings: list[list[int]] = [[] for _ in range(max(dist.values()) + 1)]
    for vert, level in dist.items():
        rings[level].append(vert)
    return rings


def _geom_key(world: np.ndarray, vert: int) -> tuple[float, float, float]:
    return (float(world[vert, 0]), float(world[vert, 1]), float(world[vert, 2]))


def _pick_geom_vertex(world: np.ndarray, candidates) -> int:
    chosen = None
    best = None
    for vert in candidates:
        key = _geom_key(world, int(vert))
        if best is None or key < best:
            best = key
            chosen = int(vert)
    if chosen is None:
        raise ValueError("region is not tube-like: closed region has no ring")
    return chosen


def _bfs_vertex_dist(adjacency, used: np.ndarray, seeds) -> dict[int, int]:
    dist = {int(seed): 0 for seed in seeds}
    queue = [int(seed) for seed in seeds]
    head = 0
    while head < len(queue):
        current = queue[head]
        head += 1
        for nxt in adjacency[current]:
            nxt = int(nxt)
            if used[nxt] and nxt not in dist:
                dist[nxt] = dist[current] + 1
                queue.append(nxt)
    return dist


def _graph_diameter_tips(world, used, adjacency) -> tuple[int, int, dict[int, int], dict[int, int]]:
    """Diameter ends of a closed region. Ties break on position, not vertex order."""
    indices = np.flatnonzero(used)
    points = world[indices]
    center = points.mean(axis=0)
    dist2 = np.sum((points - center) ** 2, axis=1)
    farthest = float(np.max(dist2))
    tied = [int(indices[i]) for i in range(len(indices)) if float(dist2[i]) >= farthest - 1e-12]
    start = _pick_geom_vertex(world, tied)
    from_start = _bfs_vertex_dist(adjacency, used, [start])
    reach = max(from_start.values())
    tip_a = _pick_geom_vertex(world, [vert for vert, dist in from_start.items() if dist == reach])
    dist_a = _bfs_vertex_dist(adjacency, used, [tip_a])
    reach = max(dist_a.values())
    tip_b = _pick_geom_vertex(world, [vert for vert, dist in dist_a.items() if dist == reach])
    dist_b = _bfs_vertex_dist(adjacency, used, [tip_b])
    return tip_a, tip_b, dist_a, dist_b


def _mid_tube_vertex(world, dist_a, dist_b, diameter: int, blocked: set[int]) -> int | None:
    half = 0.5 * float(diameter)
    chosen = None
    best = None
    for vert, value in dist_a.items():
        if vert in blocked or vert not in dist_b:
            continue
        score = abs(float(value) - half) + abs(float(dist_b[vert]) - half)
        key = (score, _geom_key(world, vert))
        if best is None or key < best:
            best = key
            chosen = int(vert)
    return chosen


def _tube_axis_at(vert, world, adjacency, dist_a) -> np.ndarray | None:
    plus = [nb for nb in adjacency[vert] if dist_a.get(int(nb), dist_a[vert]) > dist_a[vert]]
    minus = [nb for nb in adjacency[vert] if dist_a.get(int(nb), dist_a[vert]) < dist_a[vert]]
    if not plus or not minus:
        return None
    direction = world[np.asarray(plus, dtype=np.int32)].mean(axis=0) - world[np.asarray(minus, dtype=np.int32)].mean(axis=0)
    length = float(np.linalg.norm(direction))
    if length <= _EPS:
        return None
    return direction / length


def _circumference_loop(seed, world, adjacency, dist_a) -> list[int]:
    """Walk once around the tube from a mid vertex, staying across the axis."""
    axis = _tube_axis_at(seed, world, adjacency, dist_a)
    if axis is None:
        return []
    first = None
    best = None
    for nb in adjacency[seed]:
        nb = int(nb)
        delta = world[nb] - world[seed]
        align = abs(float(np.dot(delta, axis)))
        key = (align, _geom_key(world, nb))
        if best is None or key < best:
            best = key
            first = nb
    if first is None:
        return []
    loop = [int(seed)]
    prev = int(seed)
    current = first
    guard = 0
    limit = max(8, len(dist_a) + 2)
    while current != seed and guard < limit:
        guard += 1
        loop.append(current)
        incoming = world[current] - world[prev]
        length = float(np.linalg.norm(incoming))
        if length <= _EPS:
            return []
        incoming = incoming / length
        local_axis = _tube_axis_at(current, world, adjacency, dist_a)
        if local_axis is None:
            local_axis = axis
        chosen = None
        best = None
        for nb in adjacency[current]:
            nb = int(nb)
            if nb == prev:
                continue
            delta = world[nb] - world[current]
            norm = float(np.linalg.norm(delta))
            if norm <= _EPS:
                continue
            direction = delta / norm
            score = float(np.dot(direction, incoming)) - 1.5 * abs(float(np.dot(direction, local_axis)))
            if nb == seed and len(loop) >= 6:
                score += 2.0
            key = (score, tuple(-value for value in _geom_key(world, nb)))
            if best is None or key > best:
                best = key
                chosen = nb
        if chosen is None:
            return []
        prev, current = current, chosen
    if current != seed or len(loop) < 6 or len(set(loop)) != len(loop):
        return []
    return loop


def _sorted_neighbors(world, adjacency, vert: int) -> list[int]:
    return sorted((int(nb) for nb in adjacency[vert]), key=lambda nb: _geom_key(world, nb))


def _plane_residual(points: np.ndarray) -> float:
    center = points.mean(axis=0)
    centered = points - center
    _u, _s, basis = np.linalg.svd(centered, full_matrices=False)
    return float(np.max(np.abs(centered @ basis[-1])))


def _planar_circumference_loop(seed: int, first: int, world, adjacency) -> list[int]:
    """Walk a closed loop that stays in one plane, used when the axis walk misses the ring."""
    loop = [int(seed), int(first)]
    prev = int(seed)
    current = int(first)
    guard = 0
    limit = len(adjacency) + 2
    while current != seed and guard < limit:
        guard += 1
        if current in loop[:-1]:
            return []
        incoming = world[current] - world[prev]
        length = float(np.linalg.norm(incoming))
        if length <= _EPS:
            return []
        incoming = incoming / length
        chosen = None
        best = None
        plane_points = world[np.asarray(loop, dtype=np.int32)]
        for nb in adjacency[current]:
            nb = int(nb)
            if nb == prev or (nb in loop and nb != seed):
                continue
            delta = world[nb] - world[current]
            norm = float(np.linalg.norm(delta))
            if norm <= _EPS:
                continue
            straight = float(np.dot(delta / norm, incoming))
            if len(loop) >= 3:
                residual = _plane_residual(np.vstack([plane_points, world[nb]]))
                key = (residual, -straight, _geom_key(world, nb))
            else:
                key = (-straight, _geom_key(world, nb))
            # Prefer closing once the loop is long enough to be a ring.
            if nb == seed and len(loop) >= 6:
                key = (-1.0,) + key
            if best is None or key < best:
                best = key
                chosen = nb
        if chosen is None:
            return []
        if chosen == seed:
            return loop if len(loop) >= 6 else []
        loop.append(chosen)
        prev, current = current, chosen
    return []


def _ranked_mid_vertices(world, dist_a, dist_b, diameter: int, blocked: set[int], count: int) -> list[int]:
    half = 0.5 * float(diameter)
    scored = []
    for vert, value in dist_a.items():
        if vert in blocked or vert not in dist_b:
            continue
        score = abs(float(value) - half) + abs(float(dist_b[vert]) - half)
        scored.append((score, _geom_key(world, int(vert)), int(vert)))
    scored.sort()
    return [vert for _score, _key, vert in scored[:count]]


def _next_tube_ring(
    ring, world, adjacency, axis, previous: set[int] | None, dist_tip=None
) -> list[int] | None:
    """Next ring around the tube, including where a few vertices have valence 5."""
    ring_set = set(int(vert) for vert in ring)
    tip_limit = None
    if dist_tip is not None:
        tip_limit = max(int(dist_tip[int(vert)]) for vert in ring)
    candidates: set[int] = set()
    for vert in ring:
        for nb in _sorted_neighbors(world, adjacency, int(vert)):
            if nb in ring_set or (previous is not None and nb in previous):
                continue
            # A chord to the far tip can lean across a coarse ring. Keep the side
            # that does not move farther from that tip.
            if tip_limit is not None and int(dist_tip.get(nb, tip_limit + 1)) > tip_limit:
                continue
            delta = world[nb] - world[int(vert)]
            length = float(np.linalg.norm(delta))
            if length <= _EPS:
                continue
            if float(np.dot(delta / length, axis)) > 0.15:
                candidates.add(nb)
    if len(candidates) < 6:
        return None
    adjacency_c = {
        vert: [nb for nb in _sorted_neighbors(world, adjacency, vert) if nb in candidates]
        for vert in candidates
    }
    start = _pick_geom_vertex(world, candidates)
    # Walk the candidate cycle. A clean ring has degree 2. A valence change can
    # add a short side branch, so prefer the unused neighbor that continues straight.
    order = [start]
    prev = None
    current = start
    guard = 0
    limit = len(candidates) + 2
    while guard < limit:
        guard += 1
        options = [nb for nb in adjacency_c[current] if nb != prev]
        if not options:
            return None
        if len(options) == 1:
            chosen = options[0]
        else:
            incoming = world[current] - world[prev] if prev is not None else axis
            best = None
            chosen = None
            for nb in options:
                delta = world[nb] - world[current]
                length = float(np.linalg.norm(delta))
                if length <= _EPS:
                    continue
                score = float(np.dot(delta / length, incoming / max(float(np.linalg.norm(incoming)), _EPS)))
                key = (score, tuple(-value for value in _geom_key(world, nb)))
                if best is None or key > best:
                    best = key
                    chosen = nb
            if chosen is None:
                return None
        if chosen == start:
            break
        if chosen in order:
            return None
        order.append(chosen)
        prev, current = current, chosen
    else:
        return None
    if len(order) < 6 or len(set(order)) != len(order):
        return None
    if start not in adjacency_c[order[-1]]:
        return None
    return order


def _walk_rings_both_ways(
    loop, world, adjacency, tip_a: int, tip_b: int, diameter: int, dist_a=None, dist_b=None
) -> tuple[list[list[int]], bool]:
    """Advance a ring toward both diameter ends. The flag is true when the walks meet."""
    start = [int(vert) for vert in loop]
    start_set = set(start)
    center = world[np.asarray(start, dtype=np.int32)].mean(axis=0)

    def walk_toward(tip: int, dist_tip) -> tuple[list[list[int]], bool]:
        axis = world[tip] - center
        length = float(np.linalg.norm(axis))
        if length <= _EPS:
            return [], False
        axis = axis / length
        rings: list[list[int]] = []
        current = start
        previous = None
        prev_center = center
        seen = {frozenset(start)}
        for _step in range(diameter + 2):
            advanced = _next_tube_ring(current, world, adjacency, axis, previous, dist_tip)
            if advanced is None:
                break
            key = frozenset(advanced)
            if key in seen or key == frozenset(start_set):
                return rings, True
            rings.append(advanced)
            seen.add(key)
            new_center = world[np.asarray(advanced, dtype=np.int32)].mean(axis=0)
            delta = new_center - prev_center
            step = float(np.linalg.norm(delta))
            if step <= _EPS:
                break
            axis = delta / step
            previous = set(current)
            current = advanced
            prev_center = new_center
        return rings, False

    back, met_back = walk_toward(tip_a, dist_a)
    forward, met_forward = walk_toward(tip_b, dist_b)
    rings = list(reversed(back)) + [start] + forward
    return rings, bool(met_back or met_forward)


def _rings_from_tube_loop(loop, world, adjacency, tip_a, tip_b, dist_a, dist_b, diameter: int):
    """Rings from a circumference loop, or None when the walk does not reach both ends."""
    if len(loop) < 6:
        return None
    rings, met = _walk_rings_both_ways(loop, world, adjacency, tip_a, tip_b, diameter)
    if (not met) and _rings_are_capped_tube(rings, dist_a, diameter):
        return rings
    # The chord walk can admit the opposite side of a coarse bent ring. Retry
    # while refusing steps that move away from the tip being approached.
    rings, met = _walk_rings_both_ways(
        loop, world, adjacency, tip_a, tip_b, diameter, dist_a, dist_b
    )
    if (not met) and _rings_are_capped_tube(rings, dist_a, diameter):
        return rings
    return None


def _tube_loop_and_rings(world, shell, tip_a, tip_b, dist_a, dist_b, diameter: int, blocked: set[int]):
    """Find a circumference loop whose walk reaches both tube ends."""
    adjacency = shell["adjacency"]
    for seed in _ranked_mid_vertices(world, dist_a, dist_b, diameter, blocked, 16):
        loop = _circumference_loop(seed, world, adjacency, dist_a)
        rings = _rings_from_tube_loop(loop, world, adjacency, tip_a, tip_b, dist_a, dist_b, diameter)
        if rings is not None:
            return loop, rings
        seen = set()
        best = None
        for nb in adjacency[seed]:
            candidate = _planar_circumference_loop(seed, int(nb), world, adjacency)
            key = frozenset(candidate)
            if len(candidate) < 6 or key in seen:
                continue
            seen.add(key)
            rings = _rings_from_tube_loop(
                candidate, world, adjacency, tip_a, tip_b, dist_a, dist_b, diameter
            )
            if rings is None:
                continue
            score = (len(rings), -len(candidate))
            if best is None or score > best[0]:
                best = (score, candidate, rings)
        if best is not None:
            return best[1], best[2]
    return [], None


def _end_ring_continues(world, rings, adjacency) -> bool:
    """True when a wall ring still continues past an end, so the ends are not caps.

    A capped end can still step onto a cap ring. That step leaves the wall
    radius or leans out of the wall plane, so it does not count as the tube
    continuing. A torus end steps onto another wall ring.
    """
    if len(rings) < 2:
        return True
    radii = [_ring_radius(world, ring) for ring in rings]
    axial = [_ring_axial_spread(world, rings, index) for index in range(len(rings))]
    lo = len(rings) // 4
    hi = max(lo + 1, (3 * len(rings)) // 4)
    mid_radii = radii[lo:hi]
    wall_radius = float(np.median(mid_radii))
    if wall_radius <= _EPS:
        return True
    radius_span = float(max(mid_radii) - min(mid_radii))
    axial_mid = float(np.median(axial[lo:hi]))
    axial_span = float(max(axial[lo:hi]) - min(axial[lo:hi]))
    radius_tol = max(radius_span * 1.5, wall_radius * 0.08)
    axial_tol = max(axial_span * 1.5, wall_radius * 0.70)

    for index, previous_index in ((0, 1), (-1, -2)):
        ring = rings[index]
        previous = set(int(vert) for vert in rings[previous_index])
        center = world[np.asarray(ring, dtype=np.int32)].mean(axis=0)
        previous_center = world[np.asarray(rings[previous_index], dtype=np.int32)].mean(axis=0)
        axis = center - previous_center
        length = float(np.linalg.norm(axis))
        if length <= _EPS:
            continue
        nxt = _next_tube_ring(ring, world, adjacency, axis / length, previous)
        if nxt is None or abs(_ring_radius(world, nxt) - wall_radius) > radius_tol:
            continue
        # A ring that keeps the wall radius but leans off the wall plane is a cap.
        probe = list(rings) + [nxt] if index == -1 else [nxt] + list(rings)
        probe_index = len(probe) - 1 if index == -1 else 0
        if _ring_axial_spread(world, probe, probe_index) > axial_mid + axial_tol:
            continue
        return True
    return False


def _ring_radius(world, ring) -> float:
    points = world[np.asarray(ring, dtype=np.int32)]
    center = points.mean(axis=0)
    return float(np.median(np.linalg.norm(points - center, axis=1)))


def _orient_rings(world, rings: list[list[int]]) -> list[list[int]]:
    start_center = world[np.asarray(rings[0], dtype=np.int32)].mean(axis=0)
    end_center = world[np.asarray(rings[-1], dtype=np.int32)].mean(axis=0)
    start_key = (float(start_center[0]), float(start_center[1]), float(start_center[2]))
    end_key = (float(end_center[0]), float(end_center[1]), float(end_center[2]))
    if start_key > end_key:
        return list(reversed(rings))
    return rings


def _rings_are_capped_tube(rings, dist_a, diameter: int) -> bool:
    if len(rings) < 4 or len(rings[0]) < 6 or len(rings[-1]) < 6:
        return False
    if len(set(rings[0])) != len(rings[0]) or len(set(rings[-1])) != len(rings[-1]):
        return False
    # An angled rim is not one graph distance. The near end reaches the tip,
    # and the far end reaches the other tip, even when the rim spans many steps.
    near = min(
        min(dist_a[vert] for vert in rings[0]),
        min(dist_a[vert] for vert in rings[-1]),
    )
    far = max(
        max(dist_a[vert] for vert in rings[0]),
        max(dist_a[vert] for vert in rings[-1]),
    )
    limit = max(2, diameter // 8)
    return near <= limit and (diameter - far) <= limit


def _ring_axial_spread(world, rings: list[list[int]], index: int) -> float:
    """How far a ring leans out of the plane across the local centerline step."""
    points = world[np.asarray(rings[index], dtype=np.int32)]
    center = points.mean(axis=0)
    if index == 0:
        axis = world[np.asarray(rings[1], dtype=np.int32)].mean(axis=0) - center
    elif index == len(rings) - 1:
        axis = center - world[np.asarray(rings[index - 1], dtype=np.int32)].mean(axis=0)
    else:
        axis = (
            world[np.asarray(rings[index + 1], dtype=np.int32)].mean(axis=0)
            - world[np.asarray(rings[index - 1], dtype=np.int32)].mean(axis=0)
        )
    length = float(np.linalg.norm(axis))
    if length <= _EPS:
        return 0.0
    projected = (points - center) @ (axis / length)
    return float(projected.max() - projected.min())


def _trim_cap_rings(world, rings: list[list[int]]) -> list[list[int]]:
    """Drop end rings that have left the wall for a cap or the other wall.

    The middle of the walk sets the wall radius and how far a wall ring may lean.
    A ring outside that band is a cap ring. A smooth wall stays inside the band.
    """
    if len(rings) < 8:
        return rings
    radii = [_ring_radius(world, ring) for ring in rings]
    axial = [_ring_axial_spread(world, rings, index) for index in range(len(rings))]
    lo = len(rings) // 4
    hi = max(lo + 1, (3 * len(rings)) // 4)
    mid_radii = radii[lo:hi]
    mid_axial = axial[lo:hi]
    wall_radius = float(np.median(mid_radii))
    if wall_radius <= _EPS:
        return rings
    radius_span = float(max(mid_radii) - min(mid_radii))
    axial_mid = float(np.median(mid_axial))
    axial_span = float(max(mid_axial) - min(mid_axial))
    # Keep the wall's own taper and lean, and still catch a cap that leaves them.
    radius_tol = max(radius_span * 1.5, wall_radius * 0.08)
    axial_tol = max(axial_span * 1.5, wall_radius * 0.70)

    def left_wall(index: int) -> bool:
        return abs(radii[index] - wall_radius) > radius_tol or axial[index] > axial_mid + axial_tol

    start = 0
    end = len(rings)
    while end - start > 4 and left_wall(start):
        start += 1
    while end - start > 4 and left_wall(end - 1):
        end -= 1
    return rings[start:end]


def _wall_verts_between_rings(rings_list, adjacency, used) -> set[int]:
    """Vertices on the walls, stopping at the end rings so the caps stay outside."""
    wall: set[int] = set()
    for rings in rings_list:
        if len(rings) < 2:
            continue
        ends = set(int(vert) for vert in rings[0]) | set(int(vert) for vert in rings[-1])
        mid = [int(vert) for vert in rings[len(rings) // 2]]
        seen = set(mid)
        queue = list(mid)
        head = 0
        while head < len(queue):
            current = queue[head]
            head += 1
            if current in ends:
                continue
            for nxt in adjacency[current]:
                nxt = int(nxt)
                if not used[nxt] or nxt in seen:
                    continue
                seen.add(nxt)
                queue.append(nxt)
        wall.update(seen)
    return wall


def _capped_tube_layout(world, loop_verts, loop_start, loop_total, shell) -> dict[str, Any] | None:
    """Outer rings and cap faces of a closed tube with two ends, or None."""
    used = shell["used"]
    adjacency = shell["adjacency"]
    if int(np.count_nonzero(used)) < 16:
        return None
    _tip_a, tip_b, dist_a, dist_b = _graph_diameter_tips(world, used, adjacency)
    diameter = int(dist_a[tip_b])
    if diameter < 4:
        return None
    loop, rings = _tube_loop_and_rings(
        world, shell, _tip_a, tip_b, dist_a, dist_b, diameter, set()
    )
    if rings is None:
        return None
    loops = [(loop, rings)]
    # The other wall, if any, is far away in the graph: the walls meet only at the caps.
    from_loop = _bfs_vertex_dist(adjacency, used, loop)
    # A second wall is many steps away. A nearby vertex is still the same wall.
    far_limit = max(12, len(loop) // 2, diameter // 6)
    blocked = {vert for vert, dist in from_loop.items() if dist < far_limit}
    seed_b = _mid_tube_vertex(world, dist_a, dist_b, diameter, blocked)
    if seed_b is not None and from_loop.get(seed_b, 0) >= far_limit:
        other = _circumference_loop(seed_b, world, adjacency, dist_a)
        other_rings = _rings_from_tube_loop(
            other, world, adjacency, _tip_a, tip_b, dist_a, dist_b, diameter
        )
        if other_rings is None:
            other, other_rings = _tube_loop_and_rings(
                world, shell, _tip_a, tip_b, dist_a, dist_b, diameter, blocked
            )
        if other_rings is not None and set(other).isdisjoint(loop):
            loops.append((other, other_rings))
    walked = []
    for _item, item_rings in loops:
        trimmed = _trim_cap_rings(world, item_rings)
        # A torus walk can stop with both ends near the diameter tips. A capped
        # end does not continue. A ring that still advances is not a cap.
        if _end_ring_continues(world, trimmed, adjacency):
            if not walked:
                return None
            continue
        walked.append(trimmed)
    if not walked:
        return None
    walked.sort(key=lambda rings: _ring_radius(world, rings[len(rings) // 2]), reverse=True)
    outer = _orient_rings(world, walked[0])
    wall_rings = [outer]
    if len(walked) > 1:
        wall_rings.append(_orient_rings(world, walked[1]))
    wall_verts = _wall_verts_between_rings(wall_rings, adjacency, used)
    end_rings = []
    for item in wall_rings:
        end_rings.append(set(int(vert) for vert in item[0]))
        end_rings.append(set(int(vert) for vert in item[-1]))
    caps = set()
    for face_index in shell["faces"]:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        ids = [int(loop_verts[start + offset]) for offset in range(count)]
        if not ids:
            continue
        # An n-gon cap, or a fan with no center, uses only rim vertices. Those
        # vertices are on the wall flood, so the face is a cap when it lies on one end ring.
        on_end = set(ids)
        if any(vert not in wall_verts for vert in ids) or any(on_end <= end for end in end_rings):
            caps.add(int(face_index))
    if len(caps) < 2 or len(caps) > int(len(shell["faces"]) * 0.35):
        return None
    return {"rings": outer, "caps": caps}


def _closed_capped_layout(world, loop_verts, loop_start, loop_total, faces, vert_count) -> dict[str, Any] | None:
    """Cap layout for one closed face region, or None when it is not a capped tube."""
    faces = np.asarray(faces, dtype=np.int32)
    if faces.size < 16:
        return None
    shell = _component_shell(world, loop_verts, loop_start, loop_total, faces, vert_count)
    if len(shell["loops"]) != 0:
        return None
    if _outer_sheet_faces(world, loop_verts, loop_start, loop_total, faces) is not None:
        return None
    return _capped_tube_layout(world, loop_verts, loop_start, loop_total, shell)



def _polyline_length(line: np.ndarray) -> float:
    return float(np.sum(np.linalg.norm(np.diff(line, axis=0), axis=1)))


def _assert_tube_like(points: np.ndarray, line: np.ndarray) -> None:
    length = _polyline_length(line)
    if length <= _EPS:
        raise ValueError("region is not tube-like: centerline has no length")
    _s, _closest, _tangent, radii_arr = _closest_on_polyline_many(points, line)
    covered = int(np.count_nonzero(radii_arr > _EPS))
    median_r = float(np.median(radii_arr))
    if median_r <= _EPS:
        raise ValueError("region is not tube-like: radius is zero")
    # Most vertices should sit near the tube wall, not fill the interior or fly off.
    # An inner shell sits inside that wall, so judge the wall from the outer band
    # when the plain median falls between the two shells.
    near = np.abs(radii_arr - median_r) < median_r * 0.85
    if float(np.mean(near)) < 0.55:
        outer = radii_arr >= float(np.percentile(radii_arr, 60))
        if int(np.count_nonzero(outer)) >= 8:
            outer_r = float(np.median(radii_arr[outer]))
            outer_near = np.abs(radii_arr[outer] - outer_r) < outer_r * 0.85
            inside = radii_arr <= outer_r * 1.02
            if (
                outer_r > _EPS
                and float(np.mean(outer_near)) >= 0.55
                and float(np.mean(inside)) >= 0.80
            ):
                median_r = outer_r
                near = outer_near
    if length < median_r * 1.25:
        raise ValueError("region is not tube-like: length is not greater than the radius")
    if float(np.mean(near)) < 0.55:
        raise ValueError("region is not tube-like: vertices do not follow a tube wall")
    if covered < 8:
        raise ValueError("region is not tube-like: too few surface samples")


def _polyline_samples(line: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Segment starts, deltas, lengths, and arc length at each segment start.

    Zero-length segments are dropped, matching the scalar walk, which skips them
    and does not add them to arc length.
    """
    start = line[:-1]
    delta = np.diff(line, axis=0)
    length = np.linalg.norm(delta, axis=1)
    keep = length > _EPS
    if not np.any(keep):
        raise ValueError("region is not tube-like: centerline has no length")
    start = start[keep]
    delta = delta[keep]
    length = length[keep]
    arc0 = np.concatenate(([0.0], np.cumsum(length)[:-1]))
    return start, delta, length, arc0


def _closest_chunk_size(segment_count: int) -> int:
    # Bound the points-by-segments temporary. 1e6 pairs is about 24 MB of xyz work arrays.
    return int(max(64, min(4096, 1_000_000 // max(int(segment_count), 1))))


def _closest_on_polyline_many(
    points: np.ndarray, line: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Closest point on a polyline for many samples, chunked over points.

    Returns arc length, closest point, segment tangent, and distance.
    Ties keep the earlier segment, matching a strict ``<`` scan.
    """
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    start, delta, length, arc0 = _polyline_samples(np.asarray(line, dtype=np.float64))
    tangent = delta / length[:, None]
    length_sq = length * length
    count = len(pts)
    arcs = np.empty(count, dtype=np.float64)
    closest = np.empty((count, 3), dtype=np.float64)
    tangents = np.empty((count, 3), dtype=np.float64)
    dist = np.empty(count, dtype=np.float64)
    chunk = _closest_chunk_size(len(length))
    for begin in range(0, count, chunk):
        sample = pts[begin : begin + chunk]
        offset = sample[:, None, :] - start[None, :, :]
        param = np.clip(np.sum(offset * delta[None, :, :], axis=2) / length_sq[None, :], 0.0, 1.0)
        proj = start[None, :, :] + param[:, :, None] * delta[None, :, :]
        delta_p = sample[:, None, :] - proj
        dist2 = np.sum(delta_p * delta_p, axis=2)
        pick = np.argmin(dist2, axis=1)
        rows = np.arange(len(sample))
        chosen = param[rows, pick]
        arcs[begin : begin + len(sample)] = arc0[pick] + chosen * length[pick]
        closest[begin : begin + len(sample)] = proj[rows, pick]
        tangents[begin : begin + len(sample)] = tangent[pick]
        dist[begin : begin + len(sample)] = np.sqrt(dist2[rows, pick])
    return arcs, closest, tangents, dist


def _closest_on_polyline(point: np.ndarray, line: np.ndarray) -> tuple[float, np.ndarray, np.ndarray, float]:
    arcs, closest, tangents, dist = _closest_on_polyline_many(np.asarray(point, dtype=np.float64).reshape(1, 3), line)
    return float(arcs[0]), closest[0], tangents[0], float(dist[0])


def rotation_minimizing_frames(line: np.ndarray, seam: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Double-reflection rotation-minimizing frames along a polyline.

    Returns tangents, normals, and binormals. The first normal is the seam
    direction projected off the first tangent, so angle 0 is the seam side.
    """
    count = len(line)
    tangents = np.zeros((count, 3), dtype=np.float64)
    for index in range(count - 1):
        tangents[index] = _normalize(line[index + 1] - line[index])
    tangents[-1] = tangents[-2]
    normals = np.zeros((count, 3), dtype=np.float64)
    seam_dir = seam - tangents[0] * float(np.dot(seam, tangents[0]))
    if float(np.linalg.norm(seam_dir)) <= 1e-8:
        helper = np.array((1.0, 0.0, 0.0)) if abs(tangents[0][0]) < 0.9 else np.array((0.0, 1.0, 0.0))
        seam_dir = helper - tangents[0] * float(np.dot(helper, tangents[0]))
    normals[0] = _normalize(seam_dir)
    for index in range(count - 1):
        v1 = line[index + 1] - line[index]
        c1 = float(np.dot(v1, v1))
        if c1 <= _EPS:
            normals[index + 1] = normals[index]
            continue
        normal_l = normals[index] - (2.0 / c1) * float(np.dot(v1, normals[index])) * v1
        tangent_l = tangents[index] - (2.0 / c1) * float(np.dot(v1, tangents[index])) * v1
        v2 = tangents[index + 1] - tangent_l
        c2 = float(np.dot(v2, v2))
        if c2 <= _EPS:
            nxt = normal_l
        else:
            nxt = normal_l - (2.0 / c2) * float(np.dot(v2, normal_l)) * v2
        nxt = nxt - tangents[index + 1] * float(np.dot(nxt, tangents[index + 1]))
        if float(np.linalg.norm(nxt)) <= _EPS:
            nxt = normals[index]
        normals[index + 1] = _normalize(nxt)
    binormals = np.cross(tangents, normals)
    for index in range(count):
        length = float(np.linalg.norm(binormals[index]))
        if length <= _EPS:
            raise ValueError("rotation-minimizing frame is degenerate")
        binormals[index] /= length
    return tangents, normals, binormals


def _frame_at(line: np.ndarray, normals: np.ndarray, binormals: np.ndarray, tangents: np.ndarray, arc: float):
    tangent, normal, binormal = _frames_at_many(
        line, normals, binormals, tangents, np.asarray([arc], dtype=np.float64)
    )
    return tangent[0], normal[0], binormal[0]


def _frames_at_many(
    line: np.ndarray,
    normals: np.ndarray,
    binormals: np.ndarray,
    tangents: np.ndarray,
    arcs: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rotation-minimizing frame at many arc lengths.

    The segment choice matches the scalar walk: stay on a segment while
    ``arc <= traveled + length``, and use the last segment past the end.
    ``binormals`` is accepted so callers can keep the previous signature.
    """
    del binormals
    arcs = np.asarray(arcs, dtype=np.float64).reshape(-1)
    # Map kept segments back to the original sample index so frame arrays stay aligned.
    raw_delta = np.diff(line, axis=0)
    raw_length = np.linalg.norm(raw_delta, axis=1)
    keep = np.flatnonzero(raw_length > _EPS)
    if keep.size == 0:
        raise ValueError("region is not tube-like: centerline has no length")
    length = raw_length[keep]
    arc_end = np.cumsum(length)
    index = np.searchsorted(arc_end, arcs, side="left")
    index = np.clip(index, 0, len(keep) - 1)
    sample = keep[index]
    traveled = np.concatenate(([0.0], arc_end[:-1]))
    frac = np.clip((arcs - traveled[index]) / length[index], 0.0, 1.0)
    tangent = tangents[sample]
    normal = normals[sample] * (1.0 - frac)[:, None] + normals[sample + 1] * frac[:, None]
    normal = normal - tangent * np.sum(normal * tangent, axis=1, keepdims=True)
    fallback = np.linalg.norm(normal, axis=1) <= _EPS
    if np.any(fallback):
        normal[fallback] = normals[sample[fallback]]
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), _EPS)
    binormal = np.cross(tangent, normal)
    binormal /= np.maximum(np.linalg.norm(binormal, axis=1, keepdims=True), _EPS)
    return tangent, normal, binormal


def _unwrap_face_angles(angles: list[float]) -> list[float]:
    """Shift face corner angles so neighbors differ by at most pi."""
    if not angles:
        return angles
    ordered = sorted(angles)
    mid = ordered[len(ordered) // 2]
    fixed = []
    for angle in angles:
        while angle - mid > math.pi:
            angle -= 2.0 * math.pi
        while mid - angle > math.pi:
            angle += 2.0 * math.pi
        fixed.append(angle)
    return fixed


def _unwrap_angles_uniform(angles: np.ndarray) -> np.ndarray:
    """Same seam shift as ``_unwrap_face_angles``, for faces with one corner count.

    The median is the upper middle sample of the sorted corners, not the average
    of the two middle samples.
    """
    if angles.size == 0:
        return angles
    ordered = np.sort(angles, axis=1)
    mid = ordered[:, ordered.shape[1] // 2]
    fixed = angles.copy()
    fixed = np.where(fixed - mid[:, None] > math.pi, fixed - 2.0 * math.pi, fixed)
    fixed = np.where(mid[:, None] - fixed > math.pi, fixed + 2.0 * math.pi, fixed)
    return fixed


def _write_uvs(obj, uv_layer: str | None, uvs: np.ndarray) -> str:
    layer = _ensure_uv_layer(obj.data, uv_layer)
    layer.uv.foreach_set("vector", uvs.astype(np.float32).reshape(-1))
    obj.data.update()
    return layer.name


def unwrap_tube_object(
    obj,
    *,
    faces: Iterable[int] | None = None,
    centerline: Iterable[Iterable[float]] | None = None,
    seam: Iterable[float] | None = None,
    density: float = 512.0,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    pattern_repeat: float | None = None,
) -> dict[str, Any]:
    target = _require_positive("density", density)
    size = _require_positive("texture_size", texture_size)
    repeat = None
    if pattern_repeat is not None:
        repeat = float(pattern_repeat)
        if not math.isfinite(repeat) or repeat <= 0.0:
            raise ValueError("pattern_repeat must be a positive length in metres")
    world, loop_verts, loop_start, loop_total = mesh_world(obj)
    chosen = region_faces(len(loop_start), faces)
    seam_dir = _as_vec3("seam", seam if seam is not None else (1.0, 0.0, 0.0))
    if float(np.linalg.norm(seam_dir)) <= _EPS:
        raise ValueError("seam must be a non-zero direction")
    seam_dir = _normalize(seam_dir)
    extracted = None
    closed = _region_is_closed(loop_verts, loop_start, loop_total, chosen)
    layout = _LAYOUT_UNSET
    if closed:
        layout = _closed_capped_layout(
            world, loop_verts, loop_start, loop_total, chosen, len(world)
        )
    if centerline is None:
        line, extracted = extract_centerline(
            world, loop_verts, loop_start, loop_total, chosen, layout=layout
        )
    else:
        samples = [_as_vec3("centerline point", item) for item in centerline]
        if len(samples) < 2:
            raise ValueError("centerline must contain at least two points")
        line = np.asarray(samples, dtype=np.float64)
        region_verts = set()
        for face_index in chosen:
            region_verts.update(int(v) for v in face_vertices(loop_verts, loop_start, loop_total, int(face_index)))
        _assert_tube_like(world[np.asarray(sorted(region_verts), dtype=np.int32)], line)
    tangents, normals, binormals = rotation_minimizing_frames(line, seam_dir)
    scale = target / size
    layer = _ensure_uv_layer(obj.data, uv_layer)
    uvs = _uv_array(layer, len(obj.data.loops))
    written, radii = _write_tube_uvs(
        uvs,
        world,
        loop_verts,
        loop_start,
        loop_total,
        chosen,
        line,
        tangents,
        normals,
        binormals,
        scale,
        repeat,
        layout,
    )
    radius_median = float(np.median(radii)) if len(radii) else 0.0
    layer_name = _write_uvs(obj, layer.name, uvs)
    # Mark the seam so a later pack can see the cut. Edges whose loops disagree in U.
    _mark_tube_seams(obj, chosen, loop_verts, loop_start, loop_total, uvs)
    from .uv_metric import measure_metric_density

    measured = measure_metric_density(obj, texture_size=size, uv_layer=layer_name, faces=chosen)
    report = {
        "object": obj.name,
        "faces_unwrapped": written,
        "uv_layer": layer_name,
        "density_target": target,
        "texture_size": size,
        "centerline": line.tolist(),
        "centerline_info": extracted or {"samples": int(len(line)), "extracted": False},
        "seam": seam_dir.tolist(),
        "radius_median": radius_median,
        "density": measured,
    }
    if repeat is not None:
        count = _pattern_repeat_count(radii, repeat)
        report["pattern_repeat"] = repeat
        report["pattern_repeats"] = count
        report["density_spread"] = _pattern_density_spread(radii, count, repeat)
    return report


def _region_is_closed(loop_verts, loop_start, loop_total, faces) -> bool:
    """True when every edge of the face set has two incident faces."""
    counts: dict[tuple[int, int], int] = {}
    for face_index in faces:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        if count < 3:
            continue
        ids = [int(loop_verts[start + offset]) for offset in range(count)]
        for offset, a in enumerate(ids):
            b = ids[(offset + 1) % count]
            key = (a, b) if a < b else (b, a)
            counts[key] = counts.get(key, 0) + 1
    return bool(counts) and all(value >= 2 for value in counts.values())


def _extended_arcs(points: np.ndarray, line: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Closest-point arc, continued past either open end along the end tangent."""
    arcs, closest, tangents, dist = _closest_on_polyline_many(points, line)
    if len(line) < 2 or len(points) == 0:
        return arcs, closest, tangents, dist
    arcs = np.asarray(arcs, dtype=np.float64).copy()
    length = _polyline_length(line)
    start_t = line[1] - line[0]
    start_n = float(np.linalg.norm(start_t))
    if start_n > _EPS:
        behind = np.sum((points - line[0]) * (start_t / start_n), axis=1)
        # Only a vertex whose closest point is the start may continue past it.
        # A curved tube puts later stations behind the start plane as well.
        at_start = arcs <= 1e-8
        arcs = np.where(at_start & (behind < 0.0), behind, arcs)
    end_t = line[-1] - line[-2]
    end_n = float(np.linalg.norm(end_t))
    if end_n > _EPS:
        ahead = np.sum((points - line[-1]) * (end_t / end_n), axis=1)
        at_end = arcs >= length - 1e-8
        arcs = np.where(at_end & (ahead > 0.0), length + ahead, arcs)
    return arcs, closest, tangents, dist


def _face_adjacency(loop_verts, loop_start, loop_total, faces) -> dict[int, set[int]]:
    edge_faces: dict[tuple[int, int], list[int]] = {}
    adjacency = {int(face): set() for face in faces}
    for face_index in faces:
        face_index = int(face_index)
        start = int(loop_start[face_index])
        count = int(loop_total[face_index])
        ids = [int(loop_verts[start + offset]) for offset in range(count)]
        for offset, a in enumerate(ids):
            b = ids[(offset + 1) % count]
            key = (a, b) if a < b else (b, a)
            edge_faces.setdefault(key, []).append(face_index)
    for owners in edge_faces.values():
        if len(owners) == 2:
            adjacency[owners[0]].add(owners[1])
            adjacency[owners[1]].add(owners[0])
    return adjacency


def _closed_cap_faces(world, loop_verts, loop_start, loop_total, faces, arcs_by_vert, line) -> set[int]:
    """Faces past the last full ring at each end of a closed tube.

    A wall ring keeps a nearly constant vertex count. The end cap is the
    region where that ring shrinks toward the pole.
    """
    faces = [int(face) for face in faces]
    if len(faces) < 8 or len(line) < 2:
        return set()
    length = _polyline_length(line)
    if length <= _EPS:
        return set()
    adjacency: dict[int, set[int]] = {}
    face_verts: dict[int, list[int]] = {}
    for face_index in faces:
        start = int(loop_start[face_index])
        count = int(loop_total[face_index])
        ids = [int(loop_verts[start + offset]) for offset in range(count)]
        face_verts[face_index] = ids
        for offset, a in enumerate(ids):
            b = ids[(offset + 1) % count]
            adjacency.setdefault(a, set()).add(b)
            adjacency.setdefault(b, set()).add(a)
    mid = 0.5 * length
    band = max(length * 0.01, 1e-4)
    seeds = [vert for vert in adjacency if abs(float(arcs_by_vert.get(vert, mid)) - mid) <= band]
    if len(seeds) < 3:
        return set()
    dist = {vert: 0 for vert in seeds}
    queue = list(seeds)
    head = 0
    while head < len(queue):
        current = queue[head]
        head += 1
        for nxt in adjacency[current]:
            if nxt not in dist:
                dist[nxt] = dist[current] + 1
                queue.append(nxt)
    if not dist:
        return set()
    max_dist = max(dist.values())
    caps: set[int] = set()
    for low in (True, False):
        front_sizes = []
        for level in range(max_dist + 1):
            size = 0
            for vert, value in dist.items():
                if value != level:
                    continue
                arc = float(arcs_by_vert.get(vert, mid))
                if low and arc < mid:
                    size += 1
                elif (not low) and arc >= mid:
                    size += 1
            front_sizes.append(size)
        wall = [size for size in front_sizes if size > 0]
        if len(wall) < 4:
            continue
        wall_size = float(np.median(wall[: max(4, len(wall) // 2)]))
        if wall_size < 6:
            continue
        shrink = None
        seen_wall = False
        for level, size in enumerate(front_sizes):
            if size >= wall_size * 0.85:
                seen_wall = True
            elif seen_wall and size > 0 and size < wall_size * 0.85:
                shrink = level
                break
        if shrink is None:
            continue
        for face_index, ids in face_verts.items():
            if not ids or any(vert not in dist for vert in ids):
                continue
            mean_arc = float(np.mean([arcs_by_vert.get(vert, mid) for vert in ids]))
            if low and mean_arc >= mid:
                continue
            if (not low) and mean_arc < mid:
                continue
            if min(dist[vert] for vert in ids) >= shrink:
                caps.add(face_index)
    return caps


def _cap_vertex_v(
    world: np.ndarray,
    loop_verts,
    loop_start,
    loop_total,
    faces,
    cap_faces: set[int],
    vertex_v: np.ndarray,
    arcs_by_vert: dict[int, float],
    line_mid: float,
) -> None:
    """Continue V from the cap rim by inward distance. Rim vertices keep wall V."""
    if not cap_faces:
        return
    wall_verts = set()
    cap_verts = set()
    for face_index in faces:
        face_index = int(face_index)
        start = int(loop_start[face_index])
        count = int(loop_total[face_index])
        ids = [int(loop_verts[start + offset]) for offset in range(count)]
        if face_index in cap_faces:
            cap_verts.update(ids)
        else:
            wall_verts.update(ids)
    rim = sorted(cap_verts & wall_verts)
    if len(rim) < 3:
        return
    rim_points = world[np.asarray(rim, dtype=np.int32)]
    rim_v = np.asarray([vertex_v[vert] for vert in rim], dtype=np.float64)
    # One cap can have two rims only if detection merged both ends. Split by arc.
    for low in (True, False):
        side = [vert for vert in cap_verts if (arcs_by_vert.get(vert, line_mid) < line_mid) == low]
        side_rim = [vert for vert in rim if (arcs_by_vert.get(vert, line_mid) < line_mid) == low]
        if len(side_rim) < 3 or not side:
            continue
        rim_side_points = world[np.asarray(side_rim, dtype=np.int32)]
        rim_side_v = np.asarray([vertex_v[vert] for vert in side_rim], dtype=np.float64)
        sign = -1.0 if low else 1.0
        rim_set = set(side_rim)
        for vert in side:
            if vert in rim_set:
                continue
            delta = rim_side_points - world[vert]
            dist2 = np.sum(delta * delta, axis=1)
            nearest = int(np.argmin(dist2))
            vertex_v[vert] = float(rim_side_v[nearest] + sign * math.sqrt(float(dist2[nearest])))


def _write_rim_cap_disks(
    uvs,
    world,
    loop_verts,
    loop_start,
    loop_total,
    faces,
    cap_faces: set[int],
    arcs_by_vert: dict[int, float],
    line_mid: float,
    scale: float,
    pattern_repeat: float | None,
) -> None:
    """Give a rim-heavy cap face a disk chart.

    An n-gon cap, or a fan that uses only the rim, has every vertex on the wall.
    Those vertices share the rim arc, so the cap collapses to a line unless the
    cap loops get their own chart. A grid-cap corner can also triangulate to
    three rim vertices. Faces with only two rim vertices, as on a pole fan or
    the private handle caps, keep the wall chart.
    """
    if not cap_faces:
        return
    wall_verts: set[int] = set()
    cap_ids: dict[int, list[int]] = {}
    for face_index in faces:
        face_index = int(face_index)
        start = int(loop_start[face_index])
        count = int(loop_total[face_index])
        ids = [int(loop_verts[start + offset]) for offset in range(count)]
        if face_index in cap_faces:
            cap_ids[face_index] = ids
        else:
            wall_verts.update(ids)
    rim_faces = []
    for face_index, ids in cap_ids.items():
        rim_count = sum(1 for vert in ids if vert in wall_verts)
        if rim_count >= 3:
            rim_faces.append((face_index, ids))
    if not rim_faces:
        return
    unit = float(scale) if pattern_repeat is None else 1.0 / float(pattern_repeat)
    for low in (True, False):
        group = []
        for face_index, ids in rim_faces:
            mean_arc = float(np.mean([arcs_by_vert.get(vert, line_mid) for vert in ids]))
            if (mean_arc < line_mid) == low:
                group.append((face_index, ids))
        if not group:
            continue
        rim_verts = sorted({vert for _face, ids in group for vert in ids if vert in wall_verts})
        if len(rim_verts) < 3:
            continue
        points = world[np.asarray(rim_verts, dtype=np.int32)]
        center = points.mean(axis=0)
        centered = points - center
        _u, _s, basis = np.linalg.svd(centered, full_matrices=False)
        axis_u = basis[0]
        axis_v = basis[1]
        radius = float(np.median(np.linalg.norm(centered, axis=1)))
        rim_v = float(np.mean([arcs_by_vert.get(vert, line_mid) for vert in rim_verts]))
        sign = -1.0 if low else 1.0
        v_center = rim_v * unit + sign * radius * unit
        for face_index, ids in group:
            start = int(loop_start[face_index])
            for offset, vert in enumerate(ids):
                local = world[vert] - center
                uvs[start + offset, 0] = float(np.dot(local, axis_u)) * unit
                uvs[start + offset, 1] = v_center + float(np.dot(local, axis_v)) * unit


def _write_tube_uvs(
    uvs,
    world,
    loop_verts,
    loop_start,
    loop_total,
    faces,
    line,
    tangents,
    normals,
    binormals,
    scale,
    pattern_repeat: float | None = None,
    capped: Any = _LAYOUT_UNSET,
) -> tuple[int, np.ndarray]:
    """Write tube UVs. Closest-point and frames are solved once per unique vertex."""
    face_ids = np.asarray(faces, dtype=np.int32)
    counts = loop_total[face_ids]
    usable = face_ids[counts >= 3]
    if usable.size == 0:
        return 0, np.zeros(0, dtype=np.float64)
    usable_counts = loop_total[usable]
    uniform = int(usable_counts[0]) if np.all(usable_counts == usable_counts[0]) else 0
    if uniform >= 3:
        loops = (loop_start[usable][:, None] + np.arange(uniform, dtype=np.int32)).reshape(-1)
    else:
        loop_ids = []
        for face_index in usable:
            start = int(loop_start[int(face_index)])
            count = int(loop_total[int(face_index)])
            loop_ids.append(np.arange(start, start + count, dtype=np.int32))
        loops = np.concatenate(loop_ids)
    vert_ids = loop_verts[loops]
    unique, inverse = np.unique(vert_ids, return_inverse=True)
    inverse = np.asarray(inverse).reshape(-1)
    # Default V stays the previous end-ring rule. One V per vertex on a
    # zero-span end ring moves the wall vertices those rings share, and that
    # raised the uneven-handle angle p95 from 9.91 to 16.22, past the existing
    # limit of 12. An open tube still continues arc length past the line end,
    # so a lip beyond the cut does not clamp to one V. pattern_repeat also
    # writes one V per vertex.
    continuous = pattern_repeat is not None
    closed = _region_is_closed(loop_verts, loop_start, loop_total, usable)
    if capped is _LAYOUT_UNSET:
        capped = None
        if closed:
            capped = _closed_capped_layout(
                world, loop_verts, loop_start, loop_total, usable, len(world)
            )
    # A capped tube is laid out as if the caps were open ends. A joined hollow
    # tube keeps the previous closed end-ring rule.
    if (not closed) or capped is not None:
        arcs, closest, _seg_tangent, radius = _extended_arcs(world[unique], line)
    else:
        arcs, closest, _seg_tangent, radius = _closest_on_polyline_many(world[unique], line)
    line_length = _polyline_length(line)
    frame_arcs = np.clip(arcs, 0.0, line_length)
    _tangent, normal, binormal = _frames_at_many(line, normals, binormals, tangents, frame_arcs)
    radial = world[unique] - closest
    angle = np.arctan2(np.sum(radial * binormal, axis=1), np.sum(radial * normal, axis=1))
    corner_angle = angle[inverse]
    corner_arc = arcs[inverse]
    corner_radius = radius[inverse]
    # Faces that cross the seam keep a continuous chart.
    cursor = 0
    if uniform >= 3:
        face_angles = corner_angle.reshape(-1, uniform)
        face_angles = _unwrap_angles_uniform(face_angles)
        corner_angle = face_angles.reshape(-1)
    else:
        for face_index in usable:
            count = int(loop_total[int(face_index)])
            piece = corner_angle[cursor : cursor + count].tolist()
            corner_angle[cursor : cursor + count] = _unwrap_face_angles(piece)
            cursor += count
    station = _station_radii(frame_arcs, radius, line)
    if pattern_repeat is None:
        # One radius per station. A per-vertex radius shears U when the section
        # is oval, the line is off center, or the tube bends.
        uvs[loops, 0] = corner_angle * station[inverse] * scale
        uvs[loops, 1] = corner_arc * scale
        v_scale = scale
        station_corner = station[inverse]
        if uniform >= 3:
            face_arc = corner_arc.reshape(-1, uniform)
            cap = (face_arc.max(axis=1) - face_arc.min(axis=1)) <= 1e-6
            if np.any(cap):
                cap_loops = np.flatnonzero(np.repeat(cap, uniform))
                uvs[loops[cap_loops], 1] = (
                    corner_arc[cap_loops] + (corner_radius[cap_loops] - station_corner[cap_loops])
                ) * v_scale
        else:
            cursor = 0
            for face_index in usable:
                count = int(loop_total[int(face_index)])
                piece = corner_arc[cursor : cursor + count]
                if float(piece.max() - piece.min()) <= 1e-6:
                    for offset in range(count):
                        loop = int(loops[cursor + offset])
                        uvs[loop, 1] = (
                            corner_arc[cursor + offset]
                            + (corner_radius[cursor + offset] - station_corner[cursor + offset])
                        ) * v_scale
                cursor += count
        if capped is not None:
            vertex_v = np.zeros(len(world), dtype=np.float64)
            for i, vert in enumerate(unique):
                vertex_v[int(vert)] = float(arcs[i])
            arcs_by_vert = {int(unique[i]): float(arcs[i]) for i in range(len(unique))}
            _cap_vertex_v(
                world,
                loop_verts,
                loop_start,
                loop_total,
                usable,
                capped["caps"],
                vertex_v,
                arcs_by_vert,
                0.5 * line_length,
            )
            for face_index in usable:
                if int(face_index) not in capped["caps"]:
                    continue
                start = int(loop_start[int(face_index)])
                count = int(loop_total[int(face_index)])
                for offset in range(count):
                    loop = start + offset
                    vert = int(loop_verts[loop])
                    uvs[loop, 1] = vertex_v[vert] * scale
            _write_rim_cap_disks(
                uvs,
                world,
                loop_verts,
                loop_start,
                loop_total,
                usable,
                capped["caps"],
                arcs_by_vert,
                0.5 * line_length,
                scale,
                None,
            )
        return int(usable.size), corner_radius
    # One V per vertex. Arc is the wall coordinate. A face with no arc span
    # still needs a V extent, so those vertices take the radius offset once.
    vertex_v = np.asarray(arcs, dtype=np.float64).copy()
    index_of = {int(unique[i]): i for i in range(len(unique))}
    flat_verts = set()
    for face_index in usable:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        ids = [int(loop_verts[start + offset]) for offset in range(count)]
        face_arcs = [float(arcs[index_of[vert]]) for vert in ids]
        if max(face_arcs) - min(face_arcs) <= 1e-6:
            flat_verts.update(ids)
    for vert in flat_verts:
        slot = index_of[vert]
        vertex_v[slot] = float(arcs[slot] + (radius[slot] - station[slot]))
    if capped is not None or closed:
        arcs_by_vert = {int(unique[i]): float(arcs[i]) for i in range(len(unique))}
        if capped is not None:
            cap_faces = capped["caps"]
        else:
            cap_faces = _closed_cap_faces(
                world, loop_verts, loop_start, loop_total, usable, arcs_by_vert, line
            )
        vertex_v_by_id = np.zeros(len(world), dtype=np.float64)
        for i, vert in enumerate(unique):
            vertex_v_by_id[int(vert)] = float(vertex_v[i])
        _cap_vertex_v(
            world,
            loop_verts,
            loop_start,
            loop_total,
            usable,
            cap_faces,
            vertex_v_by_id,
            arcs_by_vert,
            0.5 * line_length,
        )
        for i, vert in enumerate(unique):
            vertex_v[i] = float(vertex_v_by_id[int(vert)])
    # One repeat count for the whole tube. U is in repeats and centered on
    # zero, so every ring spans that count and a tiled pattern meets at the
    # seam. V is arc length over the repeat, so one UV unit is one repeat.
    count = _pattern_repeat_count(corner_radius, pattern_repeat)
    uvs[loops, 0] = corner_angle / (2.0 * math.pi) * count
    uvs[loops, 1] = vertex_v[inverse] / pattern_repeat
    if capped is not None:
        _write_rim_cap_disks(
            uvs,
            world,
            loop_verts,
            loop_start,
            loop_total,
            usable,
            capped["caps"],
            {int(unique[i]): float(arcs[i]) for i in range(len(unique))},
            0.5 * line_length,
            scale,
            pattern_repeat,
        )
    return int(usable.size), corner_radius


def _station_radii(arcs: np.ndarray, radius: np.ndarray, line: np.ndarray) -> np.ndarray:
    """Median wall radius at each centerline station, smoothed and interpolated.

    Vertices are binned by the arc of their closest centerline point. Empty
    stations take the neighboring median. The result is one radius per vertex.
    """
    arcs = np.asarray(arcs, dtype=np.float64)
    radius = np.asarray(radius, dtype=np.float64)
    if len(line) < 2 or arcs.size == 0:
        return radius
    seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
    arc_end = np.concatenate(([0.0], np.cumsum(seg)))
    station_count = len(line) - 1
    bins = np.clip(np.searchsorted(arc_end, arcs, side="right") - 1, 0, station_count - 1)
    rad_bin = np.full(station_count, np.nan, dtype=np.float64)
    for station in range(station_count):
        mask = bins == station
        if int(np.count_nonzero(mask)) >= 3:
            rad_bin[station] = float(np.median(radius[mask]))
    good = np.flatnonzero(np.isfinite(rad_bin))
    if good.size == 0:
        return radius
    rad_bin = np.interp(np.arange(station_count), good, rad_bin[good])
    for _pass in range(3):
        if station_count < 3:
            break
        smoothed = rad_bin.copy()
        smoothed[1:-1] = 0.25 * rad_bin[:-2] + 0.5 * rad_bin[1:-1] + 0.25 * rad_bin[2:]
        rad_bin = smoothed
    mid = 0.5 * (arc_end[:-1] + arc_end[1:])
    return np.interp(arcs, mid, rad_bin)


def _pattern_repeat_count(radii: np.ndarray, pattern_repeat: float) -> int:
    if len(radii) == 0:
        return 1
    circumference = 2.0 * math.pi * float(np.median(radii))
    return max(1, int(round(circumference / pattern_repeat)))


def _pattern_density_spread(radii: np.ndarray, count: int, pattern_repeat: float) -> dict[str, float]:
    """How far local circumference sits from the chosen repeat count.

    1 means the ring matches ``count * pattern_repeat``. Taper moves this away from 1.
    """
    if len(radii) == 0 or count < 1 or pattern_repeat <= 0.0:
        return {"min": 1.0, "max": 1.0, "max_over_min": 1.0}
    local = (2.0 * math.pi * radii) / (count * pattern_repeat)
    low = float(np.min(local))
    high = float(np.max(local))
    ratio = high / low if low > _EPS else high
    return {"min": low, "max": high, "max_over_min": ratio}


def _mark_tube_seams(obj, faces, loop_verts, loop_start, loop_total, uvs) -> None:
    mesh = obj.data
    edge_key = {}
    for edge in mesh.edges:
        a, b = int(edge.vertices[0]), int(edge.vertices[1])
        edge_key[(a, b) if a < b else (b, a)] = edge
    for face_index in faces:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        for offset in range(count):
            loop_a = start + offset
            loop_b = start + ((offset + 1) % count)
            if abs(float(uvs[loop_a, 0] - uvs[loop_b, 0])) > 1e-6 and abs(
                float(uvs[loop_a, 1] - uvs[loop_b, 1])
            ) < 1e-4:
                a = int(loop_verts[loop_a])
                b = int(loop_verts[loop_b])
                edge = edge_key.get((a, b) if a < b else (b, a))
                if edge is not None:
                    edge.use_seam = True


def uv_tube(
    object: str,
    *,
    faces: list[int] | None = None,
    centerline: list[list[float]] | None = None,
    seam: list[float] | None = None,
    density: float = 512.0,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    pattern_repeat: float | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """MCP entry for ``blinder_uv_tube``."""
    import blinder

    obj = blinder.data.objects.get(str(object))
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {object!r} was not found")
    report = unwrap_tube_object(
        obj,
        faces=faces,
        centerline=centerline,
        seam=seam,
        density=density,
        texture_size=texture_size,
        uv_layer=uv_layer,
        pattern_repeat=pattern_repeat,
    )
    result = {"ok": True, **report}
    if request_id is not None:
        result["request_id"] = request_id
    return result
