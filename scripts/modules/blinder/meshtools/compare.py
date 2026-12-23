# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only ``blinder_mesh_compare`` for two live mesh objects.

Positions default to object-space (``space`` ``local`` or ``object``). ``space``
``world`` transforms vertices by each object's ``matrix_world`` and transforms
normals by the inverse-transpose of the linear part. Nothing is written.

``correspondence`` ``closest`` (the default) queries every vertex of each mesh
against the other mesh's triangles with ``mathutils.bvhtree.BVHTree``. That
query is exact for vertices (``approximate`` is false). Hausdorff is the max of
the two directed maxima. Chamfer is the mean of the two directed means.

``correspondence`` ``index`` requires the same vertex count. ``per_vertex``
``max_m``, ``mean_m``, ``p95_m``, and ``verts_moved`` are copied from
``sculpt.measure`` compare, and Hausdorff is that ``max_m``. The helper does
not return per-vertex samples, so a region on an index pair uses the same
index pairing (vertex i of A with vertex i of B) for its mean and p95.

Volume is ``sculpt.mesh.signed_volume``. ``volume_valid`` is true only when
``from_object().closed`` is true for both meshes.

``align`` defaults to ``none``. ``bbox`` translates B so its bounding-box
centroid matches A; optional ``scale`` ``uniform`` or ``per_axis`` matches
size. ``icp`` is rigid iterative closest point (NumPy, SciPy ``cKDTree``,
Kabsch SVD). An explicit 4x4 matrix is applied to B before comparison. The
report returns the applied transform. Voxel IoU, silhouette IoU, renders, and
``write_fields`` stay unimplemented and return INVALID_PARAM.
"""

from __future__ import annotations

import hashlib
import time

import numpy as np

DESCRIPTION = (
    "Read-only distance between two mesh objects. Does not move vertices, "
    "write attributes, or push an undo step. committed is false and device is cpu. "
    "a and b are mesh object names. Default space is local (object coordinates). "
    "space world transforms vertices by matrix_world and normals by the inverse-transpose "
    "of the linear part. "
    "Default metrics: distance, hausdorff, chamfer, and volume. "
    "correspondence closest queries every vertex of each mesh against the other "
    "mesh's triangles with a BVHTree. Hausdorff is the max of the two directed maxima. "
    "Chamfer is the mean of the two directed means. approximate is false. "
    "correspondence index requires equal vertex counts and calls sculpt.measure "
    "compare for per_vertex max_m, mean_m, p95_m, and verts_moved when space is local "
    "and align is none. Hausdorff is that max_m. "
    "per_region evaluates a sculpt region on A and reports the count, mean, and p95 "
    "of distances for vertices with weight > 0. "
    "Volume is the signed tetrahedron sum. volume_valid is false when either mesh is open. "
    "align none leaves B as read. align bbox translates B so bbox centroids match; "
    "scale uniform or per_axis is optional. align icp is rigid ICP with bounded iterations. "
    "An explicit 4x4 matrix is applied to B. The report returns the applied transform, "
    "and for ICP the converged flag and residual."
)

_DEFAULT_METRICS = ("distance", "hausdorff", "chamfer", "volume")
_ALLOWED_METRICS = _DEFAULT_METRICS + ("per_vertex", "per_region")
_DISTANCE_METRICS = frozenset(("distance", "hausdorff", "chamfer"))
_INDEX_KEYS = ("max_m", "mean_m", "p95_m", "verts_moved")
_LATER_KEYS = ("voxel", "views", "renders", "write_fields")
_ALIGN_MODES = ("none", "bbox", "icp")
_ICP_MAX_ITERATIONS = 40
_ICP_TOLERANCE = 1e-7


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


def _parse_metrics(metrics) -> set[str]:
    if metrics is None:
        return set(_DEFAULT_METRICS)
    if not isinstance(metrics, list) or not metrics or not all(isinstance(item, str) for item in metrics):
        raise _CallError(
            "INVALID_PARAM",
            "metrics must be a non-empty list of metric names.",
            "metrics",
            {"valid": list(_ALLOWED_METRICS)},
        )
    later = [item for item in metrics if item not in _ALLOWED_METRICS]
    if later:
        raise _CallError(
            "INVALID_PARAM",
            f"{later[0]} is later and is not part of blinder_mesh_compare yet.",
            "metrics",
            {"later": later, "valid": list(_ALLOWED_METRICS)},
        )
    return set(metrics)


def _parse_correspondence(value) -> str:
    if value is None:
        value = "closest"
    if value not in ("closest", "index"):
        raise _CallError(
            "INVALID_PARAM",
            "correspondence must be closest or index.",
            "correspondence",
            {"valid_values": ["closest", "index"]},
        )
    return value


def _parse_regions(regions):
    if regions is None:
        return None
    if not isinstance(regions, list):
        raise _CallError("INVALID_PARAM", "regions must be a list.", "regions", {})
    for index, item in enumerate(regions):
        path = f"regions[{index}]"
        if not isinstance(item, dict):
            raise _CallError(
                "INVALID_PARAM",
                "Each regions entry must be an object with name and region.",
                path,
                {},
            )
        unknown = sorted(set(item) - {"name", "region"})
        if unknown:
            raise _CallError(
                "INVALID_PARAM",
                f"Unknown regions entry key {unknown[0]!r}.",
                path,
                {"unknown": unknown},
            )
        if not isinstance(item.get("name"), str) or not item["name"]:
            raise _CallError("INVALID_PARAM", "region name must be a non-empty string.", path + ".name", {})
        if not isinstance(item.get("region"), dict):
            raise _CallError("INVALID_PARAM", "region must be a sculpt region object.", path + ".region", {})
    return list(regions)


def _normalize_space(space, path: str) -> str:
    if space is None:
        return "local"
    if space in ("local", "object"):
        return "local"
    if space == "world":
        return "world"
    raise _CallError(
        "INVALID_PARAM",
        "space must be local, object, or world.",
        path,
        {"valid_values": ["local", "object", "world"]},
    )


def _mesh_ref(value, path: str) -> tuple[str, str]:
    if isinstance(value, str):
        if not value:
            raise _CallError("INVALID_PARAM", "Expected a mesh object name.", path, {})
        return value, "local"
    if isinstance(value, dict):
        if "file" in value:
            raise _CallError(
                "INVALID_PARAM",
                "MeshRef file import is later.",
                path,
                {"later": ["file"]},
            )
        space = _normalize_space(value.get("space", "object"), path + ".space")
        name = value.get("object")
        if isinstance(name, str) and name and set(value) <= {"object", "space"}:
            return name, space
        raise _CallError(
            "INVALID_PARAM",
            "Expected a mesh object name, or {object, space} with space local, object, or world. file is later.",
            path,
            {"later": ["file"]},
        )
    raise _CallError("INVALID_PARAM", "Expected a mesh object name.", path, {})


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


def _index_summary(name_a: str, name_b: str) -> dict:
    """Four index-distance numbers from ``sculpt.measure``, unchanged."""
    from ..sculpt.measure import measure as sculpt_measure

    result = sculpt_measure(object=name_a, compare={"with": name_b})
    if not result.get("ok"):
        error = result.get("error") or {}
        raise _CallError(
            error.get("code", "INVALID_PARAM"),
            error.get("message", "compare failed"),
            error.get("path") or "b",
            error.get("details") or {},
        )
    block = result["compare"]
    return {key: block[key] for key in _INDEX_KEYS}


def _bvh(mesh):
    from mathutils.bvhtree import BVHTree

    if mesh.triangle_count == 0:
        raise _CallError(
            "EMPTY_MESH",
            "Closest-point distance needs a mesh with faces.",
            "b",
            {"triangles": 0},
        )
    return BVHTree.FromPolygons(
        mesh.positions.tolist(),
        mesh.triangles.tolist(),
        all_triangles=True,
    )


def _closest_distances(points: np.ndarray, tree) -> np.ndarray:
    count = int(points.shape[0])
    dists = np.empty(count, dtype=np.float64)
    for index in range(count):
        point = points[index]
        found = tree.find_nearest((float(point[0]), float(point[1]), float(point[2])))
        if found is None or found[0] is None:
            raise _CallError(
                "EMPTY_MESH",
                "Closest-point query failed because the mesh has no triangles.",
                "b",
                {},
            )
        dists[index] = float(found[3])
    if count and not np.all(np.isfinite(dists)):
        raise _CallError(
            "INVALID_PARAM",
            "Closest-point distances were not finite.",
            "b",
            {},
        )
    return dists


def _summarize(dists: np.ndarray, tolerance: float) -> dict:
    count = int(dists.shape[0])
    if count == 0:
        return {"mean": 0.0, "rms": 0.0, "max": 0.0, "p95": 0.0, "p99": 0.0, "within_tol_pct": 100.0}
    return {
        "mean": float(np.mean(dists)),
        "rms": float(np.sqrt(np.mean(dists * dists))),
        "max": float(np.max(dists)),
        "p95": float(np.quantile(dists, 0.95)),
        "p99": float(np.quantile(dists, 0.99)),
        "within_tol_pct": float(100.0 * np.count_nonzero(dists <= tolerance) / count),
    }


def _worst(points_a, dist_a, points_b, dist_b, limit: int = 5) -> list[dict]:
    ranked = []
    for side, points, dists in (("a", points_a, dist_a), ("b", points_b, dist_b)):
        for index, dist in enumerate(np.asarray(dists, dtype=np.float64).tolist()):
            point = points[index]
            ranked.append((float(dist), side, float(point[0]), float(point[1]), float(point[2])))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [
        {"point": [x, y, z], "side": side, "dist_m": dist}
        for dist, side, x, y, z in ranked[:limit]
    ]


def _distance_block(summary_ab: dict, summary_ba: dict, hausdorff: float, chamfer: float, diagonal: float, worst: list) -> dict:
    if diagonal > 0.0:
        relative = float(hausdorff) / float(diagonal)
    else:
        relative = 0.0
    return {
        "a_to_b": summary_ab,
        "b_to_a": summary_ba,
        "hausdorff_m": float(hausdorff),
        "hausdorff_rel": relative,
        "chamfer_m": float(chamfer),
        "worst": worst,
        "approximate": False,
    }


def _per_region(region_specs, distances: np.ndarray, mesh, obj) -> list[dict]:
    from ..sculpt.regions import InputError, evaluate

    reports = []
    for index, spec in enumerate(region_specs):
        path = f"regions[{index}].region"
        try:
            weights = evaluate(spec["region"], mesh, obj, float(mesh.diagonal_m), path)
        except InputError as exc:
            raise _CallError(exc.code, exc.message, exc.path, exc.details) from exc
        chosen = distances[np.asarray(weights) > 0.0]
        count = int(chosen.shape[0])
        if count == 0:
            raise _CallError(
                "REGION_EMPTY",
                f"Region {spec['name']!r} selects no vertices on A.",
                f"regions[{index}]",
                {"verts_a": 0},
            )
        reports.append(
            {
                "name": spec["name"],
                "verts_a": count,
                "a_to_b_mean_m": float(np.mean(chosen)),
                "a_to_b_p95_m": float(np.quantile(chosen, 0.95)),
            }
        )
    return reports


def _volume_block(mesh_a, mesh_b, warnings: list[dict]) -> dict:
    from ..sculpt.mesh import signed_volume

    volume_a = float(signed_volume(mesh_a.positions, mesh_a.triangles))
    volume_b = float(signed_volume(mesh_b.positions, mesh_b.triangles))
    closed_a = bool(mesh_a.closed)
    closed_b = bool(mesh_b.closed)
    valid = closed_a and closed_b
    if not valid:
        warnings.append(
            {
                "code": "VOLUME_INVALID",
                "message": "Signed volume is not valid when either mesh is open.",
                "path": "volume",
                "hint": "blinder_mesh_repair fill_holes",
                "details": {"a_closed": closed_a, "b_closed": closed_b},
            }
        )
    delta = volume_b - volume_a
    if volume_a != 0.0:
        delta_pct = 100.0 * delta / volume_a
    else:
        delta_pct = 0.0
    return {
        "a_m3": volume_a,
        "b_m3": volume_b,
        "delta_m3": delta,
        "delta_pct": delta_pct,
        "volume_valid": valid,
    }


def _scale_warning(mesh_a, mesh_b) -> dict | None:
    diag_a = float(mesh_a.diagonal_m)
    diag_b = float(mesh_b.diagonal_m)
    if diag_a <= 0.0 or diag_b <= 0.0:
        return None
    if max(diag_a, diag_b) <= 1.5 * min(diag_a, diag_b):
        return None
    return {
        "code": "SCALE_MISMATCH",
        "message": "Bounding-box diagonals differ by more than 1.5. Pass align bbox or icp to match them.",
        "path": "b",
        "details": {"a_diagonal_m": diag_a, "b_diagonal_m": diag_b},
    }


def _matrix4(value, path: str) -> np.ndarray:
    raw = value.get("matrix") if isinstance(value, dict) and "matrix" in value and "mode" not in value else value
    if isinstance(raw, dict) and "matrix" in raw:
        raw = raw["matrix"]
    try:
        matrix = np.asarray(raw, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise _CallError("INVALID_PARAM", "align matrix must be a 4x4 list of numbers.", path, {}) from exc
    if matrix.shape != (4, 4) or not np.all(np.isfinite(matrix)):
        raise _CallError("INVALID_PARAM", "align matrix must be a finite 4x4 matrix.", path, {})
    return matrix


def _matrix_list(matrix: np.ndarray) -> list[list[float]]:
    return [[float(matrix[r, c]) for c in range(4)] for r in range(4)]


def _transform_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    coords = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if len(coords) == 0:
        return coords.reshape(0, 3)
    homo = np.concatenate([coords, np.ones((len(coords), 1), dtype=np.float64)], axis=1)
    return (homo @ matrix.T)[:, :3]


def _transform_normals(normals: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    if len(normals) == 0:
        return np.asarray(normals, dtype=np.float64).reshape(0, 3)
    linear = np.asarray(matrix, dtype=np.float64)[:3, :3]
    try:
        inverse = np.linalg.inv(linear)
    except np.linalg.LinAlgError:
        inverse = np.linalg.pinv(linear)
    transformed = normals @ inverse
    lengths = np.linalg.norm(transformed, axis=1, keepdims=True)
    lengths = np.maximum(lengths, 1e-18)
    return transformed / lengths


def _read_normals(mesh) -> np.ndarray:
    count = len(mesh.vertices)
    normals = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("normal", normals.ravel())
    return normals


def _rebuild_mesh(positions: np.ndarray, triangles: np.ndarray):
    from ..sculpt.mesh import MeshArrays, _build_adjacency, bbox_of

    offsets, neighbors, lengths, closed = _build_adjacency(positions, triangles)
    low, high, diagonal = bbox_of(positions)
    mean_edge = float(lengths.mean()) if len(lengths) else 0.0
    return MeshArrays(
        positions=np.asarray(positions, dtype=np.float64),
        triangles=triangles,
        offsets=offsets,
        neighbors=neighbors,
        edge_lengths=lengths,
        closed=bool(closed) and len(triangles) > 0,
        mean_edge_m=mean_edge,
        bbox_min=low,
        bbox_max=high,
        diagonal_m=diagonal,
    )


def _mesh_in_space(obj, space: str):
    from ..sculpt.mesh import from_object

    mesh = from_object(obj)
    normals = _read_normals(obj.data)
    if space != "world":
        return mesh, normals, np.eye(4, dtype=np.float64)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    positions = _transform_points(mesh.positions, matrix)
    world_normals = _transform_normals(normals, matrix)
    return _rebuild_mesh(positions, mesh.triangles), world_normals, matrix


def _parse_align(align):
    if align is None or align == "none":
        return {"mode": "none"}
    if isinstance(align, str):
        if align in _ALIGN_MODES:
            return {"mode": align}
        raise _CallError(
            "INVALID_PARAM",
            f"align {align!r} is not none, bbox, icp, or a 4x4 matrix.",
            "align",
            {"valid_values": list(_ALIGN_MODES)},
        )
    if isinstance(align, (list, tuple)):
        return {"mode": "matrix", "matrix": _matrix4(align, "align")}
    if isinstance(align, dict):
        if "matrix" in align and align.get("mode") in (None, "matrix"):
            parsed = {"mode": "matrix", "matrix": _matrix4(align, "align")}
            unknown = sorted(set(align) - {"mode", "matrix"})
            if unknown:
                raise _CallError(
                    "INVALID_PARAM",
                    f"Unknown align key {unknown[0]!r}.",
                    f"align.{unknown[0]}",
                    {"unknown": unknown},
                )
            return parsed
        mode = align.get("mode", "none")
        if mode not in _ALIGN_MODES:
            raise _CallError(
                "INVALID_PARAM",
                f"align mode {mode!r} is not none, bbox, or icp.",
                "align.mode",
                {"valid_values": list(_ALIGN_MODES)},
            )
        parsed = {"mode": mode}
        if mode == "bbox":
            unknown = sorted(set(align) - {"mode", "scale"})
            if unknown:
                raise _CallError(
                    "INVALID_PARAM",
                    f"Unknown align key {unknown[0]!r}.",
                    f"align.{unknown[0]}",
                    {"unknown": unknown},
                )
            scale = align.get("scale", False)
            if scale in (False, None, "none"):
                parsed["scale"] = "none"
            elif scale in (True, "uniform"):
                parsed["scale"] = "uniform"
            elif scale == "per_axis":
                parsed["scale"] = "per_axis"
            else:
                raise _CallError(
                    "INVALID_PARAM",
                    "align.scale must be false, true, uniform, or per_axis.",
                    "align.scale",
                    {"valid_values": [False, True, "uniform", "per_axis"]},
                )
            return parsed
        if mode == "icp":
            unknown = sorted(set(align) - {"mode", "max_iterations", "tolerance"})
            if unknown:
                raise _CallError(
                    "INVALID_PARAM",
                    f"Unknown align key {unknown[0]!r}.",
                    f"align.{unknown[0]}",
                    {"unknown": unknown},
                )
            iterations = align.get("max_iterations", _ICP_MAX_ITERATIONS)
            if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
                raise _CallError(
                    "INVALID_PARAM",
                    "align.max_iterations must be an integer >= 1.",
                    "align.max_iterations",
                    {},
                )
            parsed["max_iterations"] = min(int(iterations), 200)
            tolerance = align.get("tolerance", _ICP_TOLERANCE)
            parsed["tolerance"] = _finite(tolerance, "align.tolerance")
            return parsed
        unknown = sorted(set(align) - {"mode"})
        if unknown:
            raise _CallError(
                "INVALID_PARAM",
                f"Unknown align key {unknown[0]!r}.",
                f"align.{unknown[0]}",
                {"unknown": unknown},
            )
        return parsed
    raise _CallError(
        "INVALID_PARAM",
        "align must be none, bbox, icp, a 4x4 matrix, or an object with mode or matrix.",
        "align",
        {"valid_values": list(_ALIGN_MODES)},
    )


def _bbox_align(mesh_a, mesh_b, scale: str) -> tuple[np.ndarray, np.ndarray]:
    low_a, high_a = mesh_a.bbox_min, mesh_a.bbox_max
    low_b, high_b = mesh_b.bbox_min, mesh_b.bbox_max
    centre_a = 0.5 * (low_a + high_a)
    centre_b = 0.5 * (low_b + high_b)
    scale_vec = np.ones(3, dtype=np.float64)
    if scale == "uniform":
        diag_a = float(mesh_a.diagonal_m)
        diag_b = float(mesh_b.diagonal_m)
        factor = 1.0 if diag_b <= 0.0 else diag_a / diag_b
        scale_vec[:] = factor
    elif scale == "per_axis":
        extent_a = high_a - low_a
        extent_b = high_b - low_b
        for axis in range(3):
            if extent_b[axis] > 1e-18:
                scale_vec[axis] = float(extent_a[axis] / extent_b[axis])
    matrix = np.eye(4, dtype=np.float64)
    matrix[0, 0], matrix[1, 1], matrix[2, 2] = (float(scale_vec[0]), float(scale_vec[1]), float(scale_vec[2]))
    translation = centre_a - scale_vec * centre_b
    matrix[:3, 3] = translation
    moved = (mesh_b.positions * scale_vec) + translation
    return matrix, moved


def _kabsch(source: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    centre_s = source.mean(axis=0)
    centre_t = target.mean(axis=0)
    covariance = (source - centre_s).T @ (target - centre_t)
    u_mat, _singular, vt_mat = np.linalg.svd(covariance)
    rotation = vt_mat.T @ u_mat.T
    if np.linalg.det(rotation) < 0.0:
        vt_mat = vt_mat.copy()
        vt_mat[-1, :] *= -1.0
        rotation = vt_mat.T @ u_mat.T
    translation = centre_t - rotation @ centre_s
    return rotation, translation


def _rigid_matrix(rotation: np.ndarray, translation: np.ndarray) -> np.ndarray:
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = translation
    return matrix


def _icp_align(mesh_a, mesh_b, max_iterations: int, tolerance: float) -> dict:
    from scipy.spatial import cKDTree

    if mesh_a.vertex_count == 0 or mesh_b.vertex_count == 0:
        raise _CallError("EMPTY_MESH", "ICP needs vertices on both meshes.", "align", {})
    tree = cKDTree(mesh_a.positions)
    current = np.array(mesh_b.positions, dtype=np.float64, copy=True)
    rotation_total = np.eye(3, dtype=np.float64)
    translation_total = np.zeros(3, dtype=np.float64)
    previous = None
    residual = 0.0
    converged = False
    used = 0
    diag = max(float(mesh_a.diagonal_m), 1e-12)
    limit = float(tolerance) * diag if tolerance < 1.0 else float(tolerance)
    for iteration in range(max_iterations):
        used = iteration + 1
        _distances, indices = tree.query(current, k=1)
        matched = mesh_a.positions[np.asarray(indices, dtype=np.int64)]
        rotation, translation = _kabsch(current, matched)
        current = (current @ rotation.T) + translation
        rotation_total = rotation @ rotation_total
        translation_total = rotation @ translation_total + translation
        residual = float(np.sqrt(np.mean(np.sum((current - matched) ** 2, axis=1))))
        if previous is not None and abs(previous - residual) <= limit:
            converged = True
            break
        previous = residual
    matrix = _rigid_matrix(rotation_total, translation_total)
    return {
        "matrix": matrix,
        "positions": current,
        "converged": converged,
        "residual": residual,
        "iterations": used,
    }


def _apply_align(mesh_a, mesh_b, spec: dict) -> tuple[object, dict]:
    mode = spec["mode"]
    report = {
        "mode": mode,
        "matrix": _matrix_list(np.eye(4, dtype=np.float64)),
        "applied_to": "b",
    }
    if mode == "none":
        return mesh_b, report
    if mode == "bbox":
        scale = spec.get("scale", "none")
        matrix, moved = _bbox_align(mesh_a, mesh_b, scale)
        report["matrix"] = _matrix_list(matrix)
        report["scale"] = scale
        report["translation"] = [float(matrix[0, 3]), float(matrix[1, 3]), float(matrix[2, 3])]
        return _rebuild_mesh(moved, mesh_b.triangles), report
    if mode == "icp":
        outcome = _icp_align(
            mesh_a,
            mesh_b,
            int(spec.get("max_iterations", _ICP_MAX_ITERATIONS)),
            float(spec.get("tolerance", _ICP_TOLERANCE)),
        )
        report["matrix"] = _matrix_list(outcome["matrix"])
        report["converged"] = bool(outcome["converged"])
        report["residual"] = float(outcome["residual"])
        report["iterations"] = int(outcome["iterations"])
        return _rebuild_mesh(outcome["positions"], mesh_b.triangles), report
    matrix = spec["matrix"]
    moved = _transform_points(mesh_b.positions, matrix)
    report["matrix"] = _matrix_list(matrix)
    return _rebuild_mesh(moved, mesh_b.triangles), report


def _index_summary_arrays(positions_a: np.ndarray, positions_b: np.ndarray) -> tuple[dict, np.ndarray]:
    if len(positions_a) == 0:
        zeros = np.zeros((0,), dtype=np.float64)
        return {"max_m": 0.0, "mean_m": 0.0, "p95_m": 0.0, "verts_moved": 0}, zeros
    dist = np.linalg.norm(positions_a - positions_b, axis=1)
    moved = int(np.count_nonzero(dist > 1e-12))
    return {
        "max_m": float(np.max(dist)),
        "mean_m": float(np.mean(dist)),
        "p95_m": float(np.quantile(dist, 0.95)),
        "verts_moved": moved,
    }, dist


def _execute(
    name_a: str,
    name_b: str,
    wanted: set[str],
    mode: str,
    region_specs,
    tolerance_m,
    seed_value: int,
    request_id: str,
    space_a: str = "local",
    space_b: str = "local",
    align_spec: dict | None = None,
) -> dict:
    from ..sculpt.mesh import from_object

    obj_a = _lookup(name_a, "a")
    obj_b = _lookup(name_b, "b")
    before = [_read_positions(obj_a.data), _read_positions(obj_b.data)]
    mesh_a_local = from_object(obj_a)
    mesh_a, normals_a, _matrix_a = _mesh_in_space(obj_a, space_a)
    mesh_b, normals_b, _matrix_b = _mesh_in_space(obj_b, space_b)
    align_spec = align_spec or {"mode": "none"}
    mesh_b, align_report = _apply_align(mesh_a, mesh_b, align_spec)
    if align_spec["mode"] != "none":
        normals_b = _transform_normals(normals_b, np.asarray(align_report["matrix"], dtype=np.float64))
    if tolerance_m is None:
        tolerance = 0.001 * float(mesh_a.diagonal_m)
    else:
        tolerance = _finite(tolerance_m, "tolerance_m")
    if mode == "index" and mesh_a.vertex_count != mesh_b.vertex_count:
        raise _CallError(
            "COMPARE_TOPOLOGY_MISMATCH",
            "correspondence index requires the same vertex count and order "
            f"({mesh_a.vertex_count} vs {mesh_b.vertex_count}).",
            "correspondence",
            {"a_vertices": int(mesh_a.vertex_count), "b_vertices": int(mesh_b.vertex_count)},
        )
    if "per_vertex" in wanted and mode != "index":
        raise _CallError(
            "INVALID_PARAM",
            "per_vertex requires correspondence index.",
            "metrics",
            {"correspondence": mode},
        )
    if "per_region" in wanted and region_specs is None:
        raise _CallError(
            "INVALID_PARAM",
            "per_region requires regions.",
            "regions",
            {},
        )

    warnings: list[dict] = []
    scale = _scale_warning(mesh_a, mesh_b)
    if scale is not None:
        warnings.append(scale)
    stats: dict = {
        "a": {
            "object": obj_a.name,
            "vertices": int(mesh_a.vertex_count),
            "faces": int(len(obj_a.data.polygons)),
        },
        "b": {
            "object": obj_b.name,
            "vertices": int(mesh_b.vertex_count),
            "faces": int(len(obj_b.data.polygons)),
        },
        "correspondence": mode,
        "tolerance_m": float(tolerance),
        "space": {"a": space_a, "b": space_b},
        "align": align_report,
        "normals": {
            "a_space": space_a,
            "b_space": space_b,
            "a_count": int(len(normals_a)),
            "b_count": int(len(normals_b)),
        },
    }

    per_vertex = None
    index_dist = None
    use_live_index = mode == "index" and space_a == "local" and space_b == "local" and align_spec["mode"] == "none"
    if mode == "index":
        if use_live_index:
            per_vertex = _index_summary(obj_a.name, obj_b.name)
            if mesh_a.vertex_count:
                index_dist = np.linalg.norm(mesh_a.positions - mesh_b.positions, axis=1)
            else:
                index_dist = np.zeros((0,), dtype=np.float64)
        else:
            per_vertex, index_dist = _index_summary_arrays(mesh_a.positions, mesh_b.positions)

    dist_ab = None
    dist_ba = None
    need_distance = bool(wanted & _DISTANCE_METRICS)
    need_region = region_specs is not None
    if mode == "closest" and (need_distance or need_region):
        if mesh_a.triangle_count == 0 or mesh_b.triangle_count == 0:
            raise _CallError(
                "EMPTY_MESH",
                "Closest-point distance needs both meshes to have faces.",
                "a" if mesh_a.triangle_count == 0 else "b",
                {
                    "a_triangles": int(mesh_a.triangle_count),
                    "b_triangles": int(mesh_b.triangle_count),
                },
            )
        tree_b = _bvh(mesh_b)
        dist_ab = _closest_distances(mesh_a.positions, tree_b)
        if need_distance:
            tree_a = _bvh(mesh_a)
            dist_ba = _closest_distances(mesh_b.positions, tree_a)

    if need_distance:
        if mode == "index":
            summary = _summarize(index_dist, tolerance)
            summary["mean"] = per_vertex["mean_m"]
            summary["max"] = per_vertex["max_m"]
            stats["distance"] = _distance_block(
                dict(summary),
                dict(summary),
                per_vertex["max_m"],
                per_vertex["mean_m"],
                float(mesh_a.diagonal_m),
                _worst(mesh_a.positions, index_dist, mesh_b.positions, index_dist),
            )
        else:
            summary_ab = _summarize(dist_ab, tolerance)
            summary_ba = _summarize(dist_ba, tolerance)
            hausdorff = max(summary_ab["max"], summary_ba["max"])
            chamfer = 0.5 * (summary_ab["mean"] + summary_ba["mean"])
            stats["distance"] = _distance_block(
                summary_ab,
                summary_ba,
                hausdorff,
                chamfer,
                float(mesh_a.diagonal_m),
                _worst(mesh_a.positions, dist_ab, mesh_b.positions, dist_ba),
            )
    if "volume" in wanted:
        stats["volume"] = _volume_block(mesh_a, mesh_b, warnings)
    if per_vertex is not None:
        stats["per_vertex"] = per_vertex
    if need_region:
        if mode == "index":
            samples = index_dist
        else:
            samples = dist_ab
        stats["per_region"] = _per_region(region_specs, samples, mesh_a_local, obj_a)

    after = [_read_positions(obj_a.data), _read_positions(obj_b.data)]
    return {
        "ok": True,
        "request_id": request_id,
        "committed": False,
        "device": {
            "used": "cpu",
            "name": "cpu",
            "queued_ms": 0,
            "elapsed_ms": 0.0,
            "threads": 1,
        },
        "determinism": {
            "seed": seed_value,
            "base_hash": _hash_positions(before),
            "result_hash": _hash_positions(after),
        },
        "stats": stats,
        "warnings": warnings,
        "guards": {"tripped": []},
    }


def compare(
    a,
    b,
    metrics=None,
    correspondence="closest",
    regions=None,
    tolerance_m=None,
    request_id=None,
    seed=None,
    dry_run=None,
    align=None,
    voxel=None,
    views=None,
    renders=None,
    write_fields=None,
    **extra,
):
    """Compare meshes ``a`` and ``b``. Returns the envelope, or ``{ok: false, error}``."""
    request = request_id if isinstance(request_id, str) else ""
    if request_id is not None and not isinstance(request_id, str):
        return _fail("INVALID_PARAM", "request_id must be a string.", "request_id", {}, "")
    if extra:
        unknown = sorted(str(key) for key in extra)
        return _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}.",
            unknown[0],
            {"unknown": unknown},
            request,
        )
    later_values = {
        "voxel": voxel,
        "views": views,
        "renders": renders,
        "write_fields": write_fields,
    }
    later_present = [key for key in _LATER_KEYS if later_values[key] is not None]
    if later_present:
        key = later_present[0]
        return _fail(
            "INVALID_PARAM",
            f"{key} is later and is not part of blinder_mesh_compare yet.",
            key,
            {"later": later_present},
            request,
        )
    if dry_run is not None and not isinstance(dry_run, bool):
        return _fail("INVALID_PARAM", "dry_run must be a boolean.", "dry_run", {}, request)
    if seed is None:
        seed_value = 0
    elif isinstance(seed, bool) or not isinstance(seed, int):
        return _fail("INVALID_PARAM", "seed must be an integer.", "seed", {}, request)
    else:
        seed_value = int(seed)
    started = time.perf_counter()
    try:
        name_a, space_a = _mesh_ref(a, "a")
        name_b, space_b = _mesh_ref(b, "b")
        wanted = _parse_metrics(metrics)
        mode = _parse_correspondence(correspondence)
        region_specs = _parse_regions(regions)
        align_spec = _parse_align(align)
        payload = _execute(
            name_a,
            name_b,
            wanted,
            mode,
            region_specs,
            tolerance_m,
            seed_value,
            request,
            space_a,
            space_b,
            align_spec,
        )
    except _CallError as exc:
        return _fail(exc.code, exc.message, exc.path, exc.details, request)
    payload["device"]["elapsed_ms"] = float((time.perf_counter() - started) * 1000.0)
    return payload
