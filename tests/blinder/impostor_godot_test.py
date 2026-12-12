#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Godot 4 card for one baked Lumen Lane tree.

The tree is compiled and baked through MCP with ``--no-python``.
``--installed`` reads the recipe and adapter from the binary's agent-kit.
``--godot`` runs the Compatibility consumer on an available display.
"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from agent_e2e_test import McpClient
from street_test import load_street


VIEWS = 8
RESOLUTION = 48
PADDING = 2
BOUNDARY = 22.5


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def select_view(yaw, step, count):
    return int(math.floor((float(yaw) % 360.0) / step + 0.5)) % count


def cross(left, right):
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def tree_spec(street):
    spec = street.recipe("tree")
    mesh = spec["objects"][0]
    if mesh["name"] != "Shell" or "Leaf" not in spec["materials"] or "Trunk" not in spec["materials"]:
        raise AssertionError("street recipe is not the modeled tree")
    if len(mesh["verts"]) < 200:
        raise AssertionError("street tree mesh is unexpectedly small")
    return spec


def check_manifest(body):
    # The handedness string is not evidence. The stored axes have to form the frame.
    for view in body["views"]:
        handed = cross(view["image_right"], view["image_up"])
        if dot(handed, view["camera_direction"]) < 0.99:
            raise AssertionError((view["azimuth_deg"], handed, view["camera_direction"]))
        if dot(view["image_up"], (0.0, 0.0, 1.0)) < 0.99:
            raise AssertionError(view["image_up"])
    step = body["selection"]["step_degrees"]
    count = len(body["views"])
    if select_view(0.0, step, count) != 0:
        raise AssertionError("azimuth 0")
    if select_view(BOUNDARY - 0.05, step, count) != 0:
        raise AssertionError("below boundary")
    if select_view(BOUNDARY, step, count) != 1:
        raise AssertionError("boundary index")
    if select_view(337.5, step, count) != 0:
        raise AssertionError("upper boundary")
    return step


def bake(client, spec, output):
    mesh = spec["objects"][0]
    client.tool("blinder_compile_scene", {"clear": True, "spec": spec})
    report, _ = client.tool("blinder_bake_impostor", {
        "output_dir": str(output),
        "target": mesh["name"],
        "views": VIEWS,
        "resolution": RESOLUTION,
        "padding": PADDING,
        "samples": 1,
        "holdout_azimuths": [BOUNDARY],
    })
    return report


def stage_bad(source, root):
    raw = (source / "impostor.json").read_bytes()
    manifest = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    atlas_hash = manifest["atlas"]["digest"]
    rewritten = root / "bad-manifest"
    rewritten.mkdir()
    mutated = json.loads((source / "impostor.json").read_text())
    mutated["views"][0]["azimuth_deg"] = float(mutated["views"][0]["azimuth_deg"]) + 3.0
    (rewritten / "impostor.json").write_text(json.dumps(mutated, sort_keys=True, separators=(",", ":")) + "\n")
    shutil.copyfile(source / "atlas.png", rewritten / "atlas.png")
    corrupt = root / "bad-atlas"
    corrupt.mkdir()
    shutil.copyfile(source / "impostor.json", corrupt / "impostor.json")
    blob = bytearray((source / "atlas.png").read_bytes())
    blob[40] ^= 0xFF
    (corrupt / "atlas.png").write_bytes(blob)
    return digest, atlas_hash, rewritten, corrupt


def play(godot, adapter, source, digest, atlas_hash, bad_manifest, bad_atlas, capture):
    project = capture.parent / "project"
    project.mkdir()
    (project / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="Impostor"\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
    )
    consumer = Path(__file__).resolve().parent / "consumers/impostor_godot.gd"
    env = os.environ.copy()
    env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    env["GALLIUM_DRIVER"] = "llvmpipe"
    result = subprocess.run(
        [
            godot, "--path", str(project),
            "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
            "--quit-after", "180", "--script", str(consumer), "--",
            str(adapter), str(source), digest, atlas_hash,
            str(bad_manifest), str(bad_atlas), str(capture), str(BOUNDARY),
        ],
        text=True, capture_output=True, timeout=180, env=env,
    )
    output = result.stdout + "\n" + result.stderr
    if (result.returncode != 0 or "PASS: impostor card" not in result.stdout
            or "FAIL:" in output or "SCRIPT ERROR:" in output):
        raise AssertionError(output)
    print(next(line for line in result.stdout.splitlines() if line.startswith("PASS:")))


def load_baked(source):
    raw = (source / "impostor.json").read_bytes()
    body = json.loads(raw)
    if body["atlas"].get("algorithm") != "sha256":
        raise AssertionError(body["atlas"])
    if "receipt" in body:
        unsigned = {key: value for key, value in body.items() if key != "receipt"}
        if body["receipt"] != hashlib.sha256(canonical(unsigned)).hexdigest():
            raise AssertionError("manifest receipt does not match its body")
    file_hash = hashlib.sha256((source / "atlas.png").read_bytes()).hexdigest()
    if file_hash != body["atlas"]["digest"]:
        raise AssertionError("atlas hash does not match the manifest")
    if body["target"] != "Shell" or body["members"] != ["Shell"]:
        raise AssertionError(body["members"])
    if not (source / "holdout_0.png").is_file():
        raise AssertionError("missing holdout")
    check_manifest(body)
    return hashlib.sha256(raw).hexdigest(), file_hash


def compare_switch(godot, adapter, root, glb, client, original):
    """Capture only lattice views. Never supply the withheld directions to the packer."""
    script = Path(__file__).resolve().parent / "consumers/impostor_switch.gd"
    project = root / "project"
    source, matched = root / "baked", root / "matched"
    trials = []
    report = original
    for package in (source, matched):
        command = [
            godot, "--path", str(project), "--rendering-method", "gl_compatibility",
            "--audio-driver", "Dummy", "--quit-after", "180", "--script", str(script), "--",
            str(adapter), str(package), report["manifest_digest"], report["atlas_digest"], str(glb),
        ]
        if package == source:
            command.append(str(root / "captures"))
        run = subprocess.run(command, text=True, capture_output=True, timeout=120,
                             env={**os.environ, "LIBGL_ALWAYS_SOFTWARE": "1", "GALLIUM_DRIVER": "llvmpipe"})
        assert run.returncode == 0 and "SCRIPT ERROR:" not in run.stderr, run.stdout + run.stderr
        rows = [json.loads(line[7:]) for line in run.stdout.splitlines() if line.startswith("SWITCH ")]
        assert [angle for angle, _, _ in rows] == [0, 22.5, 67.5, 157.5], run.stdout
        print(package.name, "angle / near, far draws and triangles / IoU, encoded RGB MAE:", rows)
        for angle, (near, far), (iou, error) in rows:
            assert near == [4, 462] and far == [1, 2] and iou > .8, (angle, near, far, iou)
        trials.append([row[2][1] for row in rows])
        if package == source:
            captures = next(json.loads(line[9:]) for line in run.stdout.splitlines() if line.startswith("CAPTURES "))
            assert [c["azimuth_deg"] for c in captures] == list(range(0, 360, 45))
            report, _ = client.tool("blinder_repack_impostor", {
                "source_dir": str(source), "manifest_digest": original["manifest_digest"],
                "output_dir": str(matched), "captures": captures,
            })
            print("Registration:", report["silhouette_iou"])
    baseline, revised = trials
    assert revised[0] < .02 and sum(revised[1:]) < sum(baseline[1:]), trials


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--godot")
    parser.add_argument("--installed", action="store_true", help="Use the installed agent-kit")
    args = parser.parse_args()
    street, kit = load_street(args.binary, args.installed)
    spec = tree_spec(street)
    adapter = kit / "blinder_impostor.gd"
    if not adapter.is_file():
        raise AssertionError(f"Missing adapter: {adapter}")
    with tempfile.TemporaryDirectory(prefix="blinder_impostor_godot_") as tmp:
        root = Path(tmp)
        baked = root / "baked"
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
            if "blinder_bake_impostor" not in names or "blinder_run_python" in names:
                raise AssertionError("MCP python gate or impostor tool is missing")
            report = bake(client, spec, baked)
            if args.godot:
                glb_dir = root / "game"
                asset, _ = client.tool("blinder_publish_asset", {"profile": "gltf_game", "output_dir": str(glb_dir)})
                glb = glb_dir / asset["file"]
        finally:
            client.close()
        digest, atlas_hash = load_baked(baked)
        if report.get("manifest_digest") != digest or report.get("atlas_digest") != atlas_hash:
            raise AssertionError(report)
        holdout = report["holdouts"][0]
        if holdout["azimuth_deg"] != BOUNDARY or holdout["file"] != "holdout_0.png":
            raise AssertionError(holdout)
        print(f"baked street tree views={report['views']} manifest_digest={digest[:12]}")
        if not args.godot:
            return
        file_digest, file_atlas, bad_manifest, bad_atlas = stage_bad(baked, root)
        if (file_digest, file_atlas) != (digest, atlas_hash):
            raise AssertionError("staged digests drifted from the bake")
        capture = root / "capture"
        capture.mkdir()
        play(args.godot, adapter, baked, digest, atlas_hash, bad_manifest, bad_atlas, capture)
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            compare_switch(args.godot, adapter, root, glb, client, report)
        finally:
            client.close()


if __name__ == "__main__":
    main()
