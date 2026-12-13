#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Publish Lumen Lane and check cell reuse, collision and an optional Godot frame.

    python3 tests/blinder/street_test.py --godot /path/to/godot \\
        --output /tmp/street-preview /path/to/blinder

The generator is stdlib only. Publishing uses the Blinder MCP server with
arbitrary Python disabled. --installed reads street.py from the binary's
agent-kit. Frames and path estimates are written under --output.
"""

import argparse
import importlib.util
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_street(binary, installed):
    kit = Path(binary).resolve().parent / "agent-kit" if installed else HERE.parents[1] / "scripts/blinder_agent_kit"
    path = kit / "street.py"
    if not path.is_file():
        raise SystemExit(f"Missing street generator: {path}")
    spec = importlib.util.spec_from_file_location("lumen_street", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, kit


def glb_document(path):
    raw = Path(path).read_bytes()
    if raw[:4] != b"glTF":
        raise AssertionError(f"Not a GLB: {path}")
    length, kind = struct.unpack_from("<II", raw, 12)
    if kind != 0x4E4F534A:
        raise AssertionError(f"GLB JSON chunk missing in {path}")
    return json.loads(raw[20:20 + length])


def material_record(document, name):
    found = [item for item in document["materials"] if item.get("name") == name]
    if len(found) != 1:
        raise AssertionError(f"{name} materials: {len(found)}")
    return found[0]


def position_bounds(document):
    bounds = []
    for mesh in document["meshes"]:
        for primitive in mesh["primitives"]:
            accessor = document["accessors"][primitive["attributes"]["POSITION"]]
            bounds.append((accessor["count"], accessor["min"], accessor["max"]))
    return bounds


def near(actual, expected, tol=1e-4):
    if len(actual) != len(expected):
        raise AssertionError((actual, expected))
    for left, right in zip(actual, expected):
        for got, want in zip(left[1], right[1]):
            if abs(got - want) > tol:
                raise AssertionError((left, right))
        for got, want in zip(left[2], right[2]):
            if abs(got - want) > tol:
                raise AssertionError((left, right))
        if left[0] != right[0]:
            raise AssertionError((left, right))


def cells_of(folder):
    manifest = json.loads((folder / "world.json").read_text())
    found = {}
    for entry in manifest["cells"]:
        payload = json.loads((folder / entry["runtime"]).read_text())
        found[tuple(entry["coord"])] = {"entry": entry, "payload": payload}
    return found


def publish_pair(client, root, name, glass_alpha=None, scene_id=None):
    budgets = {"max_visible_triangles": 8000, "max_resident_bytes": 8 * 1024 * 1024}
    glb_args = {"profile": "gltf_game", "output_dir": str(root / f"{name}-glb"), "budgets": budgets}
    if glass_alpha is not None:
        glb_args["transmission_fallback"] = {"Glass": glass_alpha}
    glb, _ = client.tool("blinder_publish_asset", glb_args)
    usd, _ = client.tool("blinder_publish_asset", {"profile": "usd_arkit", "output_dir": str(root / f"{name}-usd")})
    glb_path = root / f"{name}-glb" / glb["file"]
    usd_path = root / f"{name}-usd" / usd["file"]
    runtime, _ = client.tool("blinder_verify_runtime", {"filepath": str(glb_path)})
    if not runtime["ok"] or runtime["metadata"]["scene"]["id"] != (scene_id or f"street.{name}"):
        raise AssertionError(runtime)
    return glb_path, usd_path


def world_request(street, paths, dest, previous=None):
    prototypes = {}
    for name, (glb, usd) in paths.items():
        item = {"glb": str(glb), "usdz": str(usd)}
        if name == "storefront":
            item["collision_boxes"] = street.collision_boxes()
        prototypes[name] = item
    request = {
        "output_dir": str(dest),
        "cell_size": street.CELL_SIZE,
        "point_instancing": True,
        "prototypes": prototypes,
        "instances": street.instances(),
    }
    if previous:
        request["previous_dir"] = str(previous)
    return request


def check_usd(python, folder):
    script = r"""
import json, sys
from pathlib import Path
from pxr import Usd, UsdGeom
folder = Path(sys.argv[1])
stage = Usd.Stage.Open(str(folder / "world.usda"))
points = 0
colliders = []
ids = []
for prim in stage.Traverse():
    if prim.IsA(UsdGeom.PointInstancer):
        points += 1
        ids.extend(UsdGeom.PrimvarsAPI(prim).GetPrimvar("blinder:id").Get())
    name = prim.GetCustomDataByKey("blinder:collider")
    if name:
        colliders.append(name)
        applied = prim.GetMetadata("apiSchemas").GetAppliedItems()
        if "PhysicsCollisionAPI" not in applied:
            raise SystemExit(f"missing collision API on {prim.GetPath()}")
manifest = json.loads((folder / "world.json").read_text())
expect = sum(1 for cell in manifest["cells"] if cell["usd_layout"] == "points")
if points != expect or len(ids) != 16 or len(colliders) != 33:
    print(f"ERROR: points {points} ids {len(ids)} colliders {len(colliders)}", file=sys.stderr)
    raise SystemExit(1)
print("PASS: usd street", points, "point cells,", len(ids), "point ids,", len(colliders), "colliders")
"""
    result = subprocess.run([python, "-c", script, str(folder)], text=True, capture_output=True, timeout=60)
    _require_clean(result, "PASS: usd street")


def _require_clean(result, success):
    """A zero exit is not enough: Godot and the USD reader can report a script error and still quit 0."""
    output = f"{result.stdout or ''}\n{result.stderr or ''}"
    markers = ("SCRIPT ERROR", "Parse Error", "Traceback (most recent call last)", "ERROR:")
    if result.returncode or success not in (result.stdout or "") or any(marker in output for marker in markers):
        raise AssertionError(output[-5000:])
    print(result.stdout)


def bake_tiers(client, world, cells):
    """Keep the tier catalog relocatable and separate from the immutable world."""
    tiers = {}
    for cell in cells.values():
        entry = cell["entry"]
        if entry["usd_layout"] != "points":
            continue
        key = entry["key"]
        dest = world.parent / "tiers" / key
        result, _ = client.tool("blinder_build_cell_hlod", {
            "world_dir": str(world), "key": key, "output_dir": str(dest),
        })
        assert result["cell"] == key and result["counts"]["placements"] == entry["count"]
        assert {p["id"] for p in result["placements"]} == {p["id"] for p in cell["payload"]["instances"]}
        tiers[key] = {"directory": f"tiers/{key}", "manifest_sha256": result["manifest_sha256"]}
    assert len(tiers) == 3
    return tiers


def tier_route(client, world, tiers):
    """Walk out and back through the same hysteresis band on the revised street."""
    viewers = [[9, 2, 5], [9, 7, 24], [9, 7, 20], [0, 2, 4], [9, 2, 5], [9, 7, 20]]
    lod = {"near_m": 6, "far_m": 10, "viewers": viewers}
    catalog = {key: {**tier, "directory": str(world.parent / tier["directory"])} for key, tier in tiers.items()}
    result, _ = client.tool("blinder_analyze_world_path", {
        "world_dir": str(world), "cache_scope": "cell", "lod": {**lod, "tiers": catalog},
        "load_aabbs": [[[0, 0, -4], [18, 7, 13]]] * len(viewers),
    })
    steps = result["steps"]
    assert [len(step["far"]) for step in steps] == [0, 3, 3, 1, 0, 0]
    assert steps[1]["draws"] < steps[0]["draws"] == steps[-1]["draws"]
    assert all(step["triangles"] == steps[0]["triangles"] and step["collision_boxes"] == 33 for step in steps)
    assert steps[2]["load_bytes"] == steps[-1]["load_bytes"] == 0
    assert steps[1]["load_bytes"] == sum(
        (Path(tier["directory"]) / name).stat().st_size for tier in catalog.values()
        for name in ("hlod.json", "hlod.glb"))
    (world.parent / "tier-estimates.json").write_text(json.dumps(result, indent=2) + "\n")
    return {**lod, "steps": steps}


def render_godot(godot, kit, folder, probes):
    project = folder / "godot-project"
    project.mkdir()
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="LumenLane"\n')
    probe_path = folder / "probes.json"
    probe_path.write_text(json.dumps(probes))
    command = [
        godot, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
        "--path", str(project), "--quit-after", "240", "--script", str(HERE / "consumers/street.gd"),
        "--", str(kit / "blinder_cell.gd"), str(folder / "world"), str(probe_path), str(folder),
    ]
    result = subprocess.run(command, text=True, capture_output=True, timeout=180)
    _require_clean(result, "PASS: lumen lane")
    for name in ("street.png", "facade.png", "lagoon.png", "full.png", "far.png"):
        image = folder / name
        if not image.is_file() or image.stat().st_size < 10000:
            raise AssertionError(f"Missing preview {image}")


def run(binary, root, godot, usd_python, installed):
    street, kit = load_street(binary, installed)
    summary = street.check()
    print("generator", summary)
    from agent_e2e_test import McpClient

    client = McpClient(binary, "--no-python")
    paths = {}
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        for name in ("planter", "tree", "sidewalk", "road"):
            client.tool("blinder_compile_scene", {"clear": True, "spec": street.recipe(name)})
            paths[name] = publish_pair(client, root, name)
            print("published", name)
        client.tool("blinder_compile_scene", {"clear": True, "spec": street.recipe("storefront")})
        paths["storefront"] = publish_pair(client, root, "storefront", street.GLASS_ALPHA)
        print("published storefront")
        ochre = glb_document(paths["storefront"][0])
        glass = material_record(ochre, "Glass")
        if glass.get("alphaMode") != "BLEND" or abs(glass["pbrMetallicRoughness"]["baseColorFactor"][3] - street.GLASS_ALPHA) > 1e-4:
            raise AssertionError(glass)
        world = root / "world"
        report, _ = client.tool("blinder_compile_world", world_request(street, paths, world))
        if report["cells"] != 6 or report["point_cells"] != 3 or report["collision_boxes"] != 33 or report["reused"]:
            raise AssertionError(report)
        print("world", report)
        original = cells_of(world)
        shop = original[(0, 0)]["payload"]
        placed = next(item for item in shop["instances"] if item["id"] == "shop.0")
        if placed["components"]["role"] != "fiction" or shop["prototypes"]["storefront"].get("collision_boxes") is None:
            raise AssertionError(placed)
        if original[(0, 1)]["entry"]["usd_layout"] != "points":
            raise AssertionError(original[(0, 1)]["entry"])
        if any("collision_boxes" in item for item in original[(0, 1)]["payload"]["prototypes"].values()):
            raise AssertionError("Point cell inherited collision")
        overlaps = []
        prior = []
        for box in street.walk_boxes():
            step, _ = client.tool("blinder_query_payloads", {
                "world_dir": str(world), "load_aabb": box, "prior_ids": prior,
            })
            if step["stale"] or not step["overlap"]:
                raise AssertionError(step)
            overlaps.append(step["overlap"])
            prior = step["overlap"]
        if overlaps[0] == overlaps[-1]:
            raise AssertionError(f"Walk did not change residency: {overlaps}")
        preview, _ = client.tool("blinder_revise_materials", {"materials": street.revision("lagoon"), "preview": True})
        if preview["materials"] != ["Awning", "Sign"] or preview["objects"] != ["Shell"]:
            raise AssertionError(preview)
        applied, _ = client.tool("blinder_revise_materials", {
            "materials": street.revision("lagoon"), "expected_revision": preview["before"],
        })
        if applied["preview"] or applied["revision"] == preview["before"]:
            raise AssertionError(applied)
        paths["storefront"] = publish_pair(
            client, root, "storefront-lagoon", street.GLASS_ALPHA, "street.storefront")
        # The live scene is still the storefront, so the runtime id stays storefront.
        lagoon_doc = glb_document(paths["storefront"][0])
        if material_record(lagoon_doc, "Awning") == material_record(ochre, "Awning"):
            raise AssertionError("Awning factor was not revised")
        if material_record(lagoon_doc, "AwningCream") != material_record(ochre, "AwningCream"):
            raise AssertionError("Cream stripe changed")
        near(position_bounds(lagoon_doc), position_bounds(ochre))
        runtime, _ = client.tool("blinder_verify_runtime", {"filepath": str(paths["storefront"][0])})
        if runtime["metadata"]["scene"]["id"] != "street.storefront":
            raise AssertionError(runtime)
        revised_dir = root / "world-lagoon"
        revised, _ = client.tool("blinder_compile_world", world_request(street, paths, revised_dir, world))
        if revised["reused"] != 3 or revised["point_cells"] != 3 or revised["bounds_cached"] != 4:
            raise AssertionError(revised)
        updated = cells_of(revised_dir)
        for coord, before in original.items():
            after = updated[coord]
            kinds = {item["prototype"] for item in before["payload"]["instances"]}
            if "storefront" in kinds:
                if after["entry"]["key"] == before["entry"]["key"] or after["entry"]["usd_layout"] != "references":
                    raise AssertionError((coord, before["entry"]["key"], after["entry"]["key"]))
            else:
                if after["entry"]["key"] != before["entry"]["key"] or after["entry"]["usd_layout"] != "points":
                    raise AssertionError(coord)
                if (revised_dir / after["entry"]["usd"]).read_bytes() != (world / before["entry"]["usd"]).read_bytes():
                    raise AssertionError(f"Reused cell bytes changed at {coord}")
        delta, _ = client.tool("blinder_query_payloads", {
            "world_dir": str(revised_dir), "load_aabb": [[0, 0, -4], [18, 7, 13]],
            "prior_ids": [cell["entry"]["key"] for cell in original.values()],
        })
        if delta["stale"] or len(delta["overlap"]) != 6 or len(delta["load"]) != 3 or len(delta["unload"]) != 3:
            raise AssertionError(delta)
        print("revision reused the 3 street cells and rebuilt the 3 shop cells", revised)
        estimate = analyze(client, root, world, street)
        tiers = bake_tiers(client, world, original)
        route = tier_route(client, revised_dir, tiers)
        if usd_python:
            check_usd(usd_python, world)
    finally:
        client.close()
    if godot:
        render_godot(godot, kit, root, {**street.probes(), "delta": delta, "tiers": tiers, "route": route})
    return estimate


def analyze(client, root, world, street):
    estimate, _ = client.tool("blinder_analyze_world_path", {
        "world_dir": str(world),
        "load_aabbs": street.walk_boxes(),
        "cache_scope": "cell",
        "batch_points": True,
        "budgets": {"max_draws": 80, "max_triangles": 10000, "max_load_bytes": 1048576},
    })
    if not estimate["ok"] or estimate["cache_scope"] != "cell" or len(estimate["steps"]) != len(street.walk_boxes()):
        raise AssertionError(estimate)
    (root / "path-estimates.json").write_text(json.dumps(estimate, indent=2) + "\n")
    peak = estimate["peak"]
    print(
        "PATH cache_scope=cell steps", len(estimate["steps"]),
        "peak cells", peak["cells"], "instances", peak["instances"],
        "collisions", peak["collision_boxes"], "draws", peak["draws"],
        "triangles", peak["triangles"], "load_bytes", estimate["total_load_bytes"],
    )
    return estimate


def main():
    parser = argparse.ArgumentParser(description="Build and check the Lumen Lane street block")
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true", help="Use the generator shipped beside the binary")
    parser.add_argument("--output", type=Path, help="Keep packages, worlds, estimates and optional renders here")
    parser.add_argument("--godot", help="Render static beauty frames with this Godot 4 binary")
    parser.add_argument("--usd-python", help="External Python with usd-core for a stage check")
    args = parser.parse_args()
    binary = str(Path(shutil.which(args.binary) or args.binary).resolve())
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        run(binary, args.output.resolve(), args.godot, args.usd_python, args.installed)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            run(binary, Path(tmp), args.godot, args.usd_python, args.installed)


if __name__ == "__main__":
    main()
