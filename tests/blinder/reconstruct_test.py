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
    print("Held-out lamp:", metrics, "bounds:", hull["bounds"])
    assert metrics["silhouette_iou"] >= .95
    assert metrics["landmarks"]["median_px"] <= 2
    assert abs(hull["bounds"][1][2] - hull["bounds"][0][2] - .42) <= .001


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
