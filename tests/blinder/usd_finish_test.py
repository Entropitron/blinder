#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compose a reusable finish and resolve it after moving the entire layer stack."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile


def inspect(path, validate):
    from pxr import Usd, UsdGeom, UsdShade

    stage = Usd.Stage.Open(str(path))
    assert not stage.GetCompositionErrors() and str(stage.GetDefaultPrim().GetPath()) == "/Model"
    assert stage.GetRootLayer().subLayerPaths == ["../source.usdc"]
    assert UsdGeom.GetStageMetersPerUnit(stage) == .01
    leather = path.name == "leather.usda"
    material_name = "Leather" if leather else "Copper"
    directory = "mobile" if leather else "maps"
    # 1 mm of physical height is 0.1 stage units. Explicit overrides keep
    # their stage-unit meaning, even on the same centimetre stage.
    displacement = .1 if leather else .002
    for target in ("/Model/A", "/Model/B"):
        binding = UsdShade.MaterialBindingAPI(stage.GetPrimAtPath(target))
        material, _ = binding.ComputeBoundMaterial()
        assert str(material.GetPath()) == f"/Model/Looks/{material_name}"
        surface = material.ComputeSurfaceSource()[0]
        assert surface.GetIdAttr().Get() == "UsdPreviewSurface"
        assert material.ComputeDisplacementSource()[0].GetPrim() == surface.GetPrim()
        assert abs(surface.GetInput("clearcoat").Get() - .83) < 1e-6
        for slot, name in (("diffuseColor", "base_color"), ("metallic", "metallic"), ("roughness", "roughness"),
                           ("normal", "normal"), ("occlusion", "ao"), ("displacement", "height")):
            source, channel, _ = surface.GetInput(slot).GetConnectedSource()
            texture = UsdShade.Shader(source.GetPrim())
            assert texture.GetIdAttr().Get() == "UsdUVTexture"
            assert channel == ("rgb" if name in ("base_color", "normal") else "r")
            asset = texture.GetInput("file").Get()
            assert Path(asset.resolvedPath) == path.parent.parent / directory / f"{name}.png", asset
            assert texture.GetInput("sourceColorSpace").Get() == ("sRGB" if name == "base_color" else "raw")
            reader = UsdShade.Shader(texture.GetInput("st").GetConnectedSource()[0].GetPrim())
            assert reader.GetIdAttr().Get() == "UsdPrimvarReader_float2" and reader.GetInput("varname").Get() == "st"
            if slot == "normal":
                assert list(texture.GetInput("scale").Get()) == [2, 2, 2, 1]
                assert list(texture.GetInput("bias").Get()) == [-1, -1, -1, 0]
            if slot == "displacement":
                assert abs(texture.GetInput("scale").Get()[0] - displacement) < 1e-8
                assert abs(texture.GetInput("bias").Get()[0] + displacement / 2) < 1e-8
    if validate:
        from pxr import UsdValidation
        registry = UsdValidation.ValidationRegistry()
        names = [v.name for v in registry.GetAllValidatorMetadata() if not v.isSuite]
        validators = registry.GetOrLoadValidatorsByName(names)
        assert "usdShadeValidators:NormalMapTextureValidator" in names and len(validators) == len(names)
        issues = UsdValidation.ValidationContext(validators).Validate(stage)
        assert not issues, [item.GetErrorAsString() for item in issues]
        print("Preview Surface:", Usd.GetVersion(), len(validators), "validators, 2 bindings, 6 maps")


def check(binary, folder, usd_python):
    from agent_e2e_test import McpClient
    root = folder / "model"
    root.mkdir()
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        mesh = {"type": "Mesh", "points": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                "face_vertex_counts": [3], "face_vertex_indices": [0, 1, 2],
                "primvars": [{"name": "st", "type": "texCoord2f", "interpolation": "vertex",
                              "values": [[0, 0], [1, 0], [0, 1]]}]}
        src = root / "source.usdc"
        targets = ["/Model/A", "/Model/B"]
        prims = [{"type": "Xform", "path": "/Model"}, *(dict(mesh, path=t) for t in targets)]
        client.tool("blinder_create_stage", {
            "output_path": str(src), "default_prim": "/Model", "prims": prims, "meters_per_unit": .01,
        })
        original = src.read_bytes()
        surface, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "maps"), "preset": "brushed_metal", "resolution": 64,
        })
        pbr = dict(surface["pbr"], clearcoat=.83)
        dst = root / "looks/copper.usda"
        request = {"filepath": str(src), "output_layer": str(dst), "material_path": "/Model/Looks/Copper",
                   "targets": targets, "pbr": pbr, "height_scale": .002}
        for bad in ({"targets": ["/Model/A", "/Model/Missing"]}, {"uv": "missing"},
                    {"pbr": dict(pbr, normal_image=str(root / "missing.png"))}, {"material_path": "/Model/A"}):
            reply = client.call("tools/call", {"name": "blinder_bind_usd_finish", "arguments": {**request, **bad}})
            assert reply["result"]["isError"] and not dst.exists() and src.read_bytes() == original
        report, _ = client.tool("blinder_bind_usd_finish", request)
        assert report["weaker_layers_unchanged"] and len(report["maps"]) == 6 and src.read_bytes() == original
        assert str(root) not in dst.read_text()
        old = dst.read_bytes()
        reply = client.call("tools/call", {"name": "blinder_bind_usd_finish", "arguments": request})
        assert reply["result"]["isError"] and old == dst.read_bytes()
        hide, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "hide"), "preset": "pebbled_leather", "resolution": 128,
        })
        mobile, _ = client.tool("blinder_downsample_surface", {
            "output_dir": str(root / "mobile"), "tileable": True, "files": hide["files"],
            "height_scale": hide["pbr"]["height_scale"],
        })
        client.tool("blinder_bind_usd_finish", {
            "filepath": str(src), "output_layer": str(dst.with_name("leather.usda")),
            "material_path": "/Model/Looks/Leather", "targets": targets, "pbr": dict(mobile["pbr"], clearcoat=.83),
        })
        assert src.read_bytes() == original
    finally:
        client.close()
    moved = root.rename(folder / "moved project") / "looks"
    script = Path(__file__).resolve()
    for name in ("copper.usda", "leather.usda"):
        subprocess.run([binary, "--python-exit-code", "1", "--python", script, "--", "--inspect", moved / name],
                       check=True)
        if usd_python:
            subprocess.run([usd_python, script, "--validate", moved / name], check=True)


if __name__ == "__main__":
    if "--inspect" in sys.argv or "--validate" in sys.argv:
        inspect(Path(sys.argv[-1]), "--validate" in sys.argv)
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("binary")
        parser.add_argument("--usd-python")
        args = parser.parse_args()
        with tempfile.TemporaryDirectory() as temp:
            check(args.binary, Path(temp), args.usd_python)
