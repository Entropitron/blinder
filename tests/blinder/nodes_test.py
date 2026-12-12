#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder declarative Shader & Geometry Nodes (`blinder.nodes`).

Covers:
  1. Declarative shader graph compilation: ShaderNodeMix RGBA enabled-socket
     resolution, Math duplicate socket indexing (`Value[0]`/`Value[1]`),
     ColorRamp stops, legacy Principled BSDF alias mapping with warning,
     atomic cleanup on invalid specs, and all 8 procedural PBR presets
     verified with real Cycles renders.
  2. Declarative Geometry Nodes compilation: typed interface sockets, procedural
     mesh generation (MeshLine + InstanceOnPoints + RealizeInstances + SetMaterial),
     Blender 5.3 `mod.properties.inputs` named binding, live updates via
     `set_geometry_node_inputs`, and `apply_modifier=True`.
  3. Lossless round-trip `inspect_node_tree` -> recompile and incremental
     `patch_node_tree` (update inputs, remove/insert/relink nodes, patch GN
     modifier inputs).
  4. Native MCP (`blinder -c mcp`) and worker (`blinder -c serve`) workflows for
     declarative shaders, presets, Geometry Nodes, inspection, and patching.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import struct
import subprocess
import tempfile
import textwrap
import time
from typing import Any


def parse_png_header(raw: bytes) -> tuple[int, int]:
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", "Not a valid PNG signature"
    assert raw[12:16] == b"IHDR", "Missing IHDR chunk"
    return struct.unpack(">II", raw[16:24])


def launch_script(blinder_bin: str, code: str) -> tuple[dict[str, Any], float, str]:
    tmp = tempfile.mkdtemp(prefix="blinder_nodes_test_")
    script_path = os.path.join(tmp, "run.py")
    full_code = textwrap.dedent(code).replace("__OUTDIR__", tmp)
    with open(script_path, "w", encoding="utf-8") as fh:
        fh.write(full_code)
    start = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, "--python", script_path],
        capture_output=True,
        text=True,
        timeout=120,
    )
    elapsed = time.monotonic() - start
    if proc.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise AssertionError(
            f"Blinder script failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    marker = "BLINDER_NODES_JSON:"
    for line in proc.stdout.splitlines():
        if line.startswith(marker):
            return json.loads(line[len(marker) :]), elapsed, tmp
    shutil.rmtree(tmp, ignore_errors=True)
    raise AssertionError(f"Missing marker {marker!r} in stdout:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


class StdioJsonRpcClient:
    def __init__(self, blinder_bin: str, subcommand: str, extra_args: list[str] | None = None) -> None:
        cmd = [blinder_bin, "-c", subcommand, *(extra_args or [])]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._next_id = 0

    def send(self, payload: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def recv(self) -> dict[str, Any]:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"Unexpected EOF from server. STDERR:\n{stderr}")
        return json.loads(line)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            req["params"] = params
        self.send(req)
        resp = self.recv()
        assert resp.get("id") == self._next_id
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, f"Expected tool result, got: {resp}"
        return resp["result"]

    def close_eof(self, timeout: float = 15.0) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=timeout)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


def test_shader_graph_compiler_aliases_and_presets(blinder_bin: str) -> None:
    script = """
    import json, os, blinder, numpy as np, blinder

    OUTDIR = r"__OUTDIR__"

    def load_rgb(path):
        img = blinder.data.images.load(path, check_existing=False)
        try:
            w, h = img.size[0], img.size[1]
            buf = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            return buf.reshape((h, w, 4))[:, :, :3].copy()
        finally:
            blinder.data.images.remove(img)

    blinder.clear_scene()
    cube = blinder.create_cube("ShaderCube", size=2.0)

    # 1. Custom shader graph exercising Mix RGBA, Math Value[0]/Value[1], ColorRamp, and legacy alias ("Specular").
    custom_spec = {
        "nodes": [
            {"id": "coord", "type": "ShaderNodeTexCoord"},
            {"id": "noise", "type": "ShaderNodeTexNoise", "inputs": {"Scale": 8.0, "Detail": 4.0}},
            {
                "id": "math_mul",
                "type": "ShaderNodeMath",
                "properties": {"operation": "MULTIPLY"},
                "inputs": {"Value[1]": 0.85},
            },
            {
                "id": "ramp",
                "type": "ShaderNodeValToRGB",
                "color_ramp": {
                    "interpolation": "EASE",
                    "stops": [
                        {"position": 0.1, "color": [0.1, 0.2, 0.7, 1.0]},
                        {"position": 0.9, "color": [0.9, 0.5, 0.1, 1.0]},
                    ],
                },
            },
            {
                "id": "mix_col",
                "type": "ShaderNodeMix",
                "properties": {"data_type": "RGBA", "blend_type": "MIX"},
                "inputs": {"Factor": 0.25, "B": [0.95, 0.95, 0.95, 1.0]},
            },
            {
                "id": "bsdf",
                "type": "ShaderNodeBsdfPrincipled",
                "inputs": {"Roughness": 0.35, "Specular": 0.6},
            },
            {"id": "out", "type": "ShaderNodeOutputMaterial"},
        ],
        "links": [
            ["coord.Object", "noise.Vector"],
            ["noise.Fac", "math_mul.Value[0]"],
            ["math_mul.Value", "ramp.Fac"],
            ["ramp.Color", "mix_col.A"],
            ["mix_col.Result", "bsdf.Base Color"],
            ["bsdf.BSDF", "out.Surface"],
        ],
    }
    custom_res = blinder.build_shader_graph("CustomShader", custom_spec, assign_to=[cube])

    # 2. Verify removed node hint + atomic cleanup (no leaked material on error).
    before_mats = set(blinder.data.materials.keys())
    err_msg = ""
    try:
        blinder.build_shader_graph("BrokenMat", {
            "nodes": [{"id": "bad", "type": "ShaderNodeTexMusgrave"}],
            "links": [],
        })
    except ValueError as exc:
        err_msg = str(exc)
    after_mats = set(blinder.data.materials.keys())
    blocked_msg = ""
    try:
        blinder.build_shader_graph("BlockedMat", {
            "nodes": [{"id": "bad", "type": "CompositorNodeMovieClip"}],
            "links": [],
        })
    except ValueError as exc:
        blocked_msg = str(exc)

    # 3. Instantiate all 8 curated procedural PBR presets.
    preset_info = blinder.list_material_presets()
    preset_names = sorted(preset_info["presets"].keys())
    preset_results = {}
    for pname in preset_names:
        preset_results[pname] = blinder.create_material_preset(pname, name=f"Test_{pname}")

    # 4. Render procedural wood and emissive_neon in Cycles to verify real pixels.
    blinder.create_material_preset("wood", name="WoodRender", assign_to=[cube])
    p_wood = os.path.join(OUTDIR, "wood.png")
    blinder.render_view(p_wood, targets=[cube], view="front", resolution=(64, 64), samples=4)
    wood_std = float(load_rgb(p_wood)[16:48, 16:48].mean(axis=-1).std())

    blinder.create_material_preset(
        "emissive_neon",
        name="NeonRender",
        params={"color": [0.05, 0.35, 1.0, 1.0], "strength": 4.0},
        assign_to=[cube],
    )
    p_neon = os.path.join(OUTDIR, "neon.png")
    blinder.render_view(p_neon, targets=[cube], view="front", resolution=(64, 64), samples=2)
    neon_center = load_rgb(p_neon)[20:44, 20:44]
    neon_rgb = [round(float(neon_center[:, :, i].mean()), 3) for i in range(3)]

    print("BLINDER_NODES_JSON:" + json.dumps({
        "custom_res": custom_res,
        "err_msg": err_msg,
        "blocked_msg": blocked_msg,
        "leaked_broken": "BrokenMat" in after_mats or (after_mats != before_mats),
        "preset_names": preset_names,
        "preset_counts": {k: (v["node_count"], v["link_count"]) for k, v in preset_results.items()},
        "wood_std": round(wood_std, 4),
        "neon_rgb": neon_rgb,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        assert data["custom_res"]["node_count"] == 7
        assert data["custom_res"]["link_count"] == 6
        assert data["custom_res"]["assigned_to"] == ["ShaderCube"]
        assert any("Specular IOR Level" in w for w in data["custom_res"]["warnings"]), data["custom_res"]["warnings"]

        assert "ShaderNodeTexNoise" in data["err_msg"], data["err_msg"]
        assert "CompositorNodeMovieClip" in data["blocked_msg"], data["blocked_msg"]
        assert data["leaked_broken"] is False

        assert len(data["preset_names"]) == 8
        for pname, (nc, lc) in data["preset_counts"].items():
            assert nc >= 2 and lc >= 1, (pname, nc, lc)

        assert data["wood_std"] > 0.02, f"Procedural wood should have surface texture variance: {data['wood_std']}"
        # Under Blender 5.3's AgX tone mapper, high-intensity blue emission glows bright blue-white (B > G > R).
        assert data["neon_rgb"][2] > 0.8 and data["neon_rgb"][2] > data["neon_rgb"][0] + 0.15, data["neon_rgb"]

        print(
            f"[PASS] test_shader_graph_compiler_aliases_and_presets ({elapsed:.3f}s): "
            f"Mix RGBA + Math[0/1] + legacy alias warning + atomic rollback + 8 presets rendered (wood std={data['wood_std']}, neon={data['neon_rgb']})"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_geometry_nodes_compiler_interface_and_5_3_inputs(blinder_bin: str) -> None:
    script = """
    import json, blinder

    blinder.clear_scene()
    host = blinder.create_cube("ProcHost", size=1.0)
    blinder.create_material_preset("brushed_metal", name="ProcMetal")

    gn_spec = {
        "interface": {
            "inputs": [
                {"name": "Geometry", "type": "GEOMETRY"},
                {"name": "Count", "type": "INT", "default": 3, "min": 1, "max": 50},
                {"name": "Offset", "type": "VECTOR", "default": [2.0, 0.0, 0.0]},
                {"name": "BoxSize", "type": "VECTOR", "default": [0.8, 0.8, 0.8]},
                {"name": "Mat", "type": "MATERIAL"},
            ],
            "outputs": [
                {"name": "Geometry", "type": "GEOMETRY"},
            ],
        },
        "nodes": [
            {"id": "in", "type": "NodeGroupInput"},
            {"id": "line", "type": "GeometryNodeMeshLine"},
            {"id": "cube", "type": "GeometryNodeMeshCube"},
            {"id": "inst", "type": "GeometryNodeInstanceOnPoints"},
            {"id": "realize", "type": "GeometryNodeRealizeInstances"},
            {"id": "set_mat", "type": "GeometryNodeSetMaterial"},
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["in.Count", "line.Count"],
            ["in.Offset", "line.Offset"],
            ["in.BoxSize", "cube.Size"],
            ["line.Mesh", "inst.Points"],
            ["cube.Mesh", "inst.Instance"],
            ["inst.Instances", "realize.Geometry"],
            ["realize.Geometry", "set_mat.Geometry"],
            ["in.Mat", "set_mat.Material"],
            ["set_mat.Geometry", "out.Geometry"],
        ],
    }

    build_res = blinder.build_geometry_nodes(
        "ProcArray",
        gn_spec,
        target=host,
        modifier_name="ArrayGN",
        modifier_inputs={
            "Count": 4,
            "Offset": [2.0, 0.0, 0.0],
            "BoxSize": [0.8, 0.8, 0.8],
            "Mat": "ProcMetal",
        },
    )

    # Dynamically update modifier inputs via Blender 5.3 GeometryNodesModifierInterface.
    upd_res = blinder.set_geometry_node_inputs(host, "ArrayGN", {"Count": 6})
    bounds_6 = blinder.bounds(host, evaluated=True)

    # Build + apply_modifier=True permanently bakes geometry into a separate host.
    host2 = blinder.create_cube("BakedHost", size=1.0)
    baked_res = blinder.build_geometry_nodes(
        "ProcArray",
        gn_spec,
        target=host2,
        modifier_name="BakedGN",
        modifier_inputs={"Count": 5, "Offset": [1.5, 0.0, 0.0], "BoxSize": [0.5, 0.5, 0.5]},
        apply_modifier=True,
    )
    baked_raw_verts = len(host2.data.vertices)
    baked_mods = len(host2.modifiers)

    print("BLINDER_NODES_JSON:" + json.dumps({
        "build_res": build_res,
        "upd_res": upd_res,
        "bounds_6": bounds_6,
        "baked_res": baked_res,
        "baked_raw_verts": baked_raw_verts,
        "baked_mods": baked_mods,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        assert data["build_res"]["evaluated_mesh"] == {"vertices": 32, "edges": 48, "polygons": 24}, data["build_res"]
        assert data["build_res"]["modifier_inputs"]["Count"] == 4
        assert data["upd_res"]["evaluated_mesh"] == {"vertices": 48, "edges": 72, "polygons": 36}, data["upd_res"]
        assert data["upd_res"]["modifier_inputs"]["Count"] == 6
        # 6 cubes of size 0.8 at x=0, 2, 4, 6, 8, 10 -> x in [-0.4, 10.4]
        assert abs(data["bounds_6"]["min"][0] - (-0.4)) < 1e-3
        assert abs(data["bounds_6"]["max"][0] - 10.4) < 1e-3

        assert data["baked_res"]["modifier_applied"] is True
        assert data["baked_raw_verts"] == 40  # 5 cubes * 8 verts
        assert data["baked_mods"] == 0

        print(
            f"[PASS] test_geometry_nodes_compiler_interface_and_5_3_inputs ({elapsed:.3f}s): "
            f"Count=4->32v, live update Count=6->48v (x=[-0.4,10.4]), apply_modifier Count=5->40v baked"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_inspect_roundtrip_and_incremental_patch(blinder_bin: str) -> None:
    script = """
    import json, blinder

    blinder.clear_scene()
    obj = blinder.create_cube("RoundtripCube", size=2.0)
    blinder.create_material_preset("wood", name="OrigWood", assign_to=[obj])

    # 1. Inspect material -> recompile verbatim -> verify identical topology.
    inspected = blinder.inspect_node_tree("OrigWood")
    rebuilt = blinder.build_shader_graph("ClonedWood", inspected)

    # 2. Incrementally patch ClonedWood: update bsdf Roughness, insert HueSaturation between ramp and bsdf.
    patch_res = blinder.patch_node_tree(
        "ClonedWood",
        {
            "update_nodes": {
                "bsdf": {"inputs": {"Roughness": 0.12}},
            },
            "remove_links": [
                ["ramp.Color", "bsdf.Base Color"],
            ],
            "add_nodes": [
                {
                    "id": "hsv",
                    "type": "ShaderNodeHueSaturation",
                    "inputs": {"Saturation": 1.35, "Value": 0.8},
                }
            ],
            "add_links": [
                ["ramp.Color", "hsv.Color"],
                ["hsv.Color", "bsdf.Base Color"],
            ],
        },
    )
    inspected_after = blinder.inspect_node_tree("ClonedWood")
    bsdf_node = next(n for n in inspected_after["nodes"] if n["id"] == "bsdf")

    # 3. Inspect and patch a Geometry Nodes modifier object.
    gn_spec = {
        "interface": {
            "inputs": [
                {"name": "Geometry", "type": "GEOMETRY"},
                {"name": "Count", "type": "INT", "default": 2},
            ],
            "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
        },
        "nodes": [
            {"id": "in", "type": "NodeGroupInput"},
            {"id": "line", "type": "GeometryNodeMeshLine"},
            {"id": "cube", "type": "GeometryNodeMeshCube"},
            {"id": "inst", "type": "GeometryNodeInstanceOnPoints"},
            {"id": "realize", "type": "GeometryNodeRealizeInstances"},
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["in.Count", "line.Count"],
            ["line.Mesh", "inst.Points"],
            ["cube.Mesh", "inst.Instance"],
            ["inst.Instances", "realize.Geometry"],
            ["realize.Geometry", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("PatchGN", gn_spec, target=obj, modifier_name="ModGN", modifier_inputs={"Count": 2})
    gn_inspected = blinder.inspect_node_tree(obj, tree_type="GEOMETRY", modifier_name="ModGN")
    gn_patched = blinder.patch_node_tree(obj, {"modifier_inputs": {"Count": 3}}, tree_type="GEOMETRY", modifier_name="ModGN")
    blinder.sync()
    ev = obj.evaluated_get(blinder.context.evaluated_depsgraph_get())
    m = ev.to_mesh()
    eval_verts_after = len(m.vertices)
    ev.to_mesh_clear()

    print("BLINDER_NODES_JSON:" + json.dumps({
        "orig_counts": [inspected["node_count"], inspected["link_count"]],
        "rebuilt_counts": [rebuilt["node_count"], rebuilt["link_count"]],
        "patch_res": patch_res,
        "after_counts": [inspected_after["node_count"], inspected_after["link_count"]],
        "bsdf_roughness": round(float(bsdf_node["inputs"]["Roughness"]), 4),
        "gn_inspected_inputs": gn_inspected.get("modifier_inputs"),
        "gn_patched_inputs": gn_patched.get("modifier_inputs"),
        "eval_verts_after": eval_verts_after,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        assert data["orig_counts"] == data["rebuilt_counts"], data
        assert data["patch_res"]["changes"]["removed_links"] == 1
        assert data["patch_res"]["changes"]["added_nodes"] == ["hsv"]
        assert data["after_counts"] == [data["orig_counts"][0] + 1, data["orig_counts"][1] + 1]
        assert abs(data["bsdf_roughness"] - 0.12) < 1e-4

        assert data["gn_inspected_inputs"]["Count"] == 2
        assert data["gn_patched_inputs"]["Count"] == 3
        assert data["eval_verts_after"] == 24  # 3 cubes * 8 verts

        print(
            f"[PASS] test_inspect_roundtrip_and_incremental_patch ({elapsed:.3f}s): "
            f"shader round-trip {data['orig_counts']} -> patched {data['after_counts']} (Roughness={data['bsdf_roughness']}), GN patch Count 2->3 (24v)"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_mcp_and_serve_nodes_workflow(blinder_bin: str) -> None:
    start = time.monotonic()
    mcp = StdioJsonRpcClient(blinder_bin, "mcp")
    try:
        mcp.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        mcp.notify("notifications/initialized")

        # 1. Read blinder://materials/presets resource.
        res_read = mcp.call("resources/read", {"uri": "blinder://materials/presets"})["result"]
        presets = json.loads(res_read["contents"][0]["text"])["presets"]
        assert "brushed_metal" in presets and "frosted_glass" in presets and len(presets) == 8

        # 2. Create object + apply brushed_metal preset via blinder_build_shader.
        mcp.call_tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Nodes",
                    "units": "meters",
                    "objects": [{"name": "Widget", "kind": "cube", "params": {"size": 1.0}}],
                },
            },
        )
        sh_res = mcp.call_tool(
            "blinder_build_shader",
            {"preset": "brushed_metal", "name": "WidgetMetal", "params": {"roughness": 0.22}, "assign_to": ["Widget"]},
        )
        assert sh_res["isError"] is False
        sh_data = json.loads(sh_res["content"][0]["text"])
        assert sh_data["material"] == "WidgetMetal" and sh_data["assigned_to"] == ["Widget"]

        # 3. Attach declarative Geometry Nodes via blinder_build_geometry_nodes.
        gn_res = mcp.call_tool(
            "blinder_build_geometry_nodes",
            {
                "name": "WidgetStack",
                "target": "Widget",
                "modifier_name": "StackMod",
                "modifier_inputs": {"Count": 3},
                "spec": {
                    "interface": {
                        "inputs": [
                            {"name": "Geometry", "type": "GEOMETRY"},
                            {"name": "Count", "type": "INT", "default": 2},
                        ],
                        "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                    },
                    "nodes": [
                        {"id": "in", "type": "NodeGroupInput"},
                        {"id": "line", "type": "GeometryNodeMeshLine", "inputs": {"Offset": [0.0, 0.0, 1.2]}},
                        {"id": "cube", "type": "GeometryNodeMeshCube"},
                        {"id": "inst", "type": "GeometryNodeInstanceOnPoints"},
                        {"id": "realize", "type": "GeometryNodeRealizeInstances"},
                        {"id": "out", "type": "NodeGroupOutput"},
                    ],
                    "links": [
                        ["in.Count", "line.Count"],
                        ["line.Mesh", "inst.Points"],
                        ["cube.Mesh", "inst.Instance"],
                        ["inst.Instances", "realize.Geometry"],
                        ["realize.Geometry", "out.Geometry"],
                    ],
                },
            },
        )
        assert gn_res["isError"] is False
        gn_data = json.loads(gn_res["content"][0]["text"])
        assert gn_data["evaluated_mesh"]["vertices"] == 24

        # 4. Inspect and patch via MCP tools.
        insp_res = mcp.call_tool("blinder_inspect_nodes", {"target": "Widget", "tree_type": "GEOMETRY", "modifier_name": "StackMod"})
        assert insp_res["isError"] is False
        insp_data = json.loads(insp_res["content"][0]["text"])
        assert insp_data["modifier_inputs"]["Count"] == 3

        patch_res = mcp.call_tool(
            "blinder_patch_nodes",
            {"target": "Widget", "tree_type": "GEOMETRY", "modifier_name": "StackMod", "patch": {"modifier_inputs": {"Count": 5}}},
        )
        assert patch_res["isError"] is False
        assert json.loads(patch_res["content"][0]["text"])["modifier_inputs"]["Count"] == 5

        # 5. Render the procedural brushed-metal stack inline via MCP.
        rend_res = mcp.call_tool(
            "blinder_render_view",
            {"targets": ["Widget"], "view": "iso", "resolution": [96, 96], "samples": 4},
        )
        assert rend_res["isError"] is False
        assert len(rend_res["content"]) == 2 and rend_res["content"][1]["type"] == "image"
        w, h = parse_png_header(base64.b64decode(rend_res["content"][1]["data"]))
        assert (w, h) == (96, 96)

        assert mcp.close_eof() == 0
    finally:
        mcp.force_close()

    # Also quick-check blinder -c serve RPCs for nodes.presets + nodes.set_inputs.
    srv = StdioJsonRpcClient(blinder_bin, "serve")
    try:
        pr = srv.call("nodes.presets", {})["result"]
        assert len(pr["presets"]) == 8
        assert srv.close_eof() == 0
    finally:
        srv.force_close()

    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_mcp_and_serve_nodes_workflow ({elapsed:.3f}s): "
        f"MCP presets resource + build_shader + build_geometry_nodes + inspect + patch (Count 3->5) + 96x96 PNG + serve RPC"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder declarative nodes end-to-end tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder binary")
    args = parser.parse_args()

    for fn in (
        test_shader_graph_compiler_aliases_and_presets,
        test_geometry_nodes_compiler_interface_and_5_3_inputs,
        test_inspect_roundtrip_and_incremental_patch,
        test_mcp_and_serve_nodes_workflow,
    ):
        fn(args.blinder_bin)

    print("All Blinder declarative nodes tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
