#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Load Pebble, publish a skinned trot and idle, and check paws plus deformation.

The body is one diffusion-skinned mesh on a real armature. Walk and Idle are
named glTF clips. USD publishes the same take with animation enabled. Rigid
batching is refused because the armature already skins the mesh.

    python3 tests/blinder/quadruped_test.py /path/to/blinder
"""

import argparse
import importlib.util
import json
import math
import struct
import subprocess
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient


HERE = Path(__file__).resolve().parent
GENERATOR = HERE.parents[1] / "scripts/blinder_agent_kit/quadruped.py"
CLIPS = [
    {"name": "Walk", "frame_start": 1, "frame_end": 25},
    {"name": "Idle", "frame_start": 25, "frame_end": 49},
]
PLANT = 1
SWING = 19
IDLE = 31


def load_generator(path):
    spec = importlib.util.spec_from_file_location("pebble_quadruped", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_recipe(document, solves):
    rig = document["rigs"][0]
    assert rig["name"] == "Pebble"
    binding = rig["bindings"][0].copy()
    locks = binding.pop("weight_locks")
    assert len(locks) == 9
    assert binding == {
        "mesh": "Body", "method": "diffusion", "falloff": 2.0, "max_influences": 4,
    }
    assert len(rig["bones"]) >= 20
    assert {bone["name"] for bone in rig["bones"]} >= {"Pelvis", "Tail4", "Toe_FL", "Toe_HR"}
    ids = [node["id"] for node in document["runtime"]["nodes"]]
    assert len(ids) == len(set(ids)) == 5
    assert document["runtime"]["scene"]["id"] == "pebble"
    by_id = {node["id"]: node for node in document["runtime"]["nodes"]}
    assert by_id["pebble.contact_fl"]["components"]["game:contact"]["side"] == "left"
    assert by_id["pebble.contact_hr"]["components"]["game:contact"]["limb"] == "hind"
    tracks = {track["target"]: track for track in document["animation"]}
    assert tracks["Clock"]["frame_start"] == 1 and tracks["Clock"]["frame_end"] == 49
    loop = json.dumps(solves[1][0], sort_keys=True)
    for frame in (25, 49):
        assert json.dumps(solves[frame][0], sort_keys=True) == loop
    motion = document["runtime"]["scene"]["components"]["game:motion"]
    assert motion["ankle_error_mm"] < 0.2
    assert motion["lowest_contact_mm"] > -0.2
    assert motion["swing_contact_mm"] > 12
    # Idle wag must move the tail tip off the sagittal plane.
    _, plant, _ = solves[PLANT]
    _, idle, _ = solves[IDLE]
    assert abs(idle["Tail4"]["tail"][0] - plant["Tail4"]["tail"][0]) > 0.04
    print(
        f"Recipe: {len(rig['bones'])} bones, {len(rig['poses'])} poses, "
        f"ankle {motion['ankle_error_mm']} mm, swing paw {motion['swing_contact_mm']} mm"
    )


def read_glb(path):
    data = Path(path).read_bytes()
    assert data[:4] == b"glTF"
    offset = 12
    length, kind = struct.unpack_from("<I4s", data, offset)
    document = json.loads(data[offset + 8:offset + 8 + length])
    offset += 8 + length
    length, kind = struct.unpack_from("<I4s", data, offset)
    assert kind == b"BIN\0"
    return document, data[offset + 8:offset + 8 + length]


def accessor_values(document, blob, index):
    accessor = document["accessors"][index]
    view = document["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[accessor["type"]]
    count = accessor["count"]
    kind = accessor["componentType"]
    normalized = accessor.get("normalized", False)
    if kind == 5126:
        values = struct.unpack_from(f"<{count * width}f", blob, start)
        scale = 1.0
    elif kind == 5123:
        values = struct.unpack_from(f"<{count * width}H", blob, start)
        scale = 1 / 65535 if normalized else 1.0
    elif kind == 5121:
        values = struct.unpack_from(f"<{count * width}B", blob, start)
        scale = 1 / 255 if normalized else 1.0
    else:
        raise AssertionError(f"unexpected component type {kind}")
    if scale != 1.0:
        values = tuple(value * scale for value in values)
    return values, width


def quat_gap(left, right):
    same = sum((left[i] - right[i]) ** 2 for i in range(4))
    flip = sum((left[i] + right[i]) ** 2 for i in range(4))
    return math.sqrt(min(same, flip))


def check_glb(path):
    document, blob = read_glb(path)
    assert document.get("skins"), "expected a deform skin"
    joint_names = [document["nodes"][index].get("name") for index in document["skins"][0]["joints"]]
    assert {"Pelvis", "Tail4", "Toe_FL", "Head"} <= set(joint_names), joint_names
    names = [clip["name"] for clip in document["animations"]]
    assert names == ["Walk", "Idle"], names
    ends = []
    for clip in document["animations"]:
        assert len(clip["channels"]) >= 8, clip["name"]
        ends.append([])
        for sampler in clip["samplers"]:
            times, _ = accessor_values(document, blob, sampler["input"])
            values, width = accessor_values(document, blob, sampler["output"])
            assert len(times) == 25, (clip["name"], len(times))
            assert abs(times[0]) < 1e-5
            first, last = values[:width], values[-width:]
            gap = quat_gap(first, last) if width == 4 else max(abs(a - b) for a, b in zip(first, last))
            assert gap < 1e-4, (clip["name"], gap)
            ends[-1].append((first, last, width))
    for walk, idle in zip(ends[0], ends[1]):
        width = walk[2]
        for sample in (walk[0], walk[1], idle[0], idle[1]):
            gap = quat_gap(sample, walk[0]) if width == 4 else max(abs(a - b) for a, b in zip(sample, walk[0]))
            assert gap < 1e-4, gap
    blended = 0
    weighed = 0
    for mesh in document["meshes"]:
        for primitive in mesh["primitives"]:
            weights = primitive["attributes"].get("WEIGHTS_0")
            joints = primitive["attributes"].get("JOINTS_0")
            if weights is None:
                continue
            assert joints is not None
            values, width = accessor_values(document, blob, weights)
            assert width == 4
            weighed += len(values) // 4
            for index in range(0, len(values), 4):
                ordered = sorted(values[index:index + 4])
                if ordered[-2] > 0.02:
                    blended += 1
    assert weighed > 100, weighed
    assert blended > 20, blended
    print(f"GLB: Walk/Idle, {len(joint_names)} joints, {blended}/{weighed} blended vertices")


def publish(args, root, document, solves):
    recipe_path = root / "pebble.blinder.json"
    recipe_path.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.notify("notifications/initialized")
        loaded, _ = client.tool("blinder_load_scene", {"filepath": str(recipe_path)})
        assert loaded["rigs"][0]["bone_count"] >= 20, loaded["rigs"]
        blocked, _ = client.tool("blinder_plan_delivery", {"profile": "gltf_game", "batch_rigid": True})
        assert any("armature" in item.lower() for item in blocked["blocked"]), blocked["blocked"]
        named, _ = client.tool("blinder_plan_delivery", {"profile": "usd_arkit", "clips": CLIPS})
        assert named["blocked"], named
        game = {
            "profile": "gltf_game",
            "options": {"export_armature_object_remove": True},
            "clips": CLIPS,
            "required": ["animation"],
            "output_dir": str(root / "game"),
            "budgets": {
                "max_triangles": 5000,
                "max_joints": 48,
                "max_influences": 4,
                "max_draws": 12,
            },
        }
        report, _ = client.tool("blinder_publish_asset", game)
        assert "pebble.body" in report["runtime"]["bindings"]
        assert "pebble.contact_fl" in report["runtime"]["bindings"]
        inventory, _ = client.tool("blinder_inspect_gltf", {"filepath": str(root / "game/asset.glb")})
        assert [clip["name"] for clip in inventory["clips"]] == ["Walk", "Idle"]
        verified, _ = client.tool("blinder_verify_runtime", {"filepath": str(root / "game/asset.glb")})
        assert verified["ok"], verified
        targets = []
        for label, sample, lifted in (
            ("FL", "plant", False),
            ("HR", "plant", False),
            ("FL", "swing", True),
            ("FR", "swing", False),
        ):
            frame = {"plant": PLANT, "swing": SWING}[sample]
            point = solves[frame][2][label]
            targets.append({
                "name": f"Contact_{label}",
                "frame": sample,
                "kind": "socket",
                "position": [round(value, 6) for value in point],
                "tolerance": 0.012,
            })
            if lifted:
                assert point[2] > 0.02
            else:
                assert abs(point[2]) < 1e-3
        motion, _ = client.tool("blinder_inspect_motion", {
            "armature": "Pebble",
            "frames": {"plant": PLANT, "swing": SWING, "idle": IDLE},
            "targets": targets,
            "max_influences": 4,
            "discontinuity": 8,
        })
        if not motion["passed"]:
            print(json.dumps({"findings": motion["findings"][:8], "targets": motion["targets"]}, indent=2))
        assert motion["passed"], motion["summary"]
        weights = motion["weights"][0]
        assert weights["max_influences_seen"] >= 2, weights
        assert weights["unweighted"] == 0, weights
        samples = {sample["name"]: sample for sample in motion["samples"]}
        def joint(sample, name):
            return next(item for item in samples[sample]["joints"] if item["name"] == name)
        plant_tail = joint("plant", "Tail4")["tail"]
        idle_tail = joint("idle", "Tail4")["tail"]
        assert abs(idle_tail[0] - plant_tail[0]) > 0.03, (plant_tail, idle_tail)
        print(
            f"Motion: {weights['vertices']} skinned verts, "
            f"{weights['max_influences_seen']} influences, tail wag {abs(idle_tail[0] - plant_tail[0]):.3f} m"
        )
        usd, _ = client.tool("blinder_publish_asset", {
            "profile": "usd_arkit",
            "options": {"export_animation": True},
            "required": ["animation"],
            "output_dir": str(root / "usd"),
        })
        assert usd["features_written"]["animation"] > 1, usd["features_written"]
        usd_ok, _ = client.tool("blinder_verify_runtime", {"filepath": str(root / "usd/asset.usdz")})
        assert usd_ok["ok"], usd_ok
        print(f"USDZ: animation samples {usd['features_written']['animation']}")
        saved = root / "saved.blinder.json"
        client.tool("blinder_save_scene", {"filepath": str(saved)})
        binding = next(b for b in json.loads(saved.read_text())["rigs"][0]["bindings"] if b["mesh"] == "Body")
        assert binding["weight_locks"] == document["rigs"][0]["bindings"][0]["weight_locks"]
    finally:
        client.close()
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(saved)})
        client.tool("blinder_publish_asset", {**game, "output_dir": str(root / "replay")})
    finally:
        client.close()
    glb = root / "game/asset.glb"
    for path in (glb, root / "replay/asset.glb"):
        check_glb(path)
        if not args.consumers:
            continue
        with tempfile.TemporaryDirectory() as temp:
            samples = Path(temp) / "vertices.json"
            subprocess.run(["node", HERE / "consumers/quadruped.mjs", path, samples], check=True, timeout=60)
            if args.usd_python:
                subprocess.run([args.usd_python, HERE / "consumers/quadruped.py", root / "usd/asset.usdz", samples],
                               check=True, timeout=60)
    if args.godot:
        project = root / "project"
        project.mkdir()
        (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Pebble"\n')
        frames = root / "frames"
        frames.mkdir()
        result = subprocess.run([
            args.godot, "--path", project, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
            "--quit-after", "140", "--script", HERE / "consumers/courier.gd", "--", glb, frames, "Pebble",
        ], text=True, capture_output=True, timeout=90)
        assert not result.returncode and "ERROR:" not in result.stderr, result.stdout + result.stderr
        assert len(list(frames.glob("*.png"))) == 50
        for clip in ("Walk", "Idle"):
            assert (frames / f"{clip}0.png").read_bytes() != (frames / f"{clip}6.png").read_bytes()
            assert f"SEAM {clip} " in result.stdout
        print(result.stdout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--usd-python")
    parser.add_argument("--godot")
    args = parser.parse_args()
    if args.usd_python and not args.consumers:
        parser.error("--usd-python compares against Three.js; also supply --consumers")
    path = Path(args.binary).resolve().parent / "agent-kit/quadruped.py" if args.installed else GENERATOR
    module = load_generator(path)
    document, solves = module.recipe()
    check_recipe(document, solves)
    if args.output:
        args.output.mkdir(parents=True)
        publish(args, args.output.resolve(), document, solves)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            publish(args, Path(tmp), document, solves)


if __name__ == "__main__":
    main()
