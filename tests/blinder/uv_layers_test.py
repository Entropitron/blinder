#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Two named face-corner UV sets across MCP restart, GLB splits and USD primvars."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient
from drafting_lamp_test import CLIPS, GENERATOR
from gltf_basisu_test import parse_glb
from reference_project_test import png


# Shared point zero straddles a texel boundary in the first set. Five-place
# rounding would change which texel is sampled, even on a 2x2 texture.
PAINT = [[.499999, .25], [1.25, .25], [1.25, 1], [.500001, .25], [1.25, 1], [-.25, 1]]
# Rotated 90 degrees: its tangent is +Y (−Z in glTF) instead of +X.
LIGHT = [[.05, .95], [.05, .55], [.45, .55], [.55, .45], [.95, .05], [.95, .45]]
LAYERS = [{"name": "Paint", "uvs": PAINT, "active": False, "active_render": True},
          {"name": "Lightmap", "uvs": LIGHT, "active": True, "active_render": False}]
PANEL = {"name": "Panel", "kind": "mesh", "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
         "faces": [[0, 1, 2], [0, 2, 3]], "uv_layers": LAYERS, "material": "Stripe"}


def pairs(values):
    return struct.pack("<12f", *(x for pair in values for x in pair))


def check_glb(path, image, split=False):
    doc, binary = parse_glb(path)

    def rows(index):
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        code = {5121: "B", 5123: "H", 5125: "I", 5126: "4f" if acc["type"] == "VEC4" else "2f"}[acc["componentType"]]
        step = view.get("byteStride", struct.calcsize("<" + code))
        return [struct.unpack_from("<" + code, binary, start + i * step) for i in range(acc["count"])]

    primitives = doc["meshes"][0]["primitives"]
    assert len(primitives) == (2 if split else 1)
    for primitive in primitives:
        material = doc["materials"][primitive["material"]]
        normal_set = int(material["name"] == "Rotated")
        assert material["emissiveTexture"]["texCoord"] == 1, material
        assert material["normalTexture"].get("texCoord", 0) == normal_set, material
        info = material["pbrMetallicRoughness"]["baseColorTexture"]
        assert info.get("texCoord", 0) == 0, info
        texture = doc["textures"][info["index"]]
        source_view = doc["bufferViews"][doc["images"][texture["source"]]["bufferView"]]
        offset = source_view.get("byteOffset", 0)
        assert binary[offset:offset + source_view["byteLength"]] == image.read_bytes()
        corners = rows(primitive["indices"])
        tangents = rows(primitive["attributes"]["TANGENT"])
        for i, in corners:
            assert (tangents[i][0] if not normal_set else -tangents[i][2]) > .9999, (normal_set, tangents[i])
    if split:
        assert {doc["materials"][p["material"]]["name"] for p in primitives} == {"Stripe", "Rotated"}
        return

    primitive, = primitives
    for index, source in enumerate((PAINT, LIGHT)):
        coords = rows(primitive["attributes"][f"TEXCOORD_{index}"])
        actual = [coords[i] for i, in corners]
        expected = pairs((u, 1 - v) for u, v in struct.iter_unpack("<ff", pairs(source)))
        assert pairs(actual) == expected, (index, actual, list(struct.iter_unpack("<ff", expected)))
        if index == 0:
            assert [int(actual[i][0] * 64) for i in (0, 3)] == [31, 32]


def check_usd(path):
    from pxr import Usd, UsdGeom, UsdShade
    stage = Usd.Stage.Open(str(path))
    mesh, = [p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)]
    for layer in LAYERS:
        attr = UsdGeom.PrimvarsAPI(mesh).GetPrimvar(layer["name"])
        assert attr.GetInterpolation() == "faceVarying"
        indices = attr.GetIndices()
        assert indices[0] != indices[3]
        if layer["name"] == "Paint":
            assert len(attr.Get()) == 5 and indices[2] == indices[4]
        assert pairs(attr.ComputeFlattened()) == pairs(layer["uvs"])
    material, _ = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()
    shader, _, _ = material.ComputeSurfaceSource()
    for slot, name in (("diffuseColor", "Paint"), ("emissiveColor", "Lightmap")):
        texture, _, _ = shader.GetInput(slot).GetConnectedSource()
        reader, _, _ = texture.GetInput("st").GetConnectedSource()
        var = reader.GetInput("varname")
        if var.HasConnectedSource():
            node, key, _ = var.GetConnectedSource()
            var = node.GetInput(key)
        assert var.Get() == name, (slot, var.Get())
    print("OpenUSD", Usd.GetVersion(), "matched both UV sets")


def check_atlas(client, root, spec):
    """Freeze one shared chart layout without modifying the editable source."""
    spec["objects"].append({"kind": "cube", "name": "Box", "location": [3, 0, 0]})
    spec["lightmap"] = {"names": ["Box", "Panel"], "density": 32, "texture_size": 256}
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    editable, frozen = root / "editable.blinder.json", root / "frozen.blinder.json"
    client.tool("blinder_save_scene", {"filepath": str(editable)})
    source = json.loads(editable.read_text())
    assert "lightmap" in source and any(o["kind"] == "cube" for o in source["objects"])
    client.tool("blinder_save_scene", {"filepath": str(frozen), "freeze_uvs": True})
    doc = json.loads(frozen.read_text())
    assert "lightmap" not in doc and all(o["kind"] == "mesh" for o in doc["objects"])
    atlas = {o["name"]: o["uv_layers"] for o in doc["objects"]}
    assert [uv["name"] for uv in atlas["Box"]] == ["UVMap", "Lightmap"]
    paint, light = atlas["Panel"]
    assert paint["active_render"] and light["active"] and paint["name"] == "Paint"
    assert pairs(paint["uvs"]) == pairs(PAINT) and pairs(light["uvs"]) != pairs(LIGHT)
    return frozen, atlas


def run(binary, root, readers):
    image = root / "stripe.png"
    png(image, lambda x, y: (255, 0, 0) if x < 32 else (0, 0, 255))
    glow = png(root / "glow.png", lambda x, y: (0, y * 4, 0))
    normal = png(root / "normal.png", lambda x, y: (180, 128, 244))

    def request(obj):
        pbr = {"base_color_image": str(image), "emission_image": glow, "emission_strength": 1, "normal_image": normal,
               "uv_bindings": {"base_color_image": "Paint", "emission_image": "Lightmap"}}
        return {"spec": {"schema_version": "1.0", "objects": [obj],
                         "materials": {"Stripe": {"pbr": pbr}}}, "clear": True}

    recipe = root / "panel.blinder.json"
    lamp = root / "lamp.blinder.json"
    for attempt in range(2):
        client = McpClient(binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            if attempt:
                client.tool("blinder_load_scene", {"filepath": str(recipe)})
            else:
                client.tool("blinder_compile_scene", request(PANEL))
                for change in ({"uvs": PAINT}, {"uv_project": "smart"},
                               {"uv_layers": [LAYERS[0], dict(LAYERS[1], name="Paint")]},
                               {"uv_layers": [dict(LAYERS[0], active=True), LAYERS[1]]},
                               {"uv_layers": [dict(LAYERS[0], name="position")]},
                               {"uv_layers": [dict(LAYERS[0], name=".hidden")]},
                               {"uv_layers": [dict(LAYERS[0], uvs=PAINT[:-1])]},
                               {"uv_layers": [dict(LAYERS[0], name="é" * 32)]}):
                    reply = client.call("tools/call", {"name": "blinder_compile_scene",
                                                       "arguments": request(dict(PANEL, name="Bad", **change))})
                    assert reply["result"]["isError"], change
                for patch, reason in (({"uv_bindings": {"ao_image": "Paint"}}, "corresponding image"),
                                      ({"uv_bindings": {"base_color_image": "Missing"}}, "needs UV layer"),
                                      ({"opacity_image": str(image)}, "same UV layer")):
                    invalid = request(PANEL)
                    invalid["spec"]["materials"]["Stripe"]["pbr"].update(patch)
                    reply = client.call("tools/call", {"name": "blinder_compile_scene", "arguments": invalid})
                    assert reply["result"].get("isError") and reason in str(reply), reply
            client.tool("blinder_save_scene", {"filepath": str(recipe)})
            panel, = json.loads(recipe.read_text())["objects"]
            assert panel["name"] == "Panel" and "uv_project" not in panel
            for saved, original in zip(panel["uv_layers"], LAYERS, strict=True):
                assert pairs(saved.pop("uvs")) == pairs(original["uvs"])
                assert saved == {k: v for k, v in original.items() if k != "uvs"}
            path = root / f"panel{attempt}.glb"
            export_args = {"filepath": str(path), "profile": "gltf_glb", "qa_enabled": False,
                           "options": {"export_tangents": True}}
            client.tool("blinder_export_asset", export_args)
            check_glb(path, image)
            if attempt:
                for profile, suffix in (("usd_ascii", "usda"), ("usd_standard", "usdc")):
                    usd = root / f"panel.{suffix}"
                    client.tool("blinder_export_asset", {"filepath": str(usd), "profile": profile,
                                                        "options": {"rename_uvmaps": False}, "qa_enabled": False})
                    for reader in readers:
                        subprocess.run([reader, __file__, "--read", str(usd)], check=True, timeout=30)
                for first, second in (("Paint", "st"), ("Paint map", "Paint_map")):
                    layers = [dict(LAYERS[0], name=first), dict(LAYERS[1], name=second)]
                    collision = request(dict(PANEL, uv_layers=layers))
                    del collision["spec"]["materials"]["Stripe"]["pbr"]["uv_bindings"]
                    client.tool("blinder_compile_scene", collision)
                    args = {"filepath": str(root / "collision.usda"), "profile": "usd_ascii",
                            "options": {"rename_uvmaps": second == "st"}, "qa_enabled": False}
                    reply = client.call("tools/call", {"name": "blinder_export_asset", "arguments": args})
                    assert reply["result"].get("isError") and "multiple UV maps" in str(reply), reply
                client.tool("blinder_load_scene", {"filepath": str(frozen)})
                client.tool("blinder_save_scene", {"filepath": str(frozen)})
                assert {o["name"]: o["uv_layers"] for o in json.loads(frozen.read_text())["objects"]} == atlas
            else:
                alternate = request(dict(PANEL, material_slots=["Stripe", "Rotated"], face_materials=[0, 1]))
                rotated = request(PANEL)["spec"]["materials"]["Stripe"]
                rotated["pbr"]["uv_bindings"]["normal_image"] = "Lightmap"
                alternate["spec"]["materials"]["Rotated"] = rotated
                client.tool("blinder_compile_scene", alternate)
                client.tool("blinder_export_asset", export_args)
                check_glb(path, image, split=True)
                frozen, atlas = check_atlas(client, root, request(PANEL)["spec"])

            # Unlike an untextured preview, this package exercises the UVs of
            # the articulated enamel parts, alongside the joint and socket data.
            if attempt:
                client.tool("blinder_load_scene", {"filepath": str(lamp)})
            else:
                generator = Path(binary).resolve().parent / "agent-kit/drafting_lamp.py"
                spec = json.loads(subprocess.check_output([sys.executable, generator if generator.exists() else GENERATOR]))
                spec["materials"]["Lagoon"]["pbr"]["base_color_image"] = str(image)
                client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
                client.tool("blinder_save_scene", {"filepath": str(lamp), "freeze_uvs": True})
            out = root / f"game{attempt}"
            client.tool("blinder_publish_asset", {"profile": "gltf_game", "output_dir": str(out), "clips": CLIPS})
            game = out / "asset.glb"
            if attempt:
                assert game.read_bytes() == (root / "game0/asset.glb").read_bytes()
            else:
                doc, _ = parse_glb(game)
                assert len(doc["images"]) == 1 and len(doc["animations"]) == 2
                assert all("TANGENT" in p["attributes"] and "TEXCOORD_0" in p["attributes"]
                           for mesh in doc["meshes"] for p in mesh["primitives"])
        finally:
            client.close()


if __name__ == "__main__":
    if sys.argv[1] == "--read":
        check_usd(Path(sys.argv[2]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("binary")
        parser.add_argument("--usd-python", action="append", default=[])
        args = parser.parse_args()
        with tempfile.TemporaryDirectory() as tmp:
            run(args.binary, Path(tmp), args.usd_python)
