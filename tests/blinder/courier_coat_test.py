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
from courier_test import CLIPS, GENERATOR, HERE, publish_usd, read_glb, render_frames
from sable_mobile_test import derive, triangles


def compare_points(frames, usd, player):
    # The GLB splits vertices at material and normal seams. Match only at
    # frame one: re-matching in each pose could conceal a bad skin binding.
    samples = json.loads(usd.read_text())["frames"]
    expected = list(range(1, 50))
    if player == "Godot":
        expected.insert(25, 25)
    assert [row["frame"] for row in frames] == expected
    assert set(samples) == {str(frame) for frame in range(1, 50)}
    rest = samples["1"]
    indices = [min(range(len(rest)), key=lambda i: math.dist(point, rest[i])) for point in frames[0]["points"]]
    assert len(set(indices)) == len(rest) == 38
    worst = 0
    for row in frames:
        points = samples[str(row["frame"])]
        assert len(points) == len(rest)
        for actual, i in zip(row["points"], indices, strict=True):
            worst = max(worst, math.dist(actual, points[i]))
    print(f"{player}: {len(frames)} poses, {len(indices)} GLB vertices / {len(rest)} USD points: "
          f"max gap {worst*1000:.6f} mm")
    assert worst < 1e-5, worst


def check_coat_anchors(client, source, root):
    """Test a separate reduction of the cloth, not the unchanged coat in the mobile package."""
    reduced = root / "coat-lod.blinder.json"
    client.tool("blinder_load_scene", {"filepath": str(source)})
    report, _ = client.tool("blinder_derive_pose_lod", {
        "target": "CoatTail", "filepath": str(source), "output": str(reduced), "ratio": .62,
        "error_limit": .06, "frames": [1, 7, 13, 19, 25],
    })
    assert report["triangles"] < report["source_triangles"] == 72
    spec = json.loads(source.read_text())
    lod = json.loads(reduced.read_text())
    mesh = next(obj for obj in lod["objects"] if obj["name"] == "CoatTail")
    spec["objects"].append(dict(mesh, name="CoatLod"))
    rig = lod["rigs"][0]
    rig["bindings"][0]["mesh"] = "CoatLod"
    spec["rigs"].append(dict(rig, name="SableCoatLod"))
    spec["runtime"]["nodes"].append({"name": "CoatLod", "id": "sable.coatlod", "components": {}})
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    client.tool("blinder_animate", {"action": "set_frame", "frame": 1})
    view = {"targets": ["CoatTail"], "projection": [[500, 0, 0, 100], [0, 0, -500, 500], [0, 0, 0, 1]]}
    probe, _ = client.tool("blinder_probe_pixels", {
        **view,
        "direction": [0, -1, 0], "pixels": [[90, 202.5], [110, 132.5], [120, 115], [80, 132.5]],
    })
    pins = [hit["anchor"] for hit in probe["hits"]]
    frames = [1 + i * .5 for i in range(49)]
    args = {"anchors": pins, "frames": frames, "max_distance": .002, "max_normal_degrees": 5}
    matched, _ = client.tool("blinder_transfer_anchors", dict(args, target="CoatLod"))
    assert all(row["status"] == "ok" for row in matched["results"]), matched
    targets = [row["anchor"] for row in matched["results"]]
    tracked, _ = client.tool("blinder_track_anchors", {"anchors": pins + targets, "frames": frames})
    samples = tracked["samples"]
    tip = samples[0]["points"][0]["location"]
    assert max(math.dist(tip, s["points"][0]["location"]) for s in samples) > .04
    for i, result in enumerate(matched["results"]):
        gap = max(math.dist(s["points"][i]["location"], s["points"][i + len(pins)]["location"]) for s in samples)
        assert gap <= .002 and abs(result["max_distance"] - gap) < 1e-7
    cap, _ = client.tool("blinder_transfer_anchors", dict(args, target="Cap"))
    assert all(row["status"] == "lost" for row in cap["results"])

    # The lining barely changes. Test the opposite side where the reducer
    # actually removed detail, including a tighter budget that must fail.
    outer, _ = client.tool("blinder_probe_pixels", {**view, "direction": [0, 1, 0], "pixels": [[78.5, 179.5]]})
    args = dict(args, anchors=[outer["hits"][0]["anchor"]], target="CoatLod", max_normal_degrees=8)
    row, = client.tool("blinder_transfer_anchors", args)[0]["results"]
    assert row["status"] == "ok" and .001 < row["max_distance"] <= .002, row
    strict, = client.tool("blinder_transfer_anchors", dict(args, max_distance=.001))[0]["results"]
    assert strict["status"] == "lost" and "anchor" not in strict


def _batches(items, limit):
    for start in range(0, len(items), limit):
        yield items[start:start + limit]


def check_coat_fidelity(client, source, root):
    """Reduce both coat panels and keep them within 1 mm of the original.

    The 0.62 ratio above deletes an outer-panel corner. 0.72, with the same
    five poses and attribute budget, stops on panel centers. 0.70 measured
    2.8 mm on this grid.
    """
    reduced = root / "coat-fidelity.blinder.json"
    client.tool("blinder_load_scene", {"filepath": str(source)})
    report, _ = client.tool("blinder_derive_pose_lod", {
        "target": "CoatTail", "filepath": str(source), "output": str(reduced), "ratio": .72,
        "error_limit": .06, "frames": [1, 7, 13, 19, 25],
    })
    assert report["source_triangles"] == 72 and report["triangles"] == 52 and report["target_met"]
    spec = json.loads(source.read_text())
    lod = json.loads(reduced.read_text())
    mesh = next(obj for obj in lod["objects"] if obj["name"] == "CoatTail")
    spec["objects"].append(dict(mesh, name="CoatPanels"))
    rig = lod["rigs"][0]
    rig["bindings"][0]["mesh"] = "CoatPanels"
    spec["rigs"].append(dict(rig, name="SableCoatPanels"))
    spec["runtime"]["nodes"].append({"name": "CoatPanels", "id": "sable.coatpanels", "components": {}})
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    client.tool("blinder_animate", {"action": "set_frame", "frame": 1})
    # 500 px/m, so four pixels is 8 mm. The extra sample is the outer point
    # that the 0.62 reduction misses by more than 1 mm.
    pixels = [[62 + 4 * x, 88 + 4 * y] for x in range(20) for y in range(35)]
    pixels.append([78.5, 179.5])
    frames = [1 + i * .5 for i in range(49)]
    view = {"projection": [[500, 0, 0, 100], [0, 0, -500, 500], [0, 0, 0, 1]]}
    for direction, side in (([0, -1, 0], "inner"), ([0, 1, 0], "outer")):
        hits = []
        for batch in _batches(pixels, 256):
            probe, _ = client.tool("blinder_probe_pixels", {
                **view, "targets": ["CoatTail"], "direction": direction, "pixels": batch,
            })
            hits.extend(hit["anchor"] for hit in probe["hits"] if hit)
        assert len(hits) >= 300, (side, len(hits))
        worst = worst_normal = 0
        for batch in _batches(hits, 4000 // len(frames)):
            matched, _ = client.tool("blinder_transfer_anchors", {
                "anchors": batch, "target": "CoatPanels", "frames": frames,
                "max_distance": .001, "max_normal_degrees": 5,
            })
            assert len(matched["results"]) == len(batch)
            for row in matched["results"]:
                assert row["status"] == "ok", (side, row)
                worst = max(worst, row["max_distance"])
                worst_normal = max(worst_normal, row["max_normal_degrees"])
        print(f"Coat {side}: {report['triangles']} triangles, {len(hits)} hits / {len(frames)} frames, "
              f"max gap {worst * 1000:.4f} mm, normal {worst_normal:.3f}°")
        assert worst <= .001 and worst_normal <= 5
    return reduced


def check_delivered_lod(client, source, candidate):
    def selections(path):
        doc, _ = read_glb(path)
        node, = [i for i, n in enumerate(doc["nodes"]) if n.get("name") == "CoatTail"]
        parts = doc["meshes"][doc["nodes"][node]["mesh"]]["primitives"]
        assert len(parts) == 2
        return {(clip["name"], doc["materials"][part["material"]]["name"]):
                {"filepath": str(path), "node": node, "primitive": j, "animation": i}
                for i, clip in enumerate(doc["animations"]) for j, part in enumerate(parts)}

    high = selections(source)
    low = selections(candidate)
    samples = [i / 48 for i in range(49)]
    peaks = {}
    for clip in ("Walk", "Wave"):
        peaks[clip] = {}
        before = after = 0
        for material in ("Wool", "Poppy"):
            report, _ = client.tool("blinder_compare_gltf_lod", {
                "reference": high[clip, material], "candidate": low[clip, material],
                "seconds": samples, "max_distance": .001,
            })
            assert [row["seconds"] for row in report["frames"]] == samples
            before += report["reference_triangles"]
            after += report["candidate_triangles"]
            peaks[clip][material] = report["max_distance"]
            assert report["passed"], report["worst"]
        assert (before, after) == (72, 52)
    wrong, _ = client.tool("blinder_compare_gltf_lod", {
        "reference": high["Walk", "Wool"], "candidate": low["Wave", "Wool"],
        "seconds": [0, .25, .5, .75, 1], "max_distance": .001,
    })
    assert not wrong["passed"] and wrong["worst"]["seconds"] == .75
    assert wrong["worst"]["direction"] == "candidate_to_reference" and wrong["max_distance"] > .07
    assert all(f["reference_to_candidate"] < .001 for f in wrong["frames"][::2])
    peaks["Mismatch"] = {"Wool": wrong["max_distance"]}
    print("Coat GLB sampled surface gaps (m):", peaks)
    return peaks


def check_usd_poses(client, package, asset, root):
    # Anchor correspondence once, then include every intervening half frame.
    times = [1 + i / 2 for i in range(97)]
    usd, _ = client.tool("blinder_sample_usd_vertices", {
        "filepath": str(package), "prim_path": "/root/SableCoat/CoatTail/CoatTail_Mesh",
        "vertices": list(range(38)), "time_codes": times,
    })
    assert usd["time_codes_per_second"] == 24 and usd["time_codes"] == times
    rest = usd["positions"][0]
    assert math.dist(rest[0], usd["positions"][36][0]) > .05
    doc, _ = read_glb(asset)
    node, = [i for i, n in enumerate(doc["nodes"]) if n.get("name") == "CoatTail"]
    parts = doc["meshes"][doc["nodes"][node]["mesh"]]["primitives"]
    covered = set()
    peak = 0.
    for index, part in enumerate(parts):
        count = doc["accessors"][part["attributes"]["POSITION"]]["count"]
        for clip in (0, 1):
            glb, _ = client.tool("blinder_sample_gltf_vertices", {
                "filepath": str(asset), "node": node, "primitive": index, "animation": clip,
                "vertices": list(range(count)), "seconds": [i / 48 for i in range(49)],
            })
            if clip == 0:
                mapping = [min(range(38), key=lambda i: math.dist(p, rest[i])) for p in glb["positions"][0]]
                covered.update(mapping)
            rows = usd["positions"][48 * clip:48 * clip + 49]
            for row, points in zip(rows, glb["positions"], strict=True):
                peak = max(peak, max(math.dist(row[i], p) for i, p in zip(mapping, points, strict=True)))
    print("USDZ vs GLB coat at 48 Hz, peak (mm):", peak * 1000)
    assert len(covered) == 38 and peak < 1e-5

    # Side view cropped to the garment. USD spans both clips; GLB resets
    # its clock at the first sample of each clip.
    def mask(name, **props):
        return client.tool("blinder_project_silhouette", {
            "projection": [[0, 1750, 0, 408], [0, 0, -1750, 1480], [0, 0, 0, 1]],
            "resolution": [448, 640], "output": str(root / f"{name}.png"), **props,
        })[0]

    scores = []
    for t in (1, 6.5, 19, 30.5, 43.5):
        clip = int(t > 25)
        reference = mask(f"usd-{t}", usd_path=str(package), usd_time_code=t)
        actual = mask(f"glb-{t}", gltf_path=str(asset), gltf_animation=clip, gltf_seconds=(t - 1 - 24 * clip) / 24,
                      reference_path=reference["output"])
        scores.append(actual["metrics"]["silhouette_iou"])
    wrong = mask("early", usd_path=str(package), usd_time_code=1, reference_path=str(root / "glb-19.png"))
    print("Coat silhouette IoU:", scores, "wrong time:", wrong["metrics"]["silhouette_iou"])
    assert min(scores) > .999 and wrong["metrics"]["silhouette_iou"] < .75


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
        request = {
            "profile": "gltf_game", "batch_rigid": True, "options": {"export_armature_object_remove": True},
            "clips": CLIPS, "required": ["animation", "morphs"], "output_dir": str(root / "game"),
            "budgets": {"max_triangles": 4916, "max_draws": 10, "max_influences": 3, "max_joints": 36},
        }
        report, _ = client.tool("blinder_publish_asset", request)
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
        package = publish_usd(client, root / "usd")
        check_usd_poses(client, package, asset, root)
        print("Sable: 4916 triangles, 52 → 10 draws; coat depth at sampled keys (m):", depth)

        mobile = root / "mobile.blinder.json"
        reduced = derive(args.binary, kit, source, mobile)
        tier = json.loads(mobile.read_text())
        assert next(obj for obj in tier["objects"] if obj["name"] == "CoatTail") == mesh
        for key in ("rigs", "animation", "runtime"):
            assert tier[key] == document[key]
        total = reduced["triangles"] + triangles(mesh)
        assert total == sum(map(triangles, tier["objects"])) == 2972
        client.tool("blinder_load_scene", {"filepath": str(mobile)})
        low, _ = client.tool("blinder_publish_asset", {
            **request, "output_dir": str(root / "mobile"), "budgets": dict(request["budgets"], max_triangles=total),
        })
        assert low["realtime"]["geometry"]["triangles"] == total and low["realtime"]["geometry"]["draws"] == 10
        assert low["runtime"]["bindings"] == report["runtime"]["bindings"]
        print(f"Reduced body: {total} triangles including {triangles(mesh)} unchanged coat triangles")
        check_coat_anchors(client, source, root)
        # Apply the second reduction to the already simplified body. Keep
        # the first mobile tier as a same-topology control for vertex checks.
        compact = check_coat_fidelity(client, mobile, root)
        client.tool("blinder_load_scene", {"filepath": str(compact)})
        output = root / "compact"
        compact_report, _ = client.tool("blinder_publish_asset", {
            **request, "output_dir": str(output), "budgets": dict(request["budgets"], max_triangles=2952),
        })
        assert compact_report["realtime"]["geometry"]["triangles"] == 2952
        assert compact_report["runtime"]["bindings"] == report["runtime"]["bindings"]
        peaks = check_delivered_lod(client, asset, output / "asset.glb")
    finally:
        client.close()
    if args.consumers:
        for path, samples in ((asset, "three.json"), (root / "mobile/asset.glb", "mobile.json"),
                              (output / "asset.glb", "compact.json")):
            subprocess.run(["node", HERE / "consumers/courier_roll.mjs", path], check=True, timeout=60)
            subprocess.run(["node", HERE / "consumers/courier_coat.mjs", path, root / samples],
                           check=True, timeout=60)
        assert json.loads((root / "three.json").read_text()) == json.loads((root / "mobile.json").read_text())
        comparison = root / "surface-gaps.json"
        subprocess.run(["node", HERE / "consumers/coat_lod.mjs", asset, output / "asset.glb", comparison],
                       check=True, timeout=60)
        independent = json.loads(comparison.read_text())
        for clip, results in peaks.items():
            for material, distance in results.items():
                actual = independent[clip][material]
                assert (actual <= .001) == (clip != "Mismatch")
                assert abs(actual - distance) < 1e-6, (clip, material, actual, distance)
    if args.usd_python:
        subprocess.run([args.usd_python, HERE / "consumers/courier_coat.py", package, root / "usd.json"],
                       check=True, timeout=60)
        if args.consumers:
            compare_points(json.loads((root / "three.json").read_text())["frames"], root / "usd.json", "Three.js")
    if args.godot:
        render_frames(args.godot, root, coat=True)
        frames = json.loads((root / "frames/coat.json").read_text())
        assert len(frames) == 50 and all(len(row["points"]) == 74 for row in frames)
        assert frames[9]["blink"] > .99 and frames[30]["blink"] > .99 and frames[31]["glance"] > .99
        assert not any(row["glance"] for row in frames[:25])
        if args.usd_python:
            compare_points(frames, root / "usd.json", "Godot")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--usd-python")
    parser.add_argument("--godot")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        publish(args, args.output.resolve())
    else:
        with tempfile.TemporaryDirectory() as folder:
            publish(args, Path(folder))
