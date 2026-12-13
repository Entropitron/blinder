#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise native pose-aware reduction with independent playback and surface sampling."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

from agent_e2e_test import McpClient
from quadruped_test import CLIPS, GENERATOR, HERE, check_glb, load_generator


def session(binary):
    client = McpClient(binary, "--no-python")
    client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
    return client


def package(client, directory):
    report, _ = client.tool("blinder_publish_asset", {
        "profile": "gltf_game", "options": {"export_armature_object_remove": True},
        "clips": CLIPS, "required": ["animation"], "output_dir": str(directory),
        "budgets": {"max_triangles": 4032, "max_draws": 12, "max_influences": 4},
    })
    assert "pebble.body" in report["runtime"]["bindings"]
    path = directory / "asset.glb"
    assert client.tool("blinder_verify_runtime", {"filepath": str(path)})[0]["ok"]
    check_glb(path)
    return path


def check(args, root):
    source, reduced = root / "source.blinder.json", root / "lower.blinder.json"
    generator = Path(args.binary).resolve().parent / "agent-kit/quadruped.py" if args.installed else GENERATOR
    document, _ = load_generator(generator).recipe()
    original = json.dumps(document)
    source.write_text(original)
    client = session(args.binary)
    try:
        client.tool("blinder_load_scene", {"filepath": str(source)})
        request = {"target": "Body", "filepath": str(source), "output": str(reduced),
                   "protect_materials": ["Pad"], "frames": [1, 7, 13, 19, 31, 43],
                   "ratio": .5, "error_limit": .035, "max_deviation": .005}
        for bad in ({"frames": [1, 1]}, {"protect_materials": ["Missing"]}, {"target": "Clock"},
                    {"protect_materials": document["objects"][0]["material_slots"]}):
            reply = client.call("tools/call", {"name": "blinder_derive_pose_lod", "arguments": {**request, **bad}})
            assert reply["result"]["isError"] and not reduced.exists()
        report, _ = client.tool("blinder_derive_pose_lod", request)
        print(report)
        assert report["triangles"] < report["source_triangles"] * .8 and report["protected_vertices"] > 0
        assert report["target_met"] == (report["triangles"] <= math.ceil(request["ratio"] * report["source_triangles"]))
        assert source.read_text() == original
        low = json.loads(reduced.read_text())
        for field in ("animation", "runtime", "materials"):
            assert low[field] == document[field]
        assert low["rigs"][0]["poses"] == document["rigs"][0]["poses"]
        locks = low["rigs"][0]["bindings"][0]["weight_locks"]
        assert sorted(i for row in locks for i in row["vertices"]) == list(range(report["vertices"]))
        high = package(client, root / "high")
        # Authored UV seams have a different path from automatic untextured charts.
        body = document["objects"][0]
        body["uvs"] = [[body["verts"][i][0] + .5, body["verts"][i][2]] for f in body["faces"] for i in f]
        body["uvs"][0] = [.123, .456]
        del body["sharp_angle_deg"]
        body["sharp_edges"] = [body["faces"][-1][:2]]
        body["groups"] = {"tip": [len(body["faces"]) - 1], "ends": [0, len(body["faces"]) - 1]}
        chart = root / "chart.blinder.json"
        chart.write_text(json.dumps(document))
        client.tool("blinder_load_scene", {"filepath": str(chart)})
        stale = client.call("tools/call", {"name": "blinder_derive_pose_lod",
                            "arguments": {**request, "output": str(root / "stale.blinder.json")}})
        assert stale["result"]["isError"] and not (root / "stale.blinder.json").exists()
        out = root / "tiled.blinder.json"
        charts, _ = client.tool("blinder_derive_pose_lod", {**request, "filepath": str(chart), "output": str(out)})
        assert charts["uv_policy"] == "preserved"
        obj = json.loads(out.read_text())["objects"][0]
        assert len(obj["uvs"]) == 3 * len(obj["faces"])
        assert any(abs(u - .123) + abs(v - .456) < 1e-6 for u, v in obj["uvs"])
        assert [obj["verts"][i] for i in obj["sharp_edges"][0]] == [body["verts"][i] for i in body["sharp_edges"][0]]
        assert set(obj["groups"]["tip"]) < set(obj["groups"]["ends"])
        for name, indices in body["groups"].items():
            original = {tuple(body["verts"][i]) for face in indices for i in body["faces"][face]}
            remapped = {tuple(obj["verts"][i]) for face in obj["groups"][name] for i in obj["faces"][face]}
            assert remapped == original
        stacked = json.loads(chart.read_text())
        chart_body = stacked["objects"][0]
        atlas = chart_body.pop("uvs")
        chart_body["uv_layers"] = [
            {"name": "UVMap", "uvs": atlas, "active_render": True},
            {"name": "Light", "uvs": [[u + 1, v + 2] for u, v in atlas], "active": True},
        ]
        multi = root / "multi.blinder.json"
        multi.write_text(json.dumps(stacked))
        client.tool("blinder_load_scene", {"filepath": str(multi)})
        mout = root / "multi-low.blinder.json"
        multi_report, _ = client.tool("blinder_derive_pose_lod",
                                      {**request, "filepath": str(multi), "output": str(mout)})
        assert multi_report["uv_policy"] == "preserved"
        multi_obj = json.loads(mout.read_text())["objects"][0]
        assert "uvs" not in multi_obj
        assert [item["name"] for item in multi_obj["uv_layers"]] == ["UVMap", "Light"]
        assert multi_obj["uv_layers"][0].get("active", False) is False
        assert multi_obj["uv_layers"][0]["active_render"] is True and multi_obj["uv_layers"][1]["active"] is True
        assert multi_obj["uv_layers"][1].get("active_render", False) is False
        assert all(len(item["uvs"]) == 3 * len(multi_obj["faces"]) for item in multi_obj["uv_layers"])
        assert any(abs(u - .123) + abs(v - .456) < 1e-6 for u, v in multi_obj["uv_layers"][0]["uvs"])
        assert any(abs(u - 1.123) + abs(v - 2.456) < 1e-6 for u, v in multi_obj["uv_layers"][1]["uvs"])
    finally:
        client.close()

    client = session(args.binary)
    try:
        client.tool("blinder_load_scene", {"filepath": str(reduced)})
        lower = package(client, root / "low")
        if args.usd_python:
            client.tool("blinder_publish_asset", {"profile": "usd_arkit", "options": {"export_animation": True},
                                                  "required": ["animation"], "output_dir": str(root / "usd")})
    finally:
        client.close()
    if args.godot:
        project = root / "project"
        project.mkdir()
        (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Pebble"\n')
        for path in (high, lower):
            result = subprocess.run([
                args.godot, "--path", project, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
                "--quit-after", "140", "--script", HERE / "consumers/courier.gd", "--", path, path.parent, "Pebble",
            ], text=True, capture_output=True, timeout=90)
            print(result.stdout)
            assert not result.returncode and "ERROR:" not in result.stderr, result.stderr
            count = json.loads((path.parent / "delivery.json").read_text())["realtime"]["geometry"]["triangles"]
            for clip in ("Walk", "Idle"):
                assert f"PEBBLE {clip} 12 draws, {count} triangles" in result.stdout
        subprocess.run([args.binary, "--python-exit-code", "1", "--python", HERE / "consumers/compare_lod.py",
                        "--", "--frames", root],
                       check=True, timeout=60)
    if args.consumers:
        samples = []
        for path in (high, lower):
            samples.append(path.with_suffix(".json"))
            subprocess.run(["node", HERE / "consumers/quadruped.mjs", path, samples[-1]], check=True)
        subprocess.run([args.binary, "--python-exit-code", "1", "--python", HERE / "consumers/compare_lod.py",
                        "--", *samples], check=True, timeout=60)
        if args.usd_python:
            subprocess.run([args.usd_python, HERE / "consumers/quadruped.py", root / "usd/asset.usdz", samples[1]],
                           check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--usd-python")
    args = parser.parse_args()
    if args.usd_python and not args.consumers:
        parser.error("--usd-python requires --consumers")
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        if args.output:
            folder = args.output.resolve()
            folder.mkdir(parents=True)
        check(args, folder)
