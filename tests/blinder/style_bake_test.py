#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise palette lighting on an animated, four-draw asset with no arbitrary Python."""

import argparse
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

from agent_e2e_test import McpClient
from drafting_lamp_test import CLIPS, GENERATOR, HERE


PALETTES = {
    "Lagoon": ("26336a", "c94048", "ff6944", "ffbf73"),
    "Ink": ("151337", "282254", "443574", "686590"),
    "Brass": ("6f2544", "e5733c", "ffca49", "fff2aa"),
    "Light": ("ff9c52", "ffcf76", "fff1ae", "fffde0"),
}


def verify_glb(path, report):
    raw = path.read_bytes()
    size, = struct.unpack_from("<I", raw, 12)
    doc = json.loads(raw[20:20+size])
    assert [clip["name"] for clip in doc["animations"]] == ["Reach", "Return"]
    assert len(doc["skins"]) == 1 and len(doc["meshes"][0]["primitives"]) == 4

    def view(index):
        block = doc["bufferViews"][index]
        start = 28 + size + block.get("byteOffset", 0)
        return raw[start:start + block["byteLength"]]

    for prim in doc["meshes"][0]["primitives"]:
        mat = doc["materials"][prim["material"]]
        name = mat["name"]
        assert mat["extensions"] == {"KHR_materials_unlit": {}}
        slot = mat["pbrMetallicRoughness"]["baseColorTexture"]
        texture = doc["textures"][slot["index"]]
        assert doc["samplers"][texture["sampler"]] == {
            "minFilter": 9728, "magFilter": 9728, "wrapS": 33071, "wrapT": 33071,
        }
        png = view(doc["images"][texture["source"]]["bufferView"])
        assert struct.unpack_from(">II", png, 16) == (4, 1)
        # The generator emits one unfiltered RGB row in one IDAT.
        assert zlib.decompress(png[41:]) == b"\0" + bytes.fromhex("".join(PALETTES[name]))
        assert slot["texCoord"] == report["style_bakes"][name]["texcoord"] == 1
        uv = doc["accessors"][prim["attributes"]["TEXCOORD_1"]]
        coords = list(struct.iter_unpack("<ff", view(uv["bufferView"])))
        assert len(coords) == doc["accessors"][prim["attributes"]["POSITION"]]["count"]
        assert all(math.isfinite(u) and v == .5 for u, v in coords)
        assert len({max(0, min(3, int(u * 4))) for u, _ in coords}) >= 2


def check(binary, root, consumers, godot):
    recipe = json.loads(subprocess.check_output([sys.executable, GENERATOR]))
    # The authored shader replaces the PBR finish, including its coat and emitter.
    recipe["materials"]["Lagoon"]["pbr"].pop("coat")
    recipe["materials"]["Light"]["pbr"] = {"base_color": [1, .8, .4, 1]}
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        recipe_path = root / "kestrel.blinder.json"
        recipe_path.write_text(json.dumps(recipe))
        client.tool("blinder_load_scene", {"filepath": str(recipe_path)})
        styles = {}
        for name, colors in PALETTES.items():
            style, _ = client.tool("blinder_generate_style", {
                "output_dir": str(root / "styles"), "profile": "toon", "name": name,
                "palette": [[v / 255 for v in bytes.fromhex(color)] for color in colors],
            })
            styles[name] = {"style_path": style["files"]["document"], "light_local": [-.6, .75, .45],
                            "godot_material": True}
        target = root / "game"
        request = {"profile": "gltf_game", "style_bakes": styles, "batch_rigid": True,
                   "clips": CLIPS, "budgets": {"max_draws": 4, "max_textures": 4, "max_visible_triangles": 12000}}
        plan, _ = client.tool("blinder_plan_delivery", request)
        assert not plan["blocked"] and "dynamic_lighting" in plan["style_bakes"]["Ink"]["lost"]
        for change, reason in (
            ({"profile": "usd_arkit"}, "Style baking requires gltf_game"),
            ({"style_bakes": {"Missing": styles["Ink"]}}, "No selected materials for style baking"),
            ({"transmission_fallback": {"Ink": .1}}, "cannot target the same material"),
        ):
            invalid, _ = client.tool("blinder_plan_delivery", {
                "profile": "gltf_game", "style_bakes": styles, **change,
            })
            assert len(invalid["blocked"]) == 1 and reason in invalid["blocked"][0], invalid
        for change, reason in (
            ({"budgets": {"max_textures": 3}}, "max_textures"),
            ({"style_bakes": {"Ink": dict(styles["Ink"], light_local=[0, 0, 0])}}, "nonzero finite direction"),
        ):
            rejected = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": {
                **request, **change, "output_dir": str(target),
            }})["result"]
            assert rejected["isError"] and reason in rejected["content"][0]["text"], rejected
            assert not target.exists()
        report, _ = client.tool("blinder_publish_asset", {**request, "output_dir": str(target)})
        assert report["realtime"]["geometry"]["draws"] == 4
        for style in report["style_bakes"].values():
            assert style["godot_path"] in report["sha256"]
            material = (target / style["godot_path"]).read_text()
            assert "res://" not in material
        assert str(root) not in (target / "delivery.json").read_text()
        glb = target / "asset.glb"
        runtime, _ = client.tool("blinder_verify_runtime", {"filepath": str(glb)})
        assert runtime["ok"]
        verify_glb(glb, report)
    finally:
        client.close()
    if consumers:
        subprocess.run(["node", HERE / "consumers/style_bake.mjs", glb], check=True, timeout=45)
    if godot:
        project = root / "project"
        shutil.copytree(target, project / "props/lamp")
        shutil.copyfile(GENERATOR.with_name("blinder_styles.gd"), project / "blinder_styles.gd")
        (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Kestrel"\n')
        common = [godot, "--path", project, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy"]
        subprocess.run(common + ["--headless", "--import"], check=True, timeout=90, stdout=subprocess.DEVNULL)
        for label, binding in (("portable", []), ("dynamic", ["res://props/lamp"])):
            folder = root / label
            folder.mkdir()
            result = subprocess.run([
                *common, "--quit-after", "140", "--script", HERE / "consumers/kestrel_render.gd",
                "--", glb, folder, *binding,
            ], timeout=60, text=True, capture_output=True)
            assert not result.returncode and "ERROR:" not in result.stderr, result.stdout + result.stderr
            stats, = [json.loads(s[7:]) for s in result.stdout.splitlines() if s.startswith("RENDER ")]
            print(label, stats)
            assert stats["draws"] == [4, 4] and stats["triangles"] == [11032, 11032]
        for label in ("portable", "dynamic"):
            assert (root / label / "Reach0.png").read_bytes() != (root / label / "Reach24.png").read_bytes()
        assert (root / "portable/Reach0.png").read_bytes() != (root / "dynamic/Reach0.png").read_bytes()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        check(args.binary, args.output.resolve(), args.consumers, args.godot)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(args.binary, Path(tmp), args.consumers, args.godot)
