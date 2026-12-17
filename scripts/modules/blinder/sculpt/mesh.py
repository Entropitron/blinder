# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh arrays for sculpt measurements.

Positions are the mesh's local coordinates (object space), not world space.
N-gons are triangulated by a fan from the first loop vertex. That fan is what
area, volume, and edge adjacency use.

Volume is the signed tetrahedron sum ``(1/6) * sum(dot(a, cross(b, c)))``.
A triangle surface is closed when every undirected edge is shared by exactly
two triangles.

Band-energy smoothing is an iterated uniform umbrella. One step replaces each
vertex with the average of its edge neighbours (lambda 1). Neighbours of the
same degree are averaged together, and a mesh of at least 8192 vertices uses
up to 4 threads. The sum order is the CSR order, the same order as one
``add.at`` scatter. The diffusion
length of ``n`` steps is about ``sqrt(n) * mean_edge_m``, so

    n(cutoff) = min(MAX_SMOOTH_STEPS, round((cutoff_m / mean_edge_m) ** 2))

``n`` is 0 when ``cutoff_m`` or ``mean_edge_m`` is 0, and the low-pass is then
the original positions. A band ``[a, b]`` is ``lowpass(b) - lowpass(a)``.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

MAX_SMOOTH_STEPS = 64
# Host rule: Blinder-side CPU work stays at 4 threads unless a caller opts out.
_UMBRELLA_THREADS = 4
_UMBRELLA_THREAD_MIN_VERTS = 8192


@dataclass
class MeshArrays:
    positions: np.ndarray
    triangles: np.ndarray
    offsets: np.ndarray
    neighbors: np.ndarray
    edge_lengths: np.ndarray
    closed: bool
    mean_edge_m: float
    bbox_min: np.ndarray
    bbox_max: np.ndarray
    diagonal_m: float
    _adj: list | None = None

    @property
    def vertex_count(self) -> int:
        return int(self.positions.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])

    def adjacency(self) -> list[list[tuple[int, float]]]:
        if self._adj is None:
            lists: list[list[tuple[int, float]]] = [[] for _ in range(self.vertex_count)]
            counts = np.diff(self.offsets)
            for index, (vertex, count) in enumerate(zip(range(self.vertex_count), counts.tolist())):
                start = int(self.offsets[index])
                stop = start + int(count)
                nbrs = self.neighbors[start:stop]
                lens = self.edge_lengths[start:stop]
                lists[vertex] = list(zip(nbrs.tolist(), lens.tolist()))
            self._adj = lists
        return self._adj


def smooth_iterations(cutoff_m: float, mean_edge_m: float) -> int:
    """Umbrella steps whose diffusion length matches ``cutoff_m``."""
    if cutoff_m <= 0.0 or mean_edge_m <= 0.0:
        return 0
    steps = int(round((float(cutoff_m) / float(mean_edge_m)) ** 2))
    if steps < 0:
        return 0
    return min(MAX_SMOOTH_STEPS, steps)


def fan_triangles(loop_starts: np.ndarray, loop_totals: np.ndarray, loop_verts: np.ndarray) -> np.ndarray:
    """Fan-triangulate polygon loops from each polygon's first vertex."""
    triangles: list[tuple[int, int, int]] = []
    for start, total in zip(loop_starts.tolist(), loop_totals.tolist()):
        count = int(total)
        if count < 3:
            continue
        origin = int(start)
        base = int(loop_verts[origin])
        for offset in range(1, count - 1):
            triangles.append(
                (base, int(loop_verts[origin + offset]), int(loop_verts[origin + offset + 1]))
            )
    if not triangles:
        return np.zeros((0, 3), dtype=np.int32)
    return np.asarray(triangles, dtype=np.int32)


def _edge_keys(triangles: np.ndarray) -> np.ndarray:
    if len(triangles) == 0:
        return np.zeros((0,), dtype=np.int64)
    first = np.minimum(triangles[:, [0, 1, 2]], triangles[:, [1, 2, 0]]).astype(np.int64)
    second = np.maximum(triangles[:, [0, 1, 2]], triangles[:, [1, 2, 0]]).astype(np.int64)
    return (first.ravel() << 32) | second.ravel()


def _build_adjacency(positions: np.ndarray, triangles: np.ndarray):
    empty_neighbors = np.zeros((0,), dtype=np.int32)
    empty_lengths = np.zeros((0,), dtype=np.float64)
    vertex_count = int(positions.shape[0])
    offsets = np.zeros((vertex_count + 1,), dtype=np.int32)
    if len(triangles) == 0:
        return offsets, empty_neighbors, empty_lengths, False
    keys = _edge_keys(triangles)
    unique, counts = np.unique(keys, return_counts=True)
    closed = bool(unique.size and np.all(counts == 2))
    low = (unique >> 32).astype(np.int32)
    high = (unique & np.int64(0xFFFFFFFF)).astype(np.int32)
    keep = low != high
    low = low[keep]
    high = high[keep]
    src = np.concatenate([low, high])
    dst = np.concatenate([high, low])
    order = np.argsort(src, kind="mergesort")
    src = src[order]
    dst = dst[order].astype(np.int32, copy=False)
    degree = np.bincount(src, minlength=vertex_count)
    offsets[1:] = np.cumsum(degree, dtype=np.int32)
    lengths = np.linalg.norm(positions[dst] - positions[src], axis=1)
    return offsets, dst, lengths.astype(np.float64, copy=False), closed


def signed_volume(positions: np.ndarray, triangles: np.ndarray) -> float:
    if len(triangles) == 0:
        return 0.0
    a = positions[triangles[:, 0]]
    b = positions[triangles[:, 1]]
    c = positions[triangles[:, 2]]
    return float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6.0)


def surface_area(positions: np.ndarray, triangles: np.ndarray) -> float:
    if len(triangles) == 0:
        return 0.0
    a = positions[triangles[:, 0]]
    b = positions[triangles[:, 1]]
    c = positions[triangles[:, 2]]
    return float(0.5 * np.sum(np.linalg.norm(np.cross(b - a, c - a), axis=1)))


def patch_is_closed(triangles: np.ndarray) -> bool:
    if len(triangles) == 0:
        return False
    keys = _edge_keys(triangles)
    _, counts = np.unique(keys, return_counts=True)
    return bool(counts.size and np.all(counts == 2))


def triangles_inside(triangles: np.ndarray, weights: np.ndarray, threshold: float = 0.5) -> np.ndarray:
    if len(triangles) == 0:
        return triangles
    inside = weights >= threshold
    keep = inside[triangles].all(axis=1)
    return triangles[keep]


def bbox_of(positions: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    if len(positions) == 0:
        zeros = np.zeros((3,), dtype=np.float64)
        return zeros, zeros.copy(), 0.0
    low = positions.min(axis=0)
    high = positions.max(axis=0)
    return low, high, float(np.linalg.norm(high - low))


def mean_edge_length(positions: np.ndarray, triangles: np.ndarray, mask: np.ndarray | None = None) -> float:
    if len(triangles) == 0:
        return 0.0
    if mask is None:
        ends = triangles
    else:
        chosen = mask[triangles].all(axis=1)
        ends = triangles[chosen]
        if len(ends) == 0:
            return 0.0
    keys = _edge_keys(ends)
    unique = np.unique(keys)
    low = (unique >> 32).astype(np.int32)
    high = (unique & np.int64(0xFFFFFFFF)).astype(np.int32)
    keep = low != high
    if not np.any(keep):
        return 0.0
    lengths = np.linalg.norm(positions[high[keep]] - positions[low[keep]], axis=1)
    return float(lengths.mean())


@dataclass
class _UmbrellaPlan:
    """Vertices grouped by degree, each with a dense neighbor index in CSR order."""

    groups: list[tuple[np.ndarray, np.ndarray]]
    threads: int


def _umbrella_threads(vertex_count: int) -> int:
    if vertex_count < _UMBRELLA_THREAD_MIN_VERTS:
        return 1
    cpus = os.cpu_count() or 1
    return max(1, min(_UMBRELLA_THREADS, int(cpus)))


def _umbrella_plan(offsets: np.ndarray, neighbors: np.ndarray, vertex_count: int) -> _UmbrellaPlan:
    """One plan is reused for every umbrella step of a low-pass."""
    counts = np.diff(offsets)
    groups: list[tuple[np.ndarray, np.ndarray]] = []
    if len(neighbors) and vertex_count:
        for degree in np.unique(counts):
            degree_i = int(degree)
            if degree_i <= 0:
                continue
            verts = np.flatnonzero(counts == degree_i).astype(np.int32, copy=False)
            starts = offsets[verts]
            columns = np.arange(degree_i, dtype=np.int32)
            index = np.ascontiguousarray(neighbors[starts[:, None] + columns[None, :]])
            groups.append((verts, index))
    return _UmbrellaPlan(groups, _umbrella_threads(vertex_count))


def _umbrella_apply(positions: np.ndarray, plan: _UmbrellaPlan) -> np.ndarray:
    """Average each vertex's neighbors. Column order matches the CSR, so the sum matches add.at."""
    out = np.array(positions, copy=True)
    if not plan.groups:
        return out
    jobs: list[tuple[np.ndarray, np.ndarray]] = []
    if plan.threads <= 1:
        jobs = plan.groups
    else:
        for verts, index in plan.groups:
            parts = min(plan.threads, max(1, len(verts) // 4096))
            cuts = np.linspace(0, len(verts), parts + 1, dtype=int)
            for start, stop in zip(cuts[:-1], cuts[1:]):
                if start < stop:
                    jobs.append((verts[start:stop], index[start:stop]))
    if len(jobs) <= 1:
        for verts, index in jobs:
            out[verts] = positions[index].mean(axis=1)
        return out

    def _mean(job: tuple[np.ndarray, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        verts, index = job
        return verts, positions[index].mean(axis=1)

    with ThreadPoolExecutor(max_workers=min(plan.threads, len(jobs))) as pool:
        for verts, mean in pool.map(_mean, jobs):
            out[verts] = mean
    return out


def umbrella_once(positions: np.ndarray, offsets: np.ndarray, neighbors: np.ndarray) -> np.ndarray:
    plan = _umbrella_plan(offsets, neighbors, int(positions.shape[0]))
    return _umbrella_apply(positions, plan)


def lowpass(positions: np.ndarray, offsets: np.ndarray, neighbors: np.ndarray, steps: int) -> np.ndarray:
    current = np.array(positions, dtype=np.float64, copy=True)
    count = max(0, int(steps))
    if count == 0:
        return current
    plan = _umbrella_plan(offsets, neighbors, int(current.shape[0]))
    for _ in range(count):
        current = _umbrella_apply(current, plan)
    return current


def lowpass_many(
    positions: np.ndarray, offsets: np.ndarray, neighbors: np.ndarray, steps: set[int]
) -> dict[int, np.ndarray]:
    """Evaluate several umbrella depths, reusing the shorter smooths."""
    wanted = {max(0, min(MAX_SMOOTH_STEPS, int(step))) for step in steps}
    current = np.array(positions, dtype=np.float64, copy=True)
    done = 0
    out: dict[int, np.ndarray] = {}
    if 0 in wanted:
        out[0] = current.copy()
    pending = sorted(step for step in wanted if step > 0)
    if not pending:
        return out
    plan = _umbrella_plan(offsets, neighbors, int(current.shape[0]))
    for target in pending:
        while done < target:
            current = _umbrella_apply(current, plan)
            done += 1
        out[target] = current.copy()
    return out


def masked_rms(delta: np.ndarray, mask: np.ndarray) -> float:
    chosen = delta[mask]
    if len(chosen) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.sum(chosen * chosen, axis=1))))


def from_object(obj) -> MeshArrays:
    """Read one mesh object. Does not write positions."""
    mesh = obj.data
    count = len(mesh.vertices)
    positions = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", positions.ravel())
    face_count = len(mesh.polygons)
    if face_count:
        starts = np.empty(face_count, dtype=np.int32)
        totals = np.empty(face_count, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", starts)
        mesh.polygons.foreach_get("loop_total", totals)
        loops = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loops)
        triangles = fan_triangles(starts, totals, loops)
    else:
        triangles = np.zeros((0, 3), dtype=np.int32)
    offsets, neighbors, lengths, closed = _build_adjacency(positions, triangles)
    low, high, diagonal = bbox_of(positions)
    if len(lengths):
        # Each undirected edge is stored twice in the directed CSR.
        mean_edge = float(lengths.mean())
    else:
        mean_edge = 0.0
    return MeshArrays(
        positions=positions,
        triangles=triangles,
        offsets=offsets,
        neighbors=neighbors,
        edge_lengths=lengths,
        closed=closed and len(triangles) > 0,
        mean_edge_m=mean_edge,
        bbox_min=low,
        bbox_max=high,
        diagonal_m=diagonal,
    )
