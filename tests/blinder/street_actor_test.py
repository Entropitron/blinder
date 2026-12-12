#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Walk the exported courier east on Lumen Lane while static cells stream.

    python3 tests/blinder/street_actor_test.py --godot /path/to/godot \\
        --output /tmp/street-actor /path/to/blinder

street_test.run publishes the block and path-estimates.json. This process
then publishes the courier through the typed MCP server with arbitrary
Python disabled. --godot plays that GLB in its own project, using
blinder_cell.gd apply_delta for the estimate. A step may keep the same
cells. The sidewalk line is y=0.10, z=3.0, moving +X.
"""

import argparse
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient

import street_test

HERE = Path(__file__).resolve().parent
PHASE_FRACTION = 0.37
ORIGIN = (0.0, 0.10, 3.0)


def kit_dir(binary, installed):
    if installed:
        return Path(binary).resolve().parent / "agent-kit"
    return HERE.parents[1] / "scripts/blinder_agent_kit"


def glb_document(path):
    raw = Path(path).read_bytes()
    if raw[:4] != b"glTF":
        raise AssertionError(f"Not a GLB: {path}")
    length, kind = struct.unpack_from("<II", raw, 12)
    if kind != 0x4E4F534A:
        raise AssertionError(f"GLB JSON chunk missing in {path}")
    return json.loads(raw[20:20 + length])


def runtime_block(entry):
    extras = entry.get("extras") or {}
    block = extras.get("blinder_runtime")
    if not isinstance(block, dict) or "id" not in block:
        raise AssertionError(f"Missing runtime id on {entry.get('name')}")
    return block


def yaw_east(translation):
    """Rotate a Y-up stride about +Y until it points +X. Height stays put."""
    tx, ty, tz = translation
    if abs(ty) > 1e-6 or math.hypot(tx, tz) < 1e-4:
        raise AssertionError(f"Walk stride is not a flat sidewalk step: {translation}")
    yaw = math.atan2(tz, tx)
    cosine, sine = math.cos(yaw), math.sin(yaw)
    world_x = tx * cosine + tz * sine
    world_z = -tx * sine + tz * cosine
    if world_x <= 0 or abs(world_z) > 1e-6:
        raise AssertionError((translation, yaw, world_x, world_z))
    return yaw


def clip_duration(document, name):
    clip = next(item for item in document["animations"] if item["name"] == name)
    duration = 0.0
    for sampler in clip["samplers"]:
        duration = max(duration, document["accessors"][sampler["input"]]["max"][0])
    if duration <= 0:
        raise AssertionError(f"{name} has no positive duration")
    return duration


def read_actor(path):
    document = glb_document(path)
    scene = document["scenes"][document.get("scene", 0)]
    scene_block = runtime_block(scene)
    walk = scene_block["components"]["game:locomotion"]["Walk"]
    translation = walk["translation_m_yup"]
    socket = next(
        node for node in document["nodes"]
        if node.get("name") == "SocketGrip"
        and runtime_block(node)["components"]["game:socket"]["accepts"] == "parcel"
    )
    names = [clip["name"] for clip in document.get("animations", [])]
    if "Walk" not in names:
        raise AssertionError(names)
    return {
        "actor_id": scene_block["id"],
        "socket_id": runtime_block(socket)["id"],
        "socket_name": "SocketGrip",
        "clip": "Walk",
        "translation_m_yup": translation,
        "yaw": yaw_east(translation),
        "duration": clip_duration(document, "Walk"),
        "origin": list(ORIGIN),
        "phase_fraction": PHASE_FRACTION,
    }


def publish_actor(binary, root, installed):
    kit = kit_dir(binary, installed)
    recipe_path = root / "sable.blinder.json"
    recipe_path.write_bytes(subprocess.check_output([sys.executable, str(kit / "courier.py")]))
    recipe = json.loads(recipe_path.read_text())
    ranges = recipe["runtime"]["scene"]["components"]["game:clips"]
    clips = [{"name": name, "frame_start": span[0], "frame_end": span[1]} for name, span in ranges.items()]
    client = McpClient(binary, "--no-python")
    actor_dir = root / "courier"
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(recipe_path)})
        report, _ = client.tool("blinder_publish_asset", {
            "profile": "gltf_game",
            "batch_rigid": True,
            "clips": clips,
            "required": ["animation", "morphs"],
            "output_dir": str(actor_dir),
        })
    finally:
        client.close()
    file_name = Path(report["file"])
    glb_path = file_name if file_name.is_absolute() else actor_dir / file_name
    actor = read_actor(glb_path)
    actor["glb"] = str(glb_path)
    print(
        f"Actor: {actor['actor_id']} {actor['socket_id']} "
        f"stride {actor['translation_m_yup']} duration {actor['duration']:.4f} s"
    )
    return actor


def check_estimates(estimate):
    steps = estimate["steps"]
    if not steps:
        raise AssertionError("path estimate has no steps")
    changed = 0
    counts = []
    for step in steps:
        counts.append(step["cells"])
        if not isinstance(step["load"], list) or not isinstance(step["unload"], list):
            raise AssertionError(step)
        if not isinstance(step["prior_sha256"], str) or len(step["prior_sha256"]) != 64:
            raise AssertionError("missing prior hash")
        if step["load"] or step["unload"]:
            changed += 1
    # Residency has to change somewhere. It does not have to change on every step.
    if changed < 1:
        raise AssertionError(f"streaming path never changes cells: {counts}")
    print(f"Path: {len(steps)} steps, cells {counts}, residency changes {changed}")
    return counts


def _require_clean(result, success):
    output = f"{result.stdout or ''}\n{result.stderr or ''}"
    markers = ("SCRIPT ERROR", "Parse Error", "Traceback (most recent call last)", "ERROR:")
    if result.returncode or success not in (result.stdout or "") or any(marker in output for marker in markers):
        raise AssertionError(output[-6000:])
    print(result.stdout)


def check_evidence(evidence, estimate, actor):
    rows = evidence["steps"]
    sources = estimate["steps"]
    if len(rows) != len(sources) or evidence["id"] != actor["actor_id"]:
        raise AssertionError(evidence)
    if evidence["socket_id"] != actor["socket_id"]:
        raise AssertionError(evidence["socket_id"])
    duration = actor["duration"]
    yaw = actor["yaw"]
    tx, _ty, tz = actor["translation_m_yup"]
    cycle_x = tx * math.cos(yaw) + tz * math.sin(yaw)
    previous = 0.0
    for index, (row, source) in enumerate(zip(rows, sources), start=1):
        if int(row["cells"]) != int(source["cells"]) or bool(row["changed"]) != bool(source["load"] or source["unload"]):
            raise AssertionError((row, source["cells"], source["load"], source["unload"]))
        if abs(row["phase_before"] - previous) > 1e-3 or row["socket_shift_m"] > 1e-3:
            raise AssertionError(row)
        elapsed = PHASE_FRACTION * duration * index
        phase = math.fmod(elapsed, duration)
        position = row["position"]
        expect_x = ORIGIN[0] + cycle_x * (elapsed / duration)
        if abs(row["phase"] - phase) > 1e-3:
            raise AssertionError((row["phase"], phase))
        if abs(position[0] - expect_x) > 1e-3 or abs(position[1] - ORIGIN[1]) > 1e-3 or abs(position[2] - ORIGIN[2]) > 1e-3:
            raise AssertionError((position, expect_x, ORIGIN))
        previous = phase
    if evidence["cycle_drift_m"] > 1e-3 or evidence["rest_drift_m"] > 1e-3:
        raise AssertionError(evidence)
    if rows[-1]["position"][0] <= ORIGIN[0]:
        raise AssertionError("actor did not walk east")


def play_godot(godot, kit, root, actor, estimate):
    project = root / "godot-project"
    project.mkdir(parents=True, exist_ok=True)
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="StreetActor"\n')
    plan_path = root / "actor-plan.json"
    evidence_path = root / "actor-stream.json"
    plan = dict(actor)
    plan["steps"] = estimate["steps"]
    plan["evidence"] = str(evidence_path)
    plan_path.write_text(json.dumps(plan))
    command = [
        godot, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
        "--path", str(project), "--quit-after", "120", "--script", str(HERE / "consumers/street_actor.gd"),
        "--", str(kit / "blinder_cell.gd"), str(root / "world"), str(plan_path),
    ]
    result = subprocess.run(command, text=True, capture_output=True, timeout=180)
    _require_clean(result, "PASS: street actor")
    if not evidence_path.is_file():
        raise AssertionError("Godot did not write actor-stream.json")
    check_evidence(json.loads(evidence_path.read_text()), estimate, actor)


def run(binary, root, godot, installed):
    estimate = street_test.run(binary, root, None, None, installed)
    check_estimates(estimate)
    actor = publish_actor(binary, root, installed)
    if godot:
        play_godot(godot, kit_dir(binary, installed), root, actor, estimate)
    return {"actor": actor["actor_id"], "socket": actor["socket_id"], "steps": len(estimate["steps"])}


def main():
    parser = argparse.ArgumentParser(description="Stream Lumen Lane under a walking courier")
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--output", type=Path, help="Keep the world, GLB, and Godot evidence")
    parser.add_argument("--godot", help="Godot 4 binary for the streaming actor playback")
    args = parser.parse_args()
    binary = str(Path(shutil.which(args.binary) or args.binary).resolve())
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        run(binary, args.output.resolve(), args.godot, args.installed)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            run(binary, Path(tmp), args.godot, args.installed)


if __name__ == "__main__":
    main()
