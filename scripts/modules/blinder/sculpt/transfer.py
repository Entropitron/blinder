# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Closest-point transfer of sculpt data, and ``blinder_sculpt_transfer``.

New vertices sample the old surface with ``mathutils.bvhtree.BVHTree``.
A transfer whose error is not below one quarter of the local mean edge
length is refused. Layers, masks, and vertex groups are barycentric
samples. Face sets take the hit polygon. Anchors are rebound onto the
new surface. ``blinder_sculpt_topology`` uses that path unchanged.

``transfer`` is the ``sculpt.transfer`` tool. ``bake`` wraps the existing
bakers. ``project_detail`` moves only the detail band from
``detail_smooth`` / ``band_energy``: ``n = min(64, round((cutoff_m /
mean_edge_m)^2))`` umbrella steps, and the detail is ``position -
lowpass``. ``apply_displacement`` moves along vertex normals.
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


DESCRIPTION = (
    "Bake maps from an evaluated sculpt onto a low-poly mesh, project only the detail band, "
    "or apply a displacement map along vertex normals. "
    "Actions are bake, project_detail, and apply_displacement. "
    "bake writes normal, displacement, ambient occlusion (ao), and curvature through the existing "
    "bake path (bake_pbr, bake_geometry, generate_bake_cage). Lengths are metres. "
    "project_detail moves wavelengths shorter than cutoff_m from source onto object. "
    "The split is the sculpt low-pass: n = min(64, round((cutoff_m / mean_edge_m)^2)) umbrella steps, "
    "the same formula as detail_smooth and band_energy. Detail is position minus that low-pass. "
    "Form, the low-pass, stays in place. "
    "apply_displacement reads a Non-Color map and moves each vertex by (sample - midlevel) * scale_m "
    "metres along its vertex normal. scale_m defaults to 1, so a sample of 1 is 1 metre. midlevel defaults to 0. "
    "Unknown keys are INVALID_PARAM and list the valid keys. The mesh is unchanged on error. "
    "Connectivity is not changed."
)

_MAP_NAMES = ("normal", "displacement", "ao", "curvature")
_ACTIONS = ("bake", "project_detail", "apply_displacement")
_COMMON = ("object", "action", "request_id")
_ACTION_KEYS = {
    "bake": _COMMON
    + (
        "source",
        "maps",
        "output_dir",
        "width",
        "height",
        "samples",
        "margin",
        "cage_extrusion",
        "max_ray_distance",
        "uv_layer",
        "normal_convention",
    ),
    "project_detail": _COMMON + ("source", "cutoff_m"),
    "apply_displacement": _COMMON + ("filepath", "scale_m", "midlevel", "uv_layer"),
}
_ALL_KEYS = tuple(dict.fromkeys(key for keys in _ACTION_KEYS.values() for key in keys))
_NORMAL_CONVENTIONS = ("OPENGL", "DIRECTX")


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _number(
    value,
    path: str,
    *,
    low: float | None = None,
    high: float | None = None,
    exclusive_low: bool = False,
    metres: bool = False,
) -> float:
    unit = " Lengths are metres." if metres else ""
    if not _is_number(value) or not np.isfinite(value):
        _fail(f"{path} must be a finite number.{unit}", path, {})
    number = float(value)
    if exclusive_low and low is not None and number <= low:
        _fail(f"{path} must be greater than {low}.{unit}", path, {})
    if not exclusive_low and low is not None and number < low:
        _fail(f"{path} must be at least {low}.{unit}", path, {})
    if high is not None and number > high:
        _fail(f"{path} must be at most {high}.", path, {})
    return number


def _integer(value, path: str, *, low: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{path} must be an integer.", path, {})
    if low is not None and value < low:
        _fail(f"{path} must be >= {low}.", path, {})
    return int(value)


def _lookup(name: str, path: str = "object"):
    import blinder

    if not isinstance(name, str) or not name:
        _fail(f"{path} must be a non-empty mesh name.", path, {})
    obj = blinder.data.objects.get(name)
    if obj is None:
        raise InputError("OBJECT_NOT_FOUND", f"No object named {name!r}.", path, {})
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        raise InputError(
            "NOT_A_MESH",
            f"Object {name!r} is {obj.type}, not a mesh.",
            path,
            {"type": str(obj.type)},
        )
    return obj


def _reject_foreign(action: str, provided: dict) -> None:
    allowed = _ACTION_KEYS[action]
    foreign = sorted(key for key in provided if key not in allowed)
    if not foreign:
        return
    _fail(
        f"Unknown key {foreign[0]!r} for action {action!r}. Valid keys: {list(allowed)}.",
        foreign[0],
        {"valid_keys": list(allowed), "unknown": foreign},
    )


def _given(arguments: dict, key: str, default):
    value = arguments.get(key)
    return default if value is None else value


def _require_faces(obj, path: str) -> None:
    if len(obj.data.vertices) < 1 or len(obj.data.polygons) < 1:
        _fail(f"{obj.name!r} has no faces.", path, {})


def _float_coords(mesh) -> np.ndarray:
    count = len(mesh.vertices)
    raw = np.empty(count * 3, dtype=np.float32)
    if count:
        mesh.vertices.foreach_get("co", raw)
    return raw


def _restore_coords(mesh, raw: np.ndarray) -> None:
    if len(mesh.vertices) * 3 != raw.size:
        return
    mesh.vertices.foreach_set("co", np.ascontiguousarray(raw))
    mesh.update()


def _write_moved(mesh, original_f32: np.ndarray, original_f64: np.ndarray, final_f64: np.ndarray) -> bool:
    changed = np.linalg.norm(final_f64 - original_f64, axis=1) > 0.0
    if not np.any(changed):
        return False
    out = np.array(original_f32, dtype=np.float32, copy=True)
    out[changed] = final_f64[changed]
    mesh.vertices.foreach_set("co", np.ascontiguousarray(out).ravel())
    mesh.update()
    return True


def _relative_matrix(source, dest):
    return dest.matrix_world.inverted() @ source.matrix_world


def _apply_points(matrix, points: np.ndarray) -> np.ndarray:
    if len(points) == 0:
        return np.zeros((0, 3), dtype=np.float64)
    linear = np.array(matrix, dtype=np.float64)
    hom = np.ones((len(points), 4), dtype=np.float64)
    hom[:, :3] = points
    return (hom @ linear.T)[:, :3]


def _lowpass_scalar(values: np.ndarray, offsets: np.ndarray, neighbors: np.ndarray, steps: int) -> np.ndarray:
    from .mesh import lowpass

    column = np.asarray(values, dtype=np.float64).reshape(-1, 1)
    return lowpass(column, offsets, neighbors, steps)[:, 0]


def _cap_warning(cutoff: float, mean_edge: float, which: str) -> dict | None:
    if cutoff <= 0.0 or mean_edge <= 0.0:
        return None
    raw = int(round((float(cutoff) / float(mean_edge)) ** 2))
    if raw <= 64:
        return None
    return {
        "code": "SMOOTH_CAPPED",
        "message": (
            f"{which} cutoff asked for more than 64 umbrella steps; the low-pass stopped at 64."
        ),
        "path": "cutoff_m",
    }


def _sample_scalar(positions: np.ndarray, triangles: np.ndarray, values: np.ndarray, points: np.ndarray) -> tuple[np.ndarray, int]:
    """Barycentric sample of ``values`` on the closest point of ``positions``."""
    count = int(points.shape[0])
    sampled = np.zeros(count, dtype=np.float64)
    if count == 0 or len(triangles) == 0:
        return sampled, count
    surface = Surface(
        positions=positions,
        triangles=triangles,
        polygons=np.zeros(len(triangles), dtype=np.int32),
        tree=None,
    )
    from mathutils.bvhtree import BVHTree

    surface.tree = BVHTree.FromPolygons(
        positions.tolist(),
        [tuple(int(vertex) for vertex in row) for row in triangles],
        all_triangles=True,
    )
    hits = _query(surface, points)
    corners = hits.corners
    weights = hits.barycentric
    mixed = (
        values[corners[:, 0]] * weights[:, 0]
        + values[corners[:, 1]] * weights[:, 1]
        + values[corners[:, 2]] * weights[:, 2]
    )
    miss = ~np.isfinite(hits.distance)
    mixed[miss] = 0.0
    return mixed, int(np.count_nonzero(miss))


def project_detail_positions(source, dest, cutoff_m: float) -> tuple[np.ndarray, dict, list]:
    """Move the source detail band onto ``dest``. Returns new dest positions, stats, warnings.

    The band is the sculpt low-pass. On the source, detail is the part of
    ``position - lowpass(cutoff_m)`` along the low-passed normal. That scalar
    is sampled onto ``dest`` by closest point on the low-passed source, then
    the dest low-pass of the scalar is removed so form does not travel.
    """
    from .mesh import _build_adjacency, from_object, lowpass, smooth_iterations
    from .ops import vertex_normals

    _require_faces(source, "source")
    _require_faces(dest, "object")
    src = from_object(source)
    dst = from_object(dest)
    placed = _apply_points(_relative_matrix(source, dest), src.positions)
    offsets, neighbors, lengths, _closed = _build_adjacency(placed, src.triangles)
    mean_edge = float(lengths.mean()) if len(lengths) else 0.0
    warnings = []
    for warning in (
        _cap_warning(cutoff_m, mean_edge, "source"),
        _cap_warning(cutoff_m, dst.mean_edge_m, "object"),
    ):
        if warning is not None:
            warnings.append(warning)
    src_steps = smooth_iterations(cutoff_m, mean_edge)
    dst_steps = smooth_iterations(cutoff_m, dst.mean_edge_m)
    form = lowpass(placed, offsets, neighbors, src_steps)
    detail = placed - form
    form_normals = vertex_normals(form, src.triangles)
    scalar = np.einsum("ij,ij->i", detail, form_normals)
    sampled, missed = _sample_scalar(form, src.triangles, scalar, dst.positions)
    if missed:
        warnings.append(
            {
                "code": "PROJECT_MISS",
                "message": (
                    f"{missed} vertices had no closest point on the source form and were left unmoved."
                ),
                "path": "source",
            }
        )
    band = sampled - _lowpass_scalar(sampled, dst.offsets, dst.neighbors, dst_steps)
    dest_normals = vertex_normals(dst.positions, dst.triangles)
    moved = dst.positions + dest_normals * band[:, None]
    stats = {
        "cutoff_m": float(cutoff_m),
        "steps": {"source": int(src_steps), "object": int(dst_steps)},
        "mean_edge_m": {"source": mean_edge, "object": float(dst.mean_edge_m)},
        "max_disp_m": float(np.max(np.linalg.norm(moved - dst.positions, axis=1))) if len(moved) else 0.0,
    }
    return moved, stats, warnings


def _uv_samples(mesh, uv_layer: str | None) -> np.ndarray:
    layers = mesh.uv_layers
    if layers is None or len(layers) == 0:
        _fail("The mesh has no UV layer for apply_displacement.", "uv_layer", {})
    if uv_layer is None:
        layer = layers.active or layers[0]
    else:
        if not isinstance(uv_layer, str) or not uv_layer:
            _fail("uv_layer must be a UV map name.", "uv_layer", {})
        layer = layers.get(uv_layer)
        if layer is None:
            _fail(
                f"UV layer {uv_layer!r} was not found.",
                "uv_layer",
                {"valid_keys": [item.name for item in layers]},
            )
    count = len(mesh.vertices)
    loops = len(mesh.loops)
    if loops < 1:
        _fail("The mesh has no loops to sample UVs from.", "uv_layer", {})
    uvs = np.empty((loops, 2), dtype=np.float64)
    layer.data.foreach_get("uv", uvs.ravel())
    verts = np.empty(loops, dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", verts)
    acc = np.zeros((count, 2), dtype=np.float64)
    np.add.at(acc, verts, uvs)
    totals = np.bincount(verts, minlength=count).astype(np.float64)
    missing = totals <= 0.0
    if np.any(missing):
        _fail("Every vertex needs a UV for apply_displacement.", "uv_layer", {"missing": int(np.count_nonzero(missing))})
    return acc / totals[:, None]


def _image_red(filepath: str) -> np.ndarray:
    import blinder

    if not isinstance(filepath, str) or not filepath:
        _fail("filepath must be a displacement image path.", "filepath", {})
    path = blinder.path.abspath(filepath) if hasattr(blinder, "path") else filepath
    try:
        image = blinder.data.images.load(path, check_existing=False)
    except Exception as exc:
        _fail(f"Could not load displacement image {filepath!r}.", "filepath", {"error": str(exc)})
    try:
        image.colorspace_settings.name = "Non-Color"
        image.colorspace_settings.is_data = True
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1:
            _fail("The displacement image has no pixels.", "filepath", {})
        buf = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buf)
    finally:
        blinder.data.images.remove(image)
    return buf.reshape(height, width, 4)[:, :, 0].astype(np.float64)


def _sample_image(pixels: np.ndarray, uvs: np.ndarray) -> np.ndarray:
    """Bilinear sample. Row 0 of ``pixels`` is UV v = 0, matching ``image.pixels``."""
    height, width = pixels.shape
    if width == 1 and height == 1:
        return np.full(len(uvs), float(pixels[0, 0]), dtype=np.float64)
    u = np.clip(uvs[:, 0], 0.0, 1.0)
    v = np.clip(uvs[:, 1], 0.0, 1.0)
    x = u * (width - 1)
    y = v * (height - 1)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.clip(x0 + 1, 0, width - 1)
    y1 = np.clip(y0 + 1, 0, height - 1)
    tx = (x - x0)[:, None]
    ty = (y - y0)[:, None]
    c00 = pixels[y0, x0][:, None]
    c10 = pixels[y0, x1][:, None]
    c01 = pixels[y1, x0][:, None]
    c11 = pixels[y1, x1][:, None]
    mixed = c00 * (1.0 - tx) * (1.0 - ty) + c10 * tx * (1.0 - ty) + c01 * (1.0 - tx) * ty + c11 * tx * ty
    return mixed[:, 0]


def apply_displacement_positions(obj, filepath: str, scale_m: float, midlevel: float, uv_layer: str | None) -> tuple[np.ndarray, dict]:
    """Move ``obj`` by the map, in metres, along vertex normals."""
    from .mesh import from_object
    from .ops import vertex_normals

    _require_faces(obj, "object")
    pixels = _image_red(filepath)
    uvs = _uv_samples(obj.data, uv_layer)
    samples = _sample_image(pixels, uvs)
    height = (samples - float(midlevel)) * float(scale_m)
    arrays = from_object(obj)
    normals = vertex_normals(arrays.positions, arrays.triangles)
    moved = arrays.positions + normals * height[:, None]
    stats = {
        "scale_m": float(scale_m),
        "midlevel": float(midlevel),
        "max_height_m": float(np.max(np.abs(height))) if len(height) else 0.0,
        "max_disp_m": float(np.max(np.linalg.norm(moved - arrays.positions, axis=1))) if len(moved) else 0.0,
    }
    return moved, stats


def _values(action: str, arguments: dict) -> dict:
    if action == "bake":
        source = arguments.get("source")
        if not isinstance(source, str) or not source:
            _fail("bake requires source, the high mesh name.", "source", {"required": ["source"]})
        output_dir = arguments.get("output_dir")
        if not isinstance(output_dir, str) or not output_dir.strip():
            _fail("bake requires output_dir.", "output_dir", {"required": ["output_dir"]})
        maps = arguments.get("maps")
        if maps is None:
            chosen = list(_MAP_NAMES)
        else:
            if not isinstance(maps, list) or not maps:
                _fail(
                    f"maps must list one or more of {list(_MAP_NAMES)}.",
                    "maps",
                    {"valid_keys": list(_MAP_NAMES)},
                )
            chosen = []
            for item in maps:
                if not isinstance(item, str) or item not in _MAP_NAMES:
                    _fail(
                        f"Unknown map {item!r}. Valid maps: {list(_MAP_NAMES)}.",
                        "maps",
                        {"valid_keys": list(_MAP_NAMES)},
                    )
                if item not in chosen:
                    chosen.append(item)
        convention = _given(arguments, "normal_convention", "OPENGL")
        if not isinstance(convention, str) or convention not in _NORMAL_CONVENTIONS:
            _fail(
                f"normal_convention must be one of {list(_NORMAL_CONVENTIONS)}.",
                "normal_convention",
                {"valid_keys": list(_NORMAL_CONVENTIONS)},
            )
        uv_layer = arguments.get("uv_layer")
        if uv_layer is not None and (not isinstance(uv_layer, str) or not uv_layer):
            _fail("uv_layer must be a UV map name.", "uv_layer", {})
        cage = arguments.get("cage_extrusion")
        return {
            "source": source,
            "output_dir": output_dir,
            "maps": chosen,
            "width": _integer(_given(arguments, "width", 128), "width", low=4),
            "height": _integer(_given(arguments, "height", 128), "height", low=4),
            "samples": _integer(_given(arguments, "samples", 16), "samples", low=1),
            "margin": _integer(_given(arguments, "margin", 8), "margin", low=0),
            "cage_extrusion": None if cage is None else _number(cage, "cage_extrusion", low=0.0, metres=True),
            "max_ray_distance": _number(_given(arguments, "max_ray_distance", 0.0), "max_ray_distance", low=0.0, metres=True),
            "uv_layer": uv_layer,
            "normal_convention": convention,
        }
    if action == "project_detail":
        source = arguments.get("source")
        if not isinstance(source, str) or not source:
            _fail("project_detail requires source, the high mesh name.", "source", {"required": ["source"]})
        if "cutoff_m" not in arguments or arguments.get("cutoff_m") is None:
            _fail("project_detail requires cutoff_m in metres.", "cutoff_m", {"required": ["cutoff_m"]})
        return {
            "source": source,
            "cutoff_m": _number(arguments["cutoff_m"], "cutoff_m", low=0.0, metres=True),
        }
    filepath = arguments.get("filepath")
    if not isinstance(filepath, str) or not filepath:
        _fail("apply_displacement requires filepath.", "filepath", {"required": ["filepath"]})
    uv_layer = arguments.get("uv_layer")
    if uv_layer is not None and (not isinstance(uv_layer, str) or not uv_layer):
        _fail("uv_layer must be a UV map name.", "uv_layer", {})
    return {
        "filepath": filepath,
        "scale_m": _number(_given(arguments, "scale_m", 1.0), "scale_m"),
        "midlevel": _number(_given(arguments, "midlevel", 0.0), "midlevel"),
        "uv_layer": uv_layer,
    }


def _failure(exc: Exception, request_id) -> dict:
    if isinstance(exc, InputError):
        payload = exc.as_dict()
        payload["request_id"] = request_id
        payload["committed"] = False
        return payload
    code = "INVALID_PARAM" if isinstance(exc, (ValueError, TypeError, KeyError, OSError)) else "BAKE_FAILED"
    return {
        "ok": False,
        "request_id": request_id,
        "committed": False,
        "error": {"code": code, "message": str(exc), "path": "action", "details": {}},
    }


def _ok(obj, action: str, request_id, committed: bool, warnings: list, extra: dict) -> dict:
    payload = {
        "ok": True,
        "request_id": request_id,
        "object": obj.name,
        "action": action,
        "committed": bool(committed),
        "epoch": read_epoch(obj.data),
        "warnings": warnings,
    }
    payload.update(extra)
    return payload


def transfer(
    object: str,
    action: str | None = None,
    source: str | None = None,
    maps: list | None = None,
    output_dir: str | None = None,
    width: int | None = None,
    height: int | None = None,
    samples: int | None = None,
    margin: int | None = None,
    cage_extrusion: float | None = None,
    max_ray_distance: float | None = None,
    uv_layer: str | None = None,
    normal_convention: str | None = None,
    cutoff_m: float | None = None,
    filepath: str | None = None,
    scale_m: float | None = None,
    midlevel: float | None = None,
    request_id: str | None = None,
    **extra,
):
    """Bake, project the detail band, or apply a displacement map. Lengths are metres."""
    try:
        if extra:
            unknown = sorted(extra)
            _fail(
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_ALL_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_ALL_KEYS), "unknown": unknown},
            )
        if request_id is not None and (not isinstance(request_id, str) or not request_id):
            _fail("request_id must be a non-empty string.", "request_id", {})
        if not isinstance(action, str) or action not in _ACTION_KEYS:
            _fail(
                "action must be bake, project_detail, or apply_displacement.",
                "action",
                {"valid": list(_ACTIONS), "valid_keys": list(_ACTIONS)},
            )
        arguments = {
            "object": object,
            "action": action,
            "source": source,
            "maps": maps,
            "output_dir": output_dir,
            "width": width,
            "height": height,
            "samples": samples,
            "margin": margin,
            "cage_extrusion": cage_extrusion,
            "max_ray_distance": max_ray_distance,
            "uv_layer": uv_layer,
            "normal_convention": normal_convention,
            "cutoff_m": cutoff_m,
            "filepath": filepath,
            "scale_m": scale_m,
            "midlevel": midlevel,
            "request_id": request_id,
        }
        provided = {key: value for key, value in arguments.items() if value is not None or key in ("object", "action")}
        _reject_foreign(action, provided)
        values = _values(action, arguments)
        obj = _lookup(object)
        if action == "bake":
            high = _lookup(values["source"], "source")
            low_raw = _float_coords(obj.data)
            high_raw = _float_coords(high.data)
            try:
                from .bake import bake_transfer_maps

                baked = bake_transfer_maps(obj, high, values["maps"], values["output_dir"], values)
            except Exception:
                _restore_coords(obj.data, low_raw)
                _restore_coords(high.data, high_raw)
                raise
            _restore_coords(obj.data, low_raw)
            _restore_coords(high.data, high_raw)
            return _ok(
                obj,
                action,
                request_id,
                False,
                [],
                {"source": high.name, "maps": baked["maps"], "cage": baked["cage"]},
            )
        if action == "project_detail":
            high = _lookup(values["source"], "source")
            original_f32 = _float_coords(obj.data).reshape(-1, 3)
            moved, stats, warnings = project_detail_positions(high, obj, values["cutoff_m"])
            committed = _write_moved(obj.data, original_f32, _as_float64(original_f32), moved)
            return _ok(obj, action, request_id, committed, warnings, {"source": high.name, "detail": stats})
        original_f32 = _float_coords(obj.data).reshape(-1, 3)
        moved, stats = apply_displacement_positions(
            obj,
            values["filepath"],
            values["scale_m"],
            values["midlevel"],
            values["uv_layer"],
        )
        committed = _write_moved(obj.data, original_f32, _as_float64(original_f32), moved)
        return _ok(obj, action, request_id, committed, [], {"displacement": stats})
    except Exception as exc:
        return _failure(exc, request_id)


def _as_float64(raw: np.ndarray) -> np.ndarray:
    return np.asarray(raw, dtype=np.float64)
