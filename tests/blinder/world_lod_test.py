#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Two separated point cells, then Godot 4.8 HLOD distance tiers.

Pass the Blinder binary as a positional argument. ``--godot`` is optional and
runs the adapter checks.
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

from world_hlod_test import session


NEAR_M = 4.0
FAR_M = 12.0


def aabb_gap(a, b):
    squared = 0.0
    for axis in range(3):
        if a["max"][axis] < b["min"][axis]:
            squared += (b["min"][axis] - a["max"][axis]) ** 2
        elif b["max"][axis] < a["min"][axis]:
            squared += (a["min"][axis] - b["max"][axis]) ** 2
    return math.sqrt(squared)


def point_cells(world):
    manifest = json.loads((world / "world.json").read_text())
    cells = [entry for entry in manifest["cells"] if entry.get("usd_layout") == "points"]
    assert len(cells) == 2 and all(entry.get("bounds") for entry in cells), manifest["cells"]
    cells.sort(key=lambda entry: entry["bounds"]["min"][0])
    assert aabb_gap(cells[0]["bounds"], cells[1]["bounds"]) > FAR_M * 3, cells
    return cells


def bake(client, world, key, output):
    report, _ = client.tool("blinder_build_cell_hlod", {
        "world_dir": str(world), "key": key, "output_dir": str(output),
    })
    raw = (output / "hlod.json").read_bytes()
    written = json.loads(raw)
    assert "manifest_sha256" not in written, written.keys()
    digest = hashlib.sha256(raw).hexdigest()
    assert report["manifest_sha256"] == digest
    assert report["cell"] == key == written["cell"]
    assert report["output_sha256"] == hashlib.sha256((output / "hlod.glb").read_bytes()).hexdigest()
    assert report["signature"] == written["signature"]
    for field in ("counts", "placements", "comparison", "version"):
        assert field in report and report[field] == written[field]
    return {"directory": str(output.resolve()), "manifest_sha256": digest}


def corrupt_glb(source, dest):
    shutil.copytree(source, dest)
    glb = dest / "hlod.glb"
    blob = bytearray(glb.read_bytes())
    blob[20] ^= 0xFF
    glb.write_bytes(blob)
    digest = hashlib.sha256((dest / "hlod.json").read_bytes()).hexdigest()
    return {"directory": str(dest.resolve()), "manifest_sha256": digest}


def wrong_cell(source, dest, other_key):
    shutil.copytree(source, dest)
    path = dest / "hlod.json"
    data = json.loads(path.read_text())
    data["cell"] = other_key
    path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"directory": str(dest.resolve()), "manifest_sha256": digest}


def build(binary, root):
    client = session(binary)
    try:
        client.tool("blinder_compile_scene", {"clear": True, "spec": {
            "schema_version": "1.0", "name": "Marker", "units": "meters",
            "materials": {"Clay": {"pbr": {"base_color": [.2, .45, .8, 1], "metallic": 0, "roughness": .6}}},
            "objects": [{"kind": "cube", "name": "Block", "location": [0, 0, .5], "scale": [1, 1, 1],
                         "material": "Clay", "params": {"size": 1}}],
        }})
        for profile in ("gltf_game", "usd_arkit"):
            client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(root / profile)})
        world = root / "world"
        report, _ = client.tool("blinder_compile_world", {
            "output_dir": str(world), "point_instancing": True, "cell_size": 16,
            "prototypes": {"block": {"glb": str(root / "gltf_game/asset.glb"),
                                     "usdz": str(root / "usd_arkit/asset.usdz")}},
            "instances": [
                {"id": "west", "prototype": "block", "position": [0, 0, 0]},
                {"id": "east", "prototype": "block", "position": [96, 0, 0]},
            ],
        })
        assert report["point_cells"] == 2 and report["cells"] == 2, report
        cells = point_cells(world)
        tiers = {}
        for entry in cells:
            tiers[entry["key"]] = bake(client, world, entry["key"], root / "hlod" / entry["key"])
        subject, other = cells
        wide = [[-50, -50, -50], [200, 50, 50]]
        loaded, _ = client.tool("blinder_query_payloads", {"world_dir": str(world), "load_aabb": wide})
        assert loaded["stale"] == [] and loaded["load"] == sorted(tiers) and loaded["unload"] == []
        missed = [[1000, 1000, 1000], [1001, 1001, 1001]]
        empty, _ = client.tool("blinder_query_payloads", {
            "world_dir": str(world), "load_aabb": missed, "prior_ids": loaded["load"],
        })
        assert empty["overlap"] == [] and empty["load"] == [] and empty["unload"] == loaded["load"]
        bad_digest = dict(tiers[subject["key"]], manifest_sha256="0" * 64)
        return {
            "world": str(world.resolve()),
            "subject": subject["key"],
            "other": other["key"],
            "near_m": NEAR_M,
            "far_m": FAR_M,
            "load_step": loaded,
            "unload_step": empty,
            "good": tiers,
            "wrong_digest": bad_digest,
            "wrong_cell": wrong_cell(root / "hlod" / subject["key"], root / "wrong-cell", other["key"]),
            "corrupt_glb": corrupt_glb(root / "hlod" / subject["key"], root / "corrupt-glb"),
        }
    finally:
        client.close()


def play(godot, scenario):
    project = Path(scenario["world"]).parent / "project"
    project.mkdir()
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Lod"\n')
    spec = project / "scenario.json"
    spec.write_text(json.dumps(scenario))
    adapter = Path(__file__).resolve().parents[2] / "scripts/blinder_agent_kit/blinder_cell.gd"
    script = Path(__file__).resolve().parent / "consumers/world_lod.gd"
    env = os.environ.copy()
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    result = subprocess.run(
        [godot, "--headless", "--path", str(project), "--script", str(script), "--", str(adapter), str(spec)],
        text=True, capture_output=True, timeout=180, env=env,
    )
    output = result.stdout + "\n" + result.stderr
    if result.returncode != 0 or "PASS: lod tiers" not in result.stdout or "FAIL:" in output:
        raise AssertionError(f"Godot LOD adapter failed ({result.returncode})\n{output}")
    print(result.stdout.strip())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--godot", help="Godot 4.8 binary for headless adapter checks")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        scenario = build(args.binary, Path(tmp))
        print(f"baked two point cells, manifest receipts {len(scenario['good'])}")
        if args.godot:
            play(args.godot, scenario)


if __name__ == "__main__":
    main()
