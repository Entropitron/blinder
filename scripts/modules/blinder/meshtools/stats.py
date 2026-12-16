# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Curvature summaries and the read-only ``blinder_mesh_stats`` entry point.

Mean curvature is the Meyer cotangent mean-curvature normal

    H n = (1 / (2 A)) * sum_j (cot α_ij + cot β_ij) (x_i - x_j)

where α_ij and β_ij are the angles opposite edge ij, and A is the barycentric
vertex area (one third of each incident triangle). The scalar is the dot of
that vector with the area-weighted vertex normal, so a convex body with
outward normals is positive. On a sphere it is about ``2/radius`` (``k1 + k2``,
the cotangent Laplacian of position), not the averaged ``(k1 + k2) / 2``.

Gaussian curvature is the angle defect over the same area: ``(2π - Σθ) / A``
for interior vertices and ``(π - Σθ) / A`` for boundary vertices.

Both are matrix-free (``numpy.bincount`` and ``numpy.add.at``). The reported
scale is the mean edge length, the one-ring discrete operator. Multi-scale
smoothing is later.

Counts, manifold flags, area, and whole-mesh volume are copied from
``inspect_mesh_geometry``. Symmetry and bands call ``sculpt.measure``.
"""

from __future__ import annotations

import hashlib
import time

import numpy as np

from ..sculpt.mesh import fan_triangles
from .components import parts_report
from .holes import hole_report
from .selfx import intersect_report

DESCRIPTION = (
    "Read-only mesh report for one object or several. Does not move vertices, "
    "write attributes, or push an undo step. committed is false and device is cpu. "
    "Default checks: geometry, topology, parts, holes, degenerate, normals, edge_quality. "
    "Opt-in: self_intersection (exact BVH overlap, or sampled), curvature "
    "(cotangent mean curvature and angle-defect Gaussian curvature), symmetry, and bands. "
    "uv, attributes, renders, and write_fields are later. "
    "geometry and topology copy inspect_mesh_geometry, including area and volume already "
    "rounded to 6 decimals. Euler is verts - edges + faces from those counts. "
    "parts are union-find shells. The largest shell (absolute volume, then face count) "
    "is main and is never a floater. A floater is small (faces <= 0.002 of total faces, "
    "or volume <= 0.001 of the main volume) and either touches or sits inside main "
    "(gap 0) or its gap is greater than 0.02 times the bounding-box diagonal. "
    "A small shell in that open gap stays. "
    "holes are walked boundary loops. kind is tiny when edges <= 8, otherwise open_boundary. "
    "self_intersection exact mode overlaps a BVHTree with itself, drops i >= j, and drops "
    "pairs that share a vertex when ignore_adjacent is true. "
    "Mean curvature is the Meyer cotangent vector K=1/(2A) sum (cot α+cot β)(x_i-x_j), "
    "signed along the area-weighted vertex normal, about 2/radius (k1+k2) on a sphere. "
    "Gaussian curvature is the angle defect. "
    "symmetry and bands call blinder.sculpt.measure. "
    "Verdict is broken when non-manifold edges exceed 0.1% of edges or a coordinate is "
    "non-finite; needs_repair when any non-manifold edges, floaters, tiny holes, inward "
    "normals, or requested self-intersections remain; triangle_quality when the topology "
    "is otherwise fine and zero-area faces or slivers remain; minor when only "
    "open-boundary holes or smooth-shading creases remain; otherwise clean."
)

_DEFAULT_CHECKS = (
    "geometry",
    "topology",
    "parts",
    "holes",
    "degenerate",
    "normals",
    "edge_quality",
)
_OPT_IN = ("self_intersection", "curvature", "symmetry", "bands")
_LATER = ("uv", "attributes")
_KNOWN_CHECKS = _DEFAULT_CHECKS + _OPT_IN + _LATER


class _CallError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}


def _fail(code: str, message: str, path: str, details: dict, request_id: str) -> dict:
    return {
        "ok": False,
        "request_id": request_id,
        "committed": False,
        "error": {
            "code": code,
            "message": message,
            "path": path,
            "details": details,
        },
    }


def _finite(value, path: str, *, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        raise _CallError("INVALID_PARAM", f"Expected a finite number at {path}.", path, {})
    number = float(value)
    if number < minimum:
        raise _CallError("INVALID_PARAM", f"{path} must be >= {minimum}.", path, {})
    return number


def _summary(values: np.ndarray) -> dict:
    finite = values[np.isfinite(values)] if len(values) else values
    if len(finite) == 0:
        return {"min": 0.0, "p50": 0.0, "mean": 0.0, "max": 0.0}
    return {
        "min": float(np.min(finite)),
        "p50": float(np.median(finite)),
        "mean": float(np.mean(finite)),
        "max": float(np.max(finite)),
    }


def _boundary_vertices(triangles: np.ndarray, vertex_count: int) -> np.ndarray:
    mask = np.zeros(vertex_count, dtype=bool)
    if len(triangles) == 0:
        return mask
    first = triangles[:, [0, 1, 2]]
    second = triangles[:, [1, 2, 0]]
    low = np.minimum(first, second).astype(np.int64).ravel()
    high = np.maximum(first, second).astype(np.int64).ravel()
    keys = (low << 32) | high
    unique, counts = np.unique(keys, return_counts=True)
    boundary = unique[counts == 1]
    if boundary.size == 0:
        return mask
    mask[(boundary >> 32).astype(np.int32)] = True
    mask[(boundary & np.int64(0xFFFFFFFF)).astype(np.int32)] = True
    return mask


def _mean_edge(positions: np.ndarray, triangles: np.ndarray) -> float:
    if len(triangles) == 0:
        return 0.0
    first = triangles[:, [0, 1, 2]]
    second = triangles[:, [1, 2, 0]]
    low = np.minimum(first, second).astype(np.int64).ravel()
    high = np.maximum(first, second).astype(np.int64).ravel()
    keys = (low << 32) | high
    unique = np.unique(keys)
    low_u = (unique >> 32).astype(np.int32)
    high_u = (unique & np.int64(0xFFFFFFFF)).astype(np.int32)
    keep = low_u != high_u
    if not np.any(keep):
        return 0.0
    lengths = np.linalg.norm(positions[high_u[keep]] - positions[low_u[keep]], axis=1)
    return float(lengths.mean()) if len(lengths) else 0.0


def curvature_report(positions: np.ndarray, triangles: np.ndarray) -> list[dict]:
    """One-ring cotangent mean curvature and angle-defect Gaussian curvature.

    The list has one entry. ``mean`` is signed and about ``2/radius`` (``k1+k2``)
    on a sphere with outward normals.
    """
    vertex_count = int(positions.shape[0])
    scale = _mean_edge(positions, triangles)
    if len(triangles) == 0 or vertex_count == 0:
        empty = _summary(np.zeros(0, dtype=np.float64))
        return [
            {
                "scale_m": scale,
                "mean": empty,
                "gaussian": empty,
                "convention": _CURVATURE_CONVENTION,
            }
        ]
    index_i = triangles[:, 0]
    index_j = triangles[:, 1]
    index_k = triangles[:, 2]
    point_i = positions[index_i]
    point_j = positions[index_j]
    point_k = positions[index_k]
    edge_ij = point_j - point_i
    edge_ik = point_k - point_i
    edge_ji = point_i - point_j
    edge_jk = point_k - point_j
    edge_ki = point_i - point_k
    edge_kj = point_j - point_k

    def cot(left: np.ndarray, right: np.ndarray) -> np.ndarray:
        cross_norm = np.linalg.norm(np.cross(left, right), axis=1)
        dot = np.einsum("ij,ij->i", left, right)
        out = np.zeros(len(dot), dtype=np.float64)
        ok = cross_norm > 1e-16
        out[ok] = dot[ok] / cross_norm[ok]
        return out

    def angle(left: np.ndarray, right: np.ndarray) -> np.ndarray:
        cross_norm = np.linalg.norm(np.cross(left, right), axis=1)
        dot = np.einsum("ij,ij->i", left, right)
        return np.arctan2(cross_norm, dot)

    cot_i = cot(edge_ij, edge_ik)
    cot_j = cot(edge_ji, edge_jk)
    cot_k = cot(edge_ki, edge_kj)
    summed = np.zeros((vertex_count, 3), dtype=np.float64)
    np.add.at(summed, index_i, cot_k[:, None] * (point_i - point_j))
    np.add.at(summed, index_j, cot_k[:, None] * (point_j - point_i))
    np.add.at(summed, index_j, cot_i[:, None] * (point_j - point_k))
    np.add.at(summed, index_k, cot_i[:, None] * (point_k - point_j))
    np.add.at(summed, index_k, cot_j[:, None] * (point_k - point_i))
    np.add.at(summed, index_i, cot_j[:, None] * (point_i - point_k))

    cross = np.cross(edge_ij, edge_ik)
    area = 0.5 * np.linalg.norm(cross, axis=1)
    vertex_area = np.bincount(
        triangles.ravel(),
        weights=np.repeat(area / 3.0, 3),
        minlength=vertex_count,
    ).astype(np.float64)
    normal = np.zeros((vertex_count, 3), dtype=np.float64)
    np.add.at(normal, index_i, cross)
    np.add.at(normal, index_j, cross)
    np.add.at(normal, index_k, cross)
    normal_length = np.linalg.norm(normal, axis=1)
    usable = (vertex_area > 1e-16) & (normal_length > 1e-16)
    mean = np.full(vertex_count, np.nan, dtype=np.float64)
    if np.any(usable):
        mean_vector = summed[usable] / (2.0 * vertex_area[usable, None])
        unit = normal[usable] / normal_length[usable, None]
        mean[usable] = np.einsum("ij,ij->i", mean_vector, unit)

    angle_sum = np.bincount(index_i, weights=angle(edge_ij, edge_ik), minlength=vertex_count)
    angle_sum = angle_sum + np.bincount(index_j, weights=angle(edge_ji, edge_jk), minlength=vertex_count)
    angle_sum = angle_sum + np.bincount(index_k, weights=angle(edge_ki, edge_kj), minlength=vertex_count)
    boundary = _boundary_vertices(triangles, vertex_count)
    defect = np.where(boundary, np.pi, 2.0 * np.pi) - angle_sum
    gaussian = np.full(vertex_count, np.nan, dtype=np.float64)
    area_ok = vertex_area > 1e-16
    gaussian[area_ok] = defect[area_ok] / vertex_area[area_ok]
    return [
        {
            "scale_m": scale,
            "mean": _summary(mean[usable]),
            "gaussian": _summary(gaussian[area_ok]),
            "convention": _CURVATURE_CONVENTION,
        }
    ]


_CURVATURE_CONVENTION = (
    "Meyer cotangent vector K=1/(2A) sum_j (cot α_ij+cot β_ij)(x_i-x_j), "
    "dotted with the area-weighted unit vertex normal. Positive when that "
    "vector points along the outward normal. On a sphere this is about "
    "2/radius (k1+k2). Gaussian curvature is the angle defect "
    "(2π-Σθ)/A for interior vertices and (π-Σθ)/A on the boundary, "
    "with barycentric area A."
)


def _hash_positions(arrays: list[np.ndarray]) -> str:
    hasher = hashlib.sha256()
    for array in arrays:
        hasher.update(np.ascontiguousarray(array, dtype=np.float64).tobytes())
    return hasher.hexdigest()


def _read_positions(mesh) -> np.ndarray:
    count = len(mesh.vertices)
    positions = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", positions.ravel())
    return positions


def _read_loops(mesh):
    face_count = len(mesh.polygons)
    empty = np.zeros(0, dtype=np.int32)
    if face_count == 0:
        return empty, empty, empty
    starts = np.empty(face_count, dtype=np.int32)
    totals = np.empty(face_count, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    if len(mesh.loops):
        mesh.loops.foreach_get("vertex_index", loops)
    return starts, totals, loops


def _to_world(obj, local: np.ndarray) -> np.ndarray:
    if len(local) == 0:
        return local
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    if matrix.shape != (4, 4) or np.allclose(matrix, np.eye(4), atol=1e-9, rtol=0.0):
        return local
    homo = np.concatenate([local, np.ones((len(local), 1), dtype=np.float64)], axis=1)
    return (homo @ matrix.T)[:, :3]


def _triangle_metrics(positions: np.ndarray, triangles: np.ndarray, sliver_aspect: float) -> dict:
    if len(triangles) == 0:
        return {"slivers": 0, "min_angle_deg_p1": 0.0, "aspect_p99": 0.0}
    index_i = triangles[:, 0]
    index_j = triangles[:, 1]
    index_k = triangles[:, 2]
    point_i = positions[index_i]
    point_j = positions[index_j]
    point_k = positions[index_k]
    length_ij = np.linalg.norm(point_j - point_i, axis=1)
    length_jk = np.linalg.norm(point_k - point_j, axis=1)
    length_ki = np.linalg.norm(point_i - point_k, axis=1)
    longest = np.maximum(np.maximum(length_ij, length_jk), length_ki)
    shortest = np.minimum(np.minimum(length_ij, length_jk), length_ki)
    aspect = np.ones_like(longest)
    np.divide(longest, shortest, out=aspect, where=shortest > 1e-16)

    def angle(left: np.ndarray, right: np.ndarray) -> np.ndarray:
        cross_norm = np.linalg.norm(np.cross(left, right), axis=1)
        dot = np.einsum("ij,ij->i", left, right)
        return np.arctan2(cross_norm, dot)

    corner_i = angle(point_j - point_i, point_k - point_i)
    corner_j = angle(point_i - point_j, point_k - point_j)
    corner_k = angle(point_i - point_k, point_j - point_k)
    minimum = np.minimum(np.minimum(corner_i, corner_j), corner_k) * (180.0 / np.pi)
    finite_aspect = aspect[np.isfinite(aspect)]
    finite_angle = minimum[np.isfinite(minimum)]
    return {
        "slivers": int(np.count_nonzero(aspect >= float(sliver_aspect))),
        "min_angle_deg_p1": float(np.percentile(finite_angle, 1)) if len(finite_angle) else 0.0,
        "aspect_p99": float(np.percentile(finite_aspect, 99)) if len(finite_aspect) else 0.0,
    }


def _edge_stats(positions: np.ndarray, loop_starts, loop_totals, loop_verts, vertex_count: int):
    pairs: list[tuple[int, int]] = []
    for start, total in zip(loop_starts.tolist(), loop_totals.tolist()):
        count = int(total)
        origin = int(start)
        if count < 2:
            continue
        for offset in range(count):
            left = int(loop_verts[origin + offset])
            right = int(loop_verts[origin + ((offset + 1) % count)])
            if left == right:
                continue
            pairs.append((left, right) if left < right else (right, left))
    if not pairs:
        return 0.0, 0.0, {}
    unique = np.unique(np.asarray(pairs, dtype=np.int64), axis=0)
    lengths = np.linalg.norm(positions[unique[:, 1]] - positions[unique[:, 0]], axis=1)
    mean = float(lengths.mean()) if len(lengths) else 0.0
    deviation = float(lengths.std() / mean) if mean > 0.0 else 0.0
    degree = np.bincount(unique.ravel(), minlength=vertex_count)
    present = degree[degree > 0]
    values, counts = np.unique(present, return_counts=True)
    valence = {str(int(value)): int(count) for value, count in zip(values.tolist(), counts.tolist())}
    return mean, deviation, valence


def _nonplanar_count(positions: np.ndarray, loop_starts, loop_totals, loop_verts) -> int:
    count = 0
    for start, total in zip(loop_starts.tolist(), loop_totals.tolist()):
        corners = int(total)
        if corners <= 3:
            continue
        origin = int(start)
        index = loop_verts[origin : origin + corners]
        points = positions[index]
        newell = np.cross(points, np.roll(points, -1, axis=0)).sum(axis=0)
        length = float(np.linalg.norm(newell))
        if length < 1e-16:
            count += 1
            continue
        newell = newell / length
        base = points[0]
        nonplanar = False
        for corner in range(1, corners - 1):
            cross = np.cross(points[corner] - base, points[corner + 1] - base)
            cross_length = float(np.linalg.norm(cross))
            if cross_length < 1e-16:
                continue
            if float(np.dot(cross / cross_length, newell)) < 0.999:
                nonplanar = True
                break
        if nonplanar:
            count += 1
    return count


def _crease_count(positions: np.ndarray, loop_starts, loop_totals, loop_verts, *, min_dot: float = 0.5) -> int:
    face_count = int(loop_starts.shape[0])
    normals = np.zeros((face_count, 3), dtype=np.float64)
    endpoint_a: list[int] = []
    endpoint_b: list[int] = []
    faces: list[int] = []
    for face, (start, total) in enumerate(zip(loop_starts.tolist(), loop_totals.tolist())):
        corners = int(total)
        if corners < 3:
            continue
        origin = int(start)
        index = loop_verts[origin : origin + corners]
        points = positions[index]
        normals[face] = np.cross(points, np.roll(points, -1, axis=0)).sum(axis=0)
        for offset in range(corners):
            left = int(index[offset])
            right = int(index[(offset + 1) % corners])
            endpoint_a.append(left)
            endpoint_b.append(right)
            faces.append(face)
    if not endpoint_a:
        return 0
    left = np.asarray(endpoint_a, dtype=np.int64)
    right = np.asarray(endpoint_b, dtype=np.int64)
    face_ids = np.asarray(faces, dtype=np.int32)
    low = np.minimum(left, right)
    high = np.maximum(left, right)
    order = np.lexsort((face_ids, high, low))
    low = low[order]
    high = high[order]
    face_ids = face_ids[order]
    length = np.linalg.norm(normals, axis=1)
    length = np.maximum(length, 1e-16)
    unit = normals / length[:, None]
    creases = 0
    index = 0
    count = len(low)
    while index < count:
        end = index + 1
        while end < count and low[end] == low[index] and high[end] == high[index]:
            end += 1
        if end - index == 2:
            dot = float(np.dot(unit[face_ids[index]], unit[face_ids[index + 1]]))
            if dot < min_dot:
                creases += 1
        index = end
    return creases


def _parse_checks(checks) -> set[str]:
    if checks is None:
        return set(_DEFAULT_CHECKS)
    if not isinstance(checks, list) or not checks or not all(isinstance(item, str) for item in checks):
        raise _CallError(
            "INVALID_PARAM",
            "checks must be a non-empty list of check names.",
            "checks",
            {"valid": list(_KNOWN_CHECKS)},
        )
    later = [item for item in checks if item in _LATER]
    if later:
        raise _CallError(
            "INVALID_PARAM",
            f"{later[0]} is later and is not part of blinder_mesh_stats yet.",
            "checks",
            {"later": list(_LATER)},
        )
    unknown = [item for item in checks if item not in _KNOWN_CHECKS]
    if unknown:
        raise _CallError(
            "INVALID_PARAM",
            f"Unknown check {unknown[0]!r}.",
            "checks",
            {"valid": list(_KNOWN_CHECKS)},
        )
    return set(checks)


def _parse_thresholds(thresholds) -> dict:
    if thresholds is None:
        thresholds = {}
    if not isinstance(thresholds, dict):
        raise _CallError("INVALID_PARAM", "thresholds must be an object.", "thresholds", {})
    floater = thresholds.get("floater") or {}
    hole = thresholds.get("hole") or {}
    if not isinstance(floater, dict) or not isinstance(hole, dict):
        raise _CallError("INVALID_PARAM", "thresholds.floater and thresholds.hole must be objects.", "thresholds", {})
    return {
        "max_faces_frac": _finite(floater.get("max_faces_frac", 0.002), "thresholds.floater.max_faces_frac"),
        "max_volume_frac": _finite(floater.get("max_volume_frac", 0.001), "thresholds.floater.max_volume_frac"),
        "max_dist_rel": _finite(floater.get("max_dist_rel", 0.02), "thresholds.floater.max_dist_rel"),
        "max_edges_tiny": int(_finite(hole.get("max_edges_tiny", 8), "thresholds.hole.max_edges_tiny")),
        "sliver_aspect": _finite(thresholds.get("sliver_aspect", 20.0), "thresholds.sliver_aspect", minimum=0.0),
    }


def _parse_selfx(spec) -> tuple[str, int, bool]:
    if spec is None:
        spec = {}
    if not isinstance(spec, dict):
        raise _CallError("INVALID_PARAM", "self_intersection must be an object.", "self_intersection", {})
    mode = spec.get("mode", "exact")
    if mode not in ("exact", "sampled"):
        raise _CallError(
            "INVALID_PARAM",
            "self_intersection.mode must be exact or sampled.",
            "self_intersection.mode",
            {"valid_values": ["exact", "sampled"]},
        )
    scope = spec.get("scope", "all")
    if scope != "all":
        raise _CallError(
            "INVALID_PARAM",
            "self_intersection scope other than 'all' is later.",
            "self_intersection.scope",
            {"later": ["region"], "valid_values": ["all"]},
        )
    max_pairs = spec.get("max_pairs", 10000)
    if isinstance(max_pairs, bool) or not isinstance(max_pairs, int) or max_pairs < 1:
        raise _CallError(
            "INVALID_PARAM",
            "self_intersection.max_pairs must be an integer >= 1.",
            "self_intersection.max_pairs",
            {},
        )
    ignore = spec.get("ignore_adjacent", True)
    if not isinstance(ignore, bool):
        raise _CallError(
            "INVALID_PARAM",
            "self_intersection.ignore_adjacent must be a boolean.",
            "self_intersection.ignore_adjacent",
            {},
        )
    return mode, int(max_pairs), ignore


def _names(object_name, objects) -> list[str]:
    if object_name is not None and objects is not None:
        raise _CallError("INVALID_PARAM", "Pass object or objects, not both.", "objects", {})
    if object_name is None and objects is None:
        raise _CallError("INVALID_PARAM", "object or objects is required.", "object", {})
    if object_name is not None:
        if not isinstance(object_name, str) or not object_name:
            raise _CallError("INVALID_PARAM", "object must be a non-empty mesh name.", "object", {})
        return [object_name]
    if not isinstance(objects, list) or not objects or not all(isinstance(item, str) and item for item in objects):
        raise _CallError("INVALID_PARAM", "objects must be a non-empty list of mesh names.", "objects", {})
    return list(objects)


def _lookup(name: str, path: str):
    import blinder

    obj = blinder.data.objects.get(name)
    if obj is None:
        raise _CallError("OBJECT_NOT_FOUND", f"No object named {name!r}.", path, {})
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        raise _CallError(
            "NOT_A_MESH",
            f"Object {name!r} is {obj.type}, not a mesh.",
            path,
            {"type": str(obj.type)},
        )
    return obj


def _symmetry_block(name: str, spec):
    from ..sculpt.measure import measure as sculpt_measure

    if spec is None or spec == "auto" or (isinstance(spec, dict) and spec.get("axis", "auto") == "auto"):
        best = None
        for axis in ("x", "y", "z"):
            result = sculpt_measure(object=name, symmetry=axis)
            if not result.get("ok"):
                error = result.get("error") or {}
                raise _CallError(
                    error.get("code", "INVALID_PARAM"),
                    error.get("message", "symmetry failed"),
                    error.get("path") or "symmetry",
                    error.get("details") or {},
                )
            block = dict(result["symmetry"])
            block["axis"] = axis
            if best is None or block["max_error_m"] < best["max_error_m"]:
                best = block
        return best
    if isinstance(spec, str):
        if spec not in ("x", "y", "z"):
            raise _CallError(
                "INVALID_PARAM",
                "symmetry must be auto, x, y, z, or {axis, tolerance}.",
                "symmetry",
                {"valid_values": ["auto", "x", "y", "z"]},
            )
        result = sculpt_measure(object=name, symmetry=spec)
    elif isinstance(spec, dict):
        axis = spec.get("axis", "x")
        if axis not in ("x", "y", "z"):
            raise _CallError(
                "INVALID_PARAM",
                "symmetry.axis must be auto, x, y, or z.",
                "symmetry.axis",
                {"valid_values": ["auto", "x", "y", "z"]},
            )
        tolerance = _finite(spec.get("tolerance", 0.001), "symmetry.tolerance")
        result = sculpt_measure(object=name, symmetry={"plane": axis, "tolerance_m": tolerance})
    else:
        raise _CallError(
            "INVALID_PARAM",
            "symmetry must be auto, x, y, z, or {axis, tolerance}.",
            "symmetry",
            {"valid_values": ["auto", "x", "y", "z"]},
        )
    if not result.get("ok"):
        error = result.get("error") or {}
        raise _CallError(
            error.get("code", "INVALID_PARAM"),
            error.get("message", "symmetry failed"),
            error.get("path") or "symmetry",
            error.get("details") or {},
        )
    block = dict(result["symmetry"])
    block["axis"] = spec if isinstance(spec, str) else spec.get("axis", "x")
    return block


def _bands_block(name: str, spec):
    from ..sculpt.measure import measure as sculpt_measure

    if spec is None:
        spec = {}
    if not isinstance(spec, dict):
        raise _CallError("INVALID_PARAM", "bands must be an object.", "bands", {})
    cutoffs = spec.get("cutoffs_m", [0.04, 0.01, 0.004])
    if not isinstance(cutoffs, list) or not cutoffs:
        raise _CallError("INVALID_PARAM", "bands.cutoffs_m must be a non-empty list of metres.", "bands.cutoffs_m", {})
    region = spec.get("region", {"all": True})
    items = []
    for index, cutoff in enumerate(cutoffs):
        items.append(
            {
                "region": region,
                "cutoff_m": _finite(cutoff, f"bands.cutoffs_m[{index}]"),
                "bands_m": [],
            }
        )
    result = sculpt_measure(object=name, band_energy=items)
    if not result.get("ok"):
        error = result.get("error") or {}
        raise _CallError(
            error.get("code", "INVALID_PARAM"),
            error.get("message", "bands failed"),
            error.get("path") or "bands",
            error.get("details") or {},
        )
    return result["band_energy"]


def _verdict(report: dict, positions: np.ndarray) -> tuple[str, list[str]]:
    geometry = report.get("geometry")
    topology = report.get("topology")
    broken: list[str] = []
    if len(positions) and not bool(np.all(np.isfinite(positions))):
        broken.append("broken: non-finite coordinates")
    if geometry is not None and topology is not None:
        edges = int(geometry["edges"])
        non_manifold = int(topology["non_manifold_edges"])
        if edges > 0 and non_manifold > 0.001 * edges:
            broken.append("broken: non_manifold_edges exceed 0.1% of edges")
    if broken:
        return "broken", broken
    repair: list[str] = []
    if topology is not None and int(topology["non_manifold_edges"]) > 0:
        repair.append("needs_repair: non_manifold_edges > 0")
    parts = report.get("parts")
    if parts is not None and int(parts["floater_faces"]) > 0:
        repair.append("needs_repair: floaters > 0")
    holes = report.get("holes")
    if holes is not None and any(item["kind"] == "tiny" for item in holes["items"]):
        repair.append("needs_repair: tiny holes > 0")
    normals = report.get("normals")
    if normals is not None and float(normals["inward_fraction"]) > 0.5:
        repair.append("needs_repair: inward_fraction > 0.5")
    crossing = report.get("self_intersection")
    if crossing is not None and int(crossing["pairs"]) > 0:
        repair.append("needs_repair: self_intersection pairs > 0")
    degenerate = report.get("degenerate")
    quality: list[str] = []
    if degenerate is not None and int(degenerate["zero_area"]) > 0:
        quality.append("triangle_quality: zero_area faces > 0")
    if degenerate is not None and int(degenerate["slivers"]) > 0:
        quality.append("triangle_quality: slivers > 0")
    minor: list[str] = []
    if holes is not None and any(item["kind"] == "open_boundary" for item in holes["items"]):
        minor.append("minor: open_boundary holes")
    if normals is not None and int(normals["smooth_shading_discontinuities"]) > 0:
        minor.append("minor: smooth_shading_discontinuities > 0")
    if repair:
        return "needs_repair", repair + quality
    if quality:
        return "triangle_quality", quality + minor
    if minor:
        return "minor", minor
    return "clean", []


def _report_one(obj, path: str, wanted: set[str], thresholds: dict, selfx, curvature_spec, symmetry, bands):
    from ..inspect import inspect_mesh_geometry

    try:
        inspected = inspect_mesh_geometry(obj)
    except TypeError as exc:
        raise _CallError("NOT_A_MESH", str(exc), path, {"type": str(obj.type)}) from exc
    except KeyError as exc:
        raise _CallError("OBJECT_NOT_FOUND", str(exc), path, {}) from exc
    counts = inspected["counts"]
    inspected_topology = inspected["topology"]
    if int(counts["faces"]) == 0:
        raise _CallError(
            "EMPTY_MESH",
            f"Object {obj.name!r} has no faces.",
            path,
            {"faces": 0},
        )
    local = _read_positions(obj.data)
    world = _to_world(obj, local)
    starts, totals, loops = _read_loops(obj.data)
    triangles = fan_triangles(starts, totals, loops)
    warnings: list[dict] = []
    report: dict = {
        "object": obj.name,
        "epoch": 0,
        "base_hash": _hash_positions([local]),
    }
    geometry = {
        "verts": int(counts["vertices"]),
        "edges": int(counts["edges"]),
        "faces": int(counts["faces"]),
        "tris": int(counts["triangles"]),
        "volume_m3": inspected["metrics"]["signed_volume"],
        "area_m2": inspected["metrics"]["surface_area"],
        "volume_valid": bool(inspected_topology["is_watertight"]),
        "is_closed": bool(inspected_topology["is_watertight"]),
        "euler": int(counts["vertices"]) - int(counts["edges"]) + int(counts["faces"]),
    }
    topology = {
        "non_manifold_edges": int(inspected_topology["non_manifold_edges"]),
        "non_manifold_verts": int(inspected_topology["non_manifold_verts"]),
        "boundary_edges": int(inspected_topology["boundary_edges"]),
        "loose_verts": int(counts["loose_vertices"]),
        "loose_edges": int(counts["loose_edges"]),
    }
    if "geometry" in wanted:
        report["geometry"] = geometry
        if not geometry["volume_valid"]:
            warnings.append(
                {
                    "code": "VOLUME_INVALID",
                    "message": "Signed volume is not valid on an open or non-orientable mesh.",
                    "path": path + ".geometry.volume_m3",
                    "hint": "blinder_mesh_repair fill_holes",
                }
            )
    if "topology" in wanted:
        report["topology"] = topology
    if "parts" in wanted:
        report["parts"] = parts_report(
            world,
            starts,
            totals,
            loops,
            total_faces=int(counts["faces"]),
            bbox_diagonal=_diagonal(world),
            max_faces_frac=thresholds["max_faces_frac"],
            max_volume_frac=thresholds["max_volume_frac"],
            max_dist_rel=thresholds["max_dist_rel"],
        )
    if "holes" in wanted:
        report["holes"] = hole_report(
            world,
            starts,
            totals,
            loops,
            max_edges_tiny=thresholds["max_edges_tiny"],
        )
    if "degenerate" in wanted:
        metrics = _triangle_metrics(world, triangles, thresholds["sliver_aspect"])
        report["degenerate"] = {
            "zero_area": int(inspected_topology["degenerate_faces"]),
            "slivers": metrics["slivers"],
            "zero_length_edges": int(inspected_topology["zero_length_edges"]),
            "nonplanar_ngons": _nonplanar_count(world, starts, totals, loops),
            "min_angle_deg_p1": metrics["min_angle_deg_p1"],
            "aspect_p99": metrics["aspect_p99"],
        }
    if "normals" in wanted:
        smooth_ratio = float(inspected["shading"]["smooth_face_ratio"])
        creases = _crease_count(world, starts, totals, loops) if smooth_ratio > 0.0 else 0
        report["normals"] = {
            "inward_fraction": 1.0 if inspected["metrics"]["inverted_normals_suspected"] else 0.0,
            "flipped_vs_neighbors": int(inspected_topology["non_contiguous_edges"]),
            "smooth_shading_discontinuities": int(creases),
        }
    if "edge_quality" in wanted:
        mean_edge, edge_cv, valence = _edge_stats(world, starts, totals, loops, len(world))
        metrics = _triangle_metrics(world, triangles, thresholds["sliver_aspect"])
        report["edge_quality"] = {
            "mean_edge_m": mean_edge,
            "edge_cv": edge_cv,
            "min_angle_deg_p1": metrics["min_angle_deg_p1"],
            "aspect_p99": metrics["aspect_p99"],
            "valence": valence,
        }
    if "self_intersection" in wanted:
        mode, max_pairs, ignore_adjacent = _parse_selfx(selfx)
        report["self_intersection"] = intersect_report(
            world,
            triangles,
            mode=mode,
            max_pairs=max_pairs,
            ignore_adjacent=ignore_adjacent,
        )
    if "curvature" in wanted:
        if isinstance(curvature_spec, dict) and curvature_spec.get("scales"):
            warnings.append(
                {
                    "code": "CURVATURE_SCALE",
                    "message": "Multi-scale curvature is later. Reporting the one-ring discrete operator.",
                    "path": "curvature.scales",
                }
            )
        report["curvature"] = curvature_report(world, triangles)
    if "symmetry" in wanted:
        report["symmetry"] = _symmetry_block(obj.name, symmetry)
    if "bands" in wanted:
        report["bands"] = _bands_block(obj.name, bands)
    verdict, reasons = _verdict(report, world)
    report["verdict"] = verdict
    report["verdict_reasons"] = reasons
    return report, warnings, local


def _diagonal(positions: np.ndarray) -> float:
    if len(positions) == 0:
        return 0.0
    return float(np.linalg.norm(positions.max(axis=0) - positions.min(axis=0)))


def _execute(
    object_name,
    objects,
    checks,
    thresholds,
    self_intersection,
    curvature,
    symmetry,
    bands,
    request_id: str,
) -> dict:
    import blinder

    names = _names(object_name, objects)
    wanted = _parse_checks(checks)
    if self_intersection is not None:
        wanted.add("self_intersection")
    if curvature is not None:
        wanted.add("curvature")
    if symmetry is not None:
        wanted.add("symmetry")
    if bands is not None:
        wanted.add("bands")
    parsed_thresholds = _parse_thresholds(thresholds)
    if "self_intersection" in wanted:
        _parse_selfx(self_intersection)
    reports = []
    warnings: list[dict] = []
    if isinstance(thresholds, dict) and ("merge_dist" in thresholds or "degenerate_area_rel" in thresholds):
        warnings.append(
            {
                "code": "INSPECT_OWNED",
                "message": (
                    "Degenerate-face counts are copied from inspect_mesh_geometry. "
                    "merge_dist and degenerate_area_rel are not applied in this unit."
                ),
                "path": "thresholds",
            }
        )
    before: list[np.ndarray] = []
    single = object_name is not None
    for index, name in enumerate(names):
        path = "object" if single else f"objects[{index}]"
        obj = _lookup(name, path)
        report, extra, local = _report_one(
            obj,
            path,
            wanted,
            parsed_thresholds,
            self_intersection,
            curvature,
            symmetry,
            bands,
        )
        reports.append(report)
        warnings.extend(extra)
        before.append(local)
    after = []
    for report in reports:
        obj = blinder.data.objects.get(report["object"])
        if obj is None or obj.type != "MESH" or obj.data is None:
            raise _CallError("OBJECT_NOT_FOUND", f"No object named {report['object']!r}.", "object", {})
        after.append(_read_positions(obj.data))
    elapsed_ms = 0.0
    return {
        "ok": True,
        "request_id": request_id,
        "committed": False,
        "device": {
            "used": "cpu",
            "name": "cpu",
            "queued_ms": 0,
            "elapsed_ms": elapsed_ms,
            "threads": 1,
        },
        "determinism": {
            "seed": 0,
            "base_hash": _hash_positions(before),
            "result_hash": _hash_positions(after),
        },
        "stats": reports,
        "warnings": warnings,
        "guards": {"tripped": []},
    }


def run(
    object: str | None = None,
    objects: list | None = None,
    checks: list | None = None,
    thresholds: dict | None = None,
    self_intersection: dict | None = None,
    curvature: dict | None = None,
    symmetry=None,
    bands: dict | None = None,
    request_id: str | None = None,
    device: str | None = None,
    dry_run: bool | None = None,
    **extra,
):
    """Read-only mesh stats. Returns the envelope, or ``{ok: false, error}``."""
    request = request_id if isinstance(request_id, str) else ""
    if extra:
        unknown = sorted(str(key) for key in extra)
        return _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}.",
            unknown[0],
            {"unknown": unknown},
            request,
        )
    if device not in (None, "cpu", "auto"):
        return _fail(
            "INVALID_PARAM",
            "device is cpu in this unit. cuda and mps are later.",
            "device",
            {"valid_values": ["auto", "cpu"], "later": ["cuda", "mps"]},
            request,
        )
    if dry_run is not None and not isinstance(dry_run, bool):
        return _fail("INVALID_PARAM", "dry_run must be a boolean.", "dry_run", {}, request)
    if request_id is not None and not isinstance(request_id, str):
        return _fail("INVALID_PARAM", "request_id must be a string.", "request_id", {}, request)
    started = time.perf_counter()
    try:
        payload = _execute(
            object,
            objects,
            checks,
            thresholds,
            self_intersection,
            curvature,
            symmetry,
            bands,
            request,
        )
    except _CallError as exc:
        return _fail(exc.code, exc.message, exc.path, exc.details, request)
    payload["device"]["elapsed_ms"] = float((time.perf_counter() - started) * 1000.0)
    return payload
