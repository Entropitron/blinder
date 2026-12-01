#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder declarative Scene IR (.blinder.json), USD layering/inspection,
and retirement of legacy `.blend` public APIs/MCP tools.

Usage:
    python3 tests/blinder/scene_ir_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "60"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        resp = json.loads(line)
        assert resp.get("id") == self._id, resp
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        if expect_error:
            assert res["isError"] is True, f"Expected isError=True for {name}, got: {res}"
        else:
            assert res["isError"] is False, f"Tool {name} failed: {res['content'][0]['text']}"
        return json.loads(res["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=15)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


def run_python(blinder_bin: str, expr: str) -> dict[str, Any]:
    proc = subprocess.run(
        [blinder_bin, "--python-expr", expr],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"blinder --python-expr failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("RESULT_JSON:"):
            return json.loads(line[len("RESULT_JSON:") :])
    raise AssertionError(f"Missing RESULT_JSON marker.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


def test_scene_ir_compile_roundtrip_patch_and_rollback(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_ir_py_")
    start = time.monotonic()
    try:
        ir_path = os.path.join(tmp, "pedestal.blinder.json")
        glb_path = os.path.join(tmp, "pedestal_export.glb")
        script = f"""
import json, os, blinder

# 1. Confirm legacy .blend public APIs are retired from blinder and blinder.api.
assert not hasattr(blinder, "open_blend") and not hasattr(blinder, "save_blend")
assert not hasattr(blinder.api, "open_blend") and not hasattr(blinder.api, "save_blend")

spec = {{
    "schema_version": "1.0",
    "name": "StudioPedestal",
    "units": "meters",
    "qa_preset": "game_realtime",
    "materials": {{
        "PedestalWood": {{"preset": "wood", "params": {{"scale": 5.0}}}},
        "CopperTrim": {{"pbr": {{"base_color": [0.8, 0.45, 0.25, 1.0], "metallic": 1.0, "roughness": 0.22}}}},
        "CustomGlow": {{
            "graph": {{
                "nodes": [
                    {{"id": "emit", "type": "ShaderNodeEmission", "inputs": {{"Color": [0.2, 0.9, 1.0, 1.0], "Strength": 4.0}}}},
                    {{"id": "out", "type": "ShaderNodeOutputMaterial"}},
                ],
                "links": [["emit.Emission", "out.Surface"]],
            }},
        }},
    }},
    "objects": [
        {{
            "name": "BaseBox",
            "kind": "cube",
            "params": {{"size": 1.0}},
            "location": [0.0, 0.0, 3.0],
            "scale": [1.4, 1.0, 0.2],
            "apply_scale": True,
            "uv_project": "smart",
            "material": "PedestalWood",
        }},
        {{
            "name": "TopPillar",
            "kind": "cylinder",
            "params": {{"radius": 0.18, "depth": 0.6, "segments": 24}},
            "location": [0.3, -0.2, 5.0],
            "uv_project": "smart",
            "material": "CopperTrim",
            "modifiers": [
                {{"name": "EdgeBevel", "type": "BEVEL", "params": {{"width": 0.01, "segments": 2}}, "apply": False}}
            ],
        }},
        {{
            "name": "BeaconCap",
            "kind": "uv_sphere",
            "params": {{"radius": 0.12, "segments": 16, "rings": 10}},
            "location": [0.0, 0.0, 8.0],
            "parent": "TopPillar",
            "uv_project": "smart",
            "material": "CustomGlow",
        }},
        {{
            "name": "FinArray",
            "kind": "cube",
            "params": {{"size": 0.1}},
            "location": [0.45, 0.0, 4.0],
            "material": "CopperTrim",
            "geometry_nodes": [
                {{
                    "name": "FinArrayGN",
                    "inputs": {{"Count": 3}},
                    "apply_modifier": True,
                    "spec": {{
                        "interface": {{
                            "inputs": [
                                {{"name": "Geometry", "type": "GEOMETRY"}},
                                {{"name": "Count", "type": "INT", "default": 3}},
                            ],
                            "outputs": [{{"name": "Geometry", "type": "GEOMETRY"}}],
                        }},
                        "nodes": [
                            {{"id": "in", "type": "NodeGroupInput"}},
                            {{"id": "line", "type": "GeometryNodeMeshLine", "inputs": {{"Offset": [0.0, 0.15, 0.0]}}}},
                            {{"id": "box", "type": "GeometryNodeMeshCube", "inputs": {{"Size": [0.08, 0.08, 0.08]}}}},
                            {{"id": "inst", "type": "GeometryNodeInstanceOnPoints"}},
                            {{"id": "realize", "type": "GeometryNodeRealizeInstances"}},
                            {{"id": "out", "type": "NodeGroupOutput"}},
                        ],
                        "links": [
                            ["in.Count", "line.Count"],
                            ["line.Mesh", "inst.Points"],
                            ["box.Mesh", "inst.Instance"],
                            ["inst.Instances", "realize.Geometry"],
                            ["realize.Geometry", "out.Geometry"],
                        ],
                    }},
                }}
            ],
            "uv_project": "smart",
        }},
        {{
            "name": "CustomPrism",
            "kind": "mesh",
            "verts": [[-0.1, -0.1, 0.0], [0.1, -0.1, 0.0], [0.0, 0.1, 0.0], [0.0, 0.0, 0.2]],
            "faces": [[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]],
            "location": [-0.45, 0.0, 2.0],
            "material": "CopperTrim",
            "uv_project": "smart",
        }},
    ],
    "constraints": [
        {{"type": "snap_to_ground", "targets": ["BaseBox"], "ground_z": 0.0}},
        {{"type": "place_on_top", "target": "TopPillar", "support": "BaseBox", "align_xy": "center"}},
        {{"type": "place_on_top", "target": "BeaconCap", "support": "TopPillar", "align_xy": "center"}},
        {{"type": "place_on_top", "target": "FinArray", "support": "BaseBox"}},
        {{"type": "place_on_top", "target": "CustomPrism", "support": "BaseBox"}},
    ],
    "exports": [
        {{"filepath": {glb_path!r}, "profile": "gltf_glb", "qa_strict": True}}
    ],
}}

compiled = blinder.compile_scene_ir(spec, run_exports=True)
assert len(compiled["objects_created"]) == 5
assert os.path.isfile({glb_path!r})
assert blinder.check_grounding(ground_z=0.0)["all_grounded_or_supported"] is True
assert blinder.check_intersections()["has_intersections"] is False

# 2. Save -> clear_scene -> load_scene_ir lossless round-trip!
saved = blinder.save_scene_ir({ir_path!r})
assert os.path.isfile({ir_path!r}) and len(saved["sha256"]) == 64

blinder.clear_scene()
assert len(blinder.list_objects()) == 0

loaded = blinder.load_scene_ir({ir_path!r})
assert len(loaded["objects_created"]) == 5
assert blinder.check_grounding(ground_z=0.0)["all_grounded_or_supported"] is True
assert blinder.check_intersections()["has_intersections"] is False

# 3. Declarative diff + patch_scene_ir (add object + update material + remove object).
patched = blinder.patch_scene_ir(
    {ir_path!r},
    {{
        "metadata": {{"name": "StudioPedestalV2"}},
        "upsert_materials": {{"GoldTrim": {{"pbr": {{"base_color": [0.95, 0.78, 0.25, 1.0], "metallic": 1.0, "roughness": 0.15}}}}}},
        "upsert_objects": [
            {{"name": "SidePost", "kind": "cylinder", "params": {{"radius": 0.06, "depth": 0.3}}, "location": [-0.55, 0.3, 1.0], "material": "GoldTrim", "uv_project": "smart"}}
        ],
        "remove_objects": ["CustomPrism"],
        "add_constraints": [{{"type": "place_on_top", "target": "SidePost", "support": "BaseBox"}}],
    }},
    save=True,
    recompile=True,
)
diff = patched["diff"]
assert diff["objects"]["added"] == ["SidePost"], diff
assert diff["objects"]["removed"] == ["CustomPrism"], diff
assert diff["materials"]["added"] == ["GoldTrim"], diff
assert "name" in diff["metadata_changed"], diff
assert len(blinder.list_objects()) == 5
assert blinder.get_object("SidePost") is not None

# 4. Transactional rollback: invalid spec must leave the 5 live objects untouched!
bad_spec = {{"schema_version": "1.0", "objects": [{{"name": "BrokenObj", "kind": "cube", "material": "MissingMat"}}]}}
rolled_back = False
try:
    blinder.compile_scene_ir(bad_spec, clear=True)
except Exception:
    rolled_back = True
assert rolled_back is True
names_after_err = sorted(o.name for o in blinder.list_objects())
assert "SidePost" in names_after_err and "BrokenObj" not in names_after_err, names_after_err

# 5. Extract arbitrary procedural mesh (not compiled from IR) and round-trip cleanly.
blinder.clear_scene()
import bmesh
bm = bmesh.new()
bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.5)
mesh_obj = blinder.create_mesh("ArbitraryIco", [], [])
bm.to_mesh(mesh_obj.data)
bm.free()
blinder.sync()
extracted = blinder.extract_scene_ir()
assert extracted["objects"][0]["name"] == "ArbitraryIco"
assert extracted["objects"][0]["kind"] == "mesh"
assert len(extracted["objects"][0]["verts"]) == 12
blinder.clear_scene()
blinder.compile_scene_ir(extracted)
assert len(blinder.get_object("ArbitraryIco").data.vertices) == 12

print("RESULT_JSON:" + json.dumps({{"ok": True, "saved_bytes": saved["bytes"], "names_after_err": names_after_err}}))
"""
        res = run_python(blinder_bin, script)
        assert res["ok"] is True
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_scene_ir_compile_roundtrip_patch_and_rollback ({elapsed:.3f}s): "
            f"primitives+GN+custom mesh+constraints+save/load+patch/diff+rollback+arbitrary extract ({res['saved_bytes']}B)"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_usd_compose_inspect_and_mcp_tools(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_ir_mcp_")
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "ir-test", "version": "1.0"}})
        client.notify("notifications/initialized")

        # 1. Compile Scene IR directly through MCP tool `blinder_compile_scene`.
        ir_spec = {
            "schema_version": "1.0",
            "name": "McpTable",
            "materials": {
                "Oak": {"preset": "wood"},
                "Steel": {"preset": "brushed_metal"},
            },
            "objects": [
                {"name": "Plinth", "kind": "cube", "params": {"size": 1.0}, "scale": [1.2, 0.8, 0.2], "apply_scale": True, "material": "Oak", "uv_project": "smart"},
                {"name": "Sculpture", "kind": "icosphere", "params": {"radius": 0.22, "subdivisions": 2}, "location": [0.0, 0.0, 2.0], "material": "Steel", "uv_project": "smart"},
            ],
            "constraints": [
                {"type": "snap_to_ground", "targets": ["Plinth"], "ground_z": 0.0},
                {"type": "place_on_top", "target": "Sculpture", "support": "Plinth", "align_xy": "center"},
            ],
        }
        comp = client.tool("blinder_compile_scene", {"spec": ir_spec})
        assert len(comp["objects_created"]) == 2 and len(comp["constraints_applied"]) == 2, comp

        # 2. Read live Scene IR via MCP resource `blinder://scene/ir`.
        res_resp = client.call("resources/read", {"uri": "blinder://scene/ir"})["result"]
        ir_live = json.loads(res_resp["contents"][0]["text"])
        assert ir_live["schema_version"] == "1.0" and ir_live["name"] == "McpTable"
        assert {o["name"] for o in ir_live["objects"]} == {"Plinth", "Sculpture"}

        # 3. Save, reset, load, and patch via MCP tools.
        ir_file = os.path.join(tmp, "mcp_table.blinder.json")
        saved = client.tool("blinder_save_scene", {"filepath": ir_file})
        assert os.path.isfile(ir_file) and saved["bytes"] > 200

        client.tool("blinder_scene_reset")
        loaded = client.tool("blinder_load_scene", {"filepath": ir_file})
        assert len(loaded["objects_created"]) == 2

        patched = client.tool(
            "blinder_patch_scene",
            {
                "filepath": ir_file,
                "patch": {
                    "upsert_objects": [
                        {"name": "AccentOrb", "kind": "uv_sphere", "params": {"radius": 0.08}, "location": [0.35, 0.0, 2.0], "material": "Steel", "uv_project": "smart"}
                    ],
                    "add_constraints": [{"type": "place_on_top", "target": "AccentOrb", "support": "Plinth"}],
                },
            },
        )
        assert patched["diff"]["objects"]["added"] == ["AccentOrb"]
        assert len(patched["compiled"]["objects_created"]) == 3

        # 4. Compose a non-destructive `#usda 1.0` sublayer stage via `blinder_usd_stage`.
        sub_a = os.path.join(tmp, "lookdev_override.usda")
        sub_b = os.path.join(tmp, "geo_base.usda")
        stage_out = os.path.join(tmp, "shot_root.usda")
        with open(sub_a, "w", encoding="utf-8") as fh:
            fh.write('#usda 1.0\n(\n    upAxis = "Y"\n)\ndef Xform "World" {}\n')
        with open(sub_b, "w", encoding="utf-8") as fh:
            fh.write('#usda 1.0\n(\n    upAxis = "Y"\n)\ndef Xform "World" {\n    def Mesh "Box" {}\n}\n')

        composed = client.tool(
            "blinder_usd_stage",
            {
                "action": "compose",
                "output_usda": stage_out,
                "sublayers": [sub_a, sub_b],
                "up_axis": "Y",
                "meters_per_unit": 1.0,
                "default_prim": "World",
            },
        )
        assert os.path.isfile(stage_out)
        usda_text = open(stage_out, "r", encoding="utf-8").read()
        assert "#usda 1.0" in usda_text and "@./lookdev_override.usda@" in usda_text and "@./geo_base.usda@" in usda_text
        assert composed["sublayers"] == ["./lookdev_override.usda", "./geo_base.usda"]

        # 5. Inspect USD stage: works natively when pxr.Usd is bundled, or returns clean structured error when USD is OFF.
        if composed["pxr_validated"]:
            inspected = client.tool("blinder_usd_stage", {"action": "inspect", "filepath": stage_out})
            assert inspected["up_axis"] == "Y" and inspected["default_prim"] == "World"
            assert any(p["type"] == "Mesh" for p in inspected["prims"]), inspected
            usd_mode = f"pxr.Usd live ({inspected['prim_count']} prims)"
        else:
            err = client.tool("blinder_usd_stage", {"action": "inspect", "filepath": stage_out}, expect_error=True)
            assert "pxr" in err["error"].lower() or "usd" in err["error"].lower(), err
            usd_mode = "USD OFF guard verified"

        # 6. Verify legacy `blinder_open_blend` / `blinder_save_blend` are rejected as unknown tools.
        bad_open = client.call("tools/call", {"name": "blinder_open_blend", "arguments": {"filepath": "x.blend"}})
        assert "error" in bad_open and bad_open["error"]["code"] == -32602, bad_open
        bad_save = client.call("tools/call", {"name": "blinder_save_blend", "arguments": {"filepath": "x.blend"}})
        assert "error" in bad_save and bad_save["error"]["code"] == -32602, bad_save

        assert client.close() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_usd_compose_inspect_and_mcp_tools ({elapsed:.3f}s): "
            f"compile/resource/save/load/patch, #usda 1.0 sublayers, {usd_mode}, .blend tools retired"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder Scene IR & USD stage tests.")
    parser.add_argument("blinder_bin", help="Path to the installed blinder executable.")
    args = parser.parse_args()

    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"ERROR: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2

    test_scene_ir_compile_roundtrip_patch_and_rollback(blinder_bin)
    test_usd_compose_inspect_and_mcp_tools(blinder_bin)
    print("\nALL SCENE IR & USD TOOLS TESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
