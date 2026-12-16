# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Closest-point transfer of sculpt data across a connectivity change.

New vertices sample the old surface with ``mathutils.bvhtree.BVHTree``.
A transfer whose error is not below one quarter of the local mean edge
length is refused. Layers, masks, and vertex groups are barycentric
samples. Face sets take the hit polygon. Anchors are rebound onto the
new surface.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from .fields import (
    FACE_SET_ATTR,
    MaskStore,
    _read_face_ids,
    _read_store,
    _write_face_ints,
    _write_store,
)
from .layers import Layer, Stack, read_stack, write_stack
from .regions import InputError

EPOCH_PROP = "blinder_sculpt_epoch"
ANCHOR_PROP = "blinder_sculpt_anchors"
QUARTER = 0.25
FEATURE_FACTOR = 2.5
_ADVICE = "min_feature = 2.5 * local mean edge length"


@dataclass
class Surface:
    positions: np.ndarray
    triangles: np.ndarray
    polygons: np.ndarray
    tree: object | None


@dataclass
class Hits:
    distance: np.ndarray
    barycentric: np.ndarray
    corners: np.ndarray
    polygon: np.ndarray


@dataclass
class SculptState:
    stack: Stack | None = None
    masks: MaskStore | None = None
    face_sets: np.ndarray | None = None
    groups: list[tuple[str, np.ndarray]] = field(default_factory=list)
    anchors: list[dict] | None = None


def resolution_advice(mean_edge_m: float) -> dict:
    """``min_feature`` is ``2.5`` times the local mean edge length, in metres."""
    edge = float(mean_edge_m)
    return {
        "min_feature": FEATURE_FACTOR * edge,
        "mean_edge_m": edge,
        "formula": _ADVICE,
    }


def transfer_limit_m(mean_edge_m: float) -> float:
    """One quarter of the local mean edge length, in metres."""
    return QUARTER * float(mean_edge_m)


def exceeds_transfer_limit(error_m: float, mean_edge_m: float) -> bool:
    """True when ``error_m`` is not below one quarter of the local mean edge."""
    return not (float(error_m) < transfer_limit_m(mean_edge_m))


def read_epoch(mesh) -> int:
    if EPOCH_PROP not in mesh.keys():
        return 0
    value = mesh[EPOCH_PROP]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    number = int(value)
    if number < 0:
        return 0
    return number


def write_epoch(mesh, epoch: int) -> None:
    mesh[EPOCH_PROP] = int(epoch)


def connectivity_token(mesh) -> bytes:
    """Edge endpoints plus element counts. Positions are not part of the token."""
    nedges = len(mesh.edges)
    if nedges:
        raw = np.empty(nedges * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", raw)
        pairs = np.sort(raw.reshape(-1, 2), axis=1)
        order = np.lexsort((pairs[:, 1], pairs[:, 0]))
        packed = np.ascontiguousarray(pairs[order])
    else:
        packed = np.zeros((0, 2), dtype=np.int32)
    counts = np.asarray(
        [len(mesh.vertices), nedges, len(mesh.polygons), len(mesh.loops)],
        dtype=np.int64,
    )
    digest = hashlib.sha256()
    digest.update(np.ascontiguousarray(counts).tobytes())
    digest.update(packed.tobytes())
    return digest.digest()


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _positions(mesh) -> np.ndarray:
    count = len(mesh.vertices)
    coords = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", coords.ravel())
    return coords


def _loop_triangles(mesh) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mesh.calc_loop_triangles()
    count = len(mesh.loop_triangles)
    triangles = np.empty((count, 3), dtype=np.int32)
    polygons = np.empty(count, dtype=np.int32)
    loops = np.empty((count, 3), dtype=np.int32)
    if count:
        mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
        for index, triangle in enumerate(mesh.loop_triangles):
            polygons[index] = int(triangle.polygon_index)
            loops[index, 0] = int(triangle.loops[0])
            loops[index, 1] = int(triangle.loops[1])
            loops[index, 2] = int(triangle.loops[2])
    return triangles, polygons, loops


def _surface(mesh) -> Surface:
    from mathutils.bvhtree import BVHTree

    positions = _positions(mesh)
    triangles, polygons, _loops = _loop_triangles(mesh)
    tree = None
    if len(triangles):
        tree = BVHTree.FromPolygons(
            positions.tolist(),
            [tuple(int(vertex) for vertex in row) for row in triangles],
            all_triangles=True,
        )
    return Surface(positions=positions, triangles=triangles, polygons=polygons, tree=tree)


def _barycentric(point: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    v0 = b - a
    v1 = c - a
    v2 = point - a
    d00 = float(np.dot(v0, v0))
    d01 = float(np.dot(v0, v1))
    d11 = float(np.dot(v1, v1))
    d20 = float(np.dot(v2, v0))
    d21 = float(np.dot(v2, v1))
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-20:
        return np.array([1.0, 0.0, 0.0], dtype=np.float64)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    weights = np.clip(np.array([u, v, w], dtype=np.float64), 0.0, None)
    total = float(weights.sum())
    if total <= 0.0:
        return np.array([1.0, 0.0, 0.0], dtype=np.float64)
    return weights / total


def _query(surface: Surface, points: np.ndarray) -> Hits:
    count = int(points.shape[0])
    distance = np.empty(count, dtype=np.float64)
    barycentric = np.zeros((count, 3), dtype=np.float64)
    corners = np.zeros((count, 3), dtype=np.int32)
    polygon = np.zeros(count, dtype=np.int32)
    if count == 0:
        return Hits(distance, barycentric, corners, polygon)
    if surface.tree is None or len(surface.triangles) == 0:
        distance[:] = np.inf
        return Hits(distance, barycentric, corners, polygon)
    for index in range(count):
        point = points[index]
        found = surface.tree.find_nearest((float(point[0]), float(point[1]), float(point[2])))
        if found is None or found[0] is None or found[2] is None:
            distance[index] = np.inf
            barycentric[index] = (1.0, 0.0, 0.0)
            continue
        location, _normal, tri_index, gap = found
        tri_index = int(tri_index)
        tri = surface.triangles[tri_index]
        corners[index] = tri
        polygon[index] = int(surface.polygons[tri_index])
        distance[index] = float(gap)
        a = surface.positions[int(tri[0])]
        b = surface.positions[int(tri[1])]
        c = surface.positions[int(tri[2])]
        barycentric[index] = _barycentric(np.array(location, dtype=np.float64), a, b, c)
    return Hits(distance, barycentric, corners, polygon)


def _interp(values: np.ndarray, hits: Hits) -> np.ndarray:
    a = values[hits.corners[:, 0]]
    b = values[hits.corners[:, 1]]
    c = values[hits.corners[:, 2]]
    weights = hits.barycentric
    if values.ndim == 1:
        mixed = a * weights[:, 0] + b * weights[:, 1] + c * weights[:, 2]
        return mixed.astype(np.float32)
    mixed = a * weights[:, 0:1] + b * weights[:, 1:2] + c * weights[:, 2:3]
    return mixed.astype(np.float32)


def _check_anchor(anchor, nverts: int, path: str) -> None:
    if not isinstance(anchor, dict):
        _fail("Each anchor must be an object.", path, {})
    vertices = anchor.get("vertices")
    bary = anchor.get("barycentric")
    if (
        not isinstance(vertices, list)
        or len(vertices) != 3
        or not all(isinstance(item, int) and not isinstance(item, bool) for item in vertices)
    ):
        _fail("anchor.vertices must be three integer indices.", path + ".vertices", {})
    if any(item < 0 or item >= nverts for item in vertices):
        _fail("anchor.vertices are outside the mesh.", path + ".vertices", {})
    if not isinstance(bary, list) or len(bary) != 3 or not all(
        isinstance(item, (int, float)) and not isinstance(item, bool) for item in bary
    ):
        _fail("anchor.barycentric must be three numbers.", path + ".barycentric", {})
    weights = np.array([float(item) for item in bary], dtype=np.float64)
    if not np.all(np.isfinite(weights)) or float(weights.sum()) <= 0.0:
        _fail("anchor.barycentric weights must sum to a positive finite number.", path + ".barycentric", {})


def read_state(mesh, obj) -> SculptState:
    """Read sculpt layers, masks, face sets, vertex groups, and anchors."""
    stack = read_stack(obj)
    if stack is not None:
        stack = Stack(
            base=np.array(stack.base, dtype=np.float32, copy=True),
            order=list(stack.order),
            layers={
                name: Layer(
                    name,
                    float(layer.strength),
                    bool(layer.enabled),
                    np.array(layer.displacement, dtype=np.float32, copy=True),
                )
                for name, layer in stack.layers.items()
            },
        )
    store = _read_store(mesh)
    masks = store if store.order else None
    if masks is not None:
        masks = MaskStore(
            order=list(masks.order),
            weights={name: np.array(values, dtype=np.float32, copy=True) for name, values in masks.weights.items()},
        )
    face_sets = _read_face_ids(mesh)
    if face_sets is not None:
        face_sets = np.array(face_sets, dtype=np.int32, copy=True)
    groups: list[tuple[str, np.ndarray]] = []
    count = len(mesh.vertices)
    for group in obj.vertex_groups:
        weights = np.zeros(count, dtype=np.float64)
        index = group.index
        for vertex in mesh.vertices:
            for element in vertex.groups:
                if element.group == index:
                    weights[int(vertex.index)] = float(element.weight)
                    break
        groups.append((group.name, weights))
    anchors = _read_anchors(mesh, count)
    return SculptState(stack=stack, masks=masks, face_sets=face_sets, groups=groups, anchors=anchors)


def _read_anchors(mesh, nverts: int) -> list[dict] | None:
    if ANCHOR_PROP not in mesh.keys():
        return None
    raw = mesh[ANCHOR_PROP]
    if not isinstance(raw, str) or not raw:
        _fail(f"{ANCHOR_PROP} must be a JSON list.", ANCHOR_PROP, {})
    try:
        data = json.loads(raw)
    except ValueError as exc:
        _fail(f"{ANCHOR_PROP} must be a JSON list.", ANCHOR_PROP, {"error": str(exc)})
    if not isinstance(data, list):
        _fail(f"{ANCHOR_PROP} must be a JSON list.", ANCHOR_PROP, {})
    for index, anchor in enumerate(data):
        _check_anchor(anchor, nverts, f"{ANCHOR_PROP}[{index}]")
    return data


def _centroids(mesh, positions: np.ndarray) -> np.ndarray:
    count = len(mesh.polygons)
    centers = np.zeros((count, 3), dtype=np.float64)
    if count == 0:
        return centers
    for index, polygon in enumerate(mesh.polygons):
        ids = [int(vertex) for vertex in polygon.vertices]
        centers[index] = positions[ids].mean(axis=0)
    return centers


def _write_groups(obj, groups: list[tuple[str, np.ndarray]]) -> None:
    while obj.vertex_groups:
        obj.vertex_groups.remove(obj.vertex_groups[0])
    count = len(obj.data.vertices)
    for name, values in groups:
        group = obj.vertex_groups.new(name=name)
        if values.shape != (count,):
            _fail(
                f"Vertex group {name!r} has {int(values.shape[0])} weights for {count} vertices.",
                name,
                {"vertices": count, "weights": int(values.shape[0])},
            )
        for index in range(count):
            weight = float(values[index])
            if weight > 0.0:
                group.add([index], min(weight, 1.0), "REPLACE")


def _rebind_anchors(anchors: list[dict], old_positions: np.ndarray, mesh) -> list[dict]:
    surface = _surface(mesh)
    triangles, polygons, loops = _loop_triangles(mesh)
    topology = None
    if any(isinstance(anchor, dict) and "topology" in anchor for anchor in anchors):
        try:
            from ..pixel_probe import _topology

            topology = _topology(mesh)
        except Exception:
            topology = None
    rebound: list[dict] = []
    for anchor in anchors:
        weights = np.array(anchor["barycentric"], dtype=np.float64)
        weights = weights / float(weights.sum())
        vertices = [int(item) for item in anchor["vertices"]]
        point = weights @ old_positions[vertices]
        updated = dict(anchor)
        if surface.tree is None:
            rebound.append(updated)
            continue
        found = surface.tree.find_nearest((float(point[0]), float(point[1]), float(point[2])))
        if found is None or found[0] is None or found[2] is None:
            rebound.append(updated)
            continue
        location, _normal, index, _gap = found
        index = int(index)
        tri = triangles[index]
        updated["triangle"] = index
        updated["face"] = int(polygons[index])
        updated["vertices"] = [int(vertex) for vertex in tri]
        updated["loops"] = [int(loop) for loop in loops[index]]
        a = surface.positions[int(tri[0])]
        b = surface.positions[int(tri[1])]
        c = surface.positions[int(tri[2])]
        bary = _barycentric(np.array(location, dtype=np.float64), a, b, c)
        updated["barycentric"] = [float(item) for item in bary]
        if topology is not None and "topology" in updated:
            updated["topology"] = topology
        rebound.append(updated)
    return rebound


def transfer_error_m(surface: Surface, points: np.ndarray) -> tuple[float, Hits]:
    """Max closest-point distance from ``points`` to ``surface``, in metres."""
    hits = _query(surface, points)
    if len(hits.distance) == 0:
        return 0.0, hits
    finite = hits.distance[np.isfinite(hits.distance)]
    if len(finite) != len(hits.distance):
        return float("inf"), hits
    return float(np.max(hits.distance)), hits


def apply_transfer(obj, state: SculptState, surface: Surface, hits: Hits) -> None:
    """Write resampled sculpt data onto ``obj`` without moving the new vertices."""
    mesh = obj.data
    live = _positions(mesh)
    if len(live) != len(hits.distance):
        _fail(
            "Transfer vertex count does not match the remeshed mesh.",
            "action",
            {"vertices": int(len(live)), "samples": int(len(hits.distance))},
        )
    positions = live.astype(np.float32)
    if state.stack is not None:
        layers = {}
        for name in state.stack.order:
            layer = state.stack.layers[name]
            layers[name] = Layer(
                name,
                float(layer.strength),
                bool(layer.enabled),
                _interp(np.asarray(layer.displacement, dtype=np.float64), hits),
            )
        stack = Stack(
            base=_interp(np.asarray(state.stack.base, dtype=np.float64), hits),
            order=list(state.stack.order),
            layers=layers,
        )
        write_stack(obj, stack, positions)
        mesh = obj.data
    if state.masks is not None:
        weights = {}
        for name in state.masks.order:
            sampled = _interp(np.asarray(state.masks.weights[name], dtype=np.float64), hits)
            weights[name] = np.clip(sampled, 0.0, 1.0).astype(np.float32)
        _write_store(obj, MaskStore(order=list(state.masks.order), weights=weights))
        mesh = obj.data
    if state.face_sets is not None and len(mesh.polygons):
        centers = _centroids(mesh, _positions(mesh))
        face_hits = _query(surface, centers)
        source = np.asarray(state.face_sets, dtype=np.int32)
        chosen = np.clip(face_hits.polygon, 0, max(len(source) - 1, 0))
        values = source[chosen] if len(source) else np.zeros(len(centers), dtype=np.int32)
        missing = ~np.isfinite(face_hits.distance)
        if np.any(missing):
            values = np.array(values, copy=True)
            values[missing] = 0
        _write_face_ints(mesh, values.astype(np.int32))
    elif state.face_sets is not None and mesh.attributes.get(FACE_SET_ATTR) is not None:
        mesh.attributes.remove(mesh.attributes[FACE_SET_ATTR])
    if state.groups:
        sampled_groups = []
        for name, weights in state.groups:
            sampled = _interp(np.asarray(weights, dtype=np.float64), hits)
            sampled_groups.append((name, np.clip(sampled, 0.0, 1.0)))
        _write_groups(obj, sampled_groups)
    if state.anchors is not None:
        rebound = _rebind_anchors(state.anchors, surface.positions, obj.data)
        obj.data[ANCHOR_PROP] = json.dumps(rebound, separators=(",", ":"))
    obj.data.update()
