# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Per-vertex region weights in ``[0, 1]``.

Hard volumes (no ``falloff``) are 1 inside and 0 outside:

- sphere: ``||p - center|| <= radius``
- ellipsoid: ``sum(((p - center) / radii) ** 2) <= 1``
- capsule: distance to the segment ``ab`` is ``<= radius``
- box: axis-aligned, ``abs(p - center) <= size / 2`` on every axis (``size`` is the full edge lengths)
- half_space: ``dot(p - point, normalize(normal)) <= 0`` (the normal points out of the kept side)

``vertex_group`` and ``part`` both read a vertex group of that name. ``part`` is
not a separate parts database. A missing ``vertex_group`` is
``VERTEX_GROUP_NOT_FOUND``. A missing ``part`` is ``PART_NOT_FOUND``. Both list
the vertex group names that do exist. Group weights are copied through; a
vertex that is not in the group is 0.

``anchor`` is the object returned by ``blinder_spatial_raycast`` (``face``,
``triangle``, ``vertices``, ``loops``, ``barycentric``). The sample point is
the barycentric combination of those three vertices in object space. Vertices
within ``radius`` of that point are inside. A stale or incomplete anchor is
``ANCHOR_INVALID``.

``and`` is the minimum weight, ``or`` the maximum, ``not`` is ``1 - weight``,
and ``sub`` is ``clip(first - second, 0, 1)``.

``grow`` / ``shrink`` walk the edge graph. Distance is the sum of edge lengths.
Grow gives each vertex the maximum weight of vertices within ``by`` (inclusive).
Shrink gives each vertex the minimum weight within ``by``. ``blur`` replaces
each weight with the mean of the weights in that same ball of radius ``radius``.

``field`` is the name of a stored mask. The weights are the float point
attribute ``.sculpt_mask_<name>`` recorded on ``blinder_sculpt_masks``. A
missing name is ``INVALID_PARAM`` and lists the mask names that do exist.

``geodesic`` is ``{seeds, radius}``. A seed is ``{vertex: index}`` or
``[x, y, z]`` (snapped to the nearest vertex). Distance is edge-graph
Dijkstra, bounded by ``radius``. A missing edge is a wall, so the region
does not cross a gap that a Euclidean ball of the same radius does.
``metric``, when present, must be ``edge_graph``.

``curvature`` is ``clip(|H| * scale, 0, 1)``. ``H`` is the Meyer mean
curvature, about ``2/radius`` on a sphere with outward normals. ``scale``
defaults to the mean edge length. ``cavity`` keeps only the negative part
of ``H``, so a convex sphere is 0. ``height`` normalizes position along an
axis (default +Z) from the mesh minimum to the maximum. ``normal_dir`` is
``clip(dot(vertex normal, direction), 0, 1)``. ``cone_deg``, when set,
falls from 1 along the direction to 0 at that angle.

``falloff`` is allowed on ``volume``, ``anchor``, ``grow``, ``shrink``, and ``geodesic``.
``curve`` is ``smooth``, ``linear``, or ``constant``. ``hardness`` is in
``[0, 1]``. Lengths are metres, or ``{"rel": f}`` times the object bounding-box
diagonal.
"""

from __future__ import annotations

import heapq

import numpy as np

from .falloff import CURVES, weights_from_t
from .geodesic import bounded_distances
from .mesh import MeshArrays

REGION_KEYS = (
    "all",
    "volume",
    "vertex_group",
    "part",
    "anchor",
    "not",
    "and",
    "or",
    "sub",
    "grow",
    "shrink",
    "blur",
    "field",
    "geodesic",
    "curvature",
    "cavity",
    "height",
    "normal_dir",
)
_MODIFIER_KEYS = frozenset({"falloff"})
_KIND_KEYS = frozenset(REGION_KEYS)
_KNOWN_KEYS = _KIND_KEYS | _MODIFIER_KEYS
_FALLOFF_HOSTS = frozenset({"volume", "anchor", "grow", "shrink", "geodesic"})
_ATTRIBUTE_KINDS = frozenset({"curvature", "cavity", "height", "normal_dir"})
_GEODESIC_KEYS = ("seeds", "radius", "metric")
_VOLUME_KEYS = ("sphere", "ellipsoid", "capsule", "box", "half_space")


class InputError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}

    def as_dict(self) -> dict:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "path": self.path,
                "details": self.details,
            },
        }


def _fail(code: str, message: str, path: str, details: dict | None = None) -> None:
    raise InputError(code, message, path, details)


def _valid(path: str, message: str, valid: list | tuple) -> None:
    _fail("INVALID_PARAM", message, path, {"valid_keys": list(valid)})


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _finite(value, path: str) -> float:
    if not _is_number(value) or not np.isfinite(value):
        _fail("INVALID_PARAM", f"Expected a finite number at {path}.", path, {})
    return float(value)


def _vec3(value, path: str) -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3 or not all(_is_number(item) for item in value):
        _fail("INVALID_PARAM", f"Expected [x, y, z] at {path}.", path, {})
    vector = np.array([float(item) for item in value], dtype=np.float64)
    if not np.all(np.isfinite(vector)):
        _fail("INVALID_PARAM", f"Expected a finite [x, y, z] at {path}.", path, {})
    return vector


def length_m(value, diagonal: float, path: str) -> float:
    """Resolve a length in metres. ``{"rel": f}`` is a fraction of ``diagonal``."""
    if _is_number(value):
        length = float(value)
    elif isinstance(value, dict):
        if set(value) != {"rel"}:
            _valid(path, f"A length object only accepts 'rel'. Got {sorted(value)}.", ["rel"])
        length = _finite(value["rel"], path + ".rel") * float(diagonal)
    else:
        _fail(
            "INVALID_PARAM",
            "A length is a number of metres or {\"rel\": fraction of the bounding-box diagonal}.",
            path,
            {},
        )
    if not np.isfinite(length) or length < 0.0:
        _fail("INVALID_PARAM", f"Length at {path} must be a finite number >= 0.", path, {})
    return length


def _falloff(value, path: str) -> dict:
    if not isinstance(value, dict):
        _fail("INVALID_PARAM", "falloff must be an object.", path, {})
    unknown = sorted(set(value) - {"curve", "hardness"})
    if unknown:
        _valid(
            path,
            f"Unknown falloff key {unknown[0]!r}. Valid keys: curve, hardness.",
            ["curve", "hardness"],
        )
    curve = value.get("curve", "smooth")
    if not isinstance(curve, str) or curve not in CURVES:
        _fail(
            "INVALID_PARAM",
            f"falloff.curve must be one of {list(CURVES)}.",
            path + ".curve",
            {"valid_values": list(CURVES)},
        )
    hardness = value.get("hardness", 0.0)
    hardness_f = _finite(hardness, path + ".hardness")
    if hardness_f < 0.0 or hardness_f > 1.0:
        _fail("INVALID_PARAM", "falloff.hardness must be in [0, 1].", path + ".hardness", {})
    return {"curve": curve, "hardness": hardness_f}


def _object_keys(value, path: str, allowed: tuple[str, ...], label: str) -> str:
    if not isinstance(value, dict) or not value:
        _valid(path, f"{label} needs exactly one of {list(allowed)}.", allowed)
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _valid(path, f"Unknown {label} key {unknown[0]!r}. Valid keys: {list(allowed)}.", allowed)
    if len(value) != 1:
        _valid(path, f"{label} needs exactly one key. Valid keys: {list(allowed)}.", allowed)
    return next(iter(value))


def _hard_or_falloff(distance: np.ndarray, radius: float, falloff: dict | None) -> np.ndarray:
    if radius <= 0.0:
        return np.zeros(distance.shape, dtype=np.float64)
    if falloff is None:
        return (distance <= radius).astype(np.float64)
    return weights_from_t(distance / radius, falloff["curve"], falloff["hardness"])


def _sphere(positions, spec, diagonal, falloff, path: str) -> np.ndarray:
    _require_keys(spec, ("center", "radius"), path)
    center = _vec3(spec["center"], path + ".center")
    radius = length_m(spec["radius"], diagonal, path + ".radius")
    return _hard_or_falloff(np.linalg.norm(positions - center, axis=1), radius, falloff)


def _ellipsoid(positions, spec, diagonal, falloff, path: str) -> np.ndarray:
    _require_keys(spec, ("center", "radii"), path)
    center = _vec3(spec["center"], path + ".center")
    if not isinstance(spec["radii"], list) or len(spec["radii"]) != 3:
        _fail("INVALID_PARAM", "ellipsoid.radii must be [length, length, length].", path + ".radii", {})
    resolved = np.array(
        [length_m(spec["radii"][axis], diagonal, f"{path}.radii[{axis}]") for axis in range(3)],
        dtype=np.float64,
    )
    if np.any(resolved <= 0.0):
        _fail("INVALID_PARAM", "ellipsoid radii must be > 0.", path + ".radii", {})
    scaled = (positions - center) / resolved
    t = np.sqrt(np.sum(scaled * scaled, axis=1))
    if falloff is None:
        return (t <= 1.0).astype(np.float64)
    return weights_from_t(t, falloff["curve"], falloff["hardness"])


def _capsule(positions, spec, diagonal, falloff, path: str) -> np.ndarray:
    _require_keys(spec, ("a", "b", "radius"), path)
    start = _vec3(spec["a"], path + ".a")
    end = _vec3(spec["b"], path + ".b")
    radius = length_m(spec["radius"], diagonal, path + ".radius")
    segment = end - start
    length = float(np.linalg.norm(segment))
    if length == 0.0:
        distance = np.linalg.norm(positions - start, axis=1)
    else:
        direction = segment / length
        along = np.clip((positions - start) @ direction, 0.0, length)
        closest = start + along[:, None] * direction
        distance = np.linalg.norm(positions - closest, axis=1)
    return _hard_or_falloff(distance, radius, falloff)


def _box(positions, spec, diagonal, falloff, path: str) -> np.ndarray:
    _require_keys(spec, ("center", "size"), path)
    center = _vec3(spec["center"], path + ".center")
    if not isinstance(spec["size"], list) or len(spec["size"]) != 3:
        _fail("INVALID_PARAM", "box.size must be [length, length, length].", path + ".size", {})
    size = np.array(
        [length_m(spec["size"][axis], diagonal, f"{path}.size[{axis}]") for axis in range(3)],
        dtype=np.float64,
    )
    half = size * 0.5
    if np.any(half <= 0.0):
        return np.zeros(len(positions), dtype=np.float64)
    ratio = np.max(np.abs(positions - center) / half, axis=1)
    if falloff is None:
        return (ratio <= 1.0).astype(np.float64)
    return weights_from_t(ratio, falloff["curve"], falloff["hardness"])


def _half_space(positions, spec, diagonal, falloff, path: str) -> np.ndarray:
    _require_keys(spec, ("point", "normal"), path)
    point = _vec3(spec["point"], path + ".point")
    normal = _vec3(spec["normal"], path + ".normal")
    length = float(np.linalg.norm(normal))
    if length == 0.0:
        _fail("INVALID_PARAM", "half_space.normal must be non-zero.", path + ".normal", {})
    signed = (positions - point) @ (normal / length)
    if falloff is None or diagonal <= 0.0:
        return (signed <= 0.0).astype(np.float64)
    band = max(diagonal * (1.0 - falloff["hardness"]), 0.0)
    if band == 0.0:
        return (signed <= 0.0).astype(np.float64)
    # t = 0 on the inner side of the band, 1 on the outer side.
    t = np.clip((signed + band * 0.5) / band, 0.0, 1.0)
    weights = weights_from_t(t, falloff["curve"], 0.0)
    return weights


def _require_keys(spec, keys: tuple[str, ...], path: str) -> None:
    if not isinstance(spec, dict):
        _valid(path, f"Expected an object with keys {list(keys)}.", keys)
    unknown = sorted(set(spec) - set(keys))
    if unknown:
        _valid(path, f"Unknown key {unknown[0]!r}. Valid keys: {list(keys)}.", keys)
    missing = [key for key in keys if key not in spec]
    if missing:
        _fail("INVALID_PARAM", f"Missing {missing} at {path}.", path, {"required": list(keys)})


def _volume(positions, spec, diagonal, falloff, path: str) -> np.ndarray:
    kind = _object_keys(spec, path, _VOLUME_KEYS, "volume")
    body = spec[kind]
    child = f"{path}.{kind}"
    if kind == "sphere":
        return _sphere(positions, body, diagonal, falloff, child)
    if kind == "ellipsoid":
        return _ellipsoid(positions, body, diagonal, falloff, child)
    if kind == "capsule":
        return _capsule(positions, body, diagonal, falloff, child)
    if kind == "box":
        return _box(positions, body, diagonal, falloff, child)
    return _half_space(positions, body, diagonal, falloff, child)


def _group_weights(obj, name, path: str, code: str) -> np.ndarray:
    if not isinstance(name, str) or not name:
        _fail("INVALID_PARAM", f"{path} must be a non-empty vertex group name.", path, {})
    groups = list(obj.vertex_groups)
    available = [group.name for group in groups]
    group = next((item for item in groups if item.name == name), None)
    if group is None:
        label = "part" if code == "PART_NOT_FOUND" else "vertex group"
        _fail(
            code,
            f"No {label} named {name!r}.",
            path,
            {"vertex_groups_available": available},
        )
    mesh = obj.data
    weights = np.zeros(len(mesh.vertices), dtype=np.float64)
    index = group.index
    for vertex in mesh.vertices:
        for element in vertex.groups:
            if element.group == index:
                weights[vertex.index] = float(element.weight)
                break
    return np.clip(weights, 0.0, 1.0)


def _anchor_point(obj, mesh: MeshArrays, anchor, path: str) -> np.ndarray:
    if not isinstance(anchor, dict):
        _fail("ANCHOR_INVALID", "anchor must be the raycast anchor object.", path, {})
    required = ("face", "triangle", "vertices", "loops", "barycentric")
    missing = [key for key in required if key not in anchor]
    if missing:
        _fail("ANCHOR_INVALID", f"anchor is missing {missing}.", path, {"required": list(required)})
    vertices = anchor["vertices"]
    loops = anchor["loops"]
    bary = anchor["barycentric"]
    if (
        not isinstance(vertices, list)
        or not isinstance(loops, list)
        or len(vertices) != 3
        or len(loops) != 3
        or not all(isinstance(item, int) and not isinstance(item, bool) for item in vertices + loops)
    ):
        _fail("ANCHOR_INVALID", "anchor vertices and loops must be three integer indices.", path, {})
    if not isinstance(bary, list) or len(bary) != 3 or not all(_is_number(item) for item in bary):
        _fail("ANCHOR_INVALID", "anchor barycentric must be three numbers.", path, {})
    if not isinstance(anchor["triangle"], int) or isinstance(anchor["triangle"], bool):
        _fail("ANCHOR_INVALID", "anchor triangle must be an integer.", path, {})
    if not isinstance(anchor["face"], int) or isinstance(anchor["face"], bool):
        _fail("ANCHOR_INVALID", "anchor face must be an integer.", path, {})
    count = mesh.vertex_count
    if any(index < 0 or index >= count for index in vertices):
        _fail("ANCHOR_INVALID", "anchor vertices are outside the mesh.", path, {})
    data = obj.data
    data.calc_loop_triangles()
    triangles = data.loop_triangles
    triangle_index = anchor["triangle"]
    if triangle_index < 0 or triangle_index >= len(triangles):
        _fail("ANCHOR_INVALID", "anchor triangle is not on this mesh.", path, {})
    triangle = triangles[triangle_index]
    if (
        int(triangle.polygon_index) != int(anchor["face"])
        or list(triangle.vertices) != vertices
        or list(triangle.loops) != loops
    ):
        _fail("ANCHOR_INVALID", "anchor does not match the mesh triangle.", path, {})
    weights = np.array([float(item) for item in bary], dtype=np.float64)
    total = float(weights.sum())
    if not np.isfinite(total) or total <= 0.0:
        _fail("ANCHOR_INVALID", "anchor barycentric weights must sum to a positive finite number.", path, {})
    weights /= total
    if np.any(weights < -1e-6) or np.any(weights > 1.0 + 1e-6):
        _fail("ANCHOR_INVALID", "anchor barycentric weights must be in [0, 1].", path, {})
    return weights @ mesh.positions[vertices]


def _spread(weights: np.ndarray, mesh: MeshArrays, radius: float, mode: str) -> np.ndarray:
    """``max`` keeps the strongest weight within ``radius``. ``min`` keeps the weakest."""
    if radius <= 0.0 or mesh.vertex_count == 0:
        return weights.copy()
    adj = mesh.adjacency()
    best = weights.copy()
    if mode == "max":
        heap = [(-float(weights[index]), 0.0, index) for index in range(len(weights)) if weights[index] > 0.0]
        heapq.heapify(heap)
        while heap:
            negative, distance, index = heapq.heappop(heap)
            weight = -negative
            if weight < best[index] - 1e-15:
                continue
            for neighbor, edge in adj[index]:
                nxt = distance + edge
                if nxt <= radius + 1e-9 and weight > best[neighbor] + 1e-15:
                    best[neighbor] = weight
                    heapq.heappush(heap, (-weight, nxt, neighbor))
        return best
    heap = [(float(weights[index]), 0.0, index) for index in range(len(weights))]
    heapq.heapify(heap)
    while heap:
        weight, distance, index = heapq.heappop(heap)
        if weight > best[index] + 1e-15:
            continue
        for neighbor, edge in adj[index]:
            nxt = distance + edge
            if nxt <= radius + 1e-9 and weight < best[neighbor] - 1e-15:
                best[neighbor] = weight
                heapq.heappush(heap, (weight, nxt, neighbor))
    return best


def _blur(weights: np.ndarray, mesh: MeshArrays, radius: float) -> np.ndarray:
    if radius <= 0.0 or mesh.vertex_count == 0:
        return weights.copy()
    adj = mesh.adjacency()
    out = np.empty(len(weights), dtype=np.float64)
    for index in range(len(weights)):
        total = float(weights[index])
        count = 1
        seen = {index: 0.0}
        heap = [(0.0, index)]
        while heap:
            distance, current = heapq.heappop(heap)
            if distance > seen[current]:
                continue
            for neighbor, edge in adj[current]:
                nxt = distance + edge
                if nxt <= radius + 1e-9 and nxt < seen.get(neighbor, 1e300):
                    if neighbor not in seen:
                        total += float(weights[neighbor])
                        count += 1
                    seen[neighbor] = nxt
                    heapq.heappush(heap, (nxt, neighbor))
        out[index] = total / count
    return np.clip(out, 0.0, 1.0)


def _apply_distance_falloff(base: np.ndarray, spread: np.ndarray, mesh: MeshArrays, radius: float, falloff: dict):
    """Soften a grown or shrunk mask across ``radius`` using graph distance to ``base``."""
    if radius <= 0.0:
        return spread
    # Distance from vertices that the base already covered at full strength.
    seeds = base >= 0.999
    if not np.any(seeds):
        seeds = base > 0.0
    distance = np.full(len(base), np.inf, dtype=np.float64)
    heap: list[tuple[float, int]] = []
    for index in np.flatnonzero(seeds):
        distance[index] = 0.0
        heap.append((0.0, int(index)))
    heapq.heapify(heap)
    adj = mesh.adjacency()
    while heap:
        current_distance, index = heapq.heappop(heap)
        if current_distance > distance[index]:
            continue
        for neighbor, edge in adj[index]:
            nxt = current_distance + edge
            if nxt < distance[neighbor]:
                distance[neighbor] = nxt
                heapq.heappush(heap, (nxt, neighbor))
    finite = np.isfinite(distance)
    t = np.ones(len(base), dtype=np.float64)
    t[finite] = np.clip(distance[finite] / radius, 0.0, 1.0)
    curve = weights_from_t(t, falloff["curve"], falloff["hardness"])
    return np.clip(spread * curve, 0.0, 1.0)


def _distance_weights(distance: np.ndarray, radius: float, falloff: dict | None) -> np.ndarray:
    """Closed ball on a graph-distance array. Unreached vertices stay 0."""
    weights = np.zeros(distance.shape, dtype=np.float64)
    finite = np.isfinite(distance)
    if radius <= 0.0:
        weights[finite & (distance <= 1e-12)] = 1.0
        return weights
    if falloff is None:
        weights[finite & (distance <= radius + 1e-9)] = 1.0
        return weights
    t = np.full(distance.shape, 2.0, dtype=np.float64)
    t[finite] = distance[finite] / radius
    return weights_from_t(t, falloff["curve"], falloff["hardness"])


def _seed_index(mesh: MeshArrays, seed, path: str) -> int:
    if isinstance(seed, dict):
        unknown = sorted(set(seed) - {"vertex"})
        if unknown:
            _valid(path, f"Unknown seed key {unknown[0]!r}. Valid keys: ['vertex'].", ["vertex"])
        if "vertex" not in seed:
            _fail("INVALID_PARAM", "A seed object requires vertex.", path, {"required": ["vertex"]})
        index = seed["vertex"]
        if not isinstance(index, int) or isinstance(index, bool):
            _fail("INVALID_PARAM", "seed.vertex must be an integer index.", path + ".vertex", {})
        if index < 0 or index >= mesh.vertex_count:
            _fail("INVALID_PARAM", "seed.vertex is outside the mesh.", path + ".vertex", {})
        return int(index)
    if isinstance(seed, list):
        point = _vec3(seed, path)
        if mesh.vertex_count == 0:
            _fail("INVALID_PARAM", "A coordinate seed needs a mesh vertex.", path, {})
        distances = np.linalg.norm(mesh.positions - point, axis=1)
        return int(np.argmin(distances))
    _fail(
        "INVALID_PARAM",
        "A geodesic seed is {vertex: index} or [x, y, z].",
        path,
        {"valid": ["[x, y, z]", {"vertex": 0}]},
    )


def _geodesic_seeds(mesh: MeshArrays, seeds, path: str) -> list[int]:
    if not isinstance(seeds, list) or not seeds:
        _fail("INVALID_PARAM", "geodesic.seeds must be a non-empty list.", path, {})
    found = [_seed_index(mesh, seed, f"{path}[{index}]") for index, seed in enumerate(seeds)]
    return list(dict.fromkeys(found))


def _geodesic(mesh: MeshArrays, spec, diagonal: float, falloff: dict | None, path: str) -> np.ndarray:
    if not isinstance(spec, dict):
        _valid(path, "geodesic needs seeds and radius.", _GEODESIC_KEYS)
    unknown = sorted(set(spec) - set(_GEODESIC_KEYS))
    if unknown:
        _valid(path, f"Unknown key {unknown[0]!r}. Valid keys: {list(_GEODESIC_KEYS)}.", _GEODESIC_KEYS)
    if "seeds" not in spec or "radius" not in spec:
        _fail("INVALID_PARAM", "geodesic requires seeds and radius.", path, {"required": ["seeds", "radius"]})
    if "metric" in spec and spec["metric"] != "edge_graph":
        _fail(
            "INVALID_PARAM",
            "geodesic.metric must be edge_graph.",
            path + ".metric",
            {"valid_values": ["edge_graph"]},
        )
    seeds = _geodesic_seeds(mesh, spec["seeds"], path + ".seeds")
    radius = length_m(spec["radius"], diagonal, path + ".radius")
    distance = bounded_distances(mesh.adjacency(), seeds, radius)
    return _distance_weights(distance, radius, falloff)


def evaluate(region, mesh: MeshArrays, obj, diagonal: float, path: str) -> np.ndarray:
    """Return one weight per vertex. Raises ``InputError`` on a bad region."""
    if not isinstance(region, dict):
        _valid(path, "A region must be an object.", REGION_KEYS)
    allowed = set(_KNOWN_KEYS)
    if "anchor" in region:
        allowed.add("radius")
    unknown = sorted(set(region) - allowed)
    if unknown:
        _valid(
            path,
            f"Unknown region key {unknown[0]!r}. Valid keys: {list(REGION_KEYS)} plus falloff"
            + (" and radius" if "anchor" in region else "")
            + ".",
            list(REGION_KEYS) + ["falloff"] + (["radius"] if "anchor" in region else []),
        )
    kinds = [key for key in REGION_KEYS if key in region]
    if len(kinds) != 1:
        _valid(path, "A region needs exactly one key.", REGION_KEYS)
    kind = kinds[0]
    falloff = None
    if "falloff" in region:
        if kind not in _FALLOFF_HOSTS:
            _fail(
                "INVALID_PARAM",
                "falloff is only allowed on volume, anchor, grow, shrink, and geodesic.",
                path + ".falloff",
                {"valid_hosts": sorted(_FALLOFF_HOSTS)},
            )
        falloff = _falloff(region["falloff"], path + ".falloff")
    positions = mesh.positions
    if kind == "all":
        if region["all"] is not True:
            _fail("INVALID_PARAM", "all must be true.", path + ".all", {"valid_values": [True]})
        return np.ones(mesh.vertex_count, dtype=np.float64)
    if kind == "volume":
        return _volume(positions, region["volume"], diagonal, falloff, path + ".volume")
    if kind == "vertex_group":
        return _group_weights(obj, region["vertex_group"], path + ".vertex_group", "VERTEX_GROUP_NOT_FOUND")
    if kind == "part":
        return _group_weights(obj, region["part"], path + ".part", "PART_NOT_FOUND")
    if kind == "anchor":
        point = _anchor_point(obj, mesh, region["anchor"], path + ".anchor")
        if "radius" not in region:
            _fail("INVALID_PARAM", "anchor region requires radius.", path, {"required": ["anchor", "radius"]})
        extra = sorted(set(region) - {"anchor", "radius", "falloff"})
        if extra:
            _valid(path, f"Unknown key {extra[0]!r} on an anchor region.", ["anchor", "radius", "falloff"])
        radius = length_m(region["radius"], diagonal, path + ".radius")
        distance = np.linalg.norm(positions - point, axis=1)
        return _hard_or_falloff(distance, radius, falloff)
    if kind == "not":
        return 1.0 - evaluate(region["not"], mesh, obj, diagonal, path + ".not")
    if kind in ("and", "or"):
        items = region[kind]
        if not isinstance(items, list) or not items:
            _fail("INVALID_PARAM", f"{kind} must be a non-empty list of regions.", path + f".{kind}", {})
        weights = [evaluate(item, mesh, obj, diagonal, f"{path}.{kind}[{index}]") for index, item in enumerate(items)]
        stacked = np.stack(weights, axis=0)
        return np.min(stacked, axis=0) if kind == "and" else np.max(stacked, axis=0)
    if kind == "sub":
        items = region["sub"]
        if not isinstance(items, list) or len(items) != 2:
            _fail("INVALID_PARAM", "sub must be a list of exactly two regions.", path + ".sub", {})
        first = evaluate(items[0], mesh, obj, diagonal, path + ".sub[0]")
        second = evaluate(items[1], mesh, obj, diagonal, path + ".sub[1]")
        return np.clip(first - second, 0.0, 1.0)
    if kind in ("grow", "shrink"):
        body = region[kind]
        if not isinstance(body, dict):
            _fail("INVALID_PARAM", f"{kind} must be an object with region and by.", path + f".{kind}", {})
        unknown_body = sorted(set(body) - {"region", "by"})
        if unknown_body:
            _valid(path + f".{kind}", f"Unknown key {unknown_body[0]!r}.", ["region", "by"])
        if "region" not in body or "by" not in body:
            _fail("INVALID_PARAM", f"{kind} requires region and by.", path + f".{kind}", {"required": ["region", "by"]})
        base = evaluate(body["region"], mesh, obj, diagonal, path + f".{kind}.region")
        distance = length_m(body["by"], diagonal, path + f".{kind}.by")
        spread = _spread(base, mesh, distance, "max" if kind == "grow" else "min")
        if falloff is None:
            return spread
        return _apply_distance_falloff(base, spread, mesh, distance, falloff)
    if kind == "blur":
        body = region["blur"]
        if not isinstance(body, dict):
            _fail("INVALID_PARAM", "blur must be an object with region and radius.", path + ".blur", {})
        unknown_body = sorted(set(body) - {"region", "radius"})
        if unknown_body:
            _valid(path + ".blur", f"Unknown key {unknown_body[0]!r}.", ["region", "radius"])
        if "region" not in body or "radius" not in body:
            _fail("INVALID_PARAM", "blur requires region and radius.", path + ".blur", {"required": ["region", "radius"]})
        base = evaluate(body["region"], mesh, obj, diagonal, path + ".blur.region")
        radius = length_m(body["radius"], diagonal, path + ".blur.radius")
        return _blur(base, mesh, radius)
    if kind == "field":
        from .fields import read_field_weights

        return read_field_weights(obj, region["field"], path + ".field")
    if kind == "geodesic":
        return _geodesic(mesh, region["geodesic"], diagonal, falloff, path + ".geodesic")
    if kind in _ATTRIBUTE_KINDS:
        from .fields import attribute_weights

        return attribute_weights(kind, region[kind], mesh, diagonal, path + "." + kind)
    _fail("INVALID_PARAM", f"Unknown region key {kind!r}.", path, {"valid_keys": list(REGION_KEYS)})


def require_some(weights: np.ndarray, path: str) -> None:
    if int(np.count_nonzero(weights > 0.0)) == 0:
        _fail("REGION_EMPTY", "Region matched 0 vertices.", path, {})
