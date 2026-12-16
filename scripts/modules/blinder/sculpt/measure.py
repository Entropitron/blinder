# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sculpt_measure``: read-only mesh measurements.

The call never writes vertex positions. N-gons are fan-triangulated. Volume is
the signed tetrahedron sum. An open patch still returns that signed sum, with
``volume_valid`` false and a warning, instead of a bare number.

Band energy low-pass iteration count is

    n = min(64, round((cutoff_m / mean_edge_m) ** 2))

with n = 0 when either length is 0. Each step is a uniform umbrella (replace
every vertex by the average of its edge neighbours). A band ``[a, b]`` is the
RMS of ``lowpass(b) - lowpass(a)`` over vertices with weight > 0. The cutoff
term is the RMS of ``position - lowpass(cutoff)`` on the same vertices.
"""

from __future__ import annotations

import numpy as np

from .mesh import (
    MAX_SMOOTH_STEPS,
    bbox_of,
    lowpass_many,
    masked_rms,
    mean_edge_length,
    patch_is_closed,
    signed_volume,
    smooth_iterations,
    surface_area,
    triangles_inside,
    from_object,
)
from .regions import REGION_KEYS, InputError, evaluate, require_some

MOVE_EPSILON_M = 1e-9
_AXES = {"x": np.array([1.0, 0.0, 0.0]), "y": np.array([0.0, 1.0, 0.0]), "z": np.array([0.0, 0.0, 1.0])}
_MEASURE_KEYS = ("distance", "volume", "area", "width", "height", "depth", "silhouette_iou")
_EXTENT = {"width": 0, "height": 1, "depth": 2}

DESCRIPTION = (
    "Read-only measurements of one mesh. Does not move vertices. "
    "At least one of region_stats, measure, band_energy, symmetry, compare, list_fields is required. "
    "Positions are mesh local coordinates (object space), not world space. "
    "N-gons are triangulated by a fan from the first loop vertex for area, volume, and adjacency. "
    "Volume is the signed tetrahedron sum (1/6)*sum(dot(a, cross(b, c))). "
    "An open mesh or an open region patch returns that signed value with volume_valid false and a warning. "
    "Region volume and area sum only triangles whose three vertices have weight >= 0.5. "
    "volume_valid is true only when that patch is closed, or the region includes every triangle of a closed mesh. "
    "verts_nonzero counts weight > 0. verts_full counts weight >= 0.999. "
    "Lengths are metres, or {\"rel\": f} as a fraction of the object bounding-box diagonal. "
    "Region keys (exactly one, plus optional falloff on volume, anchor, grow, shrink, and geodesic): "
    "all (true); volume.sphere {center, radius}; volume.ellipsoid {center, radii}; "
    "volume.capsule {a, b, radius}; volume.box {center, size} (axis-aligned, size is the full edge lengths); "
    "volume.half_space {point, normal} keeps dot(p-point, normalize(normal)) <= 0; "
    "vertex_group (name); part (a vertex group of that name, not a separate parts tool); "
    "anchor (the blinder_spatial_raycast anchor object: face, triangle, vertices, loops, barycentric) plus radius; "
    "not; and; or; sub (exactly two regions); grow {region, by}; shrink {region, by}; blur {region, radius}. "
    "field names a stored mask (the float point attribute .sculpt_mask_<name>). "
    "geodesic is {seeds, radius} with metric edge_graph: Dijkstra on the edge graph, bounded by radius, so it does not cross a gap. "
    "curvature, cavity, height, and normal_dir are attribute regions with weights in 0..1. "
    "A missing field name is INVALID_PARAM. "
    "Hard volumes are 1 inside and 0 outside. "
    "falloff.curve is smooth, linear, or constant. falloff.hardness is 0..1, the plateau fraction before the curve falls to 0 at the boundary. "
    "grow assigns the max weight within graph distance by (edge lengths). "
    "shrink assigns the min weight within that distance. "
    "blur replaces each weight with the mean weight inside graph distance radius. "
    "Measure keys (exactly one): distance of two points, each [x,y,z] or {vertex: index}; "
    "volume {region?} (whole mesh when region is omitted); area {region?}; "
    "width, height, and depth {region?} are bounding-box extents along object X, Y, and Z "
    "(vertices with weight > 0, or the whole mesh). "
    "band_energy: {region, cutoff_m, bands_m}. "
    "Low-pass iterations n = min(64, round((cutoff_m / mean_edge_m)^2)); n = 0 leaves positions unchanged. "
    "Each iteration is a uniform umbrella (lambda 1): every vertex becomes the average of its edge neighbours. "
    "rms_m is the RMS of |position - lowpass(cutoff)| for vertices with weight > 0. "
    "Each band [a, b] is the RMS of |lowpass(b) - lowpass(a)| on those vertices. "
    "symmetry is x, y, or z (mirror through the bounding-box centre along that axis, tolerance 0.001 m) "
    "or {plane: {point, normal}, tolerance_m}. "
    "Each vertex is mirrored and the error is the distance to the nearest vertex (mathutils.kdtree). "
    "unmatched counts vertices whose nearest distance is greater than the tolerance. "
    "compare.with is another mesh object. Same vertex count and order required, otherwise COMPARE_TOPOLOGY_MISMATCH. "
    "verts_moved counts vertices farther than 1e-9 m. "
    "list_fields lists vertex group names and mesh attributes whose names start with .sculpt_ or sculpt. "
    "Unknown keys are rejected with the valid list. "
    "silhouette_iou takes {views: [{mask, projection}]} and is the mean intersection-over-union of this mesh, "
    "projected by project_silhouette, against each view mask. "
    "A view projection is a full-rank 3x4 world-to-pixel matrix. Loss is 1 minus that mean. "
    "The valid measure list includes silhouette_iou. "
    "Error codes: INVALID_PARAM, OBJECT_NOT_FOUND, NOT_A_MESH, REGION_EMPTY, PART_NOT_FOUND, "
    "VERTEX_GROUP_NOT_FOUND, ANCHOR_INVALID, COMPARE_TOPOLOGY_MISMATCH."
)


def _vec3(value, path: str) -> np.ndarray:
    if (
        not isinstance(value, list)
        or len(value) != 3
        or not all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value)
    ):
        raise InputError("INVALID_PARAM", f"Expected [x, y, z] at {path}.", path, {})
    vector = np.array([float(item) for item in value], dtype=np.float64)
    if not np.all(np.isfinite(vector)):
        raise InputError("INVALID_PARAM", f"Expected a finite [x, y, z] at {path}.", path, {})
    return vector


def _bbox_dict(low: np.ndarray, high: np.ndarray, diagonal: float) -> dict:
    return {
        "min": [float(item) for item in low],
        "max": [float(item) for item in high],
        "diagonal_m": float(diagonal),
    }


def _mesh_dict(mesh) -> dict:
    return {
        "vertices": mesh.vertex_count,
        "triangles": mesh.triangle_count,
        "bbox": _bbox_dict(mesh.bbox_min, mesh.bbox_max, mesh.diagonal_m),
        "closed": bool(mesh.closed),
        "mean_edge_m": float(mesh.mean_edge_m),
    }


def _lookup(name: str, path: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise InputError("INVALID_PARAM", "object must be a non-empty mesh name.", path, {})
    obj = blinder.data.objects.get(name)
    if obj is None:
        raise InputError("OBJECT_NOT_FOUND", f"No object named {name!r}.", path, {})
    if obj.type != "MESH":
        raise InputError(
            "NOT_A_MESH",
            f"Object {name!r} is {obj.type}, not a mesh.",
            path,
            {"type": str(obj.type)},
        )
    return obj


def _region_weights(region, mesh, obj, path: str) -> np.ndarray:
    weights = evaluate(region, mesh, obj, mesh.diagonal_m, path)
    require_some(weights, path)
    return weights


def _selected_positions(mesh, weights: np.ndarray | None) -> np.ndarray:
    if weights is None:
        return mesh.positions
    return mesh.positions[weights > 0.0]


def _volume_patch(mesh, weights: np.ndarray | None):
    if weights is None:
        triangles = mesh.triangles
        valid = bool(mesh.closed)
    else:
        triangles = triangles_inside(mesh.triangles, weights, 0.5)
        covers_all = mesh.closed and len(triangles) == len(mesh.triangles) and len(mesh.triangles) > 0
        valid = bool(covers_all or patch_is_closed(triangles))
    return signed_volume(mesh.positions, triangles), valid


def _extent(mesh, weights: np.ndarray | None, axis: int) -> float:
    chosen = _selected_positions(mesh, weights)
    if len(chosen) == 0:
        return 0.0
    return float(chosen[:, axis].max() - chosen[:, axis].min())


def girth_m(positions: np.ndarray, axis: str = "z", weights: np.ndarray | None = None) -> float:
    """Circumference ``2 * pi * mean radial distance`` about an axis-aligned axis.

    The axis is the coordinate axis ``x``, ``y``, or ``z`` (default ``z``)
    through the mean of the measured vertices, not a stored radius. Radial
    distance is measured in the plane perpendicular to that axis. An
    axis-aligned cylinder whose vertices all lie at radius ``r`` has girth
    ``2 * pi * r``. Vertices with weight 0 are left out when ``weights`` is set.
    """
    if axis not in _AXES:
        raise ValueError(f"axis must be x, y, or z, not {axis!r}")
    index = {"x": 0, "y": 1, "z": 2}[axis]
    free = [item for item in range(3) if item != index]
    if weights is None:
        chosen = np.asarray(positions, dtype=np.float64)
    else:
        chosen = np.asarray(positions, dtype=np.float64)[np.asarray(weights) > 0.0]
    if len(chosen) == 0:
        return 0.0
    radial = chosen[:, free]
    centre = radial.mean(axis=0)
    radii = np.linalg.norm(radial - centre, axis=1)
    return float(2.0 * np.pi * np.mean(radii))


def _point(spec, mesh, path: str) -> np.ndarray:
    if isinstance(spec, list):
        return _vec3(spec, path)
    if isinstance(spec, dict):
        if set(spec) != {"vertex"}:
            raise InputError(
                "INVALID_PARAM",
                "A distance point is [x, y, z] or {vertex: index}.",
                path,
                {"valid_keys": ["vertex"]},
            )
        index = spec["vertex"]
        if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= mesh.vertex_count:
            raise InputError("INVALID_PARAM", f"vertex index at {path} is outside the mesh.", path, {})
        return mesh.positions[index]
    raise InputError("INVALID_PARAM", "A distance point is [x, y, z] or {vertex: index}.", path, {})


def _optional_region(body, mesh, obj, path: str):
    if body is None:
        return None
    if not isinstance(body, dict):
        raise InputError("INVALID_PARAM", f"{path} must be an object.", path, {})
    unknown = sorted(set(body) - {"region"})
    if unknown:
        raise InputError(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: region.",
            path,
            {"valid_keys": ["region"]},
        )
    if "region" not in body:
        return None
    return _region_weights(body["region"], mesh, obj, path + ".region")


def _measure_one(spec, mesh, obj, path: str, warnings: list) -> dict:
    if not isinstance(spec, dict) or not spec:
        raise InputError(
            "INVALID_PARAM",
            f"A measure needs exactly one of {list(_MEASURE_KEYS)}.",
            path,
            {"valid_keys": list(_MEASURE_KEYS)},
        )
    unknown = sorted(set(spec) - set(_MEASURE_KEYS))
    if unknown:
        raise InputError(
            "INVALID_PARAM",
            f"Unknown measure key {unknown[0]!r}. Valid keys: {list(_MEASURE_KEYS)}.",
            path,
            {"valid_keys": list(_MEASURE_KEYS)},
        )
    if len(spec) != 1:
        raise InputError(
            "INVALID_PARAM",
            f"A measure needs exactly one key. Valid keys: {list(_MEASURE_KEYS)}.",
            path,
            {"valid_keys": list(_MEASURE_KEYS)},
        )
    kind = next(iter(spec))
    if kind == "silhouette_iou":
        from .fit import measure_silhouette

        return measure_silhouette(spec["silhouette_iou"], obj, path + ".silhouette_iou")
    if kind == "distance":
        pair = spec["distance"]
        if not isinstance(pair, list) or len(pair) != 2:
            raise InputError("INVALID_PARAM", "distance must be a list of two points.", path + ".distance", {})
        start = _point(pair[0], mesh, path + ".distance[0]")
        end = _point(pair[1], mesh, path + ".distance[1]")
        return {"kind": "distance", "value": float(np.linalg.norm(end - start)), "unit": "m"}
    weights = _optional_region(spec[kind], mesh, obj, path + f".{kind}")
    if kind == "volume":
        value, valid = _volume_patch(mesh, weights)
        if not valid:
            warnings.append(
                {
                    "code": "OPEN_VOLUME",
                    "message": "Signed volume of an open mesh or an open region patch.",
                    "path": path + ".volume",
                }
            )
        return {"kind": "volume", "value": value, "unit": "m3", "volume_valid": bool(valid)}
    if kind == "area":
        triangles = mesh.triangles if weights is None else triangles_inside(mesh.triangles, weights, 0.5)
        return {"kind": "area", "value": surface_area(mesh.positions, triangles), "unit": "m2"}
    axis = _EXTENT[kind]
    return {"kind": kind, "value": _extent(mesh, weights, axis), "unit": "m"}


def _region_stats(region, mesh, obj, path: str, warnings: list) -> dict:
    weights = _region_weights(region, mesh, obj, path)
    chosen = mesh.positions[weights > 0.0]
    low, high, diagonal = bbox_of(chosen)
    value, valid = _volume_patch(mesh, weights)
    if not valid:
        warnings.append(
            {
                "code": "OPEN_VOLUME",
                "message": "Signed volume of an open mesh or an open region patch.",
                "path": path,
            }
        )
    triangles = triangles_inside(mesh.triangles, weights, 0.5)
    return {
        "verts_nonzero": int(np.count_nonzero(weights > 0.0)),
        "verts_full": int(np.count_nonzero(weights >= 0.999)),
        "area_m2": surface_area(mesh.positions, triangles),
        "bbox": _bbox_dict(low, high, diagonal),
        "volume_m3": value,
        "volume_valid": bool(valid),
        "mean_edge_m": mean_edge_length(mesh.positions, mesh.triangles, weights >= 0.5),
    }


def _band(spec, mesh, obj, path: str, warnings: list) -> dict:
    if not isinstance(spec, dict):
        raise InputError("INVALID_PARAM", "band_energy items must be objects.", path, {})
    unknown = sorted(set(spec) - {"region", "cutoff_m", "bands_m"})
    if unknown:
        raise InputError(
            "INVALID_PARAM",
            f"Unknown band_energy key {unknown[0]!r}.",
            path,
            {"valid_keys": ["region", "cutoff_m", "bands_m"]},
        )
    if "region" not in spec or "cutoff_m" not in spec:
        raise InputError(
            "INVALID_PARAM",
            "band_energy requires region and cutoff_m.",
            path,
            {"required": ["region", "cutoff_m"]},
        )
    weights = _region_weights(spec["region"], mesh, obj, path + ".region")
    cutoff = spec["cutoff_m"]
    if not isinstance(cutoff, (int, float)) or isinstance(cutoff, bool) or not np.isfinite(cutoff) or cutoff < 0.0:
        raise InputError("INVALID_PARAM", "cutoff_m must be a finite number of metres >= 0.", path + ".cutoff_m", {})
    bands = spec.get("bands_m", [])
    if not isinstance(bands, list):
        raise InputError("INVALID_PARAM", "bands_m must be a list of [low_m, high_m] pairs.", path + ".bands_m", {})
    parsed = []
    for index, pair in enumerate(bands):
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(item, (int, float)) and not isinstance(item, bool) and np.isfinite(item) for item in pair)
            or float(pair[0]) < 0.0
            or float(pair[0]) >= float(pair[1])
        ):
            raise InputError(
                "INVALID_PARAM",
                "Each band is [low_m, high_m] with 0 <= low_m < high_m.",
                f"{path}.bands_m[{index}]",
                {},
            )
        parsed.append((float(pair[0]), float(pair[1])))
    mask = weights > 0.0
    needed = {smooth_iterations(float(cutoff), mesh.mean_edge_m)}
    for low_m, high_m in parsed:
        needed.add(smooth_iterations(low_m, mesh.mean_edge_m))
        needed.add(smooth_iterations(high_m, mesh.mean_edge_m))
    raw_cutoff = 0
    if mesh.mean_edge_m > 0.0 and float(cutoff) > 0.0:
        raw_cutoff = int(round((float(cutoff) / mesh.mean_edge_m) ** 2))
    if raw_cutoff > MAX_SMOOTH_STEPS:
        warnings.append(
            {
                "code": "SMOOTH_CAPPED",
                "message": f"Umbrella iterations capped at {MAX_SMOOTH_STEPS}.",
                "path": path + ".cutoff_m",
            }
        )
    cache = lowpass_many(mesh.positions, mesh.offsets, mesh.neighbors, needed)
    cutoff_steps = smooth_iterations(float(cutoff), mesh.mean_edge_m)
    residual = mesh.positions - cache[cutoff_steps]
    return {
        "cutoff_m": float(cutoff),
        "rms_m": masked_rms(residual, mask),
        "bands": [
            {
                "range_m": [low_m, high_m],
                "rms_m": masked_rms(
                    cache[smooth_iterations(high_m, mesh.mean_edge_m)]
                    - cache[smooth_iterations(low_m, mesh.mean_edge_m)],
                    mask,
                ),
            }
            for low_m, high_m in parsed
        ],
    }


def _plane(spec, mesh, path: str):
    if isinstance(spec, str):
        if spec not in _AXES:
            raise InputError(
                "INVALID_PARAM",
                "symmetry must be x, y, or z, or a plane object.",
                path,
                {"valid_values": ["x", "y", "z"]},
            )
        normal = _AXES[spec]
        point = (mesh.bbox_min + mesh.bbox_max) * 0.5
        return point, normal, 0.001
    if not isinstance(spec, dict):
        raise InputError(
            "INVALID_PARAM",
            "symmetry must be x, y, or z, or {plane, tolerance_m}.",
            path,
            {"valid_values": ["x", "y", "z"]},
        )
    unknown = sorted(set(spec) - {"plane", "tolerance_m"})
    if unknown:
        raise InputError(
            "INVALID_PARAM",
            f"Unknown symmetry key {unknown[0]!r}.",
            path,
            {"valid_keys": ["plane", "tolerance_m"]},
        )
    if "plane" not in spec:
        raise InputError("INVALID_PARAM", "symmetry object requires plane.", path, {"required": ["plane"]})
    plane = spec["plane"]
    if isinstance(plane, str):
        if plane not in _AXES:
            raise InputError(
                "INVALID_PARAM",
                "plane must be x, y, z, or {point, normal}.",
                path + ".plane",
                {"valid_values": ["x", "y", "z"]},
            )
        normal = _AXES[plane]
        point = (mesh.bbox_min + mesh.bbox_max) * 0.5
    elif isinstance(plane, dict):
        unknown_plane = sorted(set(plane) - {"point", "normal"})
        if unknown_plane:
            raise InputError(
                "INVALID_PARAM",
                f"Unknown plane key {unknown_plane[0]!r}.",
                path + ".plane",
                {"valid_keys": ["point", "normal"]},
            )
        if "point" not in plane or "normal" not in plane:
            raise InputError(
                "INVALID_PARAM",
                "plane requires point and normal.",
                path + ".plane",
                {"required": ["point", "normal"]},
            )
        point = _vec3(plane["point"], path + ".plane.point")
        normal = _vec3(plane["normal"], path + ".plane.normal")
    else:
        raise InputError("INVALID_PARAM", "plane must be x, y, z, or {point, normal}.", path + ".plane", {})
    length = float(np.linalg.norm(normal))
    if length == 0.0:
        raise InputError("INVALID_PARAM", "plane.normal must be non-zero.", path + ".plane.normal", {})
    normal = normal / length
    tolerance = spec.get("tolerance_m", 0.001)
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or not np.isfinite(tolerance) or tolerance < 0.0:
        raise InputError("INVALID_PARAM", "tolerance_m must be a finite number >= 0.", path + ".tolerance_m", {})
    return point, normal, float(tolerance)


def position_kdtree(positions: np.ndarray):
    """Balanced KD-tree of ``positions``. The query index is the vertex index."""
    from mathutils.kdtree import KDTree

    count = int(positions.shape[0])
    tree = KDTree(count)
    for index in range(count):
        coordinates = positions[index]
        tree.insert((float(coordinates[0]), float(coordinates[1]), float(coordinates[2])), index)
    tree.balance()
    return tree


def mirror_nearest(positions: np.ndarray, point: np.ndarray, normal: np.ndarray, tree=None):
    """Nearest vertex to each position reflected across a unit-normal plane.

    Returns ``(distances, indices)``. ``indices[i]`` is the vertex closest to
    the mirror of vertex ``i``. ``normal`` must already be unit length.
    ``tree`` is an optional balanced tree from :func:`position_kdtree` built
    on the same ``positions``. Empty input returns empty arrays and does not
    build a tree.
    """
    count = int(positions.shape[0])
    distances = np.zeros((count,), dtype=np.float64)
    indices = np.zeros((count,), dtype=np.int64)
    if count == 0:
        return distances, indices
    if tree is None:
        tree = position_kdtree(positions)
    signed = (positions - np.asarray(point, dtype=np.float64)) @ np.asarray(normal, dtype=np.float64)
    mirrored = positions - (2.0 * signed)[:, None] * np.asarray(normal, dtype=np.float64)
    for index in range(count):
        sample = mirrored[index]
        _co, found, distance = tree.find((float(sample[0]), float(sample[1]), float(sample[2])))
        distances[index] = float(distance)
        indices[index] = int(found)
    return distances, indices


def _symmetry(spec, mesh, path: str) -> dict:
    point, normal, tolerance = _plane(spec, mesh, path)
    distances, _indices = mirror_nearest(mesh.positions, point, normal)
    count = int(distances.shape[0])
    return {
        "plane": {
            "point": [float(item) for item in point],
            "normal": [float(item) for item in normal],
        },
        "max_error_m": float(distances.max()) if count else 0.0,
        "mean_error_m": float(distances.mean()) if count else 0.0,
        "unmatched": int(np.count_nonzero(distances > tolerance)) if count else 0,
    }


def _compare(spec, mesh, path: str) -> dict:
    if not isinstance(spec, dict):
        raise InputError("INVALID_PARAM", "compare must be an object with key with.", path, {})
    unknown = sorted(set(spec) - {"with"})
    if unknown:
        raise InputError(
            "INVALID_PARAM",
            f"Unknown compare key {unknown[0]!r}.",
            path,
            {"valid_keys": ["with"]},
        )
    if "with" not in spec:
        raise InputError("INVALID_PARAM", "compare requires with.", path, {"required": ["with"]})
    other_obj = _lookup(spec["with"], path + ".with")
    other = from_object(other_obj)
    if other.vertex_count != mesh.vertex_count:
        raise InputError(
            "COMPARE_TOPOLOGY_MISMATCH",
            "compare requires the same vertex count and order.",
            path + ".with",
            {"vertices": mesh.vertex_count, "with_vertices": other.vertex_count},
        )
    if mesh.vertex_count == 0:
        distances = np.zeros((0,), dtype=np.float64)
    else:
        distances = np.linalg.norm(mesh.positions - other.positions, axis=1)
    return {
        "with": other_obj.name,
        "max_m": float(distances.max()) if len(distances) else 0.0,
        "mean_m": float(distances.mean()) if len(distances) else 0.0,
        "p95_m": float(np.quantile(distances, 0.95)) if len(distances) else 0.0,
        "verts_moved": int(np.count_nonzero(distances > MOVE_EPSILON_M)),
    }


def _fields(obj) -> dict:
    groups = [group.name for group in obj.vertex_groups]
    sculpt = []
    attributes = getattr(obj.data, "attributes", None)
    if attributes is not None:
        for attribute in attributes:
            name = attribute.name
            if name.startswith(".sculpt_") or name.startswith("sculpt."):
                sculpt.append(name)
    return {"vertex_groups": groups, "sculpt_fields": sculpt}


def _require_request(region_stats, measure_list, band_energy, symmetry, compare, list_fields) -> None:
    present = any(
        value is not None
        for value in (region_stats, measure_list, band_energy, symmetry, compare)
    ) or list_fields is True
    if not present:
        raise InputError(
            "INVALID_PARAM",
            "Request at least one of region_stats, measure, band_energy, symmetry, compare, or list_fields.",
            "",
            {
                "valid_keys": [
                    "region_stats",
                    "measure",
                    "band_energy",
                    "symmetry",
                    "compare",
                    "list_fields",
                ]
            },
        )


def _as_list(value, path: str, label: str):
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        raise InputError("INVALID_PARAM", f"{label} must be a non-empty list.", path, {})
    return value


_TOP_KEYS = (
    "object",
    "region_stats",
    "measure",
    "band_energy",
    "symmetry",
    "compare",
    "list_fields",
)


def measure(
    object: str,
    region_stats=None,
    measure=None,
    band_energy=None,
    symmetry=None,
    compare=None,
    list_fields=None,
    **extra,
):
    """Measure ``object``. Returns ``{ok: true, ...}`` or ``{ok: false, error}``."""
    try:
        if extra:
            unknown = sorted(extra)
            raise InputError(
                "INVALID_PARAM",
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_TOP_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_TOP_KEYS), "unknown": unknown},
            )
        object_name = object
        measure_list = measure
        _require_request(region_stats, measure_list, band_energy, symmetry, compare, list_fields)
        if list_fields is not None and not isinstance(list_fields, bool):
            raise InputError("INVALID_PARAM", "list_fields must be a boolean.", "list_fields", {})
        region_list = _as_list(region_stats, "region_stats", "region_stats")
        measure_items = _as_list(measure_list, "measure", "measure")
        band_items = _as_list(band_energy, "band_energy", "band_energy")
        obj = _lookup(object_name, "object")
        mesh = from_object(obj)
        warnings: list[dict] = []
        result = {"ok": True, "object": obj.name, "mesh": _mesh_dict(mesh), "warnings": warnings}
        if region_list is not None:
            result["region_stats"] = [
                {"region_index": index, **_region_stats(region, mesh, obj, f"region_stats[{index}]", warnings)}
                for index, region in enumerate(region_list)
            ]
        if measure_items is not None:
            result["measure"] = [
                {
                    "measure_index": index,
                    **_measure_one(item, mesh, obj, f"measure[{index}]", warnings),
                }
                for index, item in enumerate(measure_items)
            ]
        if band_items is not None:
            result["band_energy"] = [
                {"region_index": index, **_band(item, mesh, obj, f"band_energy[{index}]", warnings)}
                for index, item in enumerate(band_items)
            ]
        if symmetry is not None:
            result["symmetry"] = _symmetry(symmetry, mesh, "symmetry")
        if compare is not None:
            result["compare"] = _compare(compare, mesh, "compare")
        if list_fields is True:
            result["fields"] = _fields(obj)
        return result
    except InputError as exc:
        return exc.as_dict()
