#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure a pose-aware mobile tier of Sable against the authored courier.

Walk and Wave, both eye morphs, footwear, clothes, the parcel and the socket
controls stay. The total budget is independent of per-part reduction targets.

    python3 tests/blinder/sable_mobile_test.py /path/to/blinder --consumers
"""

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient
import courier_test
from courier_test import CLIPS, GENERATOR, HERE, check_glb, render_frames


CONSUMER = HERE / "consumers/courier.mjs"
CONTROLS = ("game:actor", "game:expressions", "game:locomotion", "game:clips", "game:motion")
REQUESTED = 0.6


def triangles(part):
    return sum(max(len(face) - 2, 0) for face in part.get("faces", ()))


def used_materials(part):
    slots = part.get("material_slots") or []
    return {slots[index] for index in part.get("face_materials") or []}


def derive(binary, generator, source, output):
    request = json.loads(subprocess.check_output([sys.executable, generator, "--lod-request", source, output]))
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(source)})
        report, _ = client.tool("blinder_derive_rigid_lod", request)
        assert report["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
        assert [row["name"] for row in report["parts"]] == [part["name"] for part in request["parts"]]
        return report
    finally:
        client.close()


def check_recipe(source, reduced, report):
    assert [obj["name"] for obj in reduced["objects"]] == [obj["name"] for obj in source["objects"]]
    assert reduced["animation"] == source["animation"]
    assert reduced["runtime"] == source["runtime"]
    assert reduced["materials"] == source["materials"]
    controls = reduced["runtime"]["scene"]["components"]
    for key in CONTROLS:
        assert key in controls, key
    by_source = {obj["name"]: obj for obj in source["objects"]}
    by_reduced = {obj["name"]: obj for obj in reduced["objects"]}
    for name in ("SocketGrip", "SocketHat", "SocketTag", "Contact_L", "Contact_R"):
        assert by_reduced[name] == by_source[name]
        assert by_reduced[name]["kind"] == "empty"
    eyes = by_reduced["Eyes"]
    original = by_source["Eyes"]
    assert [target["name"] for target in eyes["morph_targets"]] == ["Blink", "Glance"]
    for got, src in zip(eyes["morph_targets"], original["morph_targets"]):
        assert got["keyframes"] == src["keyframes"]
        assert got["deltas"]
        assert len(got["deltas"]) == len(eyes["verts"])
        assert len({delta["vertex"] for delta in got["deltas"]}) == len(eyes["verts"])
    for name in ("Ankle_L", "Ankle_R", "Ball_L", "Ball_R"):
        assert min(vert[2] for vert in by_reduced[name]["verts"]) == min(vert[2] for vert in by_source[name]["verts"])
    assert {"Paper", "Poppy"} <= used_materials(by_reduced["Parcel"])
    assert "Wool" in used_materials(by_reduced["Chest"])
    assert "Wool" in used_materials(by_reduced["Cap"])
    assert "Leather" in used_materials(by_reduced["Bag"])
    source_tris = sum(triangles(obj) for obj in source["objects"])
    reduced_tris = sum(triangles(obj) for obj in reduced["objects"])
    assert report["source_triangles"] == source_tris
    assert report["triangles"] == reduced_tris
    assert report["shrunk"] and reduced_tris <= math.ceil(REQUESTED * source_tris)
    for row in report["parts"]:
        assert row["triangles"] == triangles(by_reduced[row["name"]])
        assert row["target_met"] is (row["triangles"] <= math.ceil(row["ratio"] * triangles(by_source[row["name"]])))
    misses = [row["name"] for row in report["parts"] if not row["target_met"]]
    assert report["target_met"] is (not misses)
    eyes_row = next(item for item in report["parts"] if item["name"] == "Eyes")
    assert eyes_row["pose_span_m"] > 0.001, eyes_row
    print(
        f"Tier: {source_tris} -> {reduced_tris} triangles "
        f"({reduced_tris / source_tris:.3f}, budget {math.ceil(REQUESTED * source_tris)}, "
        f"per-part misses {misses})"
    )
    return source_tris, reduced_tris


def publish(binary, path, output, *, usd_python=None):
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(path)})
        report, _ = client.tool("blinder_publish_asset", {
            "profile": "gltf_game", "batch_rigid": True, "clips": CLIPS,
            "required": ["animation", "morphs"], "output_dir": str(output),
            "budgets": {"max_triangles": 8000, "max_visible_triangles": 8000, "max_draws": 8,
                        "max_joints": 48, "max_influences": 1, "max_resident_bytes": 16 * 1024 * 1024},
        })
        if usd_python:
            package = courier_test.publish_usd(client, output.parent / "usd")
    finally:
        client.close()
    geometry = report["realtime"]["geometry"]
    glb = output / "asset.glb"
    check_glb(glb)
    if usd_python:
        document = json.loads(path.read_bytes())
        with tempfile.TemporaryDirectory() as moved:
            relocated = shutil.copyfile(package, Path(moved) / "courier-mobile.usdz")
            courier_test.check_usd(binary, relocated, document, courier_test.check_recipe(document), usd_python)
    return {
        "triangles": geometry["triangles"],
        "draws": geometry["draws"],
        "bytes": glb.stat().st_size,
        "primitives_before": report["batch"]["primitives_before"],
        "primitives_after": report["batch"]["primitives_after"],
        "bindings": sorted(report["runtime"]["bindings"]),
    }


def check_published(high, low):
    for needle in ("sable.socketgrip", "sable.sockethat", "sable.sockettag", "sable.contact_l",
                   "sable.contact_r", "sable.eyes", "sable.parcel"):
        assert needle in high["bindings"] and needle in low["bindings"], needle
    assert low["triangles"] < high["triangles"], (high, low)
    assert low["bytes"] < high["bytes"], (high["bytes"], low["bytes"])
    print(
        f"GLB: triangles {high['triangles']} -> {low['triangles']}, "
        f"draws {high['draws']} -> {low['draws']}, "
        f"bytes {high['bytes']} -> {low['bytes']}"
    )
    if low["draws"] >= high["draws"]:
        print("Unmet: draw count did not fall. Rigid batching is already one draw per material, plus the eyes.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--usd-python")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        return run(args, args.output.resolve())
    with tempfile.TemporaryDirectory(prefix="sable-mobile-") as tmp:
        return run(args, Path(tmp))


def run(args, root):
    root.mkdir(parents=True, exist_ok=True)
    generator = Path(args.binary).resolve().parent / "agent-kit/courier.py" if args.installed else GENERATOR
    source = root / "sable.blinder.json"
    mobile = root / "sable-mobile.blinder.json"
    original = subprocess.check_output([sys.executable, generator])
    source.write_bytes(original)
    source_doc = json.loads(original)
    report = derive(args.binary, generator, source, mobile)
    assert source.read_bytes() == original
    reduced = json.loads(mobile.read_text(encoding="utf-8"))
    counts = check_recipe(source_doc, reduced, report)
    high = publish(args.binary, source, root / "high")
    low = publish(args.binary, mobile, root / "low", usd_python=args.usd_python)
    assert (high["triangles"], low["triangles"]) == counts
    assert low["draws"] <= high["draws"]
    assert low["bindings"] == high["bindings"]
    check_published(high, low)
    if args.consumers:
        surface = root / "surface.json"
        subprocess.run(["node", CONSUMER, root / "low/asset.glb", "--tier", root / "high/asset.glb",
                        "--surface", surface], check=True, timeout=90)
        subprocess.run([args.binary, "--python-exit-code", "1", "--python", HERE / "consumers/compare_lod.py",
                        "--", "--courier-surface", surface], check=True, timeout=60)
    if args.godot:
        for name, tier in (("source", "high"), ("mobile", "low")):
            frames = root / name
            frames.mkdir()
            render_frames(args.godot, frames, root / tier / "asset.glb")
        subprocess.run([args.binary, "--python-exit-code", "1", "--python", HERE / "consumers/compare_lod.py",
                        "--", "--courier", root], check=True, timeout=60)
    summary = {
        "source_triangles": report["source_triangles"],
        "triangles": report["triangles"],
        "requested_ratio": REQUESTED,
        "budget_triangles": math.ceil(REQUESTED * counts[0]),
        "target_met": counts[1] <= math.ceil(REQUESTED * counts[0]),
        "all_part_targets_met": report["target_met"],
        "shrunk": report["shrunk"],
        "high": high,
        "low": low,
        "limitations": report["limitations"],
    }
    print("SABLE_SUMMARY " + json.dumps(summary))
    return summary


if __name__ == "__main__":
    main()
