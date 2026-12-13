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


def check_import(client, glb, samples):
    # A neutral opening pose used to clamp later signed keys to [0, 1]
    # on import. Check live, evaluated positions against the original cache.
    client.tool("blinder_import_asset", {"filepath": str(glb)})
    client.tool("blinder_animate", {"action": "set_frame", "frame": 0})
    base = 8 * COLS + 10
    face = [base, base + 1, base + COLS + 1]
    rest = samples[0]["positions"]
    pixels = [[sum(rest[v][k] for v in group) / len(group) for k in (0, 1)]
              for group in (face, [0, COLS])]
    view = {"projection": [[1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]], "direction": [0, -1, 0],
            "targets": ["Flag"], "pixels": pixels}
    moving, pin = client.tool("blinder_probe_pixels", view)[0]["hits"]
    assert moving["vertices"] == face and min(moving["barycentric"]) > .33
    frames = [s["seconds"] * FPS for s in samples]
    tracked, _ = client.tool("blinder_track_anchors", {
        "anchors": [moving["anchor"], pin["anchor"]], "frames": frames,
    })
    peak = 0.
    for sample, row in zip(samples, tracked["samples"], strict=True):
        point, edge = row["points"]
        # GLB Y-up metres become (x, -z, y) in the Z-up scene.
        x, y, z = [sum(w * sample["positions"][i][axis] for w, i in zip(moving["barycentric"], face))
                   for axis in range(3)]
        peak = max(peak, math.dist(point["location"], [x, -z, y]))
        assert math.dist(edge["location"], pin["location"]) < 1e-6
    assert peak < .0005, peak
    client.tool("blinder_animate", {"action": "set_frame", "frame": 12})
    fresh = client.tool("blinder_probe_pixels", view)[0]["hits"][0]
    assert math.dist(fresh["location"], tracked["samples"][24]["points"][0]["location"]) > .001


def check_probes(client, glb, samples):
    # Probe the delivered GLB before any import, including all the midpoints.
    peak = 0.
    for start in range(0, COLS * ROWS, 128):
        vertices = list(range(start, min(start + 128, COLS * ROWS)))
        result, _ = client.tool("blinder_invoke", {
            "operation": "blinder_sample_gltf_vertices",
            "arguments": {"filepath": str(glb), "node": 0, "animation": 0,
                          "vertices": vertices, "seconds": [s["seconds"] for s in samples]},
        })
        for row, sample in zip(result["positions"], samples, strict=True):
            for point, index in zip(row, vertices, strict=True):
                error = math.dist(point, sample["positions"][index])
                assert error < (.000001 if index % COLS == 0 else .0005), (sample["seconds"], index, error)
                peak = max(error, peak)
    print("Gale native GLB probes:", len(samples) * COLS * ROWS, "positions, peak", peak, "m")


def check_silhouettes(client, stage, glb):
    # Oblique projection makes both the lateral motion and the depth of
    # the fabric visible. Compare files before loading either into a scene.
    def project(output, **props):
        return client.tool("blinder_invoke", {
            "operation": "blinder_project_silhouette",
            "arguments": {"projection": [[360, 150, 0, 48], [0, -80, -360, 222], [0, 0, 0, 1]],
                          "resolution": [672, 480], "output": str(glb.parent / output), **props},
        })[0]

    scores = []
    for frame in [0, 6.5, 17, 30.5, 48]:
        reference = project(f"usd-{frame}.png", usd_path=stage, usd_time_code=frame)
        match = project(f"glb-{frame}.png", gltf_path=str(glb), gltf_animation=0, gltf_seconds=frame / FPS,
                        reference_path=reference["output"])
        scores.append(match["metrics"]["silhouette_iou"])
    wrong = project("offset.png", gltf_path=str(glb), gltf_animation=0, gltf_seconds=0,
                    reference_path=str(glb.parent / "usd-30.5.png"))
    control = wrong["metrics"]["silhouette_iou"]
    print("Gale USD/GLB silhouette IoU:", scores, "wrong-time control:", control)
    assert min(scores) >= .998 and control < .97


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
        samples = expected_samples(triangles, [(t / FPS, points) for t, points in enumerate(keys)])
        check_silhouettes(client, stage["path"], glb)
        check_probes(client, glb, samples)
        check_import(client, glb, samples)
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
