#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Face subsets on native meshes, then finish bindings on those paths.

Read back the files with ComputeBoundMaterial in the host or an independent reader.
An external unrestricted materialBind family is rejected even though
ValidateFamily accepts overlapping indices in that family.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

POINTS = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1]]
COUNTS = [3, 3, 3]
INDICES = [0, 1, 2, 0, 2, 3, 1, 4, 5]
UNRESTRICTED = """#usda 1.0
(
    defaultPrim = "World"
    upAxis = "Y"
    metersPerUnit = 1
)
def Xform "World" {
    def Mesh "Coat" {
        uniform token subsetFamily:materialBind:familyType = "unrestricted"
        int[] faceVertexCounts = [3, 3]
        int[] faceVertexIndices = [0, 1, 2, 0, 2, 3]
        point3f[] points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
        def GeomSubset "Wool" {
            uniform token elementType = "face"
            uniform token familyName = "materialBind"
            int[] indices = [0, 1]
        }
        def GeomSubset "Poppy" {
            uniform token elementType = "face"
            uniform token familyName = "materialBind"
            int[] indices = [1]
        }
    }
}
"""


def inspect(root: Path, validate: bool) -> None:
    from pxr import Usd, UsdGeom, UsdShade

    partition = Usd.Stage.Open(str(root / "partition.usda"))
    assert not partition.GetCompositionErrors()
    coat = UsdGeom.Mesh(partition.GetPrimAtPath("/World/Coat"))
    assert UsdGeom.Subset.GetFamilyType(coat, UsdShade.Tokens.materialBind) == UsdGeom.Tokens.partition
    ok, reason = UsdGeom.Subset.ValidateFamily(coat, UsdGeom.Tokens.face, UsdShade.Tokens.materialBind)
    assert ok, reason
    subsets = {item.GetPrim().GetName(): item for item in UsdGeom.Subset.GetGeomSubsets(
        coat, UsdGeom.Tokens.face, UsdShade.Tokens.materialBind)}
    assert list(subsets["Wool"].GetIndicesAttr().Get()) == [0, 2]
    assert list(subsets["Poppy"].GetIndicesAttr().Get()) == [1]
    assert {str(prim.GetPath()) for prim in partition.Traverse()} == {
        "/World", "/World/Coat", "/World/Coat/Poppy", "/World/Coat/Wool"}
    for subset in subsets.values():
        bound, _ = UsdShade.MaterialBindingAPI(subset.GetPrim()).ComputeBoundMaterial()
        assert not bound.GetPrim().IsValid()
    partial = Usd.Stage.Open(str(root / "looks" / "wool.usda"))
    assert not partial.GetCompositionErrors()
    mesh = UsdGeom.Mesh(partial.GetPrimAtPath("/World/Coat"))
    assert UsdGeom.Subset.GetFamilyType(mesh, UsdShade.Tokens.materialBind) == UsdGeom.Tokens.nonOverlapping
    assert list(UsdGeom.Subset.GetUnassignedIndices(mesh, UsdGeom.Tokens.face, UsdShade.Tokens.materialBind)) == [1]
    for name in ("Wool", "Hem"):
        bound, _ = UsdShade.MaterialBindingAPI(partial.GetPrimAtPath(f"/World/Coat/{name}")).ComputeBoundMaterial()
        assert str(bound.GetPath()) == "/World/Looks/Wool"
        surface = bound.ComputeSurfaceSource()[0]
        assert surface.GetIdAttr().Get() == "UsdPreviewSurface"
        color_map = surface.GetInput("diffuseColor").GetConnectedSource()[0]
        assert Path(color_map.GetInput("file").Get().resolvedPath) == root / "maps/base_color.png"
    direct, _ = UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()
    assert not direct.GetPrim().IsValid()
    if validate:
        from pxr import UsdValidation
        registry = UsdValidation.ValidationRegistry()
        names = [v.name for v in registry.GetAllValidatorMetadata() if not v.isSuite]
        validators = registry.GetOrLoadValidatorsByName(names)
        assert validators and len(validators) == len(names)
        context = UsdValidation.ValidationContext(validators)
        for stage in (partition, partial):
            issues = context.Validate(stage)
            assert not issues, [item.GetErrorAsString() for item in issues]
        print(len(validators), "validators per stage")
    external = Usd.Stage.Open(str(root / "unrestricted.usda"))
    loose = UsdGeom.Mesh(external.GetPrimAtPath("/World/Coat"))
    assert UsdGeom.Subset.GetFamilyType(loose, UsdShade.Tokens.materialBind) == UsdGeom.Tokens.unrestricted
    accepted, _ = UsdGeom.Subset.ValidateFamily(loose, UsdGeom.Tokens.face, UsdShade.Tokens.materialBind)
    assert accepted
    print("subset", Usd.GetVersion())


def _mesh(**extra):
    return {"path": "/World/Coat", "type": "Mesh", "points": POINTS,
            "face_vertex_counts": COUNTS, "face_vertex_indices": INDICES, **extra}


def _reject(client, path: Path, prims, text: str) -> None:
    reply = client.call("tools/call", {"name": "blinder_create_stage", "arguments": {
        "output_path": str(path), "default_prim": "/World", "prims": prims,
    }})
    assert reply["result"]["isError"], reply
    assert text in reply["result"]["content"][0]["text"]
    assert not path.exists()


def check(binary: str, root: Path) -> None:
    from agent_e2e_test import McpClient

    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        world = {"path": "/World", "type": "Xform"}
        bad = root / "bad.usda"
        base = [world, _mesh(subsets=[{"name": "Wool", "indices": [0, 2]}, {"name": "Poppy", "indices": [1]}],
                             subset_family_type="partition")]
        _reject(client, bad, base + [{"path": "/World/Coat/Wool", "type": "Xform"}], "collides with a prim")
        _reject(client, bad, [world, _mesh(subsets=[{"name": "Wool", "indices": [3]}], subset_family_type="nonOverlapping")],
                "face subset index out of range")
        _reject(client, bad, [world, _mesh(subsets=[{"name": "Wool", "indices": [0, 0]}], subset_family_type="nonOverlapping")],
                "overlapping face subset")
        _reject(client, bad, [world, _mesh(subsets=[{"name": "Wool", "indices": [0]}, {"name": "Poppy", "indices": [0]}],
                                           subset_family_type="nonOverlapping")], "overlapping face subset")
        _reject(client, bad, [world, _mesh(subsets=[{"name": "Wool", "indices": [0]}], subset_family_type="partition")],
                "partition must cover every face")
        _reject(client, bad, [world, _mesh(subsets=[{"name": "Wool", "indices": [0, 1, 2]}])], "subset_family_type")
        report, _ = client.tool("blinder_create_stage", {
            "output_path": str(root / "partition.usda"), "default_prim": "/World", "prims": base,
        })
        assert report["prims"] == ["/World", "/World/Coat", "/World/Coat/Wool", "/World/Coat/Poppy"]
        partial = [world, _mesh(subsets=[{"name": "Wool", "indices": [0]}, {"name": "Hem", "indices": [2]}],
                                primvars=[{"name": "st", "type": "texCoord2f", "interpolation": "vertex",
                                           "values": [[0, 0], [.5, 0], [.5, .5], [0, .5], [1, .5], [1, 0]]}],
                                subset_family_type="nonOverlapping")]
        source = root / "partial.usdc"
        client.tool("blinder_create_stage", {"output_path": str(source), "default_prim": "/World", "prims": partial})
        original = source.read_bytes()
        (root / "unrestricted.usda").write_text(UNRESTRICTED, encoding="utf-8")
        finish = {"filepath": str(root / "unrestricted.usda"), "output_layer": str(root / "looks" / "blocked.usda"),
                  "material_path": "/World/Looks/Wool", "targets": ["/World/Coat/Wool"],
                  "pbr": {"base_color": [.2, .1, .05, 1]}}
        denied = client.call("tools/call", {"name": "blinder_bind_usd_finish", "arguments": finish})
        assert denied["result"]["isError"] and "unrestricted materialBind family" in denied["result"]["content"][0]["text"]
        assert not (root / "looks" / "blocked.usda").exists() and source.read_bytes() == original
        surface, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "maps"), "preset": "pebbled_leather", "resolution": 64,
        })
        report, _ = client.tool("blinder_bind_usd_finish", {
            "filepath": str(source), "output_layer": str(root / "looks" / "wool.usda"),
            "material_path": "/World/Looks/Wool", "targets": ["/World/Coat/Wool", "/World/Coat/Hem"],
            "pbr": surface["pbr"],
        })
        assert report["bindings"] == ["/World/Coat/Wool", "/World/Coat/Hem"] and source.read_bytes() == original
        missing = client.call("tools/call", {"name": "blinder_bind_usd_finish", "arguments": {
            **finish, "filepath": str(source), "output_layer": str(root / "looks" / "missing.usda"),
            "targets": ["/World/Coat/Missing"],
        }})
        assert missing["result"]["isError"] and not (root / "looks" / "missing.usda").exists()
    finally:
        client.close()


if __name__ == "__main__":
    if "--inspect" in sys.argv or "--validate" in sys.argv:
        inspect(Path(sys.argv[-1]), "--validate" in sys.argv)
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("binary")
        parser.add_argument("--usd-python")
        args = parser.parse_args()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "asset"
            folder.mkdir()
            check(args.binary, folder)
            moved = folder.rename(Path(tmp) / "moved asset")
            script = str(Path(__file__).resolve())
            subprocess.run([args.binary, "--python-exit-code", "1", "--python", script, "--", "--inspect", moved],
                           check=True)
            if args.usd_python:
                subprocess.run([args.usd_python, script, "--validate", moved], check=True)
