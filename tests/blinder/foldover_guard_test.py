#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Slivers do not veto a sculpt step, and a far displacement sample does not set scale_m.

Does not launch Blinder. Loads the two functions with their package imports stubbed.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "scripts" / "modules" / "blinder"


def _package(name: str, path: Path) -> None:
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules[name] = module


def _load(qualname: str, path: Path):
    spec = importlib.util.spec_from_file_location(qualname, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[qualname] = module
    spec.loader.exec_module(module)
    return module


def _guards():
    _package("blinder", MODULES)
    _package("blinder.sculpt", MODULES / "sculpt")
    regions = types.ModuleType("blinder.sculpt.regions")

    class InputError(Exception):
        pass

    regions.InputError = InputError
    regions.length_m = lambda *_args, **_kwargs: 0.0
    sys.modules["blinder.sculpt.regions"] = regions
    return _load("blinder.sculpt.guards", MODULES / "sculpt" / "guards.py")


def _bake():
    _package("blinder", MODULES)
    _package("blinder.sculpt", MODULES / "sculpt")
    if "blinder.sculpt.regions" not in sys.modules:
        regions = types.ModuleType("blinder.sculpt.regions")

        class InputError(Exception):
            pass

        regions.InputError = InputError
        sys.modules["blinder.sculpt.regions"] = regions
    return _load("blinder.sculpt.bake", MODULES / "sculpt" / "bake.py")


def _triangle(origin, flip: bool = False) -> np.ndarray:
    z = -1.0 if flip else 1.0
    return np.array(
        [
            origin,
            origin + np.array([1.0, 0.0, 0.0]),
            origin + np.array([0.0, z, 0.0]),
        ],
        dtype=np.float64,
    )


def main() -> int:
    guards = _guards()
    big_a = _triangle(np.array([0.0, 0.0, 0.0]))
    big_b = _triangle(np.array([3.0, 0.0, 0.0]))
    sliver = np.array(
        [
            [6.0, 0.0, 0.0],
            [6.001, 0.0, 0.0],
            [6.0005, 1e-8, 0.0],
        ],
        dtype=np.float64,
    )
    start = np.vstack([big_a, big_b, sliver])
    flipped_sliver = sliver.copy()
    flipped_sliver[2, 1] = -1e-8
    proposed = np.vstack([big_a, big_b, flipped_sliver])
    triangles = np.arange(9, dtype=np.int64).reshape(3, 3)
    assert guards.new_foldovers(start, proposed, triangles) == 0
    clamped, scale = guards.clamp_foldovers(start, start, proposed, triangles)
    assert scale == 1.0, scale
    assert np.allclose(clamped, proposed)

    flipped_big = big_a.copy()
    flipped_big[2, 1] = -1.0
    proposed_big = np.vstack([flipped_big, big_b, sliver])
    assert guards.new_foldovers(start, proposed_big, triangles) == 1
    _clamped_big, big_scale = guards.clamp_foldovers(start, start, proposed_big, triangles)
    assert big_scale < 1.0, big_scale

    bake = _bake()
    trusted = np.array([0.001, 0.0018, 0.002], dtype=np.float64)
    mask = np.array([True, True, True])
    peak, rejected = bake._displacement_peak(trusted, mask)
    assert abs(peak - 0.002) < 1e-12, peak
    assert rejected == 0
    mixed = np.array([0.001, 0.002, 0.68], dtype=np.float64)
    mixed_mask = np.array([True, True, False])
    peak, rejected = bake._displacement_peak(mixed, mixed_mask)
    assert abs(peak - 0.002) < 1e-12, peak
    assert rejected == 1
    bulk = np.concatenate([np.full(1000, 0.0018), [0.68]])
    peak, rejected = bake._displacement_peak(bulk, np.ones(bulk.shape[0], dtype=bool))
    assert peak < 0.01, peak
    assert rejected == 0
    print("foldover_guard_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
