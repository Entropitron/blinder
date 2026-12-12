# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure posed surface changes on independently skinned Three.js samples."""

import json
from pathlib import Path
import sys

import numpy as np
from mathutils.bvhtree import BVHTree


def distances(a, a_faces, b, b_faces):
    # Vertices alone do not sample the interior of new, larger triangles.
    tree = BVHTree.FromPolygons(b, b_faces, all_triangles=True)
    query = np.vstack((a, a[a_faces].mean(axis=1)))
    return np.fromiter((tree.find_nearest(p)[3] for p in query), float, len(query))


def compare(high, low):
    hi, lo = [np.asarray(d["faces"], dtype=np.int32) for d in (high, low)]
    print("Triangles:", len(hi), "to", len(lo))
    assert len(lo) <= .8 * len(hi)
    assert len(low["samples"]) == len(high["samples"]) == 49
    lookup = {tuple(point): i for i, point in enumerate(high["bind"])}
    retained = [lookup[tuple(point)] for point in low["bind"]]
    assert {retained[i] for i in low["pads"]} == set(high["pads"])
    errors = []
    drift = 0
    for frame, sample in high["samples"].items():
        counterpart = low["samples"][frame]
        assert counterpart["contacts"] == sample["contacts"]
        a, b = np.asarray(sample["points"]), np.asarray(counterpart["points"])
        drift = max(drift, np.linalg.norm(a[retained] - b, axis=1).max())
        errors.extend((distances(a, hi, b, lo), distances(b, lo, a, hi)))
    mm = np.concatenate(errors) * 1000
    print("Retained vertex drift (mm):", drift * 1000, "Bidirectional samples:", len(mm),
          "median / p95 / max (mm):", np.percentile(mm, [50, 95, 100]))
    assert drift < 1e-5
    assert np.percentile(mm, 95) < 2 and mm.max() < 6


if __name__ == "__main__":
    compare(*(json.loads(Path(p).read_text()) for p in sys.argv[-2:]))
