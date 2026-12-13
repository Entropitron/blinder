#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the same articulated asset over MCP and in a fresh USD reader."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import struct
import tempfile

from agent_e2e_test import McpClient


def check_gltf_edits(client, root):
    def binary_tail(path):
        raw = path.read_bytes()
        length, = struct.unpack_from("<I", raw, 12)
        return raw[20 + length:]

    source = root / "gltf_glb/asset.glb"
    inventory, _ = client.tool("blinder_inspect_gltf", {"filepath": str(source)})
    assert inventory["counts"]["animations"] == 1
    index, = [item["index"] for item in inventory["materials"] if item["name"] == "Enamel"]
    output = source.with_name("satin.glb")
    client.tool("blinder_derive_gltf", {
        "filepath": str(source), "expected_sha256": inventory["sha256"], "output": str(output),
        "materials": [{"index": index, "roughnessFactor": .72}],
    })
    assert binary_tail(output) == binary_tail(source)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == inventory["sha256"]
    raw = output.read_bytes()
    length, = struct.unpack_from("<I", raw, 12)
    assert json.loads(raw[20:20 + length])["materials"][index]["pbrMetallicRoughness"]["roughnessFactor"] == .72

    style, _ = client.tool("blinder_generate_style", {
        "profile": "ink", "output_dir": str(root / "ink"), "palette": "watercolor",
    })
    ink = source.with_name("ink.glb")
    derived, _ = client.tool("blinder_derive_gltf", {
        "filepath": str(source), "expected_sha256": inventory["sha256"], "output": str(ink),
        "materials": [{"index": index, "style_path": style["files"]["document"]}],
    })
    assert derived["unlit_fallbacks"] == [index] and binary_tail(ink) == binary_tail(source)

    source = root / "gltf_separate/asset.gltf"
    doc = json.loads(source.read_text())
    ext = "KHR_materials_variants"
    doc["extensionsUsed"] = [ext, "VENDOR_test"]
    doc["extensions"] = {ext: {"variants": [{"name": "Metal"}]}, "VENDOR_test": {"opaque": [1, 0, 3]}}
    doc["meshes"][0]["primitives"][0]["extensions"] = {ext: {"mappings": [{"variants": [0], "material": 1}]}}
    variant = source.with_name("variants.gltf")
    variant.write_text(json.dumps(doc))
    output = source.with_name("metal.gltf")
    client.tool("blinder_derive_gltf", {
        "filepath": str(variant), "expected_sha256": hashlib.sha256(variant.read_bytes()).hexdigest(),
        "output": str(output), "variant": "Metal",
    })
    doc["meshes"][0]["primitives"][0]["material"] = 1
    assert json.loads(output.read_text()) == doc


def check_override(client, root):
    layer = root / "usd_standard/asset.usdc"
    original = layer.read_bytes()
    report, _ = client.tool("blinder_inspect_stage", {"filepath": str(layer), "prim_path": "/root/Hinge"})
    assert not report["flattened"] and report["prim_count"] >= 3, report
    stronger = root / "overrides/variant.usda"
    changed, _ = client.tool("blinder_override_stage", {
        "filepath": str(layer), "output_layer": str(stronger),
        "edits": [{"prim_path": "/root/Hinge/BulbSocket", "attributes": [
            {"name": "game:watts", "type": "float", "custom": True, "value": 6.5},
        ]}],
    })
    assert changed["source_unchanged"] and changed["weaker_layers_unchanged"]
    assert layer.read_bytes() == original
    assert "over " in stronger.read_text()


def check_world(client, root):
    instances = [
        {"id": f"street.lamp.{i}", "position": [i * 4, 0, 1], "prototype": "lamp", "yaw_degrees": 45}
        for i in range(-2, 4)
    ]
    args = {"cell_size": 8, "instances": instances, "prototypes": {
        "lamp": {"glb": str(root / "gltf_game/asset.glb"), "usdz": str(root / "usd_arkit/asset.usdz")},
    }}
    first = root / "street"
    next_dir = root / "revision"
    report, _ = client.tool("blinder_compile_world", {**args, "output_dir": str(first)})
    assert report["cells"] == 3 and report["instances"] == 6 and not report["reused"], report
    instances.reverse()
    instances[0]["position"][2] += 1
    revised, _ = client.tool("blinder_compile_world", {
        **args, "output_dir": str(next_dir), "previous_dir": str(first),
    })
    assert revised["reused"] == 2, revised
    manifest = json.loads((next_dir / "world.json").read_text())
    for entry in manifest["cells"]:
        data = (next_dir / entry["runtime"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["key"]
        assert (next_dir / json.loads(data)["prototypes"]["lamp"]["glb"]).is_file()


def build_lamp(binary, root):
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        spec = json.loads((Path(__file__).parent / "fixtures/task_lamp.blinder.json").read_text())
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
        request = {"profile": "usd_standard", "required": ["animation"]}
        plan, _ = client.tool("blinder_plan_delivery", request)
        assert plan["sources"]["animation"] == ["Hinge"], plan
        assert "export_animation" in plan["blocked"][0], plan

        def must_fail(arguments, reason):
            result = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": arguments})["result"]
            assert result["isError"] and reason in result["content"][0]["text"], result

        must_fail({**request, "output_dir": str(root / "bad")}, "export_animation")
        must_fail({"profile": "gltf_game", "targets": ["Shade"], "output_dir": str(root / "bad")},
                  "Selection omits runtime")
        must_fail({"profile": "gltf_game", "output_dir": str(root / "bad"), "budgets": {"max_draws": 1}},
                  "over_budget")
        assert not list(root.iterdir())
        finish = {"Enamel": {"pbr": {"base_color": [0.01, 0.08, 0.5, 1], "roughness": .35}}}
        change = {"materials": finish, "preview": True}
        preview, _ = client.tool("blinder_revise_materials", change)
        assert preview["objects"] == ["Base", "Shade"], preview

        def identities():
            result, _ = client.tool("blinder_run_python", {"code": (
                "result = [blinder.data.objects['Shade'].data.as_pointer(), "
                "blinder.data.objects['Hinge'].animation_data.action.as_pointer()]"
            )})
            assert result["ok"], result
            return result["result"]

        before = identities()
        args = {"materials": finish, "expected_revision": preview["before"]}
        applied, _ = client.tool("blinder_revise_materials", args)
        assert applied["revision"] == preview["revision"] != preview["before"]
        assert identities() == before
        stale = client.call("tools/call", {"name": "blinder_revise_materials", "arguments": args})["result"]
        assert stale["isError"] and "Stale" in stale["content"][0]["text"]
        broken = {"Enamel": spec["materials"]["Enamel"], "Steel": {"pbr": {"normal_image": str(root / "missing.png")}}}
        rejected = client.call("tools/call", {
            "name": "blinder_revise_materials", "arguments": {"materials": broken},
        })["result"]
        assert rejected["isError"], rejected
        unchanged, _ = client.tool("blinder_revise_materials", change)
        assert unchanged["before"] == applied["revision"] and not unchanged["materials"]

        recipe = root / "lamp.blinder.json"
        client.tool("blinder_save_scene", {"filepath": str(recipe)})
        assert json.loads(recipe.read_text())["runtime"] == spec["runtime"]
        client.tool("blinder_load_scene", {"filepath": str(recipe)})
        for profile in ("gltf_glb", "gltf_game", "usd_standard", "gltf_separate", "usd_ascii", "usd_arkit"):
            directory = root / profile
            args = {**request, "profile": profile, "output_dir": str(directory)}
            if profile.startswith("usd"):
                args["options"] = {"export_animation": True}
            else:
                args["budgets"] = {"max_draws": 4, "max_visible_triangles": 12000, "max_resident_bytes": 16777216}
            response = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": args})["result"]
            assert not response["isError"], response
            report = response["structuredContent"]
            assert report == json.loads(response["content"][0]["text"])
            assert report["features_written"]["animation"] > 0, report
            runtime, _ = client.tool("blinder_verify_runtime", {"filepath": str(directory / report["file"])})
            assert runtime["ok"], runtime
            assert runtime["metadata"]["scene"] == spec["runtime"]["scene"]
            assert len(report["runtime"]["bindings"]) == 5
            socket = report["runtime"]["bindings"]["lamp.socket"]
            if profile.startswith("usd"):
                assert socket.endswith("/Hinge/BulbSocket")
            else:
                assert isinstance(socket, int)
                assert report["realtime"]["geometry"]["draws"] == 3
                costs, _ = client.tool("blinder_analyze_realtime", {
                    "filepath": str(directory / report["file"]), "budgets": args["budgets"],
                })
                assert costs["ok"] and costs["geometry"] == report["realtime"]["geometry"]
            manifest = (directory / "delivery.json").read_bytes()
            assert hashlib.sha256(manifest).hexdigest() == report["manifest_sha256"]
            saved = json.loads(manifest)
            assert "manifest_sha256" not in saved and "output_dir" not in saved
            assert saved == {key: report[key] for key in saved}
            assert saved["sha256"] == report["sha256"]
            must_fail(args, "new directory")
            for name, digest in saved["sha256"].items():
                assert hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest
        client.tool("blinder_publish_asset", {
            "profile": "gltf_game", "output_dir": str(root / "hinge_clips"),
            "clips": [{"name": "Lower", "frame_start": 1, "frame_end": 13},
                      {"name": "Dip", "frame_start": 13, "frame_end": 25}],
        })
        check_gltf_edits(client, root)
        check_override(client, root)
        check_world(client, root)
        result, _ = client.tool("blinder_run_python", {"code": "blinder.data.objects['BulbSocket'].name = 'NewSocket'"})
        assert result["ok"]
        client.tool("blinder_save_scene", {"filepath": str(recipe)})
        nodes = json.loads(recipe.read_text())["runtime"]["nodes"]
        assert {n["id"]: n["name"] for n in nodes}["lamp.socket"] == "NewSocket"
    finally:
        client.close()


def check_usd(binary, root):
    script = f"""
import math
import struct
import zipfile
from pxr import Usd, UsdGeom
from pathlib import Path
from blinder.export import _repack_usdz
root = Path({str(root)!r})
variant = Usd.Stage.Open(str(root / "overrides/variant.usda"))
socket = variant.GetPrimAtPath("/root/Hinge/BulbSocket")
assert socket.GetAttribute("game:watts").Get() == 6.5
assert socket.GetAttribute("blinder:runtime:id").Get() == "lamp.socket"
assert variant.GetDefaultPrim().GetPath().pathString == "/root"
assert UsdGeom.GetStageMetersPerUnit(variant) == 1.0
assert variant.GetEndTimeCode() == 25
archive = root / "alignment.usdz"
with zipfile.ZipFile(archive, "w") as out:
    out.writestr("asset.usda", b"#usda 1.0\\n")
    out.writestr("textures/map.png", b"opaque bytes")
_repack_usdz(str(archive), "asset.usda", str(root / "usd_ascii/asset.usda"))
with archive.open("rb") as raw, zipfile.ZipFile(archive) as package:
    for entry in package.infolist():
        raw.seek(entry.header_offset + 26)
        name, extra = struct.unpack("<HH", raw.read(4))
        assert (raw.tell() + name + extra) % 64 == 0
    assert package.read("textures/map.png") == b"opaque bytes"
repacked = Usd.Stage.Open(str(archive))
assert repacked.GetDefaultPrim()
world = Usd.Stage.Open(str(root / "revision/world.usda"), load=Usd.Stage.LoadNone)
assert not any(p.IsInstance() for p in world.Traverse())
world.Load("/World/c_1_0")
assert sum(p.IsInstance() for p in world.Traverse()) == 2
world.Load()
assert sum(p.IsInstance() for p in world.Traverse()) == 6
assert len(world.GetPrototypes()) == 1
paths = [p for p in root.glob("usd_*/asset.usd*") if p.suffix in (".usd", ".usda", ".usdc", ".usdz")]
assert len(paths) == 3
for path in paths:
    stage = Usd.Stage.Open(str(path))
    assert stage.GetStartTimeCode() == 1 and stage.GetEndTimeCode() == 25
    socket, = [p for p in stage.Traverse() if p.GetName() == "BulbSocket"]
    assert socket.GetAttribute("blinder:runtime:id").Get() == "lamp.socket"
    for frame in range(1, 26):
        matrix = UsdGeom.Xformable(socket).ComputeLocalToWorldTransform(frame)
        x,y,z = matrix.ExtractTranslation()
        angle = math.radians((frame - 1) * 2.5)
        expected = (.075 * math.cos(angle) + .04 * math.sin(angle),
                    .36 + .04 * math.cos(angle) - .075 * math.sin(angle), 0)
        assert math.dist((x,y,z), expected) < .001, (path, frame, (x,y,z), expected)
"""
    subprocess.run([binary, "--python-expr", script], check=True, timeout=60)


def check_godot(godot, root, render=False):
    suite = Path(__file__).resolve().parent
    kit = suite.parents[1] / "scripts/blinder_agent_kit/blinder_events.gd"

    def run(script, *args, options=("--headless",)):
        process = subprocess.run(
            [godot, *options, "--script", suite / "consumers" / script, "--", *args],
            timeout=60, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        print(process.stdout, end="")
        process.check_returncode()
        assert "ERROR:" not in process.stdout, process.stdout
        return process.stdout

    assert "PASS: event crossings" in run("events.gd", kit)
    glb = root / "gltf_game/asset.glb"
    if render:
        project = root / "lamp_view"
        project.mkdir()
        (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Lamp"\n')
        stdout = run("lamp.gd", glb, kit, "--render",
                     options=("--path", project, "--rendering-method", "gl_compatibility",
                              "--audio-driver", "Dummy", "--quit-after", "120"))
    else:
        stdout = run("lamp.gd", glb, kit)
    report, = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
    assert report["event_id"] == "lamp" and report["event_time"] == .5, report
    assert report["switch_energy"] == [1, 0] and report["event_drift_m"] < .001, report
    if render:
        ill = report["illumination"]
        assert abs(ill["before_time_s"] - 11 / 24) < 1e-6 and abs(ill["after_time_s"] - .5) < 1e-6, ill
        assert abs(ill["before"] - ill["off"]) < .01, ill
        assert ill["after"] > ill["off"] + .04 and ill["after"] > ill["before"] + .04, ill
        assert ill["peak_after"] < .85, ill


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--consumers", action="store_true", help="Requires npm ci --prefix tests/blinder/consumers")
    parser.add_argument("--godot", help="Path to a Godot 4 executable for headless animation verification")
    parser.add_argument("--render", action="store_true",
                        help="With --godot, render the switched bulb on a fixed matte card")
    parser.add_argument("binary")
    args = parser.parse_args()
    if args.render and not args.godot:
        parser.error("--render requires --godot")
    with tempfile.TemporaryDirectory() as tmp:
        build_lamp(args.binary, Path(tmp))
        check_usd(args.binary, Path(tmp))
        if args.consumers:
            subprocess.run(["node", Path(__file__).parent / "consumers/lamp.mjs", tmp], check=True, timeout=60)
        if args.godot:
            check_godot(args.godot, Path(tmp), render=args.render)
