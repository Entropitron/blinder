#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Verify the rolling courier with an independently weighted coat tail."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient
from courier_test import CLIPS, GENERATOR, HERE, publish_usd, read_glb


def publish(args, root):
    kit = Path(args.binary).resolve().parent / "agent-kit/courier.py" if args.installed else GENERATOR
    source = root / "sable.blinder.json"
    source.write_bytes(subprocess.check_output([sys.executable, kit, "--roll", "--coat"]))
    document = json.loads(source.read_text())
    mesh = next(obj for obj in document["objects"] if obj["name"] == "CoatTail")
    locks = document["rigs"][0]["bindings"][0]["weight_locks"]
    assert sorted(i for lock in locks for i in lock["vertices"]) == list(range(len(mesh["verts"])))
    assert all(abs(sum(lock["weights"].values()) - 1) < 1e-6 for lock in locks)
    pelvis = next(track["keyframes"] for track in document["animation"] if track["target"] == "Pelvis")
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(source)})
        motion, _ = client.tool("blinder_inspect_motion", {
            "armature": "SableCoat", "frames": {str(i): i for i in (1, 7, 19, 25, 31, 43, 49)},
            "max_influences": 3,
        })
        assert motion["passed"], motion["findings"][:5]
        weights, = motion["weights"]
        assert weights["unweighted"] == 0 and weights["max_influences_seen"] == 3
        depth = {}
        for sample in motion["samples"]:
            frame = int(sample["name"])
            waist = next(item["head"] for item in sample["joints"] if item["name"] == "Waist")
            assert math.dist(waist, pelvis[frame - 1]["location"]) < .0001
            box = next(item["bounds_world"] for item in sample["meshes"] if item["mesh"] == "CoatTail")
            depth[frame] = box["min"][1]
        assert depth[7] - depth[19] > .04, depth
        assert max(abs(depth[1] - depth[i]) for i in (25, 49)) < 1e-6
        report, _ = client.tool("blinder_publish_asset", {
            "profile": "gltf_game", "batch_rigid": True, "options": {"export_armature_object_remove": True},
            "clips": CLIPS, "required": ["animation", "morphs"], "output_dir": str(root / "game"),
            "budgets": {"max_triangles": 4916, "max_draws": 10, "max_influences": 3, "max_joints": 36},
        })
        geometry = report["realtime"]["geometry"]
        assert geometry["triangles"] == geometry["visible_triangles"] == 4916
        assert report["batch"]["primitives_before"] == 52 and geometry["draws"] == 10
        assert "sable.coattail" in report["runtime"]["bindings"]
        asset = root / "game/asset.glb"
        assert client.tool("blinder_verify_runtime", {"filepath": str(asset)})[0]["ok"]
        doc, _ = read_glb(asset)
        assert [len(skin["joints"]) for skin in doc["skins"]] == [4, 32]
        assert [clip["name"] for clip in doc["animations"]] == ["Walk", "Wave"]
        assert all(any(c["target"]["path"] == "weights" for c in clip["channels"]) for clip in doc["animations"])
        publish_usd(client, root / "usd")
        print("Sable: 4916 triangles, 52 → 10 draws; coat depth at sampled keys (m):", depth)
    finally:
        client.close()
    if args.consumers:
        subprocess.run(["node", HERE / "consumers/courier_roll.mjs", asset], check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        publish(args, args.output.resolve())
    else:
        with tempfile.TemporaryDirectory() as folder:
            publish(args, Path(folder))
