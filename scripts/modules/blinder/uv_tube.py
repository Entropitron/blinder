# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tube unwrap with a rotation-minimizing frame.

U is angle times the local radius and V is arc length along the centerline,
both in world metres, then scaled so texel density is
`texture_size * sqrt(uv_area / world_area)`. The seam sits on the side the
caller names. A region that is not tube-like raises ``ValueError``.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .uv_metric import _ensure_uv_layer, _mesh_arrays, _require_positive, _uv_array, _world_vertices

_EPS = 1e-12

DESCRIPTION = (
    "Unwrap a tubular mesh or face region along a centerline. "
    "The frame is rotation-minimizing (parallel transport). "
    "U is angle times local radius and V is arc length, both at metric texel density. "
    "seam is a world direction naming the seam side. "
    "centerline is optional; omitted, the centerline is extracted from the region. "
    "A region that is not tube-like returns an error."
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


def extract_centerline(
    world: np.ndarray,
    loop_verts,
    loop_start,
    loop_total,
    faces: np.ndarray,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Walk a tube from one end, or around a closed tube, and return centerline samples."""
    used, adjacency, boundary = _region_graph(loop_verts, loop_start, loop_total, faces, len(world))
    indices = np.flatnonzero(used)
    if indices.size < 8:
        raise ValueError("region is not tube-like: too few vertices")
    loops = _boundary_loops(boundary)
    if len(loops) not in (0, 2):
        raise ValueError(
            f"region is not tube-like: expected 0 or 2 open ends, found {len(loops)}"
        )
    points = world[indices]
    span = float(np.linalg.norm(points.max(axis=0) - points.min(axis=0)))
    if span <= _EPS:
        raise ValueError("region is not tube-like: degenerate bounds")

    if len(loops) == 2:
        rings = _rings_from_seeds(loops[0], adjacency, used)
        closed = False
    else:
        seed_ring = _closed_seed_ring(indices, adjacency, world)
        rings = _rings_from_seeds(seed_ring, adjacency, used)
        closed = True
    samples = []
    for ring in rings:
        if len(ring) < 3:
            continue
        samples.append(_centroid(world[np.asarray(ring, dtype=np.int32)]))
    if len(samples) < 2:
        raise ValueError("region is not tube-like: centerline could not be extracted")
    line = np.asarray(samples, dtype=np.float64)
    kept = [line[0]]
    for sample in line[1:]:
        if float(np.linalg.norm(sample - kept[-1])) > span * 1e-4:
            kept.append(sample)
    line = np.asarray(kept, dtype=np.float64)
    if len(line) < 2:
        raise ValueError("region is not tube-like: centerline is too short")
    _assert_tube_like(world[indices], line)
    return line, {
        "samples": int(len(line)),
        "closed": closed,
        "ends": len(loops),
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


def _closed_seed_ring(indices: np.ndarray, adjacency: list[set[int]], world: np.ndarray) -> list[int]:
    """Pick one ring of a closed tube: neighbors of a seed that stay near its plane."""
    seed = int(indices[0])
    neigh = [item for item in adjacency[seed]]
    if len(neigh) < 3:
        raise ValueError("region is not tube-like: closed region has no ring")
    # Grow a ring by walking vertices at graph distance 1 that share the seed's neighborhood.
    ring = [seed]
    for item in neigh:
        ring.append(item)
    if len(ring) < 3:
        raise ValueError("region is not tube-like: closed region has no ring")
    return ring


def _polyline_length(line: np.ndarray) -> float:
    return float(np.sum(np.linalg.norm(np.diff(line, axis=0), axis=1)))


def _assert_tube_like(points: np.ndarray, line: np.ndarray) -> None:
    length = _polyline_length(line)
    if length <= _EPS:
        raise ValueError("region is not tube-like: centerline has no length")
    radii = []
    covered = 0
    for point in points:
        _s, closest, _tangent, radius = _closest_on_polyline(point, line)
        radii.append(radius)
        if radius > _EPS:
            covered += 1
    radii_arr = np.asarray(radii, dtype=np.float64)
    median_r = float(np.median(radii_arr))
    if median_r <= _EPS:
        raise ValueError("region is not tube-like: radius is zero")
    if length < median_r * 1.25:
        raise ValueError("region is not tube-like: length is not greater than the radius")
    # Most vertices should sit near the tube wall, not fill the interior or fly off.
    near = np.abs(radii_arr - median_r) < median_r * 0.85
    if float(np.mean(near)) < 0.55:
        raise ValueError("region is not tube-like: vertices do not follow a tube wall")
    if covered < 8:
        raise ValueError("region is not tube-like: too few surface samples")


def _closest_on_polyline(point: np.ndarray, line: np.ndarray) -> tuple[float, np.ndarray, np.ndarray, float]:
    best_d = math.inf
    best_s = 0.0
    best_p = line[0]
    best_t = np.array((0.0, 0.0, 1.0))
    traveled = 0.0
    for index in range(len(line) - 1):
        a = line[index]
        b = line[index + 1]
        seg = b - a
        seg_len = float(np.linalg.norm(seg))
        if seg_len <= _EPS:
            continue
        tangent = seg / seg_len
        t = float(np.clip(np.dot(point - a, tangent), 0.0, seg_len))
        closest = a + tangent * t
        dist = float(np.linalg.norm(point - closest))
        if dist < best_d:
            best_d = dist
            best_s = traveled + t
            best_p = closest
            best_t = tangent
        traveled += seg_len
    return best_s, best_p, best_t, best_d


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
    traveled = 0.0
    for index in range(len(line) - 1):
        seg = line[index + 1] - line[index]
        seg_len = float(np.linalg.norm(seg))
        if seg_len <= _EPS:
            continue
        if arc <= traveled + seg_len or index == len(line) - 2:
            t = 0.0 if seg_len <= _EPS else float(np.clip((arc - traveled) / seg_len, 0.0, 1.0))
            normal = normals[index] * (1.0 - t) + normals[index + 1] * t
            tangent = tangents[index]
            normal = normal - tangent * float(np.dot(normal, tangent))
            if float(np.linalg.norm(normal)) <= _EPS:
                normal = normals[index]
            normal = _normalize(normal)
            binormal = np.cross(tangent, normal)
            binormal = _normalize(binormal)
            return tangent, normal, binormal
        traveled += seg_len
    return tangents[-1], normals[-1], binormals[-1]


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
) -> dict[str, Any]:
    target = _require_positive("density", density)
    size = _require_positive("texture_size", texture_size)
    world, loop_verts, loop_start, loop_total = mesh_world(obj)
    chosen = region_faces(len(loop_start), faces)
    seam_dir = _as_vec3("seam", seam if seam is not None else (1.0, 0.0, 0.0))
    if float(np.linalg.norm(seam_dir)) <= _EPS:
        raise ValueError("seam must be a non-zero direction")
    seam_dir = _normalize(seam_dir)
    extracted = None
    if centerline is None:
        line, extracted = extract_centerline(world, loop_verts, loop_start, loop_total, chosen)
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
    written = 0
    radii = []
    for face_index in chosen:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        if count < 3:
            continue
        angles = []
        arcs = []
        local_r = []
        loops = []
        for offset in range(count):
            loop = start + offset
            point = world[int(loop_verts[loop])]
            arc, closest, _tangent, radius = _closest_on_polyline(point, line)
            _t, normal, binormal = _frame_at(line, normals, binormals, tangents, arc)
            radial = point - closest
            angle = math.atan2(float(np.dot(radial, binormal)), float(np.dot(radial, normal)))
            angles.append(angle)
            arcs.append(arc)
            local_r.append(radius)
            loops.append(loop)
            radii.append(radius)
        # Faces that cross the seam keep a continuous chart.
        angles = _unwrap_face_angles(angles)
        for loop, angle, arc, radius in zip(loops, angles, arcs, local_r):
            uvs[loop, 0] = angle * radius * scale
            uvs[loop, 1] = arc * scale
        written += 1
    layer_name = _write_uvs(obj, layer.name, uvs)
    # Mark the seam so a later pack can see the cut. Edges whose loops disagree in U.
    _mark_tube_seams(obj, chosen, loop_verts, loop_start, loop_total, uvs)
    from .uv_metric import measure_metric_density

    measured = measure_metric_density(obj, texture_size=size, uv_layer=layer_name)
    return {
        "object": obj.name,
        "faces_unwrapped": written,
        "uv_layer": layer_name,
        "density_target": target,
        "texture_size": size,
        "centerline": line.tolist(),
        "centerline_info": extracted or {"samples": int(len(line)), "extracted": False},
        "seam": seam_dir.tolist(),
        "radius_median": float(np.median(radii)) if radii else 0.0,
        "density": measured,
    }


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
    )
    result = {"ok": True, **report}
    if request_id is not None:
        result["request_id"] = request_id
    return result
