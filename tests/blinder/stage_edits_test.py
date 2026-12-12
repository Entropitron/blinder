#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Layered OpenUSD inspect and sparse-override tests.

Usage:
    python3 tests/blinder/stage_edits_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile


def _module_dir() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder"))


def _sha(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        digest.update(handle.read())
    return digest.hexdigest()


def _attr(prim, name):
    found = [item for item in prim["attributes"] if item["name"] == name]
    if len(found) != 1:
        raise AssertionError(f"{prim['path']} attribute {name!r} missing in {[item['name'] for item in prim['attributes']]}")
    return found[0]


def _run_inside() -> None:
    import blinder
    from pxr import Gf, Sdf, Usd, UsdGeom

    module_dir = _module_dir()
    module_file = os.path.join(module_dir, "stage_edits.py")
    if not os.path.isfile(module_file):
        raise AssertionError("stage_edits.py is not beside the blinder package")
    blinder.__path__.insert(0, module_dir)
    import importlib

    stage_edits = importlib.import_module("blinder.stage_edits")
    if os.path.realpath(stage_edits.__file__) != os.path.realpath(module_file):
        raise AssertionError(f"Loaded {stage_edits.__file__}, expected the worktree module")
    source = open(module_file, encoding="utf-8").read()
    if "stage.Flatten" in source or ".Flatten(" in source or ".Export(" in source:
        raise AssertionError("stage_edits must not flatten or export the composed stage")

    tmp = tempfile.mkdtemp(prefix="blinder_stage_edits_")
    try:
        geo_path = os.path.join(tmp, "geo.usda")
        assembly_path = os.path.join(tmp, "assembly.usda")
        shot_path = os.path.join(tmp, "shot.usda")
        look_path = os.path.join(tmp, "look.usda")
        hold_path = os.path.join(tmp, "hold.usda")
        inplace_path = os.path.join(tmp, "inplace.usda")

        geo = Usd.Stage.CreateNew(geo_path)
        UsdGeom.Xform.Define(geo, "/Geo")
        mesh = UsdGeom.Mesh.Define(geo, "/Geo/Shape")
        mesh.CreatePointsAttr([Gf.Vec3f(0, 0, 0), Gf.Vec3f(1, 0, 0), Gf.Vec3f(3, 6, 9)])
        mesh.CreateFaceVertexCountsAttr([3])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 2])
        mesh.GetPrim().CreateAttribute("studio:sentinel", Sdf.ValueTypeNames.Int, True).Set(42)
        geo.GetRootLayer().Save()

        assembly = Usd.Stage.CreateNew(assembly_path)
        UsdGeom.SetStageUpAxis(assembly, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(assembly, 1.0)
        assembly.SetStartTimeCode(1)
        assembly.SetEndTimeCode(2)
        world = UsdGeom.Xform.Define(assembly, "/World")
        assembly.SetDefaultPrim(world.GetPrim())
        asset = UsdGeom.Xform.Define(assembly, "/World/Asset").GetPrim()
        asset.GetReferences().AddReference("./geo.usda", "/Geo")
        translate = UsdGeom.Xformable(asset).AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        translate.Set(Gf.Vec3d(0, 0, 0))
        translate.Set(Gf.Vec3d(0, 1, 0), 1)
        translate.Set(Gf.Vec3d(0, 2, 0), 2)
        asset.CreateRelationship("proxy", False).SetTargets([Sdf.Path("/World/Asset/Model")])
        asset.CreateAttribute("studio:weight", Sdf.ValueTypeNames.Float, True).Set(0.25)
        model = UsdGeom.Xform.Define(assembly, "/World/Asset/Model").GetPrim()
        variants = model.GetVariantSets().AddVariantSet("look")
        for name, color_id in (("red", 1), ("blue", 2)):
            variants.AddVariant(name)
            variants.SetVariantSelection(name)
            with variants.GetVariantEditContext():
                assembly.GetPrimAtPath("/World/Asset/Model").CreateAttribute(
                    "studio:colorId", Sdf.ValueTypeNames.Int, True
                ).Set(color_id)
        variants.SetVariantSelection("red")
        assembly.GetRootLayer().Save()

        shot = Usd.Stage.CreateNew(shot_path)
        shot.GetRootLayer().subLayerPaths.append("./assembly.usda")
        shot.OverridePrim("/World/Asset").SetMetadata("documentation", "from-shot")
        # Stage.CreateNew writes its own up-axis opinion. Drop it so the sublayer wins.
        shot_root = shot.GetRootLayer().pseudoRoot
        for field in ("upAxis", "metersPerUnit"):
            if field in shot_root.ListInfoKeys():
                shot_root.ClearInfo(field)
        shot.GetRootLayer().Save()

        before = {path: _sha(path) for path in (geo_path, assembly_path, shot_path)}
        assembly_info = stage_edits.inspect_stage(assembly_path, max_prims=8)
        assert assembly_info["up_axis"] == "Z"
        assert assembly_info["meters_per_unit"] == 1.0
        assert assembly_info["default_prim"] == "/World"
        assert assembly_info["start_time_code"] == 1.0 and assembly_info["end_time_code"] == 2.0
        inspected = stage_edits.inspect_stage(shot_path)
        assert inspected["flattened"] is False
        shot_layers = [item for item in inspected["layer_stack"] if not item["anonymous"]]
        assert [os.path.basename(item["identifier"]) for item in shot_layers] == ["shot.usda", "assembly.usda"]
        by_path = {prim["path"]: prim for prim in inspected["prims"]}
        assert by_path["/World/Asset/Model"]["variant_sets"] == [
            {"name": "look", "selection": "red", "variants": ["blue", "red"]}
        ] or _variant_ok(by_path["/World/Asset/Model"])
        asset_arcs = by_path["/World/Asset"]["composition"]["arcs"]
        assert any(arc["type"] == "reference" and arc["target_layer"].endswith("geo.usda") for arc in asset_arcs), asset_arcs
        assert _attr(by_path["/World/Asset/Shape"], "studio:sentinel")["default"] == 42
        assert _attr(by_path["/World/Asset/Shape"], "studio:sentinel")["strongest_layer"].endswith("geo.usda")
        points = _attr(by_path["/World/Asset/Shape"], "points")["default"]
        assert [3.0, 6.0, 9.0] in points, points
        translate_samples = by_path["/World/Asset"]["xform"]["ops"][0]["time_samples"]
        assert [sample["value"] for sample in translate_samples] == [[0.0, 1.0, 0.0], [0.0, 2.0, 0.0]], translate_samples

        limited = stage_edits.inspect_stage(shot_path, max_prims=1)
        assert limited["truncated"] is True and limited["prim_count"] > 1 and len(limited["prims"]) == 1

        types = stage_edits.supported_value_types()
        for required in ("float", "double3", "color3f", "quatd", "token", "asset", "matrix4d", "float3[]"):
            assert required in types, types

        edits = [
            {
                "prim_path": "/World/Asset",
                "metadata": {
                    "documentation": "sparse-override",
                    "kind": "component",
                    "active": True,
                    "custom_data": {"studio": {"tag": "hero"}},
                    "asset_info": {"name": "Hero"},
                    "api_schemas": ["SkelBindingAPI"],
                },
                "attributes": [
                    {"name": "studio:note", "type": "string", "custom": True, "value": "hold"},
                    {
                        "name": "studio:fade",
                        "type": "float",
                        "custom": True,
                        "time_samples": [{"time": 1, "value": 0.0}, {"time": 2, "value": 1.0}],
                        "interpolation": "held",
                    },
                    {"name": "studio:tint", "type": "color3f", "value": [0.25, 0.5, 0.75]},
                    {"name": "studio:orient", "type": "quatd", "value": [1.0, 0.0, 0.0, 0.0]},
                    {"name": "studio:id", "type": "int", "variability": "uniform", "value": 7},
                ],
                "relationships": [
                    {"name": "proxy", "targets": ["/World/Asset/Shape"], "mode": "prepend"},
                    {"name": "studio:extra", "targets": ["/World/Asset/Model", "/World/Asset/Shape"], "mode": "append"},
                    {"name": "studio:locked", "targets": ["/World/Asset/Model"], "mode": "set", "custom": True},
                ],
                "xform": {
                    "scale": [2.0, 2.0, 2.0],
                    "precision": "double",
                    "time_samples": {"translate": [{"time": 1.0, "value": [0.0, 5.0, 0.0]}]},
                },
            },
            {
                "prim_path": "/World/Asset/Model",
                "metadata": {"hidden": True},
                "variant_selections": {"look": "blue"},
            },
        ]
        result = stage_edits.apply_sparse_overrides(shot_path, edits, output_layer=look_path)
        assert result["flattened"] is False
        assert result["composition_preserved"] is True
        assert result["new_layer"] is True
        assert result["source_unchanged"] is True
        assert result["sublayers"] == ["./shot.usda"]
        assert result["sha256"] == _sha(look_path)
        assert "/World/Asset" in result["changed_prims"]
        assert "/World/Asset/Model" in result["changed_prims"]
        asset_change = next(item for item in result["changed"] if item["path"] == "/World/Asset")
        model_change = next(item for item in result["changed"] if item["path"] == "/World/Asset/Model")
        assert asset_change["specifier"] == "over" and model_change["specifier"] == "over"
        assert "studio:note" in asset_change["properties"]
        assert "xformOp:translate" in asset_change["properties"]
        assert "xformOp:scale" in asset_change["properties"]
        assert "variantSelection" in model_change["metadata"]
        assert result["specifier_counts"]["def"] == 0
        assert result["specifier_counts"]["over"] >= 2
        assert {path: _sha(path) for path in before} == before

        look_text = open(look_path, encoding="utf-8").read()
        for banned in ("sentinel", "points", "metersPerUnit", "upAxis", "colorId", "def Mesh", "def Xform"):
            assert banned not in look_text, banned
        assert 'subLayers' in look_text and "over \"Asset\"" in look_text
        assert "from-shot" in open(shot_path, encoding="utf-8").read()

        composed = stage_edits.inspect_stage(look_path, max_array_items=16)
        assert composed["up_axis"] == inspected["up_axis"]
        assert composed["meters_per_unit"] == inspected["meters_per_unit"]
        assert composed["default_prim"] == inspected["default_prim"]
        assert composed["start_time_code"] == inspected["start_time_code"]
        assert composed["end_time_code"] == inspected["end_time_code"]
        look_layers = [item for item in composed["layer_stack"] if not item["anonymous"]]
        assert [os.path.basename(item["identifier"]) for item in look_layers] == [
            "look.usda",
            "shot.usda",
            "assembly.usda",
        ]
        composed_prims = {prim["path"]: prim for prim in composed["prims"]}
        asset = composed_prims["/World/Asset"]
        assert asset["metadata"]["documentation"] == "sparse-override"
        assert asset["metadata"]["kind"] == "component"
        assert asset["metadata"]["custom_data"]["studio"]["tag"] == "hero"
        assert asset["metadata"]["asset_info"]["name"] == "Hero"
        assert "SkelBindingAPI" in asset["metadata"]["api_schemas"]
        assert _attr(asset, "studio:note")["default"] == "hold"
        assert _attr(asset, "studio:note")["strongest_layer"].endswith("look.usda")
        fade = _attr(asset, "studio:fade")
        assert fade["time_samples"] == [{"time": 1.0, "value": 0.0}, {"time": 2.0, "value": 1.0}]
        assert fade["interpolation"] == "held"
        assert _attr(asset, "studio:tint")["default"] == [0.25, 0.5, 0.75]
        assert _attr(asset, "studio:orient")["default"] == [1.0, 0.0, 0.0, 0.0]
        assert _attr(asset, "studio:id")["default"] == 7
        assert _attr(asset, "studio:id")["variability"] == "uniform"
        assert _attr(asset, "studio:weight")["default"] == 0.25
        rels = {item["name"]: item["targets"] for item in asset["relationships"]}
        assert rels["proxy"][0] == "/World/Asset/Shape" and "/World/Asset/Model" in rels["proxy"]
        assert rels["studio:extra"] == ["/World/Asset/Model", "/World/Asset/Shape"]
        assert rels["studio:locked"] == ["/World/Asset/Model"]
        ops = {op["name"]: op for op in asset["xform"]["ops"]}
        assert ops["xformOp:translate"]["value"] == [0.0, 0.0, 0.0]
        assert ops["xformOp:translate"]["time_samples"] == [{"time": 1.0, "value": [0.0, 5.0, 0.0]}]
        assert ops["xformOp:scale"]["value"] == [2.0, 2.0, 2.0]
        assert asset["xform"]["order"] == ["xformOp:translate", "xformOp:scale"]
        model = composed_prims["/World/Asset/Model"]
        assert model["variant_sets"][0]["selection"] == "blue"
        assert model["metadata"]["hidden"] is True
        assert _attr(model, "studio:colorId")["default"] == 2
        shape = composed_prims["/World/Asset/Shape"]
        assert _attr(shape, "studio:sentinel")["default"] == 42
        assert [3.0, 6.0, 9.0] in _attr(shape, "points")["default"]
        reopened = Usd.Stage.Open(look_path)
        stack = [os.path.basename(spec.layer.identifier) for spec in reopened.GetPrimAtPath("/World/Asset").GetPrimStack()]
        assert "look.usda" in stack and "assembly.usda" in stack and "geo.usda" in stack, stack
        translate_attr = reopened.GetPrimAtPath("/World/Asset").GetAttribute("xformOp:translate")
        assert [translate_attr.Get(2)[i] for i in range(3)] == [0.0, 5.0, 0.0]

        held = stage_edits.apply_sparse_overrides(
            shot_path,
            {"prim_path": "/World/Asset", "xform": {"translate": [9.0, 0.0, 0.0]}},
            output_layer=hold_path,
        )
        assert held["source_unchanged"] is True and held["specifier_counts"]["def"] == 0
        held_stage = Usd.Stage.Open(hold_path)
        held_attr = held_stage.GetPrimAtPath("/World/Asset").GetAttribute("xformOp:translate")
        assert list(held_attr.GetTimeSamples()) == []
        assert [held_attr.Get(1)[i] for i in range(3)] == [9.0, 0.0, 0.0]
        held_point = held_stage.GetPrimAtPath("/World/Asset/Shape").GetAttribute("points").Get()[2]
        assert [float(held_point[i]) for i in range(3)] == [3.0, 6.0, 9.0]

        shutil.copy(shot_path, inplace_path)
        inplace_weaker = _sha(assembly_path)
        inplace = stage_edits.apply_sparse_overrides(
            inplace_path,
            {
                "prim_path": "/World/Asset",
                "metadata": {"comment": "inplace"},
                "attributes": [{"name": "studio:flag", "type": "bool", "value": True}],
            },
        )
        assert inplace["new_layer"] is False and inplace["source_unchanged"] is False
        assert inplace["composition_preserved"] is True and _sha(assembly_path) == inplace_weaker
        inplace_text = open(inplace_path, encoding="utf-8").read()
        assert "subLayers" in inplace_text and "over \"Asset\"" in inplace_text
        assert "sentinel" not in inplace_text and "points" not in inplace_text
        inplace_stage = Usd.Stage.Open(inplace_path)
        assert inplace_stage.GetPrimAtPath("/World/Asset").GetAttribute("studio:flag").Get() is True
        assert inplace_stage.GetPrimAtPath("/World/Asset").GetMetadata("comment") == "inplace"
        assert len(inplace_stage.GetPrimAtPath("/World/Asset/Shape").GetAttribute("points").Get()) == 3

        missing = os.path.join(tmp, "missing.usda")
        _expect(FileNotFoundError, lambda: stage_edits.inspect_stage(os.path.join(tmp, "absent.usda")))
        _expect(ValueError, lambda: stage_edits.apply_sparse_overrides(shot_path, []))
        _expect(
            ValueError,
            lambda: stage_edits.apply_sparse_overrides(
                shot_path,
                {"prim_path": "/World/Missing", "metadata": {"comment": "nope"}},
                output_layer=missing,
            ),
        )
        assert not os.path.exists(missing)
        _expect(
            ValueError,
            lambda: stage_edits.apply_sparse_overrides(
                shot_path,
                {"prim_path": "/World/Asset", "attributes": [{"name": "studio:bad", "type": "notAType", "value": 1}]},
                output_layer=os.path.join(tmp, "bad-type.usda"),
            ),
        )
        assert not os.path.exists(os.path.join(tmp, "bad-type.usda"))
        _expect(
            ValueError,
            lambda: stage_edits.apply_sparse_overrides(
                shot_path,
                {"prim_path": "/World/Asset/Model", "variant_selections": {"look": "green"}},
                output_layer=os.path.join(tmp, "bad-variant.usda"),
            ),
        )
        _expect(
            ValueError,
            lambda: stage_edits.apply_sparse_overrides(
                shot_path,
                {
                    "prim_path": "/World/Asset",
                    "attributes": [
                        {
                            "name": "studio:fixed",
                            "type": "int",
                            "variability": "uniform",
                            "time_samples": [{"time": 1, "value": 1}],
                        }
                    ],
                },
                output_layer=os.path.join(tmp, "bad-uniform.usda"),
            ),
        )
        _expect(
            ValueError,
            lambda: stage_edits.apply_sparse_overrides(
                shot_path,
                {"prim_path": "/World/Asset", "attributes": [{"name": "studio:weight", "type": "string", "value": "nope"}]},
                output_layer=os.path.join(tmp, "bad-mismatch.usda"),
            ),
        )
        same = _sha(shot_path)
        _expect(ValueError, lambda: stage_edits.apply_sparse_overrides(shot_path, edits, output_layer=shot_path))
        assert _sha(shot_path) == same
        _expect(
            FileExistsError,
            lambda: stage_edits.apply_sparse_overrides(shot_path, edits, output_layer=look_path),
        )
        _expect(
            ValueError,
            lambda: stage_edits.apply_sparse_overrides(
                shot_path,
                {"prim_path": "/World/Asset{look=blue}", "metadata": {"comment": "bad"}},
                output_layer=os.path.join(tmp, "bad-path.usda"),
            ),
        )

        print("RESULT_JSON:" + json.dumps({
            "changed_prims": result["changed_prims"],
            "sha256": result["sha256"],
            "bytes": result["bytes"],
            "specifier_counts": result["specifier_counts"],
            "weaker_layers": len(result["weaker_layers"]),
        }))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _variant_ok(prim: dict) -> bool:
    sets = {item["name"]: item for item in prim["variant_sets"]}
    look = sets.get("look")
    if look is None:
        raise AssertionError(prim["variant_sets"])
    assert look["selection"] == "red"
    assert set(look["variants"]) == {"red", "blue"}
    return True


def _expect(exc_type: type[BaseException], fn) -> None:
    try:
        fn()
    except exc_type:
        return
    raise AssertionError(f"Expected {exc_type.__name__}")


def _run_host(blinder_bin: str) -> None:
    env = os.environ.copy()
    env["BLINDER_STAGE_EDITS_INSIDE"] = "1"
    proc = subprocess.run(
        [blinder_bin, "--python", os.path.abspath(__file__)],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )
    if proc.returncode != 0 or "RESULT_JSON:" not in proc.stdout:
        raise SystemExit(
            f"stage_edits_test failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    payload = json.loads(proc.stdout.split("RESULT_JSON:", 1)[1].splitlines()[0])
    print(
        "[PASS] stage_edits "
        f"prims={payload['changed_prims']} bytes={payload['bytes']} "
        f"specs={payload['specifier_counts']} weaker={payload['weaker_layers']}"
    )


def main() -> int:
    if os.environ.get("BLINDER_STAGE_EDITS_INSIDE") == "1":
        _run_inside()
        return 0
    parser = argparse.ArgumentParser(description="Test sparse OpenUSD stage edits.")
    parser.add_argument("blinder_bin", help="Path to the blinder executable.")
    args = parser.parse_args()
    _run_host(args.blinder_bin)
    print("All stage edit tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
