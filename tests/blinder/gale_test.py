#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Play Gale's pinned cloth loop with the default eight-target morph budget."""

import argparse
import math
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient
from quadruped_test import read_glb
from usd_morph_test import check_motion, expected_samples, f32, grid, run_consumers

COLS, ROWS, KEYS, FPS = 49, 25, 49, 24
META = {"game:wind:seam": "pin_left", "game:loopSeconds": 2}


def xyz(t):
    q = t * math.tau

    def pos(u, v):
        phase = math.tau * (1.42 * u - t) + 0.68 * v
        billow = 0.13 * math.sin(phase) + .031 * math.sin(2 * phase + v * 1.6) + .022 * math.cos(q * 2 - 5 * v)
        raw = (1.53 * u + .024 * u * math.cos(phase),
               v - .5 - .094 * u * u + .04 * u * math.sin(q - 6 * u + 2 * v),
               billow * math.sqrt(u))
        return [f32(round(axis, 6)) for axis in raw]

    return [pos(i / (COLS - 1), j / (ROWS - 1)) for j in range(ROWS) for i in range(COLS)]


def check(args, root):
    keys = [xyz(t / (KEYS - 1)) for t in range(KEYS)]
    assert keys[0] == keys[-1] and all(frame[::COLS] == keys[0][::COLS] for frame in keys)
    quads, triangles = grid(COLS, ROWS)
    mesh = {
        "type": "Mesh", "path": "/Gale/Flag", "points": keys[0], "subdivision_scheme": "none",
        "double_sided": True, "face_vertex_counts": [4] * len(quads),
        "face_vertex_indices": [v for quad in quads for v in quad],
        "point_samples": [{"time": t, "value": points} for t, points in enumerate(keys)],
        "attributes": [{"name": name, "type": "string" if isinstance(value, str) else "float", "value": value}
                       for name, value in META.items()],
    }
    glb = root / "gale.glb"
    client = McpClient(args.binary, "--compact", "--no-python", "--max-line-bytes", "16777216")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        stage, _ = client.tool("blinder_invoke", {"operation": "blinder_create_stage", "arguments": {
            "output_path": str(root / "gale.usdc"), "default_prim": "/Gale", "up_axis": "Y", "meters_per_unit": 1,
            "fps": FPS, "prims": [{"type": "Xform", "path": "/Gale"}, mesh],
        }})
        report, _ = client.tool("blinder_invoke", {"operation": "blinder_compile_usd_morph", "arguments": {
            "filepath": stage["path"], "prim_path": mesh["path"], "output_path": str(glb),
        }})
    finally:
        client.close()
    assert report["samples"] == KEYS and report["vertices"] == COLS * ROWS
    assert report["triangles"] == len(triangles) and not report["losses"]
    assert report["max_active_targets"] <= report["targets"] <= 8 and report["duration_seconds"] == 2
    assert report["max_error_m"] <= .0005 and report["max_normal_degrees"] <= 3
    low, high = report["weight_range"]
    assert report["normal_fit"] == "refitted" and low < 0 and high > 1
    doc, blob = read_glb(glb)
    assert doc["nodes"][0]["name"] == "Flag" and doc["nodes"][0]["extras"] == META
    samples = expected_samples(triangles, [(t / FPS, points) for t, points in enumerate(keys)])
    check_motion(doc, blob, report, samples, .0005, 3, pinned=range(0, COLS * ROWS, COLS))
    run_consumers(args, glb, report, samples, .0005, 3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    with tempfile.TemporaryDirectory() as temp:
        check(parser.parse_args(), Path(temp))
    print("gale ok")
