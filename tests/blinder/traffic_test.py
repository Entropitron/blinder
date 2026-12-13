#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build, move and replay a shared courier crowd and two rolling vans on Lumen Lane."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb
from gltf_texture_transform_test import scene as triangle
from street_actor_test import _require_clean, kit_dir, publish_actor
import street_test

HERE = Path(__file__).resolve().parent
TOOL = "blinder_compile_actors"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_clocks(client, root):
    # Hand-pack a non-one-second turn. Its final quaternion has the opposite
    # sign from the first; that is a closed loop. Accessor bounds are not a clock.
    doc, payload = triangle()
    doc["scenes"][0]["extras"]["blinder_runtime"] = {
        "id": "fan", "version": 1, "components": {"game:locomotion": {"Turn": {"translation_m_yup": [0, 0, -2]}}},
    }
    view, track = len(doc["bufferViews"]), len(doc["accessors"])
    doc["bufferViews"].extend([
        {"buffer": 0, "byteOffset": len(payload), "byteLength": 12},
        {"buffer": 0, "byteOffset": len(payload) + 12, "byteLength": 48},
    ])
    doc["accessors"].extend([
        {"bufferView": view, "type": "SCALAR", "componentType": 5126, "count": 3, "min": [0], "max": [99]},
        {"bufferView": view + 1, "type": "VEC4", "componentType": 5126, "count": 3},
    ])
    doc["buffers"][0]["byteLength"] = len(payload) + 60
    doc["animations"] = [{"name": "Turn", "samplers": [{"input": track, "output": track + 1}],
                          "channels": [{"sampler": 0, "target": {"node": 0, "path": "rotation"}}]}]
    path, out = root / "turn.glb", root / "turn"
    spec = {"id": "fan", "clip": "Turn", "size": [1, 1, 1], "glb": str(path)}
    actor = {"id": "one", "prototype": "fan", "position": [0, 0, 0]}
    request = {"horizon_s": 1, "instances": [actor], "prototypes": [spec], "output_dir": str(out)}

    def write(middle=1.25, last=(0, 0, 0, -1)):
        path.write_bytes(glb(doc, payload + struct.pack("<15f", 0, middle, 2.5, 0, 0, 0, 1, 1, 0, 0, 0, *last)))

    def rejected(error):
        reply = client.call("tools/call", {"name": TOOL, "arguments": request})["result"]
        assert reply["isError"] and error in reply["content"][0]["text"] and not out.exists(), reply

    write(middle=2.5)
    rejected("strictly increasing")
    write(last=(1, 0, 0, 0))
    rejected("endpoint mismatch")
    doc["images"].append({"uri": "unpacked.png"})
    write()
    rejected("self-contained")
    doc["images"].pop()
    write()
    # One physical file can supply independent prototype choices.
    request["prototypes"].append({**spec, "id": "fan2"})
    request["instances"].append({**actor, "id": "two", "prototype": "fan2", "position": [2, 0, 0]})
    request["instances"].append({**actor, "id": "three", "position": [4, 0, 0]})
    # Both prototypes share one imported digest. Charge its 1x1 RGB image once,
    # not once per prototype, instance or texture slot.
    limited = client.tool(TOOL, {**request, "budgets": {"max_resident_bytes": 2}})[0]
    assert not limited["ok"] and limited["estimates"]["resident_bytes"] == 3 and not out.exists()
    report = client.tool(TOOL, request)[0]
    assert report["glbs"] == 1 and report["published"] and len(list(out.glob("*.glb"))) == 1
    assert report["estimates"]["glb_bytes"] == path.stat().st_size
    assert all(p["duration_s"] == 2.5 for p in json.loads((out / "actors.json").read_bytes())["prototypes"])
    budget = client.tool("blinder_analyze_world_path", {
        "world_dir": str(root / "world"), "load_aabbs": [[[80, 0, 0], [81, 5, 1]]],
        "actors": {"directory": str(out), "manifest_sha256": report["manifest_sha256"]},
        "budgets": {"max_staging_bytes": 2},
    })[0]
    assert not budget["ok"] and budget["peak"]["staging_bytes"] == budget["peak"]["resident_bytes"] == 3
    assert budget["peak"]["draws"] == 3 and budget["unique_glbs"] == 1


def layout(root):
    def prototype(name, clip, size):
        path = root / name / "asset.glb"
        return {"id": name, "glb": str(path), "expected_sha256": digest(path), "size": size, "clip": clip}

    people = []
    for i in range(12):
        east = i < 6
        people.append({
            "id": f"walker.{i:02}", "prototype": "courier", "yaw_degrees": -90 if east else 90,
            "position": [1 + i * 2.7 if east else 17 - (i - 6) * 2.7, .1, 3.05 if east else 4.25],
            "phase": i / 12, "speed": .9 + (i % 5) * .05, "components": {"street:lane": int(east)},
        })
    return {
        "horizon_s": 4, "world_dir": str(root / "world"),
        "prototypes": [prototype("courier", "Walk", [.8, 1.8, .85]), prototype("van", "Roll", [1.6, 2.1, 3.6])],
        "instances": people + [
            {"id": "parcel.east", "prototype": "van", "position": [3.8, .08, 7.6], "yaw_degrees": -90},
            {"id": "parcel.west", "prototype": "van", "position": [14.2, .08, 10.55], "yaw_degrees": 90,
             "phase": .3, "speed": 1.1},
        ],
    }


def check_conflicts(client, request, root):
    output = root / "refused"
    courier = request["prototypes"][0]
    spec = {"output_dir": str(output), "horizon_s": 4, "prototypes": [courier]}
    a = {"id": "a", "prototype": "courier", "yaw_degrees": -90, "position": [0, 0, 0]}
    b = {"id": "b", "prototype": "courier", "yaw_degrees": 90, "position": [2, 0, 0]}

    def reject(message, **changes):
        args = {**spec, "instances": [a, b], **changes}
        response = client.call("tools/call", {"name": TOOL, "arguments": args})["result"]
        assert response["isError"] and message in response["content"][0]["text"], response
        assert not output.exists()

    reject("Duplicate actor", instances=[a, a])
    reject("used prototype", instances=[{**a, "prototype": "unknown"}])
    reject("game:locomotion", prototypes=[{**courier, "clip": "Wave"}])
    reject("Stale actor", prototypes=[{**courier, "expected_sha256": "0" * 64}])
    reject("positive box", prototypes=[{**courier, "size": [0, 1, 1]}])
    reject("must be less than 1", instances=[a, {**b, "phase": 1}])
    reject("must be greater than 0", instances=[a, {**b, "speed": 0}])
    reject("conflicts with world", world_dir=request["world_dir"], instances=[{**a, "id": "shop.0"}])

    # Both endpoints clear. The overlapping interval lies strictly inside this one leg.
    blocked = client.tool(TOOL, {**spec, "instances": [a, b]})[0]
    hit = blocked["first_hit"]
    assert not blocked["ok"] and not blocked["published"] and not output.exists()
    assert {hit["actor"], hit["other"]} == {"a", "b"} and hit["static_box"] is None
    assert abs(hit["enter_s"] - (2 - .85) / .88) < 1e-7 and abs(hit["exit_s"] - (2 + .85) / .88) < 1e-7
    for position in ([2, 0, .8], [2, 1.8, 0]):
        clear = client.tool(TOOL, {"prototypes": [courier], "horizon_s": 4,
                                   "instances": [a, {**b, "position": position}]})[0]
        assert clear["ok"] and not clear["published"], clear
    # Start at the step height so that only the pier blocks this path.
    pier = {"id": "across", "prototype": "courier", "position": [.825, .26, 1.5]}
    hit = client.tool(TOOL, {**spec, "world_dir": request["world_dir"], "instances": [pier]})[0]["first_hit"]
    assert hit["other"] == "shop.0" and hit["static_box"] == "pier_west" and not output.exists(), hit
    assert abs(hit["enter_s"] - (1.5 - .07 - .425) / .44) < 1e-7

    # Exercise the full layer limit. A collision between only the last two actors,
    # diagonally across the grid, must survive the swept-envelope filter.
    walkers = [{**a, "id": f"w{i:03}", "position": [i % 32 * 1.5, .1, 4 + (i // 32) * 2.0]}
               for i in range(512)]
    group = {"horizon_s": 4, "world_dir": request["world_dir"], "prototypes": [courier], "instances": walkers}
    clear = client.tool(TOOL, group)[0]
    assert clear["ok"] and clear["glbs"] == 1 and clear["estimates"]["draws"] == 512 * 8
    theta = math.radians(30)
    walkers[-2].update(position=[0, .1, 40], yaw_degrees=30)
    walkers[-1].update(position=[-2 * math.sin(theta), .1, 40 - 2 * math.cos(theta)], yaw_degrees=210)
    hit = client.tool(TOOL, group)[0]["first_hit"]
    assert {hit["actor"], hit["other"]} == {"w510", "w511"}
    assert abs(hit["enter_s"] - (2 - .85) / .88) < 1e-7


def check_path(client, root, estimates):
    tool = "blinder_analyze_world_path"
    block = [[0, 0, -4], [18, 5, 13]]
    empty = [[80, 0, 0], [81, 5, 1]]
    args = {"world_dir": str(root / "world"), "load_aabbs": [block, empty, block], "batch_points": True}
    baseline = client.tool(tool, args)[0]
    manifest = root / "traffic/actors.json"
    pin = {"directory": str(manifest.parent), "manifest_sha256": digest(manifest)}
    first_load = manifest.stat().st_size + estimates["glb_bytes"]
    combined = client.tool(tool, {**args, "actors": pin})[0]
    assert combined["ok"] and combined["unique_glbs"] == baseline["unique_glbs"] + 2
    assert combined["total_load_bytes"] == baseline["total_load_bytes"] + first_load
    assert combined["steps"][1]["cells"] == 0 and combined["steps"][1]["instances"] == 14
    for i, (before, after) in enumerate(zip(baseline["steps"], combined["steps"])):
        for key in ("load", "unload", "prior_sha256", "cells", "collision_boxes"):
            assert before[key] == after[key], key
        for key in ("draws", "triangles", "resident_bytes"):
            assert after[key] == before[key] + estimates[key], key
        assert after["staging_bytes"] == before["staging_bytes"] + estimates["resident_bytes"]
        assert after["load_bytes"] == before["load_bytes"] + (0 if i else first_load)
    limited = client.tool(tool, {**args, "actors": pin, "budgets": {"max_draws": combined["peak"]["draws"] - 1}})[0]
    assert not limited["ok"] and [e["step"] for e in limited["budget_errors"]] == [0, 2]
    for change, reason in (({"manifest_sha256": "0" * 64}, "Stale actor manifest"),
                           ({"directory": str(root / "stale")}, "stale world GLB")):
        response = client.call("tools/call", {"name": tool, "arguments": {**args, "actors": {**pin, **change}}})
        assert response["result"]["isError"] and reason in response["result"]["content"][0]["text"], response
    print("Combined peak:", combined["peak"])


def compile_layer(client, root):
    request = layout(root)
    check_conflicts(client, request, root)
    preview = client.tool(TOOL, request)[0]
    assert preview["ok"] and not preview["published"] and preview["static_instances_without_boxes"] == 22, preview
    assert (preview["instances"], preview["prototypes"], preview["glbs"]) == (14, 2, 2)
    estimates = preview["estimates"]
    assert estimates["glb_bytes"] == sum(Path(p["glb"]).stat().st_size for p in request["prototypes"])
    assert estimates["triangles"] > 12 * 4844 and estimates["draws"] > 12 * 8, estimates
    budgets = {"max_" + key: value for key, value in estimates.items()}
    staged = root / "out"
    request["output_dir"] = str(staged)
    for key in ("max_glb_bytes", "max_draws", "max_triangles"):
        bad = client.tool(TOOL, {**request, "budgets": {key: budgets[key] - 1}})[0]
        assert not bad["ok"] and not staged.exists() and bad["budget_errors"][0]["budget"] == key
    result = client.tool(TOOL, {**request, "budgets": budgets})[0]
    assert result["ok"] and result["published"] and result["estimates"] == estimates
    traffic = staged.rename(root / "traffic")
    manifest = traffic / "actors.json"
    assert result["manifest_sha256"] == digest(manifest)
    data = json.loads(manifest.read_bytes())
    assert data["schema"] == "blinder.actors.v1" and len(data["instances"]) == 14
    assert data["instances"][-1]["components"]["street:lane"] == 0
    for proto, spec in zip(data["prototypes"], request["prototypes"]):
        assert proto["sha256"] == digest(traffic / proto["file"]) == spec["expected_sha256"]
        assert proto["duration_s"] == 1
        distance = .44 if proto["id"] == "courier" else math.tau * .3
        assert math.dist(proto["translation_m_yup"], [0, 0, -distance]) < 1e-6
    # Caller order is not an identity. A replay must produce the same manifest.
    request["instances"].reverse()
    request["prototypes"].reverse()
    assert client.tool(TOOL, request)[0]["manifest_sha256"] == result["manifest_sha256"]
    stale = staged.rename(root / "stale")
    van = stale / data["prototypes"][1]["file"]
    van.write_bytes(van.read_bytes() + b"stale")
    check_path(client, root, estimates)
    print("Traffic:", result)


def run(binary, kit, root, args):
    street_test.run(binary, root, None, None, args.installed)
    publish_actor(binary, root, args.installed)
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check_clocks(client, root)
        scene = root / "van.blinder.json"
        scene.write_bytes(subprocess.check_output([sys.executable, kit / "van.py"]))
        client.tool("blinder_load_scene", {"filepath": str(scene)})
        client.tool("blinder_publish_asset", {
            "profile": "gltf_game", "batch_rigid": True, "required": ["animation"],
            "clips": [{"name": "Roll", "frame_start": 1, "frame_end": 25}], "output_dir": str(root / "van"),
        })
        compile_layer(client, root)
    finally:
        client.close()
    if args.consumers:
        subprocess.run(["node", HERE / "consumers/van.mjs", root / "van/asset.glb"], check=True, timeout=60)
    if args.godot:
        project = root / "project"
        project.mkdir()
        (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Lumen Lane"\n')
        command = [args.godot, "--path", project, "--audio-driver", "Dummy", "--rendering-method",
                   "gl_compatibility", "--quit-after", "450", "--script", HERE / "consumers/traffic.gd",
                   "--", kit, root]
        if args.output:
            command.append(root / "traffic.png")
        result = subprocess.run(command, text=True, capture_output=True, timeout=180)
        _require_clean(result, "PASS: traffic")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    args = parser.parse_args()
    binary = str(Path(shutil.which(args.binary) or args.binary).resolve())
    kit = kit_dir(binary, args.installed)
    if args.output:
        args.output.mkdir(parents=True)
        run(binary, kit, args.output.resolve(), args)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            run(binary, kit, Path(tmp), args)
