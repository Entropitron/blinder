#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional offline replay: board_photos.py /path/to/blinder /path/to/opencv/samples/data

Use the nine named OpenCV 4.10.0 sample photographs. No images are fetched
or redistributed. Four grid orientation hints per image were obtained by
rounding external corner detections to the nearest eight pixels. Blinder
measures the intersections, fits both models, and corrects the original JPEGs.
The square size is unknown. This compares withheld observations in the same
images, not independent cameras, lens ground truth or metric reconstruction.
"""

import argparse
import hashlib
import math
from pathlib import Path
import statistics
import tempfile

from agent_e2e_test import McpClient


HINTS = {
    "left01": [[472, 264], [280, 256], [272, 96], [480, 88]],
    "left02": [[256, 312], [248, 80], [544, 136], [456, 352]],
    "left03": [[496, 376], [224, 272], [312, 80], [560, 152]],
    "left06": [[392, 360], [416, 160], [584, 176], [560, 392]],
    "left07": [[160, 304], [216, 136], [360, 168], [296, 368]],
    "left08": [[200, 328], [272, 104], [464, 128], [416, 384]],
    "left12": [[424, 72], [448, 312], [200, 312], [224, 80]],
    "left13": [[304, 352], [216, 176], [416, 112], [464, 312]],
    "left14": [[416, 56], [448, 288], [264, 352], [216, 80]],
}
# Do not score any of the four orientation hints (0, 6, 41, 35).
HOLDOUT = range(2, 42, 5)


def project(projection, index, model=None):
    point = [index % 7, index // 7, 0, 1]
    x, y, w = [sum(a*b for a, b in zip(row, point)) for row in projection]
    if model is None:
        return [x/w, y/w]
    cx, cy = model["principal_px"]
    dx, dy = x/w - cx, y/w - cy
    r2 = (dx*dx + dy*dy) / model["focal_px"]**2
    coeff = model["distortion"]
    gain = 1 + r2 * (coeff["k1"] + r2 * coeff["k2"])
    return [cx + dx*gain, cy + dy*gain]


def measure(client, path, name, hints):
    result, _ = client.tool("blinder_detect_board", {
        "image": str(path), "name": name, "grid": [7, 6], "square_size": 1, "corners": hints,
    })
    assert result["resolution"] == [640, 480]
    return dict(zip(result["indices"], result["view"]["pixels"], strict=True))


def stats(label, errors):
    rms = math.sqrt(statistics.mean(e*e for e in errors))
    print(f"{label}: {len(errors)} withheld, median {statistics.median(errors):.3f}, "
          f"RMS {rms:.3f}, max {max(errors):.3f} px")
    return rms


def withheld_views(client, observations):
    """Fit eight cameras, then locate the ninth with a frozen lens."""
    for name, pixels in observations.items():
        training = [
            {"name": key, "board_xy": [[i % 7, i // 7] for i in marks], "pixels": list(marks.values())}
            for key, marks in observations.items() if key != name
        ]
        used = [i for i in pixels if i not in HOLDOUT]
        view = {"name": name, "board_xy": [[i % 7, i // 7] for i in used], "pixels": [pixels[i] for i in used]}
        for free in (False, True):
            model, _ = client.tool("blinder_fit_board", {
                "views": training, "resolution": [640, 480],
                "estimate_distortion": True, "estimate_principal_point": free,
            })
            assert not model["rejected_views"], model["rejected_views"]
            pose, _ = client.tool("blinder_pose_board", {
                "view": view, "intrinsics": model["intrinsics"], "distortion": model["distortion"],
            })
            assert not pose["rejected_indices"], pose["rejected_indices"]
            yield free, view, model, pose


def score_withheld(client, observations):
    errors = {False: [], True: []}
    for free, view, model, pose in withheld_views(client, observations):
        pixels = observations[view["name"]]
        errors[free].extend(math.dist(pixels[i], project(pose["projection"], i, model)) for i in HOLDOUT)
    fixed = stats("Unseen frames, fixed center", errors[False])
    shifted = stats("Unseen frames, estimated center", errors[True])
    assert shifted < fixed < .35


def check(client, photos, output):
    observations, views = {}, []
    for name, hints in HINTS.items():
        path = photos / (name + ".jpg")
        pixels = measure(client, path, name, hints)
        assert len(pixels) == 42, (name, sorted(set(range(42)) - pixels.keys()))
        print(name, hashlib.sha256(path.read_bytes()).hexdigest(), len(pixels), "marks")
        observations[name] = pixels
        train = [i for i in pixels if i not in HOLDOUT]
        views.append({"name": name, "board_xy": [[i % 7, i // 7] for i in train],
                      "pixels": [pixels[i] for i in train]})
    request = {"views": views, "resolution": [640, 480]}
    control, _ = client.tool("blinder_fit_board", request)
    fitted, _ = client.tool("blinder_fit_board", {**request, "estimate_distortion": True})
    print("Pinhole rejected:", control["rejected_views"], "radial rejected:", fitted["rejected_views"])
    # Don't let either calibration use more training photographs than the other.
    excluded = set(control["rejected_views"]) | set(fitted["rejected_views"])
    if excluded:
        request["views"] = [v for v in views if v["name"] not in excluded]
        control, _ = client.tool("blinder_fit_board", request)
        fitted, _ = client.tool("blinder_fit_board", {**request, "estimate_distortion": True})
        assert not control["rejected_views"] and not fitted["rejected_views"]
    print("Fitted:", fitted["intrinsics"], fitted["distortion"])
    baseline = {v["name"]: v["projection"] for v in control["views"]}
    raw, radial, corrected = [], [], []
    for view in fitted["views"]:
        name, projection = view["name"], view["projection"]
        warp, _ = client.tool("blinder_undistort_reference", {
            "image": str(photos / (name + ".jpg")), "output_dir": str(output / name),
            "intrinsics": fitted["intrinsics"], "distortion": fitted["distortion"],
        })
        hints = [project(projection, i) for i in (0, 6, 41, 35)]
        ideal = measure(client, warp["image"], name, hints)
        for i in HOLDOUT:
            pixel = observations[name][i]
            raw.append(math.dist(pixel, project(baseline[name], i)))
            radial.append(math.dist(pixel, project(projection, i, fitted)))
            corrected.append(math.dist(ideal[i], project(projection, i)))
    assert len(raw) >= 64
    pinhole_rms = stats("Pinhole", raw)
    radial_rms = stats("Radial, same corners", radial)
    corrected_rms = stats("Remeasured after correction", corrected)
    assert max(radial_rms, corrected_rms) < min(.35, .5 * pinhole_rms)
    score_withheld(client, observations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("photos", type=Path)
    args = parser.parse_args()
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(client, args.photos.resolve(), Path(tmp))
    finally:
        client.close()
