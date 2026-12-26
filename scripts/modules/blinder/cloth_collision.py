# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Python cloth contact: spatial-hash self-collision, group stiffness, garment pairs.

These helpers run on the NumPy XPBD path. They stay optional so the default
drape keeps its previous contacts.
"""

from __future__ import annotations

from typing import Any

import numpy as np


def group_weights(obj: Any, name: str) -> np.ndarray:
    """Per-vertex weights for ``name``, zeros when the group is missing."""
    count = len(obj.data.vertices)
    weights = np.zeros(count, dtype=np.float64)
    group = obj.vertex_groups.get(name)
    if group is None:
        return weights
    index = group.index
    for vert in obj.data.vertices:
        for item in vert.groups:
            if item.group == index:
                weights[vert.index] = float(item.weight)
                break
    return weights


def apply_group_stiffness(
    compliance: np.ndarray | float,
    edges_i: np.ndarray,
    edges_j: np.ndarray,
    weights: np.ndarray,
    scale: float,
) -> np.ndarray:
    """Raise compliance on edges whose vertices sit in a soft group.

    ``scale`` above 1 softens the group. A vertex weight of 1 with scale 4
    multiplies that edge compliance by 4.
    """
    base = np.full(len(edges_i), float(compliance), dtype=np.float64) if np.isscalar(compliance) else np.asarray(
        compliance, dtype=np.float64
    )
    if scale == 1.0 or len(edges_i) == 0:
        return base
    mix = 0.5 * (weights[edges_i] + weights[edges_j])
    return base * (1.0 + (float(scale) - 1.0) * mix)


def neighbor_pairs(mesh: Any) -> set[tuple[int, int]]:
    pairs: set[tuple[int, int]] = set()
    for edge in mesh.edges:
        a, b = int(edge.vertices[0]), int(edge.vertices[1])
        pairs.add((a, b) if a < b else (b, a))
    return pairs


def self_collide(
    x: np.ndarray,
    inv: np.ndarray,
    *,
    radius: float,
    neighbors: set[tuple[int, int]] | None = None,
) -> int:
    """Push non-neighbor vertices apart when they sit closer than ``2 * radius``.

    Returns the number of pairs that were separated.
    """
    if radius <= 0.0 or len(x) == 0:
        return 0
    cell = max(float(radius) * 2.0, 1e-6)
    buckets: dict[tuple[int, int, int], list[int]] = {}
    keys = np.floor(x / cell).astype(np.int32)
    for index, key in enumerate(keys):
        buckets.setdefault((int(key[0]), int(key[1]), int(key[2])), []).append(index)
    skip = neighbors or set()
    hits = 0
    min_dist = float(radius) * 2.0
    offsets = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)]
    for index, point in enumerate(x):
        if inv[index] <= 0.0:
            continue
        cx, cy, cz = (int(keys[index, 0]), int(keys[index, 1]), int(keys[index, 2]))
        for dx, dy, dz in offsets:
            for other in buckets.get((cx + dx, cy + dy, cz + dz), ()):
                if other <= index:
                    continue
                pair = (index, other) if index < other else (other, index)
                if pair in skip:
                    continue
                delta = x[other] - point
                dist = float(np.linalg.norm(delta))
                if dist >= min_dist or dist < 1e-10:
                    continue
                wi = float(inv[index])
                wj = float(inv[other])
                weight = wi + wj
                if weight <= 0.0:
                    continue
                push = (min_dist - dist) / dist
                x[index] -= delta * (wi / weight) * push
                x[other] += delta * (wj / weight) * push
                hits += 1
    return hits


def collide_meshes(
    x: np.ndarray,
    inv: np.ndarray,
    other: np.ndarray,
    *,
    radius: float,
) -> int:
    """Push cloth vertices out of another garment point cloud."""
    if radius <= 0.0 or len(x) == 0 or len(other) == 0:
        return 0
    cell = max(float(radius) * 2.0, 1e-6)
    buckets: dict[tuple[int, int, int], list[int]] = {}
    keys = np.floor(other / cell).astype(np.int32)
    for index, key in enumerate(keys):
        buckets.setdefault((int(key[0]), int(key[1]), int(key[2])), []).append(index)
    hits = 0
    min_dist = float(radius) * 2.0
    cloth_keys = np.floor(x / cell).astype(np.int32)
    offsets = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)]
    for index, point in enumerate(x):
        if inv[index] <= 0.0:
            continue
        cx, cy, cz = (int(cloth_keys[index, 0]), int(cloth_keys[index, 1]), int(cloth_keys[index, 2]))
        nearest = None
        nearest_dist = min_dist
        for dx, dy, dz in offsets:
            for other_i in buckets.get((cx + dx, cy + dy, cz + dz), ()):
                delta = point - other[other_i]
                dist = float(np.linalg.norm(delta))
                if dist < nearest_dist:
                    nearest = delta
                    nearest_dist = dist
        if nearest is None or nearest_dist < 1e-10:
            continue
        push = (min_dist - nearest_dist) / nearest_dist
        x[index] += nearest * push
        hits += 1
    return hits
