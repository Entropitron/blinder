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
from phase4_test import read_png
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


def check_gloss(client, root):
    """A flat panel with two dielectric finishes, before and after game export."""
    ring = [[.6, 0, .8], [-.6, 0, .8], [0, .6, .8], [0, -.6, .8]]
    flat = png(root / "flat.png", lambda x, y: (116, 125, 143))
    args = {"views": [{"image": flat, "direction": light} for light in ring],
            "roughness": .55, "span_m": .064, "output_dir": str(root / "gloss")}
    # sRGB codes for GGX perceptual roughness 0.32 and 0.72, F0=0.04.
    readings = [(1., .2, 121, 21), (.98, .4, 89, 31), (.92, 1., 58, 48),
                (.8, 1., 23, 41), (.6, 2., 15, 47), (.4, 4., 14, 53)]
    lights = []
    for i, (z, gain, left, right) in enumerate(readings):
        x, y, _ = ring[i % 4]
        radius = math.sqrt(1 - z*z) / .6
        image = png(root / f"spec{i}.png", lambda u, v: (left if u < 32 else right,) * 3)
        lights.append({"image": image, "intensity": gain, "direction": [radius*x, radius*y, z]})
    # Changing azimuth alone on a flat surface gives the same highlight
    # at every light. It cannot resolve both sides of the GGX response.
    single_angle = [dict(lights[3], direction=light) for light in ring]
    for change in ({"specular_views": single_angle}, {"specular_holdout": lights[0]},
                   {"specular_views": lights, "specular_holdout": lights[1]},
                   {"specular_views": lights, "holdout": lights[0]}):
        reply = client.call("tools/call", {"name": "blinder_scan_surface", "arguments": {**args, **change}})
        assert reply["result"]["isError"] and not Path(args["output_dir"]).exists()
    scan, _ = client.tool("blinder_scan_surface", dict(args, specular_views=lights))
    assert scan["roughness_coverage"] == 1
    # Reserve the frontal exposure for a strict highlight prediction.
    # A darkened evaluation must raise error without changing any map.
    held = dict(args, specular_views=lights[1:], specular_holdout=lights[0])
    prediction, _ = client.tool("blinder_scan_surface", dict(held, output_dir=str(root / "prediction")))
    black = png(root / "dark.png", lambda u, v: (0, 0, 0))
    fault, _ = client.tool("blinder_scan_surface", dict(held, output_dir=str(root / "dark"),
                                                       specular_holdout=dict(lights[0], image=black)))
    assert prediction["specular_holdout"]["coverage"] == 1
    assert prediction["specular_holdout"]["linear_rgb_mae"] < .01, prediction["specular_holdout"]
    assert fault["specular_holdout"]["linear_rgb_mae"] > .4
    for key, path in prediction["files"].items():
        assert Path(path).read_bytes() == Path(fault["files"][key]).read_bytes()
    print("Frontal highlight MAE:", prediction["specular_holdout"]["linear_rgb_mae"])
    # The same signal plus an sRGB 30 background, summed in linear light
    # and then re-encoded. Clip only the subtracted image in the first strip.
    background = png(root / "background.png", lambda u, v: (255, 30, 30) if u < 8 else (30,) * 3)
    combined = [(125, 39), (94, 45), (66, 58), (40, 53), (36, 57), (36, 62)]
    pairs = []
    for i, (left, right) in enumerate(combined):
        image = png(root / f"combined{i}.png", lambda u, v: (left if u < 32 else right,) * 3)
        pairs.append(dict(lights[i], image=image, diffuse_image=background))
    paired, _ = client.tool("blinder_scan_surface", dict(args, specular_views=pairs, output_dir=str(root / "pair")))
    assert paired["coverage"] == 1 and paired["roughness_coverage"] == 7 / 8
    background_digest = hashlib.sha256(Path(background).read_bytes()).hexdigest()
    assert paired["options"]["specular_views"][0]["diffuse_sha256"] == background_digest
    for i, pixel in enumerate(read_png(paired["files"]["roughness"])[-1]):
        expected = .55 if i % 64 < 8 else .32 if i % 64 < 32 else .72
        assert abs(pixel[0] / 65535 - expected) < .01, (i, pixel, expected)
    tier, _ = client.tool("blinder_downsample_surface", {
        "output_dir": str(root / "gloss-tier"), "files": scan["files"], "depth": 8,
    })
    client.tool("blinder_revise_materials", {"materials": {"Stone": {"pbr": tier["pbr"]}}})
    for profile in ("gltf_game", "usd_arkit"):
        client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(root / ("gloss-" + profile))})
    doc, blob = read_glb(root / "gloss-gltf_game/asset.glb")
    pbr = doc["materials"][0]["pbrMetallicRoughness"]
    assert pbr.get("roughnessFactor", 1) == 1, pbr
    image = doc["images"][doc["textures"][pbr["metallicRoughnessTexture"]["index"]]["source"]]
    view = doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    path = root / "embedded.png"
    path.write_bytes(blob[start:start + view["byteLength"]])
    samples = read_png(path)[-1]
    source = Path(tier["files"]["roughness"])
    assert [p[1] for p in samples] == [p[0] for p in read_png(source)[-1]]
    assert all(abs(p[1] / 255 - (.32 if i % 32 < 16 else .72)) < .01 for i, p in enumerate(samples))
    with zipfile.ZipFile(root / "gloss-usd_arkit/asset.usdz") as archive:
        assert any(archive.read(p) == source.read_bytes() for p in archive.namelist() if p.endswith(".png"))
    print("Delivered roughness codes:", sorted({p[1] for p in samples}))


def relight(godot, root):
    (root / "project.godot").write_text("config_version=5\n")
    script = Path(__file__).resolve().parent / "consumers/scan_delivery.gd"
    run = subprocess.run(
        [godot, "--path", root, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
         "--quit-after", "120", "--script", script, "--", root / "gltf_game/asset.glb",
         root / "gloss-gltf_game/asset.glb"],
        capture_output=True, text=True, timeout=120,
        env={**os.environ, "LIBGL_ALWAYS_SOFTWARE": "1", "GALLIUM_DRIVER": "llvmpipe"})
    rows = [line for line in run.stdout.splitlines() if line.startswith("SCAN ")]
    assert run.returncode == 0 and len(rows) == 1 and "SCRIPT ERROR:" not in run.stderr, run.stdout + run.stderr
    errors, controls, gloss = json.loads(rows[0][5:])
    print("Godot, four lights vs geometry (linear MAE), measured normals / flat:", errors, controls)
    assert len(errors) == len(controls) == 4 and max(errors) < .015
    assert sum(controls) > .04 and sum(errors) < sum(controls) / 4
    assert len(gloss) == 3 and all(len(row) == 4 for row in gloss)
    for side in (0, 2):
        correct = [row[side] for row in gloss]
        swapped = [row[side + 1] for row in gloss]
        print("Godot, three lights, measured roughness vs intended / swapped:", correct, swapped)
        assert max(correct) < .015 and sum(swapped) > .04 and sum(correct) < sum(swapped) / 4


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--godot")
    parser.add_argument("--usd-python", action="append", default=[])
    args = parser.parse_args()
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(client, Path(tmp))
            check_gloss(client, Path(tmp))
            if args.usd_python:
                root = Path(tmp)
                moved = root / "new location" / "sample.usdz"
                moved.parent.mkdir()
                (root / "gloss-usd_arkit/asset.usdz").rename(moved)
                for python in args.usd_python:
                    subprocess.run([python, Path(__file__).parent / "consumers/scan_delivery.py",
                                    moved, root / "gloss-tier/roughness.png"], check=True, timeout=60)
            if args.godot:
                relight(args.godot, Path(tmp))
    finally:
        client.close()
