# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Distance weights, a small geodesic voxel solve, and linear blend skinning.

The voxel grid stays at or below 16 cells on its longest axis. Larger meshes
keep the distance weights from ``blinder_rig`` ``bind_skinned``.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any

import numpy as np


MAX_AXIS = 16
MAX_VERTS = 20000
MAX_EDGES = 60000


def linear_blend_skin(
    points: np.ndarray,
    bone_index: np.ndarray,
    bone_weight: np.ndarray,
    rest_mats: np.ndarray,
    pose_mats: np.ndarray,
) -> np.ndarray:
    """Pose ``points`` (N, 3) with up to K influences.

    ``bone_index`` and ``bone_weight`` are (N, K). ``rest_mats`` and ``pose_mats``
    are (B, 4, 4) armature-space bone matrices. The result is armature space.
    """
    coords = np.asarray(points, dtype=np.float64)
    index = np.asarray(bone_index, dtype=np.int32)
    weight = np.asarray(bone_weight, dtype=np.float64)
    rest = np.asarray(rest_mats, dtype=np.float64)
    pose = np.asarray(pose_mats, dtype=np.float64)
    if coords.ndim != 2 or coords.shape[1] != 3:
        raise ValueError("points must be (N, 3)")
    if index.shape != weight.shape or index.ndim != 2:
        raise ValueError("bone_index and bone_weight must be (N, K)")
    if len(index) != len(coords):
        raise ValueError("influence rows must match the vertex count")
    skin = pose @ np.linalg.inv(rest)
    blend = np.zeros((len(coords), 4, 4), dtype=np.float64)
    for slot in range(index.shape[1]):
        blend += weight[:, slot, None, None] * skin[index[:, slot]]
    homo = np.concatenate([coords, np.ones((len(coords), 1), dtype=np.float64)], axis=1)
    posed = np.einsum("nij,nj->ni", blend, homo)
    return posed[:, :3]


def rows_to_locks(rows: list[dict[str, float]], max_influences: int) -> list[dict[str, Any]] | None:
    """Group vertices that share a weight map into ``bind_skinned`` weight locks.

    Returns None when a row cannot be made to sum to 1 inside the influence cap.
    """
    grouped: dict[tuple[tuple[str, float], ...], list[int]] = {}
    for index, row in enumerate(rows):
        locked = _exact_weights(row, max_influences)
        if locked is None:
            return None
        key = tuple(sorted(locked.items()))
        grouped.setdefault(key, []).append(index)
    if not grouped:
        return None
    locks = []
    for key, vertices in grouped.items():
        locks.append({
            "vertices": [int(index) for index in vertices],
            "weights": {name: float(weight) for name, weight in key},
        })
    return locks


def plan_rows(
    points: np.ndarray,
    edges: list[tuple[int, int]] | None,
    bones: list[dict[str, Any]],
    *,
    method: str,
    max_influences: int,
    min_weight: float,
    max_cells: int,
) -> tuple[list[dict[str, float]] | None, str]:
    """Return per-vertex weights and the method that produced them.

    ``geodesic_voxel`` uses surface voxels when the grid is small enough and
    otherwise returns None so the caller keeps distance weights.
    """
    coords = np.asarray(points, dtype=np.float64)
    if method == "geodesic_voxel":
        geodesic = _geodesic_matrix(coords, edges, bones, max_cells)
        if geodesic is None:
            return None, "proximity"
        return _matrix_to_rows(geodesic, [bone["name"] for bone in bones], max_influences, min_weight), "geodesic_voxel"
    distances = _euclidean_matrix(coords, bones)
    sigma = _sigma(bones)
    weights = np.exp(-(distances ** 2) / (2.0 * sigma * sigma))
    return _matrix_to_rows(weights, [bone["name"] for bone in bones], max_influences, min_weight), "proximity"


def symmetrize_rows(
    points: np.ndarray,
    rows: list[dict[str, float]],
    mirror: dict[str, str],
    axis: int,
    center: float,
) -> list[dict[str, float]]:
    """Average each vertex with the bone-mirrored weights of its reflected twin."""
    coords = np.asarray(points, dtype=np.float64)
    if len(rows) != len(coords) or not mirror:
        return rows
    reflected = np.array(coords, copy=True)
    reflected[:, axis] = (2.0 * center) - reflected[:, axis]
    twins = []
    for point in reflected:
        twins.append(int(np.argmin(np.linalg.norm(coords - point, axis=1))))
    merged: list[dict[str, float]] = []
    for index, row in enumerate(rows):
        other = rows[twins[index]]
        acc: dict[str, float] = {}
        for name, weight in row.items():
            acc[name] = acc.get(name, 0.0) + 0.5 * float(weight)
        for name, weight in other.items():
            mirrored = mirror.get(name, name)
            acc[mirrored] = acc.get(mirrored, 0.0) + 0.5 * float(weight)
        positive = {name: weight for name, weight in acc.items() if weight > 1e-8}
        total = math.fsum(positive.values())
        if total <= 0.0:
            merged.append(dict(row))
            continue
        merged.append({name: weight / total for name, weight in positive.items()})
    return merged


def _exact_weights(row: dict[str, float], max_influences: int) -> dict[str, float] | None:
    items = [(str(name), float(weight)) for name, weight in row.items() if float(weight) > 0.0 and math.isfinite(float(weight))]
    if not items:
        return None
    items.sort(key=lambda item: (-item[1], item[0]))
    items = items[:max_influences]
    total = math.fsum(weight for _, weight in items)
    if total <= 0.0:
        return None
    names = [name for name, _ in items]
    values = [weight / total for _, weight in items]
    quantized = [round(value, 6) for value in values]
    if not any(value > 0.0 for value in quantized):
        quantized[0] = 1.0
    paired = [(name, value) for name, value in zip(names, quantized) if value > 0.0]
    drift = 1.0 - math.fsum(value for _, value in paired)
    best = max(range(len(paired)), key=lambda index: paired[index][1])
    name, value = paired[best]
    value = value + drift
    if not (0.0 < value <= 1.0):
        paired = [(item_name, item_value) for item_name, item_value in zip(names, values)]
        drift = 1.0 - math.fsum(item_value for _, item_value in paired)
        best = max(range(len(paired)), key=lambda index: paired[index][1])
        name, value = paired[best]
        value = value + drift
    paired[best] = (name, value)
    locked = {item_name: float(item_value) for item_name, item_value in paired}
    if any(type(item) is not float or not (0.0 < item <= 1.0) for item in locked.values()):
        return None
    if abs(math.fsum(locked.values()) - 1.0) > 1e-6:
        return None
    if not 1 <= len(locked) <= max_influences:
        return None
    return locked


def _matrix_to_rows(
    matrix: np.ndarray,
    names: list[str],
    max_influences: int,
    min_weight: float,
) -> list[dict[str, float]]:
    rows: list[dict[str, float]] = []
    for values in np.asarray(matrix, dtype=np.float64):
        order = np.argsort(-values, kind="stable")
        chosen: list[tuple[str, float]] = []
        for slot in order[:max_influences]:
            weight = float(values[int(slot)])
            if weight >= min_weight and math.isfinite(weight):
                chosen.append((names[int(slot)], weight))
        if not chosen:
            slot = int(order[0])
            chosen = [(names[slot], 1.0)]
        total = math.fsum(weight for _, weight in chosen)
        rows.append({name: weight / total for name, weight in chosen})
    return rows


def _sigma(bones: list[dict[str, Any]]) -> float:
    lengths = []
    for bone in bones:
        head = np.asarray(bone["head"], dtype=np.float64)
        tail = np.asarray(bone["tail"], dtype=np.float64)
        lengths.append(float(np.linalg.norm(tail - head)))
    mean = float(np.mean(lengths)) if lengths else 1.0
    return max(mean * 0.35, 1e-4)


def _euclidean_matrix(points: np.ndarray, bones: list[dict[str, Any]]) -> np.ndarray:
    columns = []
    for bone in bones:
        columns.append(_segment_distance(points, np.asarray(bone["head"], dtype=np.float64), np.asarray(bone["tail"], dtype=np.float64)))
    return np.stack(columns, axis=1)


def _segment_distance(points: np.ndarray, head: np.ndarray, tail: np.ndarray) -> np.ndarray:
    span = tail - head
    length = float(np.linalg.norm(span))
    if length < 1e-8:
        return np.linalg.norm(points - head, axis=1)
    direction = span / length
    delta = points - head
    along = np.clip(delta @ direction, 0.0, length)
    nearest = head + along[:, None] * direction
    return np.linalg.norm(points - nearest, axis=1)


def _geodesic_matrix(
    points: np.ndarray,
    edges: list[tuple[int, int]] | None,
    bones: list[dict[str, Any]],
    max_cells: int,
) -> np.ndarray | None:
    if points.ndim != 2 or points.shape[1] != 3 or len(points) == 0 or len(points) > MAX_VERTS:
        return None
    if not np.isfinite(points).all() or not bones:
        return None
    edge_list = list(edges or [])
    if len(edge_list) > MAX_EDGES:
        return None
    lo = points.min(axis=0)
    hi = points.max(axis=0)
    extent = np.maximum(hi - lo, 1e-8)
    grid = _grid(extent, max_cells)
    if grid is None:
        return None
    pitch, dims = grid
    occupied = _occupied(points, edge_list, lo, pitch, dims)
    if len(occupied) < 1:
        return None
    occ = sorted(occupied)
    index = {key: slot for slot, key in enumerate(occ)}
    neighbors = _neighbors(occ, index)
    centers = lo + (np.asarray(occ, dtype=np.float64) + 0.5) * pitch
    vert_ijk = _ijk(points, lo, pitch, dims)
    vert_ids = np.array([index[tuple(int(v) for v in ijk)] for ijk in vert_ijk], dtype=np.int32)
    distances = np.full((len(bones), len(occ)), np.inf, dtype=np.float64)
    for bone_index, bone in enumerate(bones):
        head = np.asarray(bone["head"], dtype=np.float64)
        tail = np.asarray(bone["tail"], dtype=np.float64)
        seed = int(np.argmin(_segment_distance(centers, head, tail)))
        _bfs(seed, neighbors, distances[bone_index], pitch)
    vert_dist = distances[:, vert_ids].T
    sigma = max(_sigma(bones), pitch * 2.0)
    weights = np.exp(-vert_dist / sigma)
    weights[~np.isfinite(vert_dist)] = 0.0
    empty = weights.sum(axis=1) <= 1e-12
    if np.any(empty):
        nearest = np.argmin(_euclidean_matrix(points, bones), axis=1)
        for vertex in np.nonzero(empty)[0]:
            weights[int(vertex), :] = 0.0
            weights[int(vertex), int(nearest[int(vertex)])] = 1.0
    return weights


def _grid(extent: np.ndarray, max_cells: int) -> tuple[float, np.ndarray] | None:
    axis = MAX_AXIS
    cap = max(1, int(max_cells))
    while axis >= 4:
        pitch = float(np.max(extent) / axis)
        dims = np.maximum(1, np.ceil(extent / pitch - 1e-9).astype(int))
        dims = np.minimum(dims, axis)
        cells = int(np.prod(dims.astype(np.int64)))
        if cells <= cap:
            return pitch, dims
        axis //= 2
    return None


def _ijk(points: np.ndarray, lo: np.ndarray, pitch: float, dims: np.ndarray) -> np.ndarray:
    raw = np.floor((points - lo) / pitch).astype(int)
    return np.clip(raw, 0, dims - 1)


def _occupied(
    points: np.ndarray,
    edges: list[tuple[int, int]],
    lo: np.ndarray,
    pitch: float,
    dims: np.ndarray,
) -> set[tuple[int, int, int]]:
    occupied = {tuple(int(v) for v in ijk) for ijk in _ijk(points, lo, pitch, dims)}
    for a, b in edges:
        if a < 0 or b < 0 or a >= len(points) or b >= len(points):
            continue
        start = points[a]
        stop = points[b]
        steps = int(np.linalg.norm(stop - start) / max(pitch * 0.5, 1e-8)) + 1
        steps = min(steps, 64)
        for step in range(steps + 1):
            mix = step / max(steps, 1)
            sample = start * (1.0 - mix) + stop * mix
            key = tuple(int(v) for v in _ijk(sample[None, :], lo, pitch, dims)[0])
            occupied.add(key)
    return occupied


def _neighbors(
    occ: list[tuple[int, int, int]],
    index: dict[tuple[int, int, int], int],
) -> list[list[int]]:
    neighbors: list[list[int]] = []
    for x, y, z in occ:
        found = []
        for step in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            slot = index.get((x + step[0], y + step[1], z + step[2]))
            if slot is not None:
                found.append(slot)
        neighbors.append(found)
    return neighbors


def _bfs(seed: int, neighbors: list[list[int]], dist: np.ndarray, pitch: float) -> None:
    seen = np.full(len(neighbors), -1, dtype=np.int32)
    queue: deque[int] = deque([seed])
    seen[seed] = 0
    dist[seed] = 0.0
    while queue:
        current = queue.popleft()
        step = int(seen[current]) + 1
        for other in neighbors[current]:
            if seen[other] >= 0:
                continue
            seen[other] = step
            dist[other] = step * pitch
            queue.append(other)


def _self_check() -> None:
    rest = np.eye(4, dtype=np.float64)[None, :, :]
    pose = np.eye(4, dtype=np.float64)
    pose[:3, :3] = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    posed = linear_blend_skin(
        np.array([[1.0, 0.0, 0.0]]),
        np.array([[0]]),
        np.array([[1.0]]),
        rest,
        pose[None, :, :],
    )
    if np.linalg.norm(posed[0] - np.array([0.0, 1.0, 0.0])) > 1e-9:
        raise SystemExit(f"z rotation {posed}")
    identity = linear_blend_skin(
        np.array([[2.0, 0.0, 0.0], [0.0, 3.0, 0.0]]),
        np.array([[0, 0], [0, 0]]),
        np.array([[1.0, 0.0], [0.5, 0.5]]),
        np.stack([np.eye(4), np.eye(4)]),
        np.stack([np.eye(4), np.eye(4)]),
    )
    if np.max(np.abs(identity - np.array([[2.0, 0.0, 0.0], [0.0, 3.0, 0.0]]))) > 1e-9:
        raise SystemExit(f"rest identity {identity}")

    rows = [{"a": 0.2, "b": 0.2, "c": 0.2, "d": 0.2, "e": 0.55}, {"b": 1.0}]
    locks = rows_to_locks(rows, 4)
    if locks is None:
        raise SystemExit("locks failed")
    seen: set[int] = set()
    for lock in locks:
        assert set(lock) == {"vertices", "weights"}
        for index in lock["vertices"]:
            assert type(index) is int and index not in seen
            seen.add(index)
        assert abs(math.fsum(lock["weights"].values()) - 1.0) <= 1e-6
        assert len(lock["weights"]) <= 4
        for weight in lock["weights"].values():
            assert type(weight) is float and 0.0 < weight <= 1.0
    if seen != {0, 1}:
        raise SystemExit(seen)

    cluster_a = np.array([[0.0, 0.0, z] for z in np.linspace(-0.02, 0.02, 8)])
    cluster_b = np.array([[0.0, 0.0, z] for z in np.linspace(0.38, 0.42, 8)])
    points = np.vstack([cluster_a, cluster_b])
    edges = [(i, i + 1) for i in range(7)] + [(i, i + 1) for i in range(8, 15)]
    bones = [
        {"name": "leg_a", "head": [0.0, 0.0, -0.04], "tail": [0.0, 0.0, 0.04]},
        {"name": "leg_b", "head": [0.0, 0.0, 0.36], "tail": [0.0, 0.0, 0.44]},
    ]
    solved, method = plan_rows(points, edges, bones, method="geodesic_voxel", max_influences=4, min_weight=0.01, max_cells=4096)
    if solved is None or method != "geodesic_voxel":
        raise SystemExit(f"geodesic did not run: {method}")
    if solved[0].get("leg_a", 0.0) < 0.8 or solved[-1].get("leg_b", 0.0) < 0.8:
        raise SystemExit(f"leak {solved[0]} {solved[-1]}")
    mirrored = symmetrize_rows(
        np.array([[-0.2, 0.0, 0.0], [0.2, 0.0, 0.0]]),
        [{"left": 1.0}, {"right": 1.0}],
        {"left": "right", "right": "left"},
        0,
        0.0,
    )
    if abs(mirrored[0].get("left", 0.0) - 1.0) > 1e-8 or abs(mirrored[1].get("right", 0.0) - 1.0) > 1e-8:
        raise SystemExit(f"mirror {mirrored}")
    print("weights ok")


if __name__ == "__main__":
    _self_check()
