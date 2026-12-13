#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drive real USD payload residency from an MCP camera path after relocating the package."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
from statistics import median
import subprocess
import tempfile


def entrances(client, root, pair):
    boxes = [
        {"id": "west", "center": [-1.75, 1.375, 0], "size": [.5, 2.75, .8]},
        {"id": "east", "center": [1.75, 1.375, 0], "size": [.5, 2.75, .8]},
        {"id": "beam", "center": [0, 3, 0], "size": [4, .5, .8]},
        {"id": "landing", "center": [0, -.1, 2], "size": [4, .2, 4]},
    ]
    dest = root / "entrances"
    entrance = dict(pair, collision_boxes=boxes)
    request = {"cell_size": 16, "point_instancing": True, "output_dir": str(dest),
               "prototypes": {"arch": entrance, "background": pair}, "instances": [
                   {"id": "front", "position": [0, 0, 0], "prototype": "arch", "components": {"room": "hall"}},
                   {"id": "side", "position": [8, 0, 0], "prototype": "arch", "yaw_degrees": 90, "scale": 1.5},
                   {"id": "distant", "position": [-24, 0, 0], "prototype": "background"},
               ]}
    for invalid in ([boxes[0]] * 2, [dict(boxes[0], size=[1, 0, 2])]):
        entrance["collision_boxes"] = invalid
        reply = client.call("tools/call", {"name": "blinder_compile_world", "arguments": request})
        assert reply["result"]["isError"] and not dest.exists()
    entrance["collision_boxes"] = boxes
    report, _ = client.tool("blinder_compile_world", request)
    assert report["point_cells"] == 1 and report["collision_boxes"] == 8 and report["cells"] == 2
    dest = dest.rename(root / "doors")
    clearance(client, dest)
    boxes.reverse()
    request.update(previous_dir=str(dest), output_dir=str(root / "reordered"))
    assert client.tool("blinder_compile_world", request)[0]["reused"] == 2
    boxes[0]["size"][2] = 2
    request.update(output_dir=str(root / "narrow"))
    revised, _ = client.tool("blinder_compile_world", request)
    assert revised["reused"] == 1 and revised["bounds_cached"] == 2
    # These probes are outside both visible assets, inside only the original landings.
    for position in ([0, -.1, 3.75], [13.5, -.1, 0]):
        for folder, count in ((dest, 1), (root / "narrow", 0)):
            query = {"world_dir": str(folder), "load_aabb": [position, position]}
            hits, _ = client.tool("blinder_query_payloads", query)
            assert not hits["stale"] and len(hits["overlap"]) == count, hits

    # Oblique, thin obstacle: the world AABB overlaps the first route but
    # the actual rotated box does not. The second crosses its narrow side.
    diagonal = root / "diagonal"
    request.update(output_dir=str(diagonal), instances=[
        {"id": "panel", "position": [0, 0, 0], "prototype": "arch", "yaw_degrees": 45}])
    entrance["collision_boxes"] = [{"id": "screen", "center": [0, 1, 0], "size": [4, 2, .01]}]
    client.tool("blinder_compile_world", request)
    probe = {"world_dir": str(diagonal), "size": [.2, 1.8, .2],
             "feet": [[1, 0, .8], [.8, 0, 1], [-.8, 0, -1]]}
    result, _ = client.tool("blinder_check_world_clearance", probe)
    hit, = result["first_hit_per_segment"]
    assert hit["segment"] == 1 and hit["box"] == "screen"
    assert abs(hit["enter"] - (.5 - (.2 + math.sqrt(2)*.005) / 3.6)) < 1e-8
    route = {"world_dir": str(diagonal), "size": probe["size"], "start": probe["feet"][0],
             "goal": probe["feet"][1], "bounds": [[-2, -2], [2, 2]], "spacing": .5}
    # Both off-grid points are inside the panel's AABB, but on the same
    # side of the actual rotated box.
    direct, _ = client.tool("blinder_plan_world_route", route)
    assert direct["feet"] == probe["feet"][:2] and direct["expanded"] == 0
    checked_detour(client, dict(route, goal=probe["feet"][2]))
    with (diagonal / (hit["cell"] + ".json")).open("a") as file:
        file.write(" ")
    reply = client.call("tools/call", {"name": "blinder_check_world_clearance", "arguments": probe})["result"]
    assert reply["isError"] and "Stale cell" in reply["content"][0]["text"]
    # Even a direct, unobstructed leg must reject the stale world.
    reply = client.call("tools/call", {"name": "blinder_plan_world_route", "arguments": route})["result"]
    assert reply["isError"] and "Stale cell" in reply["content"][0]["text"], reply
    route_controls(client, root, pair)


def checked_detour(client, request):
    result, _ = client.tool("blinder_plan_world_route", request)
    feet = result["feet"]
    assert result["found"] and result["reason"] is None and result["expanded"] > 0
    assert len(feet) > 2 and feet[0] == request["start"] and feet[-1] == request["goal"]
    assert math.isclose(result["length_m"], sum(math.dist(a, b) for a, b in zip(feet, feet[1:])))
    (x0, z0), (x1, z1) = request["bounds"]
    assert all(x0 <= x <= x1 and z0 <= z <= z1 and y == feet[0][1] for x, y, z in feet)
    sweep, _ = client.tool("blinder_check_world_clearance", {
        "world_dir": request["world_dir"], "feet": feet, "size": request["size"],
    })
    assert sweep["clear_of_boxes"] and not sweep["first_hit_per_segment"]
    return result


def route_controls(client, root, pair):
    # A half-metre body can graze both posts only at x=.25. A coarser
    # grid misses the gap, but a straight, off-grid route still fits.
    directory = str(root / "gap")
    posts = [{"id": "west", "center": [-1, 1, 0], "size": [2, 2, .5]},
             {"id": "east", "center": [1.5, 1, 0], "size": [2, 2, .5]}]
    client.tool("blinder_compile_world", {
        "output_dir": directory, "cell_size": 16,
        "prototypes": {"gate": dict(pair, collision_boxes=posts)},
        "instances": [{"id": "gate", "position": [0, 0, 0], "prototype": "gate"}],
    })
    route = {"world_dir": directory, "start": [-1, 0, -1], "goal": [-1, 0, 1],
             "size": [.5, 1.6, .5], "bounds": [[-2, -1.5], [2, 1.5]], "spacing": .25}
    detour = checked_detour(client, route)
    assert detour["length_m"] > 2 and detour["collision_boxes"] == 2
    assert client.tool("blinder_plan_world_route", route)[0] == detour
    route["spacing"] = .5
    blocked, _ = client.tool("blinder_plan_world_route", route)
    assert blocked["reason"] == "no_grid_route" and not blocked["feet"] and blocked["expanded"] > 0
    straight = dict(route, start=[.25, 0, -.75], goal=[.25, 0, .75])
    assert client.tool("blinder_plan_world_route", straight)[0]["feet"] == [straight["start"], straight["goal"]]
    for change, message in [({"goal": [0, 1, 0]}, "same height"), ({"size": [0, 1, 1]}, "micrometre"),
                            ({"goal": [3, 0, 0]}, "ordered bounds"), ({"spacing": .001}, "65536")]:
        reply = client.call("tools/call", {"name": "blinder_plan_world_route", "arguments": {**route, **change}})
        assert reply["result"]["isError"] and message in reply["result"]["content"][0]["text"], reply


def clearance(client, folder):
    def query(path, size):
        report, _ = client.tool("blinder_check_world_clearance", {
            "world_dir": str(folder), "feet": path, "size": size,
        })
        assert report["instances_without_boxes"] == 1 and report["collision_boxes"] == 8
        assert report["clear_of_boxes"] == (not report["first_hit_per_segment"])
        return report["first_hit_per_segment"]

    route = [[0, 0, 4], [0, 0, -4], [0, 0, 4]]
    assert not query(route, [3, 2.75, .6])  # exact side, floor and lintel contact
    wide = query(route, [3.01, 2, .6])
    assert len(wide) == 2
    for hit in wide:
        assert hit["instance"] == "front" and hit["box"] in {"west", "east"}
    forward, back = query(route, [.5, 2.76, .6])
    for i, hit in enumerate((forward, back)):
        assert hit["segment"] == i and hit["box"] == "beam"
        assert abs(hit["enter"] - 3.3/8) < 1e-8 and abs(hit["exit"] - 4.7/8) < 1e-8
        assert abs(hit["feet"][2] - (.7 if i == 0 else -.7)) < 1e-8
    hit, = query([[14, 0, 2.7], [3, 0, 2.7]], [.4, 1.8, .4])
    assert hit["instance"] == "side" and hit["box"] == "west" and abs(hit["feet"][0] - 8.8) < 1e-8
    hit, = query([[13.5, -.01, 0]] * 2, [.4, 1.8, .4])
    assert hit["box"] == "landing" and hit["enter"] == 0 and hit["exit"] == 1


def check_staging(client, root):
    """Jump between disjoint cells that reference the same textured arch."""
    finish, _ = client.tool("blinder_generate_surface", {
        "preset": "stone", "resolution": 32, "output_dir": str(root / "finish"),
    })
    client.tool("blinder_revise_materials", {"materials": {"Stone": {"pbr": finish["pbr"]}}})
    for profile in ("gltf_game", "usd_arkit"):
        client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(root / ("stone-" + profile))})
    glb = str(root / "stone-gltf_game/asset.glb")
    costs, _ = client.tool("blinder_analyze_realtime", {"filepath": glb})
    size = costs["textures"]["resident_bytes"]
    assert size > 0
    world = str(root / "textured")
    client.tool("blinder_compile_world", {
        "output_dir": world, "cell_size": 8, "point_instancing": True,
        "prototypes": {"arch": {"glb": glb, "usdz": str(root / "stone-usd_arkit/asset.usdz")}},
        "instances": [{"id": f"arch.{x}", "position": [x, 0, 0], "prototype": "arch"} for x in (0, 16)],
    })
    request = {"world_dir": world, "batch_points": True,
               "load_aabbs": [[[x, 0, 0], [x, 1, 0]] for x in (0, 16, 16, 32)],
               "budgets": {"max_resident_bytes": size, "max_staging_bytes": size}}
    shared, _ = client.tool("blinder_analyze_world_path", request)
    assert shared["ok"] and shared["peak"]["staging_bytes"] == size
    (root / "textured/steps.json").write_text(json.dumps(shared["steps"]))
    separate, _ = client.tool("blinder_analyze_world_path", {**request, "cache_scope": "cell"})
    assert [s["resident_bytes"] for s in separate["steps"]] == [size, size, size, 0]
    assert [s["staging_bytes"] for s in separate["steps"]] == [size, 2 * size, size, size]
    assert separate["budget_errors"] == [
        {"step": 1, "code": "over_budget", "budget": "max_staging_bytes", "actual": 2 * size, "limit": size}]


def check_instance_masks(client, root):
    from leather_test import decode_png

    def project(stage, name, camera, resolution, **options):
        output = root / f"{name}.png"
        client.tool("blinder_project_silhouette", {
            "usd_path": str(stage), "projection": camera, "resolution": resolution,
            "output": str(output), **options,
        })
        rows = decode_png(output)[-1]
        return {(x, y) for y, row in enumerate(rows) for x, v in enumerate(row) if v}

    # Nonsequential IDs, different prototype roots, a moving copy, and
    # successive invisible IDs. No prototype should appear on its own.
    stage = root / "copies.usda"
    stage.write_text("""#usda 1.0
(
    metersPerUnit = 0.01
    upAxis = "Z"
)
def PointInstancer "Tiles" {
    double3 xformOp:translate = (1,1,0)
    uniform token[] xformOpOrder = ["xformOp:translate"]
    rel prototypes = [</Tiles/Panel>, </Tiles/Frame>]
    int[] protoIndices = [0, 1, 0]
    int64[] ids = [99, 6, 23]
    int64[] invisibleIds.timeSamples = {0: [6], 2: [99]}
    point3f[] positions.timeSamples = {
        0: [(2,0,0),(6,0,0),(10,0,0)],
        2: [(2,0,0),(6,0,0),(10,4,0)]
    }
    def Mesh "Panel" {
        uniform token subdivisionScheme = "none"
        double3 xformOp:translate = (1,0,0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
        point3f[] points = [(0,0,0),(2,0,0),(2,2,0),(0,2,0),(5,5,0),(6,5,0),(6,6,0)]
        int[] faceVertexCounts = [4]
        int[] faceVertexIndices = [0,1,2,3]
    }
    def Xform "Frame" {
        double3 xformOp:translate = (0,2,0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
        def Mesh "Child" {
            uniform token subdivisionScheme = "none"
            double3 xformOp:translate = (0,1,0)
            uniform token[] xformOpOrder = ["xformOp:translate"]
            point3f[] points = [(0,0,0),(1,0,0),(1,3,0),(0,3,0)]
            int[] faceVertexCounts = [4]
            int[] faceVertexIndices = [0,1,2,3]
        }
    }
}
""")
    for t in (0, 1, 2):
        camera = [[100, 0, 0, 0], [0, 100, 0, 0], [0, 0, 0, 1]]
        got = project(stage, f"tiles-{t}", camera, [16, 10], usd_time_code=t)
        fixed = {(4, 1), (4, 2), (5, 1), (5, 2)} if t < 2 else {(7, 4), (7, 5), (7, 6)}
        assert got == fixed | {(x, y + 2 * t) for x in (12, 13) for y in (1, 2)}, (t, got)
    for i, broken in enumerate((stage.read_text().replace("protoIndices = [0, 1, 0]", "protoIndices = [0, 1, 2]"),
                                stage.read_text().replace('def Mesh "Panel"', 'def PointInstancer "Panel"'))):
        bad = root / f"bad-copies-{i}.usda"
        bad.write_text(broken)
        output = root / "bad-copies.png"
        reply = client.call("tools/call", {"name": "blinder_project_silhouette", "arguments": {
            "usd_path": str(bad), "usd_time_code": 0, "projection": camera,
            "resolution": [16, 10], "output": str(output),
        }})["result"]
        assert reply["isError"] and not output.exists()

    # A top-down view turns each lintel into a rectangle. Only the last
    # arch, at (31, 31), grew from scale 1 to 2.5 after relocation.
    camera = [[12, 0, 0, 64], [0, -12, 0, 64], [0, 0, 0, 1]]
    before, after = [project(root / name / "world.usda", name, camera, [512, 512])
                     for name in ("original", "relocated-points")]

    def footprint(i, scale):
        angle = math.radians(i % 360)
        c, s = math.cos(angle), math.sin(angle)
        dx, dy = 64 + 12 * (i % 32), 64 + 12 * (i // 32)
        half_width, half_depth = 24 * scale, 4.8 * scale
        rx = math.ceil(abs(c) * half_width + abs(s) * half_depth)
        ry = math.ceil(abs(s) * half_width + abs(c) * half_depth)
        for y in range(-ry, ry):
            for x in range(-rx, rx):
                if (abs(c * (x + .5) - s * (y + .5)) < half_width
                        and abs(s * (x + .5) + c * (y + .5)) < half_depth):
                    yield x + dx, y + dy

    fixed = {p for i in range(1023) for p in footprint(i, 1 + (i % 3) * .25)}
    for actual, scale in ((before, 1), (after, 2.5)):
        expected = fixed.union(footprint(1023, scale))
        assert len(actual ^ expected) <= 4, (scale, len(actual ^ expected))
    assert len(after - before) > 990


def build(binary, root):
    from agent_e2e_test import McpClient

    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_compile_scene", {"clear": True, "spec": {
            "schema_version": "1.0", "name": "Arch", "units": "meters",
            "materials": {"Stone": {"pbr": {"base_color": [.4, .3, .2, 1]}}},
            "objects": [{"kind": "cube", "name": name, "location": location, "scale": scale,
                         "material": "Stone", "params": {"size": 2}}
                        for name, location, scale in [
                            ("Lintel", [0, 0, 3], [2, .4, .25]), ("West", [-1.75, 0, 1.375], [.25, .4, 1.375]),
                            ("East", [1.75, 0, 1.375], [.25, .4, 1.375]),
                        ]],
        }})
        for profile in ("gltf_game", "usd_arkit"):
            client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(root / profile)})
        report, _ = client.tool("blinder_compile_world", {
            "output_dir": str(root / "street"), "cell_size": 8,
            "prototypes": {"arch": {"glb": str(root / "gltf_game/asset.glb"),
                                    "usdz": str(root / "usd_arkit/asset.usdz")}},
            "instances": [{"prototype": "arch", "id": name, "position": [x, 0, 0], "yaw_degrees": yaw,
                           "scale": scale} for name, x, yaw, scale in (
                               ("west", -8.5, 0, 1), ("center", 7.5, 0, 1), ("east", 12, 90, 2),
                           )],
        })
        assert report["cells"] == 3 and not report["always_resident"], report
        copies = [{"id": f"arch.{i}", "prototype": ("rough", "smooth")[i % 2],
                   "position": [i % 32, 0, i // 32], "scale": 1 + (i % 3) * .25, "yaw_degrees": i % 360}
                  for i in range(1024)]
        prototype = {"glb": str(root / "gltf_game/asset.glb"), "usdz": str(root / "usd_arkit/asset.usdz")}
        entrances(client, root, prototype)
        args = {"prototypes": {"rough": prototype, "smooth": prototype}, "instances": copies,
                "point_instancing": True, "cell_size": 16}
        result, _ = client.tool("blinder_compile_world", {**args, "output_dir": str(root / "plaza")})
        assert result["point_cells"] == 4 and not result["reused"]
        copies.reverse()
        copies[0]["scale"] = 2.5
        result, _ = client.tool("blinder_compile_world", {
            **args, "output_dir": str(root / "edited"), "previous_dir": str(root / "plaza"),
        })
        assert result["point_cells"] == 4 and result["reused"] == 3
        (root / "plaza").rename(root / "original")
        (root / "edited").rename(root / "relocated-points")
        check_instance_masks(client, root)
        path = [(-10, -10), (7, 7), (15, 7), (15, 15), (22, 15), (22, 22), (50, 50)]
        request = {
            "world_dir": str(root / "original"), "batch_points": True,
            "load_aabbs": [[[x, 0, z], [x+1, 5, z+1]] for x, z in path], "budgets": {"max_draws": 6},
        }
        route, _ = client.tool("blinder_analyze_world_path", dict(request, cache_scope="cell"))
        shared, _ = client.tool("blinder_analyze_world_path", dict(request, cache_scope="world"))
        assert [step["cells"] for step in route["steps"]] == [0, 1, 2, 4, 2, 1, 0]
        assert not route["ok"] and route["budget_errors"] == [
            {"step": 3, "code": "over_budget", "budget": "max_draws", "limit": 6, "actual": 12}]
        size = (root / "gltf_game/asset.glb").stat().st_size
        for a, b, saved in zip(route["steps"], shared["steps"], (0, 0, 1, 2, 0, 0, 0), strict=True):
            assert dict(b, load_bytes=b["load_bytes"] + saved * size) == a, (a, b)
        (root / "original/route.json").write_text(json.dumps({
            "path": path, "steps": route["steps"], "shared_steps": shared["steps"],
        }))
        street = (root / "street").rename(root / "relocated")
        steps = []
        prior = []
        for left, right, ids in [
            (-7, -6.9, ["west"]), (0, 1, []), (9, 9.1, ["center"]), (9, 12, ["center", "east"]),
            (11.3, 11.4, ["east"]), (11.3, 11.4, ["east"]), (13, 15, []),
        ]:
            result, _ = client.tool("blinder_query_payloads", {
                "world_dir": str(street), "load_aabb": [[left, 0, -1], [right, 7, 1]], "prior_ids": prior,
            })
            assert not result["stale"] and not result["always_resident"]
            assert sorted(set(prior) - set(result["overlap"])) == result["unload"]
            assert sorted(set(result["overlap"]) - set(prior)) == result["load"]
            prior = result["overlap"]
            assert len(prior) == len(ids), result
            steps.append({"ids": ids, **result})
        (street / "path.json").write_text(json.dumps(steps))
        check_staging(client, root)
        return street
    finally:
        client.close()


def play(street, validate=False):
    from pxr import Sdf, Usd, UsdGeom

    stage = Usd.Stage.Open(str(street / "world.usda"), load=Usd.Stage.LoadNone)
    assert not stage.GetLoadSet()
    paths = {item["key"]: Sdf.Path(item["prim"]) for item in json.loads((street / "world.json").read_text())["cells"]}
    for step in json.loads((street / "path.json").read_text()):
        stage.LoadAndUnload([paths[k] for k in step["load"]], [paths[k] for k in step["unload"]])
        assert set(stage.GetLoadSet()) == {paths[k] for k in step["overlap"]}
        actual = sorted(p.GetCustomDataByKey("blinder:id") for p in stage.Traverse() if p.GetName().startswith("i_"))
        assert actual == step["ids"], (step, actual)
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
        for payload in step["payloads"]:
            prim = stage.GetPrimAtPath(payload["prim"])
            box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
            assert not box.IsEmpty()
            for key, corner in (("min", box.GetMin()), ("max", box.GetMax())):
                assert max(abs(a-b) for a, b in zip(corner, payload["bounds"][key])) < 1e-5, (box, payload)
    original = check_points(street.parent / "original", False, validate)
    assert check_points(street.parent / "relocated-points", True, validate) == original
    check_collisions(street.parent / "doors", validate)


def check_collisions(folder, validate):
    from pxr import Gf, Usd, UsdGeom

    stage = Usd.Stage.Open(str(folder / "world.usda"))
    cache = UsdGeom.XformCache()
    seen = set()
    for prim in stage.Traverse():
        name = prim.GetCustomDataByKey("blinder:collider")
        if not name:
            continue
        item = prim.GetParent().GetCustomDataByKey("blinder:id")
        seen.add((item, name))
        assert "PhysicsCollisionAPI" in prim.GetMetadata("apiSchemas").GetAppliedItems()
        if validate:
            from pxr import UsdPhysics
            assert prim.HasAPI(UsdPhysics.CollisionAPI) and UsdPhysics.CollisionAPI(prim).GetCollisionEnabledAttr().Get()
        box = UsdGeom.Cube(prim)
        assert box.GetSizeAttr().Get() == 1 and box.ComputeVisibility() == "invisible"
        if name == "landing":
            edge = cache.GetLocalToWorldTransform(prim).Transform(Gf.Vec3d(0, .5, .5))
            expected = (0, 0, 4) if item == "front" else (14, 0, 0)
            assert math.dist(edge, expected) < 1e-6, edge
    assert seen == {(item, part) for item in ("front", "side") for part in ("west", "east", "beam", "landing")}
    if validate:
        validate_stage(stage)


def check_points(root, edited, validate):
    from pxr import Gf, Usd, UsdGeom

    stage = Usd.Stage.Open(str(root / "world.usda"), load=Usd.Stage.LoadNone)
    manifest = json.loads((root / "world.json").read_text())
    ids = {}
    for cell in manifest["cells"]:
        stage.Load(cell["prim"])
        parent = stage.GetPrimAtPath(cell["prim"])
        instancer = UsdGeom.PointInstancer(parent.GetChild("Copies"))
        collection = Usd.CollectionAPI.Get(parent, "placements")
        assert collection.ComputeMembershipQuery().IsPathIncluded(instancer.GetPath())
        targets = instancer.GetPrototypesRel().GetTargets()
        assert len(targets) == 2
        labels = [stage.GetPrimAtPath(p).GetCustomDataByKey("blinder:prototype") for p in targets]
        names = UsdGeom.PrimvarsAPI(instancer).GetPrimvar("blinder:id").Get()
        numeric = instancer.GetIdsAttr().Get()
        indices = instancer.GetProtoIndicesAttr().Get()
        now = Usd.TimeCode.Default()
        transforms = instancer.ComputeInstanceTransformsAtTime(now, now, UsdGeom.PointInstancer.ExcludeProtoXform)
        assert len(transforms) == len(names) == len(numeric) == len(indices) == 256
        for name, point_id, matrix, index in zip(names, numeric, transforms, indices):
            i = int(name.split(".")[1])
            assert labels[index] == ("rough", "smooth")[i % 2]
            ids[name] = point_id
            scale = 2.5 if edited and i == 1023 else 1 + (i % 3) * .25
            angle = math.radians(i % 360)
            expected = Gf.Vec3d(i % 32 + scale * math.cos(angle), 0, i // 32 - scale * math.sin(angle))
            assert (matrix.Transform(Gf.Vec3d(1, 0, 0)) - expected).GetLength() < 1e-5, name
        extent = instancer.ComputeExtentAtTime(now, now)
        assert len(extent) == 2
        for axis in range(3):
            assert cell["bounds"]["min"][axis] <= extent[0][axis] <= extent[1][axis] <= cell["bounds"]["max"][axis]
        stage.Unload(cell["prim"])
        assert not stage.GetLoadSet()
    assert len(ids) == len(set(ids.values())) == 1024
    if validate:
        stage.Load()
        validate_stage(stage)
    print("USD: checked 1024 stable IDs, collections, transforms, prototype bindings and bounds")
    return ids


def validate_stage(stage):
    from pxr import Usd, UsdValidation

    registry = UsdValidation.ValidationRegistry()
    names = [m.name for m in registry.GetAllValidatorMetadata() if not m.isSuite]
    validators = registry.GetOrLoadValidatorsByName(names)
    assert validators and len(validators) == len(names)
    issues = UsdValidation.ValidationContext(validators).Validate(stage)
    assert not issues, [e.GetErrorAsString() for e in issues]
    print("OpenUSD", Usd.GetVersion(), len(validators), "validators")


def device_profile(stdout, directory, renderer, adapter):
    from drafting_lamp_test import hardware_timings

    encoded, = [line.removeprefix("WORLD_PROFILE ") for line in stdout.splitlines() if line.startswith("WORLD_PROFILE ")]
    report = json.loads(encoded)
    route = json.loads((directory / "route.json").read_bytes())
    if report["viewport"] != [768, 768] or report["renderer"] != renderer or len(report["steps"]) != 7:
        raise ValueError("Incorrect viewport, renderer or incomplete route")
    report["schema"] = "blinder.world-device.v1"
    report["adapter_sha256"] = hashlib.sha256(adapter.read_bytes()).hexdigest()
    report["inputs_sha256"] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                               for path in sorted(directory.iterdir()) if path.is_file()}
    planned = route["shared_steps" if report["share_points"] else "steps"]
    baseline = report["steps"][0]
    complete = True
    for i, (row, step) in enumerate(zip(report["steps"], planned, strict=True)):
        if (row["step"] != i or row["target"] != route["path"][i]
                or any(row[key] != step[key] for key in ("cells", "draws", "triangles"))):
            raise ValueError(f"Device submissions diverged from the planned route at step {i}")
        row["planned_load_bytes"] = step["load_bytes"]
        warm = sorted(row["warm_apply_us"])
        if len(warm) != 20 or not all(math.isfinite(value) and value >= 0 for value in warm):
            raise ValueError(f"Incomplete residency transition measurements at step {i}")
        row["warm_apply_median_us"] = median(warm)
        row["warm_apply_p95_us"] = warm[math.ceil(.95 * len(warm)) - 1]
        for key in ("buffer", "texture"):
            row[key + "_delta_bytes"] = row[key + "_bytes"] - baseline[key + "_bytes"]
        for key in ("cpu", "gpu"):
            values = row.pop(key + "_ms")
            if len(values) != 50:
                raise ValueError(f"Incomplete measurement window at step {i}")
            valid = sorted(x for x in values if x is not None and math.isfinite(x) and x > 0)
            row["viewport_" + key] = {
                "samples": len(valid), "median_ms": median(valid) if valid else None,
                "p95_ms": valid[math.ceil(.95 * len(valid)) - 1] if valid else None,
            }
            current = row["viewport_" + key]
            empty = baseline["viewport_" + key]
            current["median_delta_ms"] = (current["median_ms"] - empty["median_ms"]
                                          if current["samples"] == empty["samples"] == 50 else None)
        complete &= hardware_timings({**report, **row})
    report["hardware_timings"] = complete
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--usd-python")
    parser.add_argument("--godot")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--renderer", choices=["gl_compatibility", "mobile"], default="gl_compatibility")
    parser.add_argument("--device-report", type=Path, help="Collect warm viewport counters at each route stop")
    parser.add_argument("--compare-adapter", type=Path, help="Profile a second trusted blinder_cell.gd on the same files")
    parser.add_argument("--share-points", action="store_true", help="Share resident point meshes on the primary run")
    parser.add_argument("--require-hardware", action="store_true")
    args = parser.parse_args()
    if args.render and not args.godot:
        parser.error("--render requires --godot")
    if not args.render and (args.device_report or args.renderer != "gl_compatibility" or args.share_points):
        parser.error("renderer selection and profiling require --render")
    if args.require_hardware and not args.device_report:
        parser.error("--require-hardware requires --device-report")
    if args.compare_adapter and (not args.device_report or not args.compare_adapter.is_file()):
        parser.error("--compare-adapter requires a script and --device-report")
    if args.device_report and args.device_report.exists():
        parser.error("choose a new device report path")
    with tempfile.TemporaryDirectory() as tmp:
        street = build(args.binary, Path(tmp))
        code = (f"import runpy, pathlib; runpy.run_path({__file__!r})['play']("
                f"pathlib.Path({str(street)!r}), {bool(args.usd_python)})")
        runtime = [args.usd_python, "-c"] if args.usd_python else [args.binary, "--python-exit-code", "1", "--python-expr"]
        subprocess.run([*runtime, code], check=True, timeout=45)
        if args.godot:
            here = Path(__file__).resolve().parent
            project = Path(tmp) / "project"
            project.mkdir()
            (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Cell"\n')
            adapter = here.parents[1] / "scripts/blinder_agent_kit/blinder_cell.gd"
            stale = Path(tmp) / "changed"
            shutil.copytree(Path(tmp) / "doors", stale)
            for glb in stale.glob("*.glb"):
                glb.write_bytes(b"changed asset")
            driver = ["--rendering-method", args.renderer, "--audio-driver", "Dummy"] if args.render else [
                "--headless"]

            def run(script, share=False, primary=False):
                result = subprocess.run([args.godot, *driver, "--path", project, "--quit-after",
                                         "900" if args.device_report else "100", "--script",
                                         here / "consumers/world.gd", "--", script, Path(tmp) / "doors", stale,
                                         Path(tmp) / "original", *(["render"] if args.render else []),
                                         *(["profile"] if args.device_report else []), *(["share"] if share else []),
                                         *(["primary"] if primary and args.render else [])],
                                        text=True, capture_output=True, timeout=120 if args.device_report else 45)
                assert not result.returncode and "ERROR:" not in result.stderr + result.stdout, result
                assert "PASS: two entrances" in result.stdout, result
                if args.render:
                    assert "GODOT ordinary" in result.stdout and "PASS: 3072" in result.stdout, result
                    assert "PASS: 7 route steps" in result.stdout, result
                    if primary:
                        assert "PASS: shared textured mesh" in result.stdout, result
                print(result.stdout.partition("WORLD_PROFILE ")[0])
                if args.device_report:
                    return device_profile(result.stdout, Path(tmp) / "original", args.renderer, script)

            report = run(adapter, args.share_points, primary=True)
            if args.device_report:
                if args.compare_adapter:
                    baseline = run(args.compare_adapter.resolve())
                    for field in ("inputs_sha256", "device", "api", "engine", "renderer", "viewport"):
                        if report[field] != baseline[field]:
                            raise ValueError(f"Adapter runs disagree on {field}")
                    report["baseline"] = baseline
                with args.device_report.open("x") as out:
                    json.dump(report, out, indent=2, allow_nan=False)
                    out.write("\n")
                if args.require_hardware and (not report["hardware_timings"] or
                                              (args.compare_adapter and not baseline["hardware_timings"])):
                    raise SystemExit("Physical GPU and 50 valid CPU and GPU samples per route step required")
