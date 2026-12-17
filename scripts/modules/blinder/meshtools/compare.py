# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only ``blinder_mesh_compare`` for two live mesh objects.

Positions are object-space coordinates. Nothing is written.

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

Alignment, voxel IoU, silhouette IoU, renders, and ``write_fields`` are later.
"""

from __future__ import annotations

import hashlib
import time

import numpy as np

DESCRIPTION = (
    "Read-only distance between two mesh objects. Does not move vertices, "
    "write attributes, or push an undo step. committed is false and device is cpu. "
    "a and b are mesh object names in object space. "
    "Default metrics: distance, hausdorff, chamfer, and volume. "
    "correspondence closest queries every vertex of each mesh against the other "
    "mesh's triangles with a BVHTree. Hausdorff is the max of the two directed maxima. "
    "Chamfer is the mean of the two directed means. approximate is false. "
    "correspondence index requires equal vertex counts and calls sculpt.measure "
    "compare for per_vertex max_m, mean_m, p95_m, and verts_moved. Hausdorff is that max_m. "
    "per_region evaluates a sculpt region on A and reports the count, mean, and p95 "
    "of distances for vertices with weight > 0. "
    "Volume is the signed tetrahedron sum. volume_valid is false when either mesh is open. "
    "align, voxel, views, renders, and write_fields are later."
)

_DEFAULT_METRICS = ("distance", "hausdorff", "chamfer", "volume")
_ALLOWED_METRICS = _DEFAULT_METRICS + ("per_vertex", "per_region")
_DISTANCE_METRICS = frozenset(("distance", "hausdorff", "chamfer"))
_INDEX_KEYS = ("max_m", "mean_m", "p95_m", "verts_moved")
_LATER_KEYS = ("align", "voxel", "views", "renders", "write_fields")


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


def _mesh_ref(value, path: str) -> str:
    if isinstance(value, str):
        if not value:
            raise _CallError("INVALID_PARAM", "Expected a mesh object name.", path, {})
        return value
    if isinstance(value, dict):
        if "file" in value:
            raise _CallError(
                "INVALID_PARAM",
                "MeshRef file import is later.",
                path,
                {"later": ["file"]},
            )
        space = value.get("space", "object")
        if space != "object":
            raise _CallError(
                "INVALID_PARAM",
                "World space is later. This unit reads object-space coordinates.",
                path,
                {"later": ["world"], "valid_values": ["object"]},
            )
        name = value.get("object")
        if isinstance(name, str) and name and set(value) <= {"object", "space"}:
            return name
        raise _CallError(
            "INVALID_PARAM",
            "Expected a mesh object name, or {object} in object space. file and world are later.",
            path,
            {"later": ["file", "world"]},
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
        "message": "Bounding-box diagonals differ by more than 1.5. Alignment is later.",
        "path": "b",
        "details": {"a_diagonal_m": diag_a, "b_diagonal_m": diag_b},
    }


def _execute(
    name_a: str,
    name_b: str,
    wanted: set[str],
    mode: str,
    region_specs,
    tolerance_m,
    seed_value: int,
    request_id: str,
) -> dict:
    from ..sculpt.mesh import from_object

    obj_a = _lookup(name_a, "a")
    obj_b = _lookup(name_b, "b")
    before = [_read_positions(obj_a.data), _read_positions(obj_b.data)]
    mesh_a = from_object(obj_a)
    mesh_b = from_object(obj_b)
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
    }

    per_vertex = None
    index_dist = None
    if mode == "index":
        per_vertex = _index_summary(obj_a.name, obj_b.name)
        if mesh_a.vertex_count:
            index_dist = np.linalg.norm(mesh_a.positions - mesh_b.positions, axis=1)
        else:
            index_dist = np.zeros((0,), dtype=np.float64)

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
        stats["per_region"] = _per_region(region_specs, samples, mesh_a, obj_a)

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
        "align": align,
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
        name_a = _mesh_ref(a, "a")
        name_b = _mesh_ref(b, "b")
        wanted = _parse_metrics(metrics)
        mode = _parse_correspondence(correspondence)
        region_specs = _parse_regions(regions)
        payload = _execute(
            name_a,
            name_b,
            wanted,
            mode,
            region_specs,
            tolerance_m,
            seed_value,
            request,
        )
    except _CallError as exc:
        return _fail(exc.code, exc.message, exc.path, exc.details, request)
    payload["device"]["elapsed_ms"] = float((time.perf_counter() - started) * 1000.0)
    return payload
