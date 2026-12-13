#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Carry a calibrated planar slope through a smaller finish, GLB and USDZ."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from agent_e2e_test import McpClient
from quadruped_test import read_glb
from reference_project_test import png, read


def captures(root, masked=False):
    # The crop is 64 mm wide. A height ramp in X and V does not wrap.
    # The normal is (-1, 2, 5) / sqrt(30); X slope +0.2, V slope -0.4.
    views = []
    for index, (x, y) in enumerate([(1, 0), (-1, 0), (0, 1), (0, -1)]):
        direction = [.6 * x, .6 * y, .8]
        intensity = .6 + index * .15
        cosine = (4 - .6 * x + 1.2 * y) / math.sqrt(30)
        rgb = tuple(round(255 * (1.055 * (a * intensity * cosine) ** (1 / 2.4) - .055))
                    for a in (.24, .35, .67))
        path = root / f"light{index}-{masked}.png"
        png(path, lambda col, row: (255, 90, 120) if masked and index == 1 and col < 8 else rgb)
        views.append({"image": str(path), "intensity": intensity, "direction": direction})
    return views


def check(client, root):
    def scan(name, views, **options):
        result, _ = client.tool("blinder_scan_surface", {
            "views": views, "span_m": .064, "roughness": .68, "output_dir": str(root / name), **options,
        })
        assert [r["sha256"] for r in result["options"]["views"]] == [
            hashlib.sha256(Path(v["image"]).read_bytes()).hexdigest() for v in views]
        return result

    masked = scan("clipped", captures(root, True))
    assert masked["coverage"] == 7 / 8 and masked["support_histogram"] == [512, 0, 0, 0, 3584]
    views = captures(root)
    front = tuple(round(255 * (1.055 * (a * 5 / math.sqrt(30)) ** (1 / 2.4) - .055))
                  for a in (.24, .35, .67))
    holdout = {"direction": [0, 0, 1], "image": png(root / "front.png", lambda x, y: front)}
    master = scan("master", views, holdout=holdout)
    assert master["coverage"] == 1 and master["depth"] == 16
    assert master["holdout"]["coverage"] == 1 and master["holdout"]["linear_rgb_mae"] < .005
    assert Path(master["holdout"]["error_image"]).is_file()
    shadow = dict(holdout, image=png(root / "shadow.png", lambda x, y: (0, 0, 0) if x < 32 else front))
    damaged = scan("damaged", views, holdout=shadow)
    assert damaged["holdout"]["linear_rgb_mae"] > .15
    for key, path in master["files"].items():
        assert Path(path).read_bytes() == Path(damaged["files"][key]).read_bytes()
    for repeat in (dict(holdout, image=views[1]["image"]), dict(holdout, direction=views[1]["direction"])):
        reply = client.call("tools/call", {"name": "blinder_scan_surface", "arguments": {
            "views": views, "holdout": repeat, "span_m": .064, "roughness": .68, "output_dir": str(root / "bad"),
        }})
        assert reply["result"]["isError"] and not (root / "bad").exists() and not list(root.glob(".scan-*"))
    scale = master["pbr"]["height_scale"]
    assert abs(scale - .063 * .6) < .0006, scale
    tier, _ = client.tool("blinder_downsample_surface", {
        "output_dir": str(root / "tier"), "files": master["files"], "height_scale": scale, "depth": 8,
    })
    assert tier["pbr"]["height_scale"] == scale
    assert set(read(tier["files"]["ao"], 3)) == {(255, 255, 255)}
    samples = read(tier["files"]["height"], 3)
    for index, (value, _, _) in enumerate(samples):
        y, x = divmod(index, 32)
        expected = .002 * (.2 * (x - 15.5) + .4 * (y - 15.5))
        assert abs((value / 255 - .5) * scale - expected) < .0004

    spec = {"name": "Scan", "schema_version": "1.0", "materials": {"Stone": {"pbr": tier["pbr"]}},
            "objects": [{"name": "Sample", "kind": "mesh", "material": "Stone",
                         "verts": [[0, 0, 0], [.064, 0, 0], [.064, .064, 0], [0, .064, 0]],
                         "faces": [[0, 1, 2, 3]], "uvs": [[0, 0], [1, 0], [1, 1], [0, 1]]}]}
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    for profile in ("gltf_game", "usd_arkit"):
        client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(root / profile)})
    doc, blob = read_glb(root / "gltf_game/asset.glb")
    mat = doc["materials"][0]
    with zipfile.ZipFile(root / "usd_arkit/asset.usdz") as archive:
        images = [archive.read(p) for p in archive.namelist() if p.endswith(".png")]
        for role, ref in (("normal", mat["normalTexture"]),
                          ("base_color", mat["pbrMetallicRoughness"]["baseColorTexture"])):
            image = doc["images"][doc["textures"][ref["index"]]["source"]]
            view = doc["bufferViews"][image["bufferView"]]
            start = view.get("byteOffset", 0)
            data = Path(tier["files"][role]).read_bytes()
            assert blob[start:start + view["byteLength"]] == data and data in images, role
    print(f"Scan: clipped coverage {masked['coverage']}, relief {scale * 1000:.3f} mm; GLB and USDZ maps matched")


def relight(godot, root):
    (root / "project.godot").write_text("config_version=5\n")
    script = Path(__file__).resolve().parent / "consumers/scan_delivery.gd"
    run = subprocess.run(
        [godot, "--path", root, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
         "--quit-after", "120", "--script", script, "--", root / "gltf_game/asset.glb"],
        capture_output=True, text=True, timeout=120,
        env={**os.environ, "LIBGL_ALWAYS_SOFTWARE": "1", "GALLIUM_DRIVER": "llvmpipe"})
    rows = [line for line in run.stdout.splitlines() if line.startswith("SCAN ")]
    assert run.returncode == 0 and len(rows) == 1 and "SCRIPT ERROR:" not in run.stderr, run.stdout + run.stderr
    errors, controls = json.loads(rows[0][5:])
    print("Godot, four lights vs geometry (linear MAE), measured normals / flat:", errors, controls)
    assert len(errors) == len(controls) == 4 and max(errors) < .015
    assert sum(controls) > .04 and sum(errors) < sum(controls) / 4


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--godot")
    args = parser.parse_args()
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(client, Path(tmp))
            if args.godot:
                relight(args.godot, Path(tmp))
    finally:
        client.close()
