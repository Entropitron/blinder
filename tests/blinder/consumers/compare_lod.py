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
        if int(frame) in (1, 7, 13, 19, 31, 43):
            assert max(errors[-1].max(), errors[-2].max()) < .0051
    mm = np.concatenate(errors) * 1000
    print("Retained vertex drift (mm):", drift * 1000, "Bidirectional samples:", len(mm),
          "median / p95 / max (mm):", np.percentile(mm, [50, 95, 100]))
    assert drift < 1e-5
    assert np.percentile(mm, 95) < 2 and mm.max() < 6


def compare_frames(root, mode):
    from blinder.render import _load_rgba

    differences, overlaps = [], []
    tiers, second, min_iou, max_mae = {
        "--motion": (("frames", "compact/frames"), "Wave", .999, .001),
        "--frames": (("high", "low"), "Idle", .99, .01),
        "--courier": (("source/frames", "mobile/frames"), "Wave", .984, .028),
    }[mode]
    for clip in ("Walk", second):
        for frame in range(25):
            a, b = [_load_rgba(str(root / tier / f"{clip}{frame}.png"), linear=True)[..., :3] for tier in tiers]
            x, y = [np.max(abs(image - image[0, 0]), axis=2) > .02 for image in (a, b)]
            assert min(x.sum(), y.sum()) > 50000
            differences.append(float(abs(a - b).sum() / (3 * x.sum())))
            overlaps.append(float((x & y).sum() / (x | y).sum()))
    print("Godot minimum silhouette IoU:", min(overlaps), "worst normalized linear RGB MAE:", max(differences))
    assert min(overlaps) > min_iou and max(differences) < max_mae


# Regression limits for these eight poses, not bounds on the continuous surface.
SURFACE_P95_MM = 3.5
SURFACE_WORST_MM = 18


def compare_courier_surface(path):
    """Bidirectional world distances for a mobile courier tier.

    ``distances`` queries every vertex and every triangle center.
    """
    data = json.loads(path.read_bytes())
    frames = data["frames"]
    assert len(set(frames)) == len(frames) == 8, frames
    assert any(item.startswith("Walk:") for item in frames) and any(item.startswith("Wave:") for item in frames)
    hi = np.asarray(data["high"]["faces"], np.int32)
    lo = np.asarray(data["low"]["faces"], np.int32)
    assert 0 < len(lo) < len(hi), (len(hi), len(lo))
    vertices, centers = [], []
    worst_frame, worst_m = "", -1.0
    for key in frames:
        a = np.asarray(data["high"]["points"][key], float)
        b = np.asarray(data["low"]["points"][key], float)
        assert 0 <= hi.min() <= hi.max() < len(a) and 0 <= lo.min() <= lo.max() < len(b), key
        forward, backward = distances(a, hi, b, lo), distances(b, lo, a, hi)
        vertices.extend((forward[:len(a)], backward[:len(b)]))
        centers.extend((forward[len(a):], backward[len(b):]))
        frame_m = float(max(forward.max(), backward.max()))
        if frame_m > worst_m:
            worst_frame, worst_m = key, frame_m
    verts, cents = np.concatenate(vertices) * 1000, np.concatenate(centers) * 1000
    both = np.concatenate((verts, cents))

    def report(label, samples):
        median, p95, worst = (float(item) for item in np.percentile(samples, [50, 95, 100]))
        print(f"{label} median / p95 / worst (mm): {median:.3f} / {p95:.3f} / {worst:.3f} n={len(samples)}")
        return p95, worst

    print(f"Courier surface: {len(frames)} frames, triangles {len(hi)} -> {len(lo)}, samples {len(both)}")
    print(f"Worst frame: {worst_frame} {worst_m * 1000:.3f} mm")
    report("Vertices", verts)
    report("Triangle centers", cents)
    p95, worst = report("Bidirectional", both)
    print(f"Regression bound: p95 < {SURFACE_P95_MM:.0f} mm, worst < {SURFACE_WORST_MM:.0f} mm")
    assert p95 < SURFACE_P95_MM and worst < SURFACE_WORST_MM, (round(p95, 3), round(worst, 3))


if __name__ == "__main__":
    flag = sys.argv[-2] if len(sys.argv) >= 2 else ""
    if flag in ("--frames", "--motion", "--courier"):
        compare_frames(Path(sys.argv[-1]), flag)
    elif flag == "--courier-surface":
        compare_courier_surface(Path(sys.argv[-1]))
    else:
        compare(*(json.loads(Path(p).read_text()) for p in sys.argv[-2:]))
