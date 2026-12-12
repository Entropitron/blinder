#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drive real USD payload residency from an MCP camera path after relocating the package."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile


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
        from pxr import UsdValidation

        stage.Load()
        registry = UsdValidation.ValidationRegistry()
        names = [m.name for m in registry.GetAllValidatorMetadata() if not m.isSuite]
        validators = registry.GetOrLoadValidatorsByName(names)
        assert validators and len(validators) == len(names)
        issues = UsdValidation.ValidationContext(validators).Validate(stage)
        assert not issues, [e.GetErrorAsString() for e in issues]
        print("OpenUSD", Usd.GetVersion(), len(validators), "validators")
    print("USD: checked 1024 stable IDs, collections, transforms, prototype bindings and bounds")
    return ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--usd-python")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        street = build(args.binary, Path(tmp))
        code = (f"import runpy, pathlib; runpy.run_path({__file__!r})['play']("
                f"pathlib.Path({str(street)!r}), {bool(args.usd_python)})")
        runtime = [args.usd_python, "-c"] if args.usd_python else [args.binary, "--python-exit-code", "1", "--python-expr"]
        subprocess.run([*runtime, code], check=True, timeout=45)
