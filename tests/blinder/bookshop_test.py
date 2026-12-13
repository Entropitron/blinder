#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Walk into a furnished shop, replacing only its cell. The neighboring shell stays resident."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

from agent_e2e_test import McpClient
from street_test import HERE, _require_clean, cells_of, load_street, publish_pair


def route(client, target, stocked):
    # Reserve 2 cm on either side of the actual Godot box. The same endpoints
    # remain open, but the original shortcut crosses the new counter.
    sweep = {"world_dir": str(target), "size": [.64, 1.8, .44]}
    start, goal = [2, .28, -1.4], [4.8, .28, -2.1]
    request = {**sweep, "start": start, "goal": goal, "bounds": [[1, -2.5], [5, -.4]], "spacing": .05}
    shortcut, _ = client.tool("blinder_check_world_clearance", {**sweep, "feet": [start, goal]})
    assert shortcut["clear_of_boxes"] == (not stocked)
    if stocked:
        assert shortcut["first_hit_per_segment"][0]["box"] == "counter"
    result, _ = client.tool("blinder_plan_world_route", request)
    assert result["found"] and not result["instances_without_boxes"], result
    feet = result["feet"]
    assert feet[0] == start and feet[-1] == goal and all(point[1] == start[1] for point in feet)
    assert (len(feet) > 2) == stocked
    length = sum(math.dist(a, b) for a, b in zip(feet, feet[1:]))
    assert math.isclose(result["length_m"], length, abs_tol=1e-6) and length < 3.6
    replay, _ = client.tool("blinder_check_world_clearance", {**sweep, "feet": feet})
    assert replay["clear_of_boxes"] and result["collision_boxes"] == shortcut["collision_boxes"]
    if stocked:
        assert client.tool("blinder_plan_world_route", request)[0] == result
        for endpoint in ("start", "goal"):
            blocked, _ = client.tool("blinder_plan_world_route", {**request, endpoint: [3.62, .28, -1.57]})
            assert not blocked["feet"] and blocked["reason"] == endpoint + "_blocked"
        # Neither endpoint is obstructed. Confine the entire search to a
        # narrow strip across the middle of the counter: no detour fits.
        blocked, _ = client.tool("blinder_plan_world_route", {
            **request, "goal": [4.8, .28, -1.4], "bounds": [[1.8, -1.9], [5, -1.3]],
        })
        assert not blocked["found"] and not blocked["feet"] and blocked["reason"] == "no_grid_route", blocked
        for change in ({"spacing": .0001}, {"start": [2, .29, -1.4]}, {"bounds": [[2.1, -2.5], [5, -.4]]}):
            response = client.call("tools/call", {"name": "blinder_plan_world_route",
                                                   "arguments": {**request, **change}})["result"]
            assert response["isError"], response
    print(target.name, "route", feet, "length", length)
    return feet


def publish(client, street, root):
    def pair(name, recipe, boxes, glass=None):
        client.tool("blinder_compile_scene", {"clear": True, "spec": recipe})
        glb, usdz = publish_pair(client, root, name, glass, recipe["runtime"]["scene"]["id"])
        return {"glb": str(glb), "usdz": str(usdz), "collision_boxes": boxes}

    shell = pair("open", street.recipe("storefront", entrance="open"),
                 street.collision_boxes("open"), street.GLASS_ALPHA)
    furniture = pair("interior", street.recipe("interior"), street.collision_boxes("interior"))
    world = {"cell_size": street.CELL_SIZE, "prototypes": {"shell": shell}, "instances": [
        {"id": f"shop.{i}", "prototype": "shell", "position": [3 + 6*i, 0, 0]} for i in range(3)
    ]}
    steps = []
    previous = []
    for directory in ("empty", "stocked"):
        target = root / directory
        if previous:
            world["previous_dir"] = str(root / "empty")
            world["prototypes"]["interior"] = furniture
            world["instances"].append(street.furnish("shop.0"))
        report, _ = client.tool("blinder_compile_world", {**world, "output_dir": str(target)})
        assert report["cells"] == 3 and report["reused"] == (2 if previous else 0)
        cells = cells_of(target)
        if previous:
            for coord in ((1, 0), (2, 0)):
                relative = cells[coord]["entry"]["usd"]
                assert (root / "empty" / relative).read_bytes() == (target / relative).read_bytes()
        step, _ = client.tool("blinder_query_payloads", {
            "world_dir": str(target), "load_aabb": [[0, 0, -4], [18, 7, 2]], "prior_ids": previous,
        })
        assert not step["stale"] and len(step["overlap"]) == 3
        assert (len(step["load"]), len(step["unload"])) == ((1, 1) if previous else (3, 0))
        previous = step["overlap"]
        # The end point crosses the back wall. An interior shelf should
        # intercept the actor earlier without obstructing the doorway.
        probe, _ = client.tool("blinder_check_world_clearance", {
            "world_dir": str(target), "size": [.6, 1.8, .4],
            "feet": [[2, .28, 1.5], [2, .28, -1.4], [2, .28, -3.8]],
        })
        hit, = probe["first_hit_per_segment"]
        assert hit["segment"] == 1 and hit["instance"] == ("shop.0" if directory == "empty" else "shop.0.interior"), hit
        assert probe["collision_boxes"] == report["collision_boxes"] and not probe["instances_without_boxes"]
        steps.append({**step, "directory": directory, "fraction": hit["enter"],
                      "route": route(client, target, directory == "stocked"),
                      "neighbor": cells[1, 0]["entry"]["key"]})
        print(directory, hit["box"], "contact at", hit["feet"], "boxes", report["collision_boxes"])
    assert steps[0]["fraction"] > steps[1]["fraction"] + .05
    unload, _ = client.tool("blinder_query_payloads", {
        "world_dir": str(root / "stocked"), "load_aabb": [[50, 0, 50], [60, 7, 60]], "prior_ids": previous,
    })
    assert not unload["overlap"] and len(unload["unload"]) == 3
    (root / "steps.json").write_text(json.dumps([*steps, {**unload, "directory": "stocked"}]))


def check_usd(root):
    from pxr import Gf, Usd, UsdGeom, UsdPhysics

    for directory in ("empty", "stocked"):
        world = root / directory
        stage = Usd.Stage.Open(str(world / "world.usda"), load=Usd.Stage.LoadNone)
        assert not stage.GetLoadSet()
        cell = cells_of(world)[0, 0]
        stage.Load(cell["entry"]["prim"])
        assert not stage.GetCompositionErrors() and len(stage.GetLoadSet()) == 1
        cache = UsdGeom.XformCache()
        expected = {}
        for item in cell["payload"]["instances"]:
            asset = cell["payload"]["prototypes"][item["prototype"]]
            for box in asset["collision_boxes"]:
                expected[item["id"], box["id"]] = box
        for prim in stage.Traverse():
            name = prim.GetCustomDataByKey("blinder:collider")
            if not name:
                continue
            ident = prim.GetParent().GetCustomDataByKey("blinder:id")
            box = expected.pop((ident, name))
            assert prim.HasAPI(UsdPhysics.CollisionAPI) and UsdPhysics.CollisionAPI(prim).GetCollisionEnabledAttr().Get()
            matrix = cache.GetLocalToWorldTransform(prim)
            assert UsdGeom.Cube(prim).GetSizeAttr().Get() == 1
            for sign in (-.5, .5):
                actual = matrix.Transform(Gf.Vec3d(sign))
                corner = [origin + p + sign * d for origin, p, d in zip((3, 0, 0), box["center"], box["size"])]
                assert math.dist(actual, corner) < 1e-6
        assert not expected
        stage.Unload(cell["entry"]["prim"])
        assert not stage.GetLoadSet()
        print("OpenUSD", Usd.GetVersion(), directory, "collision volumes matched")


def check(args, root):
    street, kit = load_street(args.binary, args.installed)
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        publish(client, street, root)
    finally:
        client.close()
    if args.usd_python:
        code = ("import runpy, sys, pathlib; sys.path.insert(0, sys.argv[1]); "
                "runpy.run_path(sys.argv[2])['check_usd'](pathlib.Path(sys.argv[3]))")
        subprocess.run([args.usd_python, "-c", code, HERE, Path(__file__).resolve(), root], check=True, timeout=45)
    if args.godot:
        project = root / "project"
        project.mkdir()
        (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Bookshop"\n')
        proc = subprocess.run([
            args.godot, "--path", project, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
            "--quit-after", "180", "--script", HERE / "consumers/bookshop.gd",
            "--", kit / "blinder_cell.gd", root,
        ], timeout=90, capture_output=True, text=True)
        _require_clean(proc, "PASS: bookshop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--usd-python")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        check(args, args.output.resolve())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(args, Path(tmp))
