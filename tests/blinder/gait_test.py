#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Transfer two imported GLB clips to shorter, differently proportioned legs."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient
from courier_test import CLIPS, GENERATOR, HERE, check_glb, check_usd, evaluate, floats_of, read_glb, sole_probes


def neutral(donor):
    target = json.loads(json.dumps(donor))
    target.pop("animation")
    components = target["runtime"]["scene"]["components"]
    for key in ("game:clips", "game:motion", "game:locomotion"):
        del components[key]
    for obj in target["objects"]:
        part = obj["name"].split("_")[0]
        if part in ("Ball", "Contact", "Ankle"):
            continue
        # 360/340 mm to 295/315 mm. Scale the actual segment meshes,
        # keep the same shoes, and lower the entire torso by 90 mm.
        if part in ("Hip", "Knee"):
            factor = 295/360 if part == "Hip" else 315/340
            for vertex in obj["verts"]:
                vertex[2] *= factor
        obj["location"][2] -= .025 if part == "Knee" else .09
        for shape in obj.get("morph_targets", []):
            shape.pop("keyframes")
            shape["value"] = 0
    return target


def session(binary):
    client = McpClient(binary, "--no-python")
    client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
    return client


def pack_motion(client, game, root):
    destination = root / "compact/game"
    settings = {"translation_m": .00005, "rotation_degrees": .015, "weights": .000001,
                "protected_frames": [13, 37]}
    request = {**game, "key_reduction": settings, "output_dir": str(destination)}
    for bad in ({"protected_frames": [50]}, {"rotation_degrees": -1}):
        rejected = client.call("tools/call", {"name": "blinder_publish_asset",
                                              "arguments": dict(request, key_reduction=bad)})
        assert rejected["result"]["isError"] and not destination.exists(), rejected
    report, _ = client.tool("blinder_publish_asset", request)
    stats = report["motion_packing"]
    print(stats)
    assert stats["applied"] and stats["candidate_keys"] < .7 * stats["original_keys"]
    assert stats["candidate_bytes"] < stats["original_bytes"]
    assert (destination / "asset.glb").stat().st_size < (root / "game/asset.glb").stat().st_size
    for key, limit in (("translation", .00005), ("rotation", .015), ("weights", .000001), ("scale", 0)):
        assert stats["candidate_max_error"][key] <= limit
    doc, blob = read_glb(destination / "asset.glb")
    count = 0
    for clip in doc["animations"]:
        for sampler in clip["samplers"]:
            times, _ = floats_of(doc, blob, sampler["input"])
            assert times[0] == 0 and .5 in times and times[-1] == 1
            count += len(times)
    assert count == stats["candidate_keys"]


def check(args, root):
    generator = Path(args.binary).resolve().parent / "agent-kit/courier.py" if args.installed else GENERATOR
    donor = json.loads(subprocess.check_output([sys.executable, generator]))
    target = neutral(donor)
    path = root / "short.blinder.json"
    path.write_text(json.dumps(target))
    out = root / "motion.blinder.json"
    src = root / "source/asset.glb"
    game = {"profile": "gltf_game", "batch_rigid": True, "clips": CLIPS, "required": ["animation", "morphs"],
            "budgets": {"max_draws": 8, "max_joints": 32, "max_influences": 1}}
    client = session(args.binary)
    try:
        # Rename both a limb and an animated facial node on the donor.
        names = {"Hip_L": "LeftThigh", "Eyes": "Face"}
        for obj in donor["objects"] + donor["runtime"]["nodes"]:
            obj["name"] = names.get(obj["name"], obj["name"])
            if "parent" in obj:
                obj["parent"] = names.get(obj["parent"], obj["parent"])
        for track in donor["animation"]:
            track["target"] = names.get(track["target"], track["target"])
        client.tool("blinder_compile_scene", {"spec": donor, "clear": True})
        client.tool("blinder_publish_asset", {**game, "output_dir": str(src.parent)})
        before = src.read_bytes()
        walk = {"animation": 0, "name": "Walk", "loop": True, "translation_m_yup": [0, 0, -.44],
                "stance_phase": {"L": [0, .5], "R": [.5, 1]}}
        request = {"source": str(src), "filepath": str(path), "output": str(out), "root": "Pelvis",
                   "clips": [walk, {"animation": 1, "name": "Wave", "loop": True}], "source_names": names,
                   "stride_scale": 1.06, "legs": [
                       {"side": s, "hip": f"Hip_{s}", "knee": f"Knee_{s}", "ankle": f"Ankle_{s}",
                        "contact": f"Contact_{s}"} for s in ("L", "R")]}
        for bad in ({"source_names": {}}, {"stride_scale": 4}, {"clips": [walk, walk]},
                    {"clips": [dict(walk, translation_m_yup=[0, 0, -.40])]},
                    {"clips": [dict(walk, stance_phase={"L": [0, .5]})]}):
            result = client.call("tools/call", {"name": "blinder_retarget_gait", "arguments": {**request, **bad}})
            assert result["result"]["isError"] and not out.exists(), result
        report, _ = client.tool("blinder_retarget_gait", request)
        print(report)
        assert report["uncorrected_stance_error_m"] > .01 and report["solved_ankle_error_m"] < .00001
        assert report["clips"] == {"Walk": [1, 25], "Wave": [25, 49]} and report["morph_tracks"] == 2
        assert report["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
        existing = client.call("tools/call", {"name": "blinder_retarget_gait", "arguments": request})
        assert existing["result"]["isError"] and hashlib.sha256(out.read_bytes()).hexdigest() == report["sha256"]
        assert src.read_bytes() == before and json.loads(path.read_text()) == target

        # Switch containers and remove facial animation only from Wave. Its
        # nonzero defaults must start on a new frame instead of overwriting
        # the final Walk sample or picking up the previous expression.
        doc, blob = read_glb(src)
        doc["buffers"][0]["uri"] = "donor.bin"
        (root / "donor.bin").write_bytes(blob)
        wave = doc["animations"][1]
        wave["channels"] = [ch for ch in wave["channels"] if ch["target"]["path"] != "weights"]
        face = next(node for node in doc["nodes"] if node.get("name") == "Face")
        face["weights"] = [.2, .3]
        source = root / "sparse.gltf"
        source.write_text(json.dumps(doc))
        alternate = root / "sparse.blinder.json"
        changed, _ = client.tool("blinder_retarget_gait", {**request, "source": str(source), "output": str(alternate)})
        assert changed["clips"]["Wave"] == [26, 50]
        eyes = next(obj for obj in json.loads(alternate.read_text())["objects"] if obj["name"] == "Eyes")
        for shape, value in zip(eyes["morph_targets"], face["weights"], strict=True):
            keys = shape["keyframes"]
            assert keys[24]["value"] == 0 and all(k["value"] == value for k in keys[25:])
        doc["nodes"].append({"name": "Face"})
        source.write_text(json.dumps(doc))
        ambiguous = root / "ambiguous.blinder.json"
        result = client.call("tools/call", {"name": "blinder_retarget_gait", "arguments": {
            **request, "source": str(source), "output": str(ambiguous)}})
        assert result["result"]["isError"] and not ambiguous.exists()
    finally:
        client.close()
    document = json.loads(out.read_text())
    assert document["runtime"]["nodes"] == target["runtime"]["nodes"]
    for track in document["animation"]:
        keys = [{k: v for k, v in key.items() if k != "frame"} for key in track["keyframes"]]
        assert keys[0] == keys[24] == keys[48]
    for obj, original in zip(document["objects"], target["objects"], strict=True):
        assert obj.get("verts") == original.get("verts")
    stride = .44 * .61 / .70 * 1.06
    assert abs(report["locomotion"]["Walk"]["translation_m_yup"][2] + stride) < 1e-6
    for frame in range(1, 50):
        worlds = evaluate(document, frame)
        for side, index in (("L", 1), ("R", -1)):
            if frame <= 25 and not (frame <= 13 if side == "L" else frame >= 13):
                continue
            phase = (frame - 1) / 24 if frame <= 25 else 0
            expected = index * stride / 4 if phase == 0 else (1 if side == "L" else 3) * stride / 4
            contact = worlds[f"Contact_{side}"][0]
            assert abs(contact[2]) < 1e-5 and abs(contact[1] + phase * stride - expected) < 1e-5
    client = session(args.binary)
    try:
        client.tool("blinder_load_scene", {"filepath": str(out)})
        client.tool("blinder_publish_asset", {**game, "output_dir": str(root / "game")})
        pack_motion(client, game, root)
        client.tool("blinder_publish_asset", {"profile": "usd_arkit", "options": {"export_animation": True},
                                              "required": ["animation", "morphs"], "output_dir": str(root / "usd")})
        for asset in ("game/asset.glb", "compact/game/asset.glb", "usd/asset.usdz"):
            assert client.tool("blinder_verify_runtime", {"filepath": str(root / asset)})[0]["ok"]
    finally:
        client.close()
    glb = root / "game/asset.glb"
    check_glb(glb)
    probes = {name: sole_probes(document, name) for name in ("Ankle_L", "Ankle_R", "Ball_L", "Ball_R")}
    check_usd(args.binary, root / "usd/asset.usdz", document, probes, args.usd_python)
    if args.consumers:
        subprocess.run(["node", HERE / "consumers/courier.mjs", glb, str(stride)], check=True, timeout=60)
        subprocess.run(["node", HERE / "consumers/courier.mjs", root / "compact/game/asset.glb", str(stride), glb],
                       check=True, timeout=60)
    if args.godot:
        from courier_test import render_frames
        render_frames(args.godot, root)
        render_frames(args.godot, root / "compact")
        subprocess.run([args.binary, "--python-exit-code", "1", "--python", HERE / "consumers/compare_lod.py",
                        "--", "--motion", root], check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--usd-python")
    parser.add_argument("--godot")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.output.resolve() if args.output else Path(tmp)
        folder.mkdir(exist_ok=True, parents=True)
        check(args, folder)
