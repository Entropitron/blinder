#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""detail_smooth's umbrella matches a scatter average, including the threaded path.

Usage:
    python3 tests/blinder/umbrella_speed_test.py
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np


def _load_mesh():
    path = Path(__file__).resolve().parents[2] / "scripts" / "modules" / "blinder" / "sculpt" / "mesh.py"
    spec = importlib.util.spec_from_file_location("sculpt_mesh_speed", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _reference(positions: np.ndarray, offsets: np.ndarray, neighbors: np.ndarray) -> np.ndarray:
    counts = np.diff(offsets)
    summed = np.zeros_like(positions)
    if len(neighbors):
        src = np.repeat(np.arange(positions.shape[0], dtype=np.int32), counts)
        np.add.at(summed, src, positions[neighbors])
    out = positions.copy()
    mask = counts > 0
    out[mask] = summed[mask] / counts[mask, None]
    return out


def _graph(vertex_count: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    counts = rng.integers(0, 7, size=vertex_count).astype(np.int32)
    offsets = np.zeros(vertex_count + 1, dtype=np.int32)
    offsets[1:] = np.cumsum(counts)
    neighbors = rng.integers(0, vertex_count, size=int(offsets[-1]), dtype=np.int32)
    positions = rng.normal(size=(vertex_count, 3))
    return positions, offsets, neighbors


def _check(mesh, positions, offsets, neighbors, steps: int) -> None:
    once = mesh.umbrella_once(positions, offsets, neighbors)
    ref = _reference(positions, offsets, neighbors)
    assert once.shape == ref.shape
    assert np.array_equal(once, ref), float(np.max(np.abs(once - ref)))
    current = positions
    for _ in range(steps):
        current = _reference(current, offsets, neighbors)
    assert np.array_equal(mesh.lowpass(positions, offsets, neighbors, steps), current)


def main() -> int:
    mesh = _load_mesh()
    assert mesh._umbrella_threads(100) == 1
    assert mesh._umbrella_threads(9000) == min(4, __import__("os").cpu_count() or 1)

    positions, offsets, neighbors = _graph(40, 1)
    _check(mesh, positions, offsets, neighbors, 5)
    many = mesh.lowpass_many(positions, offsets, neighbors, {0, 2, 5})
    assert np.array_equal(many[0], positions)
    assert np.array_equal(many[2], mesh.lowpass(positions, offsets, neighbors, 2))
    assert np.array_equal(many[5], mesh.lowpass(positions, offsets, neighbors, 5))

    empty = np.zeros((3, 3))
    offsets0 = np.zeros(4, dtype=np.int32)
    neighbors0 = np.zeros((0,), dtype=np.int32)
    assert np.array_equal(mesh.umbrella_once(empty, offsets0, neighbors0), empty)
    assert np.array_equal(mesh.lowpass(empty, offsets0, neighbors0, 0), empty)

    # Past the thread threshold. The averages still match the single-thread scatter.
    big, big_offsets, big_neighbors = _graph(9000, 2)
    _check(mesh, big, big_offsets, big_neighbors, 2)
    print("umbrella_speed_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
