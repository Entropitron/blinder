#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recover a known camera and an asymmetric shape from independent masks."""

from itertools import product
import math
from pathlib import Path
import sys
import tempfile

from agent_e2e_test import McpClient


def assert_diagnostics(report):
    """Per-view counts partition the running hull; coverage is the in-frame share."""
    confidence = report["confidence"]
    assert confidence["support_views"] == len(report["views"])
    assert confidence["scale_dependency"] == "known_scale"
    assert confidence["scale_source"] == "supplied_projections_and_bounds"
    assert confidence["scale_uncertainty"] is None
    assert confidence["scale_estimated_from_silhouettes"] is False
    assert "out of frame" in confidence["note"]
    assert "do not estimate" in confidence["note"]
    assert "unobserved" in report["limitations"]
    assert "not estimated" in report["limitations"]
    previous = 1
    for extent in report["grid"]:
        previous *= extent
    removed = 0
    supports = []
    coverages = []
    for view in report["views"]:
        parts = view["supported_voxels"] + view["contradicted_voxels"] + view["unobserved_voxels"]
        assert parts == previous, view
        assert view["supported_voxels"] == view["remaining_voxels"]
        assert view["contradicted_voxels"] >= 0 and view["unobserved_voxels"] >= 0
        observed = previous - view["unobserved_voxels"]
        if observed:
            assert abs(view["support"] - view["remaining_voxels"] / observed) < 1e-12
        assert 0.0 <= view["frame_coverage"] <= 1.0
        supports.append(view["support"])
        coverages.append(view["frame_coverage"])
        removed += view["contradicted_voxels"] + view["unobserved_voxels"]
        previous = view["remaining_voxels"]
    assert confidence["unobserved_voxels"] + confidence["contradicted_voxels"] == removed
    assert abs(confidence["min_support"] - min(supports)) < 1e-12
    assert abs(confidence["mean_support"] - sum(supports) / len(supports)) < 1e-12
    assert abs(confidence["mean_frame_coverage"] - sum(coverages) / len(coverages)) < 1e-12
    assert confidence["frame_coverage"] <= min(coverages) + 1e-12
    voxel = 1.0
    for size in report["voxel_size"]:
        voxel *= size
    assert abs(confidence["unobserved_volume"] - confidence["unobserved_voxels"] * voxel) <= 1e-9
    assert abs(confidence["contradicted_volume"] - confidence["contradicted_voxels"] * voxel) <= 1e-9
    assert abs(report["inferred_volume"] - report["views"][-1]["remaining_voxels"] * voxel) <= 1e-9


def test_holdout(client, root):
    """Reconstruct from masks only, then score the actual mesh at an unseen angle."""
    recipe = Path(__file__).parent / "fixtures/task_lamp.blinder.json"
    client.tool("blinder_load_scene", {"filepath": str(recipe)})
    views = []
    for degrees in (*range(0, 180, 12), 33):
        angle = math.radians(degrees)
        projection = [[2200 * math.cos(angle), 2200 * math.sin(angle), 0, 512],
                      [0, 0, -2200, 974], [0, 0, 0, 1]]
        path = str(root / f"lamp_{degrees}.png")
        client.tool("blinder_project_silhouette", {
            "targets": ["Base", "Stand", "Shade"], "projection": projection,
            "resolution": [1024, 1024], "output": path,
        })
        views.append({"mask": path, "projection": projection})
    holdout = views.pop()
    client.tool("blinder_scene_reset", {})
    hull, _ = client.tool("blinder_visual_hull", {
        "name": "Reconstruction", "views": views, "resolution": 512,
        "bounds": [[-.14, -.14, -.014], [.196, .14, .434]],
    })
    result, _ = client.tool("blinder_project_silhouette", {
        "targets": ["Reconstruction"], "projection": holdout["projection"],
        "resolution": [1024, 1024], "output": str(root / "held_out.png"), "reference_path": holdout["mask"],
    })
    metrics = result["metrics"]
    print("Held-out lamp:", metrics, "bounds:", hull["bounds"], "confidence:", hull["confidence"])
    assert metrics["silhouette_iou"] >= .95
    assert metrics["landmarks"]["median_px"] <= 2
    assert abs(hull["bounds"][1][2] - hull["bounds"][0][2] - .42) <= .001
    assert_diagnostics(hull)
    assert hull["confidence"]["support_views"] == len(views)


def test_reconstruction(binary, root):
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        world = list(product((-1, 1), repeat=3))
        pixels = [[32 + x * 50 / (z + 4), 24 - y * 50 / (z + 4)] for x, y, z in world]
        fit, _ = client.tool("blinder_calibrate_camera", {"world": world, "pixels": pixels})
        assert fit["rms_px"] < 1e-7, fit
        # A point not used to solve the camera.
        u, v, d = [sum(a*b for a, b in zip(row, (.25, -.5, 0, 1))) for row in fit["projection"]]
        assert d > 0 and abs(u/d - 35.125) < 1e-7 and abs(v/d - 30.25) < 1e-7
        cameras, _ = client.tool("blinder_fit_cameras", {
            "intrinsics": {"fx": 50, "fy": 50, "cx": 32, "cy": 24},
            "views": [{"points_3d": world, "points_2d": [[u, 48-v] for u, v in pixels]}],
        })
        projection = cameras["views"][0]["projection"]
        assert cameras["reprojection_rmse_px"] < 1e-6
        assert abs(projection[2][3] - 4) < 1e-6

        code = f"""
from blinder.textures import _write_png
import numpy as np
mask = np.zeros((32,32))
mask[4:24, 8:24] = 1
_write_png({str(root / 'front.png')!r}, mask, depth=8)
mask[:] = 0
mask[4:24, 2:12] = 1
_write_png({str(root / 'side.png')!r}, mask, depth=8)
"""
        generated, _ = client.tool("blinder_run_python", {"code": code})
        assert generated["ok"], generated
        comparison, _ = client.tool("blinder_compare_images", {
            "reference_path": str(root / "front.png"), "candidate_path": str(root / "side.png"),
            "fit": False, "overlay_dir": str(root / "differences"),
        })
        assert abs(comparison["metrics"]["silhouette_iou"] - 4 / 22) < 1e-6, comparison
        assert comparison["metrics"]["edges"]["chamfer_px"] > 1
        views = [
            {"mask": str(root / "front.png"), "projection": [[32, 0, 0, 0], [0, 0, -32, 32], [0, 0, 0, 1]]},
            {"mask": str(root / "side.png"), "projection": [[0, 32, 0, 0], [0, 0, -32, 32], [0, 0, 0, 1]]},
        ]
        report, _ = client.tool("blinder_visual_hull", {
            "name": "Hull", "views": views, "resolution": 32, "bounds": [[0, 0, 0], [1, 1, 1]],
        })
        assert report["bounds"] == [[.25, 2/32, .25], [.75, 12/32, .875]], report
        assert report["inferred_volume"] == 16 * 10 * 20 / 32**3
        assert report["faces"] == 2 * (16 * 10 + 10 * 20 + 20 * 16)
        assert_diagnostics(report)
        assert report["views"][0]["unobserved_voxels"] == 0
        assert report["views"][1]["unobserved_voxels"] == 0
        assert report["views"][0]["contradicted_voxels"] == 32**3 - 16 * 32 * 20
        assert report["views"][1]["contradicted_voxels"] == 16 * 32 * 20 - 16 * 10 * 20
        assert report["views"][0]["support"] == .3125
        assert report["confidence"]["frame_coverage"] == 1
        assert report["confidence"]["unobserved_voxels"] == 0
        assert report["confidence"]["min_support"] == .3125
        # Fully framed taller silhouette, then the same object with its top out of frame.
        code = f"""
from blinder.textures import _write_png
import numpy as np
wide = np.zeros((32, 32))
wide[:, 2:22] = 1
_write_png({str(root / 'wide_side.png')!r}, wide, depth=8)
cropped = np.zeros((32, 32))
cropped[:, [2 * i + 1 for i in range(2, 16)]] = 1
_write_png({str(root / 'crop_side.png')!r}, cropped, depth=8)
"""
        written, _ = client.tool("blinder_run_python", {"code": code})
        assert written["ok"], written
        front = {"mask": str(root / "front.png"), "projection": views[0]["projection"]}
        wide, _ = client.tool("blinder_visual_hull", {
            "name": "WideHull", "views": [
                front,
                {"mask": str(root / "wide_side.png"),
                 "projection": [[0, 32, 0, 0], [0, 0, -32, 32], [0, 0, 0, 1]]},
            ],
            "resolution": 32, "bounds": [[0, 0, 0], [1, 1, 1]],
        })
        cropped, _ = client.tool("blinder_visual_hull", {
            "name": "CroppedHull", "views": [
                front,
                {"mask": str(root / "crop_side.png"),
                 "projection": [[0, 64, 0, 0], [0, 0, -32, 32], [0, 0, 0, 1]]},
            ],
            "resolution": 32, "bounds": [[0, 0, 0], [1, 1, 1]],
        })
        assert_diagnostics(wide)
        assert_diagnostics(cropped)
        assert wide["bounds"] == [[.25, 2/32, .25], [.75, 22/32, .875]], wide
        assert wide["inferred_volume"] == 16 * 20 * 20 / 32**3
        assert wide["views"][1]["unobserved_voxels"] == 0
        assert wide["views"][1]["contradicted_voxels"] == 16 * 12 * 20
        assert wide["confidence"]["frame_coverage"] == 1
        assert cropped["bounds"] == [[.25, 2/32, .25], [.75, .5, .875]], cropped
        assert cropped["inferred_volume"] == 16 * 14 * 20 / 32**3
        assert cropped["faces"] == 2 * (16 * 14 + 14 * 20 + 20 * 16)
        side = cropped["views"][1]
        assert side["frame_coverage"] == .5
        assert side["unobserved_voxels"] == 16 * 16 * 20
        assert side["contradicted_voxels"] == 16 * 2 * 20
        assert side["support"] == .875
        assert cropped["confidence"]["frame_coverage"] == .5
        assert cropped["confidence"]["unobserved_voxels"] == side["unobserved_voxels"]
        assert cropped["confidence"]["contradicted_voxels"] == (
            cropped["views"][0]["contradicted_voxels"] + side["contradicted_voxels"])
        assert cropped["confidence"]["min_support"] == .3125
        assert cropped["confidence"]["mean_support"] == .59375
        assert wide["inferred_volume"] - cropped["inferred_volume"] == 16 * 6 * 20 / 32**3
        mesh, _ = client.tool("blinder_inspect_mesh", {"name": "Hull"})
        assert mesh["counts"]["faces"] == report["faces"]
        assert mesh["topology"]["is_watertight"]
        assert abs(mesh["metrics"]["signed_volume"] - report["inferred_volume"]) < 1e-6
        test_holdout(client, root)
    finally:
        client.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        test_reconstruction(sys.argv[1], Path(tmp))
