# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Split a mesh into regions and unwrap each with its own projection.

The revolution axis is fit from geometry. Its origin is the circle center of
the body, so an axis that does not pass through the world origin is kept.
Caller-supplied regions override detection. Density across regions is matched
with ``normalize_metric_object``.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .uv_metric import _ensure_uv_layer, _require_positive, _uv_array, normalize_metric_object
from .uv_tube import (
    _boundary_loops,
    _closest_on_polyline_many,
    _region_graph,
    extract_centerline,
    face_vertices,
    mesh_world,
    unwrap_tube_object,
)

_EPS = 1e-12

DESCRIPTION = (
    "Split a mesh into regions and unwrap each with its own projection: "
    "cylinder around a detected revolution axis, tube, or radial lid. "
    "The axis origin is fit from the body and is not assumed to pass through the world origin. "
    "regions overrides detection. A handle is the protrusion that meets the body "
    "at both ends; a spout meets it at one. Taper is measured along the centerline. "
    "Density is matched with the metric normalize path. "
    "The report includes the detected axis and region labels. "
    "A lone shell with no tube is one non-tube region: lid when the axial span "
    "is at most 1.25 times the radial extent, otherwise body. A shallow body can "
    "receive the lid label, because the shell alone does not separate those two."
)

_PROJECTIONS = ("cylinder", "tube", "radial")


def _circle_fit(xy: np.ndarray) -> tuple[float, float, float]:
    """Kasa circle fit. Returns center x, center y, and radius."""
    if len(xy) < 3:
        raise ValueError("revolution axis needs at least three body samples")
    x = xy[:, 0]
    y = xy[:, 1]
    a = np.column_stack((x, y, np.ones(len(xy))))
    b = -(x * x + y * y)
    try:
        solution, *_ = np.linalg.lstsq(a, b, rcond=None)
    except np.linalg.LinAlgError as exc:
        raise ValueError("revolution axis circle fit failed") from exc
    cx = -0.5 * float(solution[0])
    cy = -0.5 * float(solution[1])
    radius_sq = cx * cx + cy * cy - float(solution[2])
    radius = math.sqrt(radius_sq) if radius_sq > 0.0 else 0.0
    return cx, cy, radius


def _basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    helper = np.array((1.0, 0.0, 0.0)) if abs(axis[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
    u = np.cross(axis, helper)
    u /= max(float(np.linalg.norm(u)), _EPS)
    v = np.cross(axis, u)
    v /= max(float(np.linalg.norm(v)), _EPS)
    return u, v


def fit_revolution_axis(points: np.ndarray) -> dict[str, Any]:
    """Fit a revolution axis. Origin is a point on the axis, not the world origin."""
    if len(points) < 8:
        raise ValueError("revolution axis needs more body vertices")
    center = points.mean(axis=0)
    centered = points - center
    cov = centered.T @ centered
    values, vectors = np.linalg.eigh(cov)
    candidates = [vectors[:, index] for index in range(3)]
    candidates.append(np.array((0.0, 0.0, 1.0)))
    candidates.append(np.array((0.0, 1.0, 0.0)))
    candidates.append(np.array((1.0, 0.0, 0.0)))
    best = None
    for raw in candidates:
        axis = np.asarray(raw, dtype=np.float64)
        length = float(np.linalg.norm(axis))
        if length <= _EPS:
            continue
        axis = axis / length
        if axis[2] < 0.0 or (abs(axis[2]) <= 1e-8 and axis[1] < 0.0):
            axis = -axis
        u, v = _basis(axis)
        xy = np.column_stack((centered @ u, centered @ v))
        cx, cy, _radius = _circle_fit(xy)
        origin = center + cx * u + cy * v
        height = (points - origin) @ axis
        radial_vec = (points - origin) - height[:, None] * axis
        radii = np.linalg.norm(radial_vec, axis=1)
        h0 = float(height.min())
        h1 = float(height.max())
        if h1 - h0 <= _EPS:
            continue
        bins = 8
        scores = []
        for index in range(bins):
            lo = h0 + (h1 - h0) * index / bins
            hi = h0 + (h1 - h0) * (index + 1) / bins
            mask = (height >= lo) & (height <= hi if index == bins - 1 else height < hi)
            if int(np.count_nonzero(mask)) < 4:
                continue
            sample = radii[mask]
            mean = float(sample.mean())
            if mean <= _EPS:
                continue
            scores.append(float(sample.std()) / mean)
        if not scores:
            continue
        # Median ignores a pole cap, whose radii run from the axis to the rim.
        score = float(np.median(scores))
        if best is None or score < best["score"]:
            best = {
                "origin": origin,
                "direction": axis,
                "score": score,
                "radius_median": float(np.median(radii)),
            }
    if best is None:
        raise ValueError("could not fit a revolution axis")
    return best


def _components(loop_verts, loop_start, loop_total, face_count: int) -> list[list[int]]:
    parent = list(range(face_count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    edge_face: dict[tuple[int, int], int] = {}
    for face_index in range(face_count):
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
    for face_index in range(face_count):
        groups.setdefault(find(face_index), []).append(face_index)
    return list(groups.values())


def _face_centroids(world, loop_verts, loop_start, loop_total, faces) -> np.ndarray:
    out = np.zeros((len(faces), 3), dtype=np.float64)
    for index, face_index in enumerate(faces):
        verts = face_vertices(loop_verts, loop_start, loop_total, int(face_index))
        out[index] = world[verts].mean(axis=0)
    return out


def _revolution_gap(points: np.ndarray, fit: dict[str, Any]) -> float:
    """Largest empty angle around the fitted axis. A body fills the circle."""
    origin = np.asarray(fit["origin"], dtype=np.float64)
    axis = np.asarray(fit["direction"], dtype=np.float64)
    rel = points - origin
    height = rel @ axis
    radial = rel - height[:, None] * axis
    helper = np.array((1.0, 0.0, 0.0)) if abs(float(axis[0])) < 0.9 else np.array((0.0, 1.0, 0.0))
    basis_u = np.cross(axis, helper)
    basis_u = basis_u / max(float(np.linalg.norm(basis_u)), _EPS)
    basis_v = np.cross(axis, basis_u)
    angles = np.sort(np.arctan2(radial @ basis_v, radial @ basis_u))
    if len(angles) < 2:
        return math.pi
    gaps = np.diff(angles)
    wrap = float(angles[0] + 2.0 * math.pi - angles[-1])
    return float(max(float(gaps.max()) if len(gaps) else 0.0, wrap))


def _component_points(world, loop_verts, loop_start, loop_total, faces) -> np.ndarray:
    verts = set()
    for face_index in faces:
        verts.update(int(v) for v in face_vertices(loop_verts, loop_start, loop_total, int(face_index)))
    return world[np.asarray(sorted(verts), dtype=np.int32)]


def _label_component(
    name_points: np.ndarray,
    axis: dict[str, Any],
    body_radius: float,
    body_top: float,
) -> str:
    origin = axis["origin"]
    direction = axis["direction"]
    rel = name_points - origin
    height = rel @ direction
    radial = np.linalg.norm(rel - height[:, None] * direction, axis=1)
    median_r = float(np.median(radial))
    median_h = float(np.median(height))
    span = float(height.max() - height.min()) if len(height) else 0.0
    # Lid sits above the body and stays near the axis. Compare with the body top,
    # not with the component's own median height.
    if median_h > body_top - body_radius * 0.15 and median_r < body_radius * 0.85 and span < body_radius * 1.4:
        return "lid"
    reach = float(np.max(radial))
    if reach > body_radius * 1.15:
        return "spout" if _looks_tapered(name_points) else "handle"
    return "body"


def _looks_tapered(points: np.ndarray) -> bool:
    """Fallback taper from end slabs. Prefer ``_centerline_tapered`` when a tube walk exists."""
    center = points.mean(axis=0)
    centered = points - center
    cov = centered.T @ centered
    _values, vectors = np.linalg.eigh(cov)
    axis = vectors[:, 2]
    t = centered @ axis
    lo = points[t <= np.percentile(t, 20)]
    hi = points[t >= np.percentile(t, 80)]
    if len(lo) < 3 or len(hi) < 3:
        return False

    def ring_radius(sample):
        c = sample.mean(axis=0)
        return float(np.median(np.linalg.norm(sample - c, axis=1)))

    r0 = ring_radius(lo)
    r1 = ring_radius(hi)
    bigger = max(r0, r1)
    smaller = min(r0, r1)
    if bigger <= _EPS:
        return False
    return (bigger - smaller) / bigger > 0.18


def _centerline_tapered(world, loop_verts, loop_start, loop_total, faces) -> bool | None:
    """True when radius measured along the tube centerline changes by more than 18%.

    A straight PCA axis cuts a bent handle on a chord, and a double wall makes
    those end slabs disagree even when the tube radius is constant.
    """
    faces = np.asarray(faces, dtype=np.int32)
    if faces.size < 8:
        return None
    try:
        line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, faces)
    except ValueError:
        faces = _faces_without_patch_loops(loop_verts, loop_start, loop_total, faces, len(world))
        try:
            line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, faces)
        except ValueError:
            return None
    verts = set()
    for face_index in faces:
        verts.update(int(v) for v in face_vertices(loop_verts, loop_start, loop_total, int(face_index)))
    points = world[np.asarray(sorted(verts), dtype=np.int32)]
    arcs, _closest, _tangent, dist = _closest_on_polyline_many(points, line)
    if len(arcs) < 8:
        return None
    lo = float(np.percentile(arcs, 15))
    hi = float(np.percentile(arcs, 85))
    start = dist[arcs <= lo]
    end = dist[arcs >= hi]
    if len(start) < 3 or len(end) < 3:
        return None
    r0 = float(np.median(start))
    r1 = float(np.median(end))
    bigger = max(r0, r1)
    smaller = min(r0, r1)
    if bigger <= _EPS:
        return None
    return (bigger - smaller) / bigger > 0.18


def _body_profile(height: np.ndarray, radial: np.ndarray, body_mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Median body radius in height bins."""
    if not np.any(body_mask):
        return np.zeros(0), np.zeros(0)
    h = height[body_mask]
    r = radial[body_mask]
    order = np.argsort(h)
    h = h[order]
    r = r[order]
    bins = 12
    edges = np.linspace(float(h.min()), float(h.max()), bins + 1)
    centers = []
    radii = []
    for index in range(bins):
        if index == bins - 1:
            pick = (h >= edges[index]) & (h <= edges[index + 1])
        else:
            pick = (h >= edges[index]) & (h < edges[index + 1])
        if int(np.count_nonzero(pick)) < 3:
            continue
        centers.append(0.5 * (edges[index] + edges[index + 1]))
        radii.append(float(np.median(r[pick])))
    return np.asarray(centers, dtype=np.float64), np.asarray(radii, dtype=np.float64)


def _local_body_radius(height: np.ndarray, profile_h: np.ndarray, profile_r: np.ndarray, fallback: float) -> np.ndarray:
    if len(profile_h) == 0:
        return np.full(len(height), fallback, dtype=np.float64)
    return np.interp(height, profile_h, profile_r)


def _faces_without_patch_loops(loop_verts, loop_start, loop_total, faces, vert_count: int):
    """Drop faces on short boundary loops, such as a body patch at a tube join.

    A tube ring is a long loop. A patch adds a short loop and makes the walk
    report a branch. Real branch openings stay, because those loops are ring-sized.
    """
    face_ids = np.asarray(faces, dtype=np.int32)
    _used, _adjacency, boundary = _region_graph(loop_verts, loop_start, loop_total, face_ids, vert_count)
    loops = [loop for loop in _boundary_loops(boundary) if len(loop) >= 3]
    if len(loops) <= 2:
        return face_ids
    longest = max(len(loop) for loop in loops)
    short = set()
    for loop in loops:
        if len(loop) < max(6, int(longest * 0.5)):
            short.update(int(vert) for vert in loop)
    if not short:
        return face_ids
    keep = []
    for face_index in face_ids:
        verts = face_vertices(loop_verts, loop_start, loop_total, int(face_index))
        if any(int(vert) in short for vert in verts):
            continue
        keep.append(int(face_index))
    if len(keep) >= 8:
        return np.asarray(keep, dtype=np.int32)
    return face_ids


def _cluster_count(points: list[np.ndarray], span: float) -> int:
    if not points:
        return 0
    parent = list(range(len(points)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            if float(np.linalg.norm(points[i] - points[j])) <= span:
                parent[find(j)] = find(i)
    return len({find(index) for index in range(len(points))})


def _protrusion_label(
    world,
    loop_verts,
    loop_start,
    loop_total,
    faces,
    body_cents: np.ndarray,
    body_radius: float,
    axis=None,
) -> str:
    """Label a protrusion. A handle meets the body at both ends, a spout at one."""
    face_ids = np.asarray(faces, dtype=np.int32)
    try:
        extract_centerline(world, loop_verts, loop_start, loop_total, face_ids)
    except ValueError:
        face_ids = _faces_without_patch_loops(
            loop_verts, loop_start, loop_total, face_ids, len(world)
        )
    cents = _face_centroids(world, loop_verts, loop_start, loop_total, face_ids)
    tapered = _centerline_tapered(world, loop_verts, loop_start, loop_total, face_ids)
    if tapered is None:
        tapered = _looks_tapered(cents)
    ends = []
    try:
        line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, face_ids)
        ends = [line[0], line[-1]]
    except ValueError:
        _used, _adjacency, boundary = _region_graph(
            loop_verts, loop_start, loop_total, face_ids, len(world)
        )
        for loop in _boundary_loops(boundary):
            if len(loop) >= 3:
                ends.append(world[np.asarray(loop, dtype=np.int32)].mean(axis=0))
    attachments = 0
    if len(body_cents) and ends:
        limit = max(body_radius * 0.55, 0.03)
        near = []
        for end in ends:
            nearest = float(np.min(np.linalg.norm(body_cents - end, axis=1)))
            if nearest <= limit:
                near.append(np.asarray(end, dtype=np.float64))
        attachments = _cluster_count(near, max(body_radius * 0.45, 0.03))
    if attachments >= 2:
        return "handle"
    if attachments == 1:
        return "spout"
    return "spout" if tapered else "handle"


def detect_regions(obj) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    world, loop_verts, loop_start, loop_total = mesh_world(obj)
    face_count = len(loop_start)
    components = _components(loop_verts, loop_start, loop_total, face_count)
    regions = []
    if len(components) == 1:
        body_faces = components[0]
        body_verts = set()
        for face_index in body_faces:
            body_verts.update(int(v) for v in face_vertices(loop_verts, loop_start, loop_total, face_index))
        points = world[np.asarray(sorted(body_verts), dtype=np.int32)]
        axis = fit_revolution_axis(points)
        # Refit on vertices near the body radius so a handle or spout does not
        # pull the axis off the body.
        origin = np.asarray(axis["origin"], dtype=np.float64)
        direction = np.asarray(axis["direction"], dtype=np.float64)
        rel = points - origin
        height = rel @ direction
        radial = np.linalg.norm(rel - height[:, None] * direction, axis=1)
        radius = float(axis["radius_median"])
        seed = points[(radial > radius * 0.45) & (radial < radius * 1.18)]
        if len(seed) >= 8:
            axis = fit_revolution_axis(seed)
        regions = _segment_connected(world, loop_verts, loop_start, loop_total, axis)
        regions = _single_shell_regions(world, loop_verts, loop_start, loop_total, axis, regions, face_count)
        return axis, regions

    # Body is the component whose vertices best match a surface of revolution.
    scored = []
    for faces in components:
        verts = set()
        for face_index in faces:
            verts.update(int(v) for v in face_vertices(loop_verts, loop_start, loop_total, face_index))
        if len(verts) < 8:
            continue
        try:
            fit = fit_revolution_axis(world[np.asarray(sorted(verts), dtype=np.int32)])
        except ValueError:
            continue
        scored.append((fit["score"], -len(faces), faces, fit))
    if not scored:
        raise ValueError("could not find a body region with a revolution axis")
    # A lid can fit a revolution axis as well as the body. A bent double-wall
    # handle can also score under the fit cutoff, and its median radius can
    # beat the body. Keep fits that fill the circle, then take the larger radius.
    fitting = [item for item in scored if item[0] <= 0.08]
    filled = []
    for item in fitting:
        points = _component_points(world, loop_verts, loop_start, loop_total, item[2])
        if _revolution_gap(points, item[3]) <= 1.2:
            filled.append(item)
    pool = filled or fitting or scored
    pool.sort(key=lambda item: (-item[3]["radius_median"], item[0]))
    _score, _neg, body_faces, axis = pool[0]
    body_set = set(body_faces)
    body_radius = float(axis["radius_median"])
    origin = axis["origin"]
    direction = axis["direction"]
    body_cents = _face_centroids(world, loop_verts, loop_start, loop_total, body_faces)
    body_heights = (body_cents - origin) @ direction
    body_top = float(np.max(body_heights)) if len(body_heights) else 0.0
    leftovers = []
    regions.append({"name": "body", "label": "body", "faces": list(body_faces), "projection": "cylinder"})
    for faces in components:
        if set(faces) == body_set:
            continue
        cents = _face_centroids(world, loop_verts, loop_start, loop_total, faces)
        if _label_component(cents, axis, body_radius, body_top) == "lid":
            regions.append({"name": "lid", "label": "lid", "faces": list(faces), "projection": "radial"})
            continue
        leftovers.append(faces)
    for faces in leftovers:
        label = _protrusion_label(
            world, loop_verts, loop_start, loop_total, faces, body_cents, body_radius, axis
        )
        regions.append({"name": label, "label": label, "faces": list(faces), "projection": "tube"})
    regions = _disambiguate(regions, world, loop_verts, loop_start, loop_total, axis)
    return axis, regions


def _projection_for(label: str) -> str:
    if label in ("spout", "handle"):
        return "tube"
    if label == "lid":
        return "radial"
    return "cylinder"


def _disambiguate(regions, world, loop_verts, loop_start, loop_total, axis) -> list[dict[str, Any]]:
    """If two protrusions were both called spout or handle, keep one of each."""
    extras = [item for item in regions if item["label"] in ("spout", "handle")]
    if len(extras) < 2:
        return regions
    scored = []
    for item in extras:
        flag = _centerline_tapered(world, loop_verts, loop_start, loop_total, item["faces"])
        if flag is None:
            cents = _face_centroids(world, loop_verts, loop_start, loop_total, item["faces"])
            flag = _looks_tapered(cents)
        scored.append((flag, float(np.max(np.linalg.norm(
            _face_centroids(world, loop_verts, loop_start, loop_total, item["faces"]) - axis["origin"], axis=1
        ))), item))
    tapered = [item for flag, _reach, item in scored if flag]
    plain = [item for flag, _reach, item in scored if not flag]
    if len(tapered) == 1 and len(plain) >= 1:
        tapered[0]["label"] = "spout"
        tapered[0]["name"] = "spout"
        tapered[0]["projection"] = "tube"
        for item in plain:
            item["label"] = "handle"
            item["name"] = "handle"
            item["projection"] = "tube"
    return regions


def _cluster_radial_max(world, loop_verts, loop_start, loop_total, faces, axis) -> float:
    cents = _face_centroids(world, loop_verts, loop_start, loop_total, faces)
    origin = np.asarray(axis["origin"], dtype=np.float64)
    direction = np.asarray(axis["direction"], dtype=np.float64)
    rel = cents - origin
    height = rel @ direction
    radial = np.linalg.norm(rel - height[:, None] * direction, axis=1)
    return float(np.max(radial)) if len(radial) else 0.0


def _region_is_tube(world, loop_verts, loop_start, loop_total, faces) -> bool:
    try:
        extract_centerline(world, loop_verts, loop_start, loop_total, np.asarray(faces, dtype=np.int32))
    except ValueError:
        return False
    return True


def _single_shell_regions(world, loop_verts, loop_start, loop_total, axis, regions, face_count):
    """Keep real tubes. A lone lid or shallow body becomes one non-tube region.

    A lid alone and a shallow body alone cannot be told apart from the shell.
    Both get one label: lid when the axial span is at most 1.25 times the
    radial extent, otherwise body. Neither is unwrapped as a tube.
    """
    kept = []
    dropped = False
    body = next((region for region in regions if region["label"] == "body"), None)
    body_outer = 0.0
    if body is not None and body["faces"]:
        body_outer = _cluster_radial_max(world, loop_verts, loop_start, loop_total, body["faces"], axis)
    for region in regions:
        if region["label"] in ("spout", "handle"):
            tube = _region_is_tube(world, loop_verts, loop_start, loop_total, region["faces"])
            outer = _cluster_radial_max(world, loop_verts, loop_start, loop_total, region["faces"], axis)
            # A welded spout can fail the walk and still reach past the body.
            if not tube and outer <= body_outer + max(body_outer * 0.08, 0.008):
                dropped = True
                continue
        kept.append(region)
    if any(region["label"] in ("spout", "handle") for region in kept):
        # A short shell can keep a rim labeled spout. If no kept protrusion is
        # a tube and the shell is short, fall through to one non-tube label.
        real_tube = any(
            region["label"] in ("spout", "handle")
            and _region_is_tube(world, loop_verts, loop_start, loop_total, region["faces"])
            for region in kept
        )
        if real_tube:
            if not dropped:
                return regions
            claimed = set()
            for region in kept:
                claimed.update(region["faces"])
            missing = [index for index in range(face_count) if index not in claimed]
            if missing:
                body_region = next((region for region in kept if region["label"] == "body"), None)
                if body_region is None:
                    kept.append({
                        "name": "body",
                        "label": "body",
                        "faces": missing,
                        "projection": "cylinder",
                    })
                else:
                    body_region["faces"] = list(body_region["faces"]) + missing
            return kept
        # No real tube. A lone lid or a shallow body gets one non-tube label.
        regions = kept
    verts = set()
    for face_index in range(face_count):
        verts.update(int(v) for v in face_vertices(loop_verts, loop_start, loop_total, face_index))
    points = world[np.asarray(sorted(verts), dtype=np.int32)]
    origin = np.asarray(axis["origin"], dtype=np.float64)
    direction = np.asarray(axis["direction"], dtype=np.float64)
    rel = points - origin
    height = rel @ direction
    radial = np.linalg.norm(rel - height[:, None] * direction, axis=1)
    span = float(np.max(height) - np.min(height)) if len(height) else 0.0
    extent = float(np.max(radial)) if len(radial) else 0.0
    label = "lid" if extent > _EPS and span <= extent * 1.25 else "body"
    return [{
        "name": label,
        "label": label,
        "faces": list(range(face_count)),
        "projection": _projection_for(label),
    }]


def _segment_connected(world, loop_verts, loop_start, loop_total, axis) -> list[dict[str, Any]]:
    face_count = len(loop_start)
    origin = np.asarray(axis["origin"], dtype=np.float64)
    direction = np.asarray(axis["direction"], dtype=np.float64)
    body_radius = float(axis["radius_median"])
    cents = _face_centroids(world, loop_verts, loop_start, loop_total, range(face_count))
    rel = cents - origin
    height = rel @ direction
    radial = np.linalg.norm(rel - height[:, None] * direction, axis=1)
    # Seed the body from faces near the fitted radius, then measure the local
    # profile. A belly wider than 1.12 times the median radius is still body.
    seed = (radial > body_radius * 0.45) & (radial < body_radius * 1.18)
    if int(np.count_nonzero(seed)) < 8:
        seed = radial < float(np.percentile(radial, 70))
    profile_h, profile_r = _body_profile(height, radial, seed)
    local = _local_body_radius(height, profile_h, profile_r, body_radius)
    margin = np.maximum(local * 0.08, 0.008)
    on_body = np.abs(radial - local) <= margin
    top = float(np.percentile(height[on_body], 92)) if np.any(on_body) else float(np.percentile(height, 92))
    labels = np.array(["body"] * face_count, dtype=object)
    labels[(height >= top) & (radial < local * 0.9)] = "lid"
    protrusion = (~on_body) & (radial > local + margin) & (labels != "lid")
    # Cluster protrusion faces by connectivity.
    parent = list(range(face_count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    edge_face: dict[tuple[int, int], int] = {}
    for face_index in range(face_count):
        if not protrusion[face_index]:
            continue
        verts = face_vertices(loop_verts, loop_start, loop_total, face_index)
        for offset in range(len(verts)):
            a = int(verts[offset])
            b = int(verts[(offset + 1) % len(verts)])
            key = (a, b) if a < b else (b, a)
            other = edge_face.get(key)
            if other is None:
                edge_face[key] = face_index
            else:
                ra, rb = find(face_index), find(other)
                if ra != rb:
                    parent[rb] = ra
    clusters: dict[int, list[int]] = {}
    for face_index in range(face_count):
        if protrusion[face_index]:
            clusters.setdefault(find(face_index), []).append(face_index)
    ranked = sorted(clusters.values(), key=len, reverse=True)
    body_cents = cents[labels == "body"]
    for faces in ranked[:2]:
        label = _protrusion_label(
            world, loop_verts, loop_start, loop_total, faces, body_cents, body_radius, axis
        )
        for face_index in faces:
            labels[face_index] = label
    present = {}
    for face_index, label in enumerate(labels):
        present.setdefault(str(label), []).append(face_index)
    if "spout" in present and "handle" not in present and len(ranked) >= 2:
        for face_index in ranked[1]:
            labels[face_index] = "handle"
    if "handle" in present and "spout" not in present and len(ranked) >= 2:
        for face_index in ranked[0]:
            labels[face_index] = "spout"
    regions = []
    for label in ("body", "spout", "handle", "lid"):
        faces = [index for index, item in enumerate(labels) if item == label]
        if faces:
            regions.append({
                "name": label,
                "label": label,
                "faces": faces,
                "projection": _projection_for(label),
            })
    return regions


def _parse_regions(raw, face_count: int) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("regions must be a non-empty array")
    parsed = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"regions[{index}] must be an object")
        extra = sorted(set(item) - {"name", "label", "faces", "projection"})
        if extra:
            raise ValueError(f"regions[{index}] has unknown key {extra[0]!r}")
        faces = item.get("faces")
        if not isinstance(faces, list) or not faces:
            raise ValueError(f"regions[{index}].faces must be a non-empty array")
        projection = item.get("projection")
        if projection not in _PROJECTIONS:
            raise ValueError(f"regions[{index}].projection must be cylinder, tube, or radial")
        label = str(item.get("label") or item.get("name") or f"region_{index}")
        name = str(item.get("name") or label)
        clean = []
        for face in faces:
            if isinstance(face, bool) or not isinstance(face, int):
                raise ValueError(f"regions[{index}].faces must be integers")
            if face < 0 or face >= face_count:
                raise ValueError(f"regions[{index}] face {face} is outside the mesh")
            clean.append(face)
        parsed.append({"name": name, "label": label, "faces": clean, "projection": projection})
    return parsed


def _cylinder_unwrap(obj, faces, axis, seam, scale, uvs, loop_verts, loop_start, loop_total, world) -> None:
    origin = np.asarray(axis["origin"], dtype=np.float64)
    direction = np.asarray(axis["direction"], dtype=np.float64)
    direction = direction / max(float(np.linalg.norm(direction)), _EPS)
    u_axis, v_axis = _basis(direction)
    seam_dir = np.asarray(seam, dtype=np.float64)
    seam_dir = seam_dir - direction * float(np.dot(seam_dir, direction))
    if float(np.linalg.norm(seam_dir)) <= 1e-8:
        seam_dir = u_axis
    seam_dir = seam_dir / float(np.linalg.norm(seam_dir))
    # Angle 0 along the seam side.
    u_axis = seam_dir
    v_axis = np.cross(direction, u_axis)
    v_axis /= max(float(np.linalg.norm(v_axis)), _EPS)
    # Meridian arc length from height and radius, so a sloping body does not stretch in V.
    heights = []
    radii = []
    vert_ids = set()
    for face_index in faces:
        verts = face_vertices(loop_verts, loop_start, loop_total, int(face_index))
        vert_ids.update(int(v) for v in verts)
    for vert in vert_ids:
        rel = world[vert] - origin
        h = float(np.dot(rel, direction))
        r = float(np.linalg.norm(rel - direction * h))
        heights.append(h)
        radii.append(r)
    heights_arr = np.asarray(heights)
    radii_arr = np.asarray(radii)
    pole = max(float(np.median(radii_arr)) * 0.08, 1e-5) if len(radii_arr) else 1e-5
    # Profile from wall vertices only. A pole cap mixes radius 0 with the rim.
    wall = radii_arr >= pole
    if int(np.count_nonzero(wall)) >= 2:
        h_wall = heights_arr[wall]
        r_wall = radii_arr[wall]
    else:
        h_wall = heights_arr
        r_wall = radii_arr
    # One profile sample per height. Coarse bins collapse a short shoulder
    # band into a single radius and flatten V, which drops density on that band.
    # V stays a function of height, so body rows stay level.
    h_sorted = []
    r_sorted = []
    if len(h_wall):
        order = np.argsort(h_wall)
        h_sorted_list = []
        r_sorted_list = []
        span = float(h_wall.max() - h_wall.min())
        tol = max(span * 1e-4, 1e-6)
        group_h = []
        group_r = []
        last = None
        for index in order:
            height = float(h_wall[index])
            radius = float(r_wall[index])
            if last is None or abs(height - float(np.median(group_h))) <= tol:
                group_h.append(height)
                group_r.append(radius)
                last = height
            else:
                h_sorted_list.append(float(np.median(group_h)))
                r_sorted_list.append(float(np.median(group_r)))
                group_h = [height]
                group_r = [radius]
                last = height
        if group_h:
            h_sorted_list.append(float(np.median(group_h)))
            r_sorted_list.append(float(np.median(group_r)))
        h_sorted = h_sorted_list
        r_sorted = r_sorted_list
    h_sorted = np.asarray(h_sorted, dtype=np.float64)
    r_sorted = np.asarray(r_sorted, dtype=np.float64)
    arc = np.zeros(len(h_sorted))
    for index in range(1, len(h_sorted)):
        dh = h_sorted[index] - h_sorted[index - 1]
        dr = r_sorted[index] - r_sorted[index - 1]
        arc[index] = arc[index - 1] + math.hypot(dh, dr)

    def profile_v(height: float) -> float:
        if len(h_sorted) == 0:
            return height
        return float(np.interp(height, h_sorted, arc))

    face_ids = np.asarray(list(faces), dtype=np.int32)
    if face_ids.size:
        counts = loop_total[face_ids]
        if bool(np.all(counts == counts[0])) and int(counts[0]) >= 3:
            _cylinder_unwrap_uniform(
                face_ids,
                int(counts[0]),
                origin,
                direction,
                u_axis,
                v_axis,
                pole,
                h_sorted,
                r_sorted,
                arc,
                scale,
                uvs,
                loop_verts,
                loop_start,
                world,
            )
            return

    for face_index in faces:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        if count < 3:
            continue
        pts = world[loop_verts[start : start + count]]
        rel = pts - origin
        hs = rel @ direction
        radial = rel - hs[:, None] * direction
        rs = np.linalg.norm(radial, axis=1)
        normal = np.cross(pts[1] - pts[0], pts[2] - pts[0])
        normal_len = float(np.linalg.norm(normal))
        along = abs(float(np.dot(normal / normal_len, direction))) if normal_len > _EPS else 0.0
        height_span = float(np.max(hs) - np.min(hs))
        radial_span = float(np.max(rs) - np.min(rs))
        if float(np.min(rs)) < pole or (along > 0.75 and height_span < max(radial_span, pole) * 0.35):
            # Pole cap, including an n-gon with no center vertex: planar chart so the pole does not pinch.
            center = pts.mean(axis=0)
            for offset in range(count):
                delta = pts[offset] - center
                uvs[start + offset, 0] = float(np.dot(delta, u_axis)) * scale
                uvs[start + offset, 1] = float(np.dot(delta, v_axis)) * scale
            continue
        angles = []
        for offset in range(count):
            if rs[offset] <= _EPS:
                angles.append(0.0)
            else:
                angles.append(math.atan2(float(np.dot(radial[offset], v_axis)), float(np.dot(radial[offset], u_axis))))
        from .uv_tube import _unwrap_face_angles
        angles = _unwrap_face_angles(angles)
        h_lo = float(np.min(hs))
        h_hi = float(np.max(hs))
        r_lo = float(np.median(rs[hs <= h_lo + max(height_span, 1e-6) * 0.25]))
        r_hi = float(np.median(rs[hs >= h_hi - max(height_span, 1e-6) * 0.25]))
        # A sloping band is a cone frustum. U = angle * local radius shears the
        # meridians and ruins corner angles even when area density stays right.
        # The sector chart is the isometric development of that frustum.
        slant = math.hypot(h_hi - h_lo, r_hi - r_lo)
        conical = slant > _EPS and abs(r_hi - r_lo) > max(r_lo, r_hi, 1e-6) * 0.02
        if conical and abs(h_hi - h_lo) > _EPS:
            h_apex = h_lo - r_lo * (h_hi - h_lo) / (r_hi - r_lo)
            k = abs(r_hi - r_lo) / slant
        else:
            conical = False
            h_apex = 0.0
            k = 0.0
        band = int(np.searchsorted(h_sorted, 0.5 * (h_lo + h_hi))) if len(h_sorted) else 0
        # Keep bands from landing on top of each other.
        u_shift = float(band) * (2.0 * math.pi * float(np.max(r_sorted)) + 0.02) if len(r_sorted) else 0.0
        for offset, angle in enumerate(angles):
            radius = float(rs[offset])
            height = float(hs[offset])
            if conical and k > _EPS:
                slant_s = math.hypot(radius, height - h_apex)
                phi = angle * k
                uvs[start + offset, 0] = (slant_s * math.sin(phi) + u_shift) * scale
                uvs[start + offset, 1] = slant_s * math.cos(phi) * scale
            else:
                uvs[start + offset, 0] = (angle * radius + u_shift) * scale
                uvs[start + offset, 1] = profile_v(height) * scale


def _masked_row_median(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Median of the selected corners on each face, matching ``numpy.median``."""
    filled = np.where(mask, values, np.inf)
    ordered = np.sort(filled, axis=1)
    counts = mask.sum(axis=1)
    rows = np.arange(len(values))
    mid = np.maximum(counts // 2, 0)
    upper = ordered[rows, mid]
    lower = ordered[rows, np.maximum(mid - 1, 0)]
    even = (counts % 2) == 0
    median = np.where(even, 0.5 * (lower + upper), upper)
    median[counts == 0] = np.nan
    return median


def _cylinder_unwrap_uniform(
    face_ids,
    corners: int,
    origin,
    direction,
    u_axis,
    v_axis,
    pole: float,
    h_sorted,
    r_sorted,
    arc,
    scale: float,
    uvs,
    loop_verts,
    loop_start,
    world,
) -> None:
    from .uv_tube import _unwrap_angles_uniform

    starts = loop_start[face_ids]
    index = starts[:, None] + np.arange(corners, dtype=np.int32)
    pts = world[loop_verts[index]]
    rel = pts - origin
    hs = rel @ direction
    radial = rel - hs[:, :, None] * direction
    rs = np.linalg.norm(radial, axis=2)
    normal = np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0])
    normal_len = np.linalg.norm(normal, axis=1)
    along = np.zeros(len(face_ids), dtype=np.float64)
    usable = normal_len > _EPS
    along[usable] = np.abs((normal[usable] / normal_len[usable, None]) @ direction)
    height_span = hs.max(axis=1) - hs.min(axis=1)
    radial_span = rs.max(axis=1) - rs.min(axis=1)
    pole_face = (rs.min(axis=1) < pole) | (
        (along > 0.75) & (height_span < np.maximum(radial_span, pole) * 0.35)
    )
    if np.any(pole_face):
        centers = pts.mean(axis=1)
        delta = pts - centers[:, None, :]
        pole_uv = np.empty((int(np.count_nonzero(pole_face)), corners, 2), dtype=np.float64)
        pole_uv[:, :, 0] = (delta[pole_face] @ u_axis) * scale
        pole_uv[:, :, 1] = (delta[pole_face] @ v_axis) * scale
        uvs[index[pole_face]] = pole_uv

    wall = ~pole_face
    if not np.any(wall):
        return
    wall_hs = hs[wall]
    wall_rs = rs[wall]
    wall_radial = radial[wall]
    angles = np.arctan2(wall_radial @ v_axis, wall_radial @ u_axis)
    angles = np.where(wall_rs <= _EPS, 0.0, angles)
    angles = _unwrap_angles_uniform(angles)
    h_lo = wall_hs.min(axis=1)
    h_hi = wall_hs.max(axis=1)
    span = np.maximum(height_span[wall], 1e-6)
    r_lo = _masked_row_median(wall_rs, wall_hs <= (h_lo + span * 0.25)[:, None])
    r_hi = _masked_row_median(wall_rs, wall_hs >= (h_hi - span * 0.25)[:, None])
    slant = np.hypot(h_hi - h_lo, r_hi - r_lo)
    conical = (slant > _EPS) & (np.abs(r_hi - r_lo) > np.maximum(np.maximum(r_lo, r_hi), 1e-6) * 0.02)
    conical &= np.abs(h_hi - h_lo) > _EPS
    h_apex = np.zeros(len(h_lo), dtype=np.float64)
    k = np.zeros(len(h_lo), dtype=np.float64)
    h_apex[conical] = h_lo[conical] - r_lo[conical] * (h_hi[conical] - h_lo[conical]) / (r_hi[conical] - r_lo[conical])
    k[conical] = np.abs(r_hi[conical] - r_lo[conical]) / slant[conical]
    if len(h_sorted):
        band = np.searchsorted(h_sorted, 0.5 * (h_lo + h_hi))
        u_shift = band.astype(np.float64) * (2.0 * math.pi * float(np.max(r_sorted)) + 0.02)
    else:
        u_shift = np.zeros(len(h_lo), dtype=np.float64)
    wall_uv = np.empty((int(np.count_nonzero(wall)), corners, 2), dtype=np.float64)
    cyl = ~conical
    if np.any(cyl):
        wall_uv[cyl, :, 0] = (angles[cyl] * wall_rs[cyl] + u_shift[cyl, None]) * scale
        if len(h_sorted):
            wall_uv[cyl, :, 1] = np.interp(wall_hs[cyl].reshape(-1), h_sorted, arc).reshape(-1, corners) * scale
        else:
            wall_uv[cyl, :, 1] = wall_hs[cyl] * scale
    if np.any(conical):
        slant_s = np.hypot(wall_rs[conical], wall_hs[conical] - h_apex[conical, None])
        phi = angles[conical] * k[conical, None]
        wall_uv[conical, :, 0] = (slant_s * np.sin(phi) + u_shift[conical, None]) * scale
        wall_uv[conical, :, 1] = slant_s * np.cos(phi) * scale
    uvs[index[wall]] = wall_uv


def _lid_unwrap(faces, axis, seam, scale, uvs, loop_verts, loop_start, loop_total, world) -> None:
    """Lid caps stay planar so the pole does not pinch. Lid sides use the cylinder chart."""
    direction = np.asarray(axis["direction"], dtype=np.float64)
    direction = direction / max(float(np.linalg.norm(direction)), _EPS)
    caps = []
    sides = []
    for face_index in faces:
        verts = face_vertices(loop_verts, loop_start, loop_total, int(face_index))
        pts = world[verts]
        if len(pts) < 3:
            continue
        normal = np.cross(pts[1] - pts[0], pts[2] - pts[0])
        length = float(np.linalg.norm(normal))
        along = abs(float(np.dot(normal / length, direction))) if length > _EPS else 0.0
        if along > 0.7:
            caps.append(int(face_index))
        else:
            sides.append(int(face_index))
    if caps:
        _radial_unwrap(caps, axis, scale, uvs, loop_verts, loop_start, loop_total, world)
    if sides:
        _cylinder_unwrap(None, sides, axis, seam, scale, uvs, loop_verts, loop_start, loop_total, world)


def _radial_unwrap(faces, axis, scale, uvs, loop_verts, loop_start, loop_total, world) -> None:
    origin = np.asarray(axis["origin"], dtype=np.float64)
    direction = np.asarray(axis["direction"], dtype=np.float64)
    direction = direction / max(float(np.linalg.norm(direction)), _EPS)
    u_axis, v_axis = _basis(direction)
    # Center on the lid itself so an offset axis does not shift the chart.
    pts = []
    for face_index in faces:
        verts = face_vertices(loop_verts, loop_start, loop_total, int(face_index))
        pts.append(world[verts])
    center = np.concatenate(pts, axis=0).mean(axis=0) if pts else origin
    for face_index in faces:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        for offset in range(count):
            point = world[int(loop_verts[start + offset])]
            delta = point - center
            # Planar lid chart. The pole stays a point with neighboring area, not a collapsed fan.
            uvs[start + offset, 0] = float(np.dot(delta, u_axis)) * scale
            uvs[start + offset, 1] = float(np.dot(delta, v_axis)) * scale


def _mark_junction_seams(obj, regions, loop_verts, loop_start, loop_total) -> int:
    face_region = {}
    for index, region in enumerate(regions):
        for face in region["faces"]:
            face_region[int(face)] = index
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for face_index, region_index in face_region.items():
        verts = face_vertices(loop_verts, loop_start, loop_total, face_index)
        for offset in range(len(verts)):
            a = int(verts[offset])
            b = int(verts[(offset + 1) % len(verts)])
            key = (a, b) if a < b else (b, a)
            edge_faces.setdefault(key, []).append(region_index)
    marked = 0
    lookup = {}
    for edge in obj.data.edges:
        a, b = int(edge.vertices[0]), int(edge.vertices[1])
        lookup[(a, b) if a < b else (b, a)] = edge
    for key, owners in edge_faces.items():
        if len(set(owners)) > 1 or len(owners) == 1:
            edge = lookup.get(key)
            if edge is not None and (len(set(owners)) > 1):
                edge.use_seam = True
                marked += 1
    return marked


def unwrap_region_object(
    obj,
    *,
    regions: list[dict[str, Any]] | None = None,
    density: float = 512.0,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    seam: list[float] | None = None,
) -> dict[str, Any]:
    target = _require_positive("density", density)
    size = _require_positive("texture_size", texture_size)
    world, loop_verts, loop_start, loop_total = mesh_world(obj)
    axis_fit, detected = detect_regions(obj)
    if regions is None:
        chosen = detected
        source = "detected"
    else:
        chosen = _parse_regions(regions, len(loop_start))
        source = "caller"
    seam_dir = seam if seam is not None else [1.0, 0.0, 0.0]
    scale = target / size
    layer = _ensure_uv_layer(obj.data, uv_layer)
    uvs = _uv_array(layer, len(obj.data.loops))
    reports = []
    for region in chosen:
        projection = region["projection"]
        faces = region["faces"]
        if projection == "tube":
            # Write tube UVs for this face set. unwrap_tube_object writes the layer itself.
            layer.uv.foreach_set("vector", uvs.astype(np.float32).reshape(-1))
            tube = unwrap_tube_object(
                obj,
                faces=faces,
                seam=seam_dir,
                density=target,
                texture_size=size,
                uv_layer=layer.name,
            )
            uvs = _uv_array(layer, len(obj.data.loops))
            reports.append({
                "name": region["name"],
                "label": region["label"],
                "projection": projection,
                "faces": len(faces),
                "tube": {
                    "radius_median": tube["radius_median"],
                    "centerline_samples": len(tube["centerline"]),
                },
            })
        elif projection == "cylinder":
            _cylinder_unwrap(obj, faces, axis_fit, seam_dir, scale, uvs, loop_verts, loop_start, loop_total, world)
            reports.append({
                "name": region["name"],
                "label": region["label"],
                "projection": projection,
                "faces": len(faces),
            })
        elif projection == "radial":
            _lid_unwrap(faces, axis_fit, seam_dir, scale, uvs, loop_verts, loop_start, loop_total, world)
            reports.append({
                "name": region["name"],
                "label": region["label"],
                "projection": projection,
                "faces": len(faces),
            })
        else:
            raise ValueError(f"unknown projection {projection!r}")
    layer.uv.foreach_set("vector", uvs.astype(np.float32).reshape(-1))
    obj.data.update()
    seams = _mark_junction_seams(obj, chosen, loop_verts, loop_start, loop_total)
    normalized = normalize_metric_object(obj, target, texture_size=size, uv_layer=layer.name)
    # Per-region density after the shared normalize.
    from .uv_metric import measure_metric_density

    measured = measure_metric_density(obj, texture_size=size, uv_layer=layer.name)
    return {
        "object": obj.name,
        "uv_layer": layer.name,
        "region_source": source,
        "axis": {
            "origin": [float(v) for v in axis_fit["origin"]],
            "direction": [float(v) for v in axis_fit["direction"]],
            "score": float(axis_fit["score"]),
        },
        "regions": reports,
        "labels": [item["label"] for item in reports],
        "junction_seams": seams,
        "density_target": target,
        "texture_size": size,
        "normalize": {
            "islands_scaled": normalized["islands_scaled"],
            "density": normalized["density"],
        },
        "density": measured,
    }


def uv_region(
    object: str,
    *,
    regions: list[dict[str, Any]] | None = None,
    density: float = 512.0,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    seam: list[float] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """MCP entry for ``blinder_uv_region``."""
    import blinder

    obj = blinder.data.objects.get(str(object))
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {object!r} was not found")
    report = unwrap_region_object(
        obj,
        regions=regions,
        density=density,
        texture_size=texture_size,
        uv_layer=uv_layer,
        seam=seam,
    )
    result = {"ok": True, **report}
    if request_id is not None:
        result["request_id"] = request_id
    return result
