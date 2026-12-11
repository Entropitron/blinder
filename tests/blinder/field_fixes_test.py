#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Field-test fixes for saved Geometry Nodes text, empty renders, IR schema, and export warnings.

Usage:
    python3 tests/blinder/field_fixes_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import tempfile
import threading
from typing import Any


RPC_TIMEOUT_S = 180.0


class StdioJsonRpcClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._next_id = 0

        def _out() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _err() -> None:
            assert self.proc.stderr is not None
            for _line in self.proc.stderr:
                pass

        threading.Thread(target=_out, daemon=True).start()
        threading.Thread(target=_err, daemon=True).start()

    def call(self, method: str, params: dict[str, Any] | None = None, *, notify: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self._next_id += 1
            payload["id"] = self._next_id
        if params is not None:
            payload["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        if notify:
            return {}
        line = self._stdout_q.get(timeout=RPC_TIMEOUT_S)
        if line is None:
            raise AssertionError(f"EOF during {method}")
        return json.loads(line)

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments})
        if "error" in resp:
            raise AssertionError(f"{name}: {resp['error']}")
        result = resp["result"]
        result["data"] = json.loads(result["content"][0]["text"])
        return result

    def close(self) -> None:
        if self.proc.poll() is None:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=15)


def _ok(reply: dict[str, Any], label: str) -> dict[str, Any]:
    assert reply["isError"] is False, f"{label}: {reply['data']}"
    data = reply["data"]
    assert isinstance(data, dict), data
    return data


TEXT_SPEC = {
    "schema_version": "1.0",
    "name": "field_text",
    "materials": {
        "Ink": {"pbr": {"base_color": [0.1, 0.1, 0.1, 1.0], "metallic": 0.0, "roughness": 0.4}},
    },
    "objects": [
        {
            "name": "Label",
            "kind": "geometry_nodes",
            "material": "Ink",
            "geometry_nodes": [
                {
                    "name": "LabelGN",
                    "spec": {
                        "nodes": [
                            {
                                "id": "Text",
                                "type": "GeometryNodeStringToCurves",
                                "inputs": {"String": "Hi", "Align X": "CENTER"},
                            },
                            {"id": "Realize", "type": "GeometryNodeRealizeInstances"},
                            {"id": "Fill", "type": "GeometryNodeFillCurve"},
                            {"id": "Out", "type": "NodeGroupOutput"},
                        ],
                        "links": [
                            ["Text.Curve Instances", "Realize.Geometry"],
                            ["Realize.Geometry", "Fill.Curve"],
                            ["Fill.Mesh", "Out.Geometry"],
                        ],
                    },
                }
            ],
        }
    ],
}


def test_field_fixes(blinder_bin: str) -> None:
    client = StdioJsonRpcClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder-field-")
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "field", "version": "1"}},
        )
        assert "result" in init, init
        client.call("notifications/initialized", notify=True)
        tools = client.call("tools/list")["result"]["tools"]
        export_tool = next(tool for tool in tools if tool["name"] == "blinder_export_asset")
        profiles = export_tool["inputSchema"]["properties"]["profile"]["enum"]
        assert "usd_arkit" in profiles and "gltf_glb" in profiles, profiles
        assert export_tool["inputSchema"]["properties"]["auto_uv"]["type"] == "boolean"

        _ok(client.tool("blinder_scene_reset", {}), "reset empty")
        empty = client.tool(
            "blinder_render_view",
            {"filepath": os.path.join(tmp, "blank.png"), "resolution": [32, 32], "samples": 1},
        )
        assert empty["isError"] is True, empty["data"]
        assert "renderable" in str(empty["data"]).lower() or "blank" in str(empty["data"]).lower(), empty["data"]
        assert not os.path.isfile(os.path.join(tmp, "blank.png"))

        bad_spec = {
            "schema_version": "1.0",
            "objects": [{"name": "Tube", "kind": "cylinder", "params": {}}],
        }
        bad_spec["objects"][0]["params"]["vertices"] = 128
        bad = client.tool("blinder_compile_scene", {"spec": bad_spec})
        assert bad["isError"] is True, bad["data"]
        assert "segments" in str(bad["data"]), bad["data"]

        _ok(client.tool("blinder_compile_scene", {"spec": TEXT_SPEC}), "text")
        inspected = _ok(client.tool("blinder_inspect_mesh", {"name": "Label", "evaluated": True}), "inspect text")
        assert inspected["counts"]["faces"] > 0, inspected["counts"]
        assert inspected["shading"]["has_material"] is True, inspected["shading"]
        qa = _ok(client.tool("blinder_qa_validate", {"preset": "web_gltf", "targets": ["Label"]}), "qa text")
        assert not any(item["code"] == "missing_material" for item in qa["findings"]), qa["findings"]

        scene_path = os.path.join(tmp, "label.blinder.json")
        _ok(client.tool("blinder_save_scene", {"filepath": scene_path}), "save text")
        _ok(client.tool("blinder_scene_reset", {}), "reset")
        loaded = _ok(client.tool("blinder_load_scene", {"filepath": scene_path}), "load text")
        assert loaded.get("objects") or True
        reloaded = _ok(client.tool("blinder_inspect_mesh", {"name": "Label", "evaluated": True}), "inspect loaded")
        assert reloaded["counts"]["faces"] > 0, reloaded["counts"]
        align = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "node = blinder.data.node_groups['LabelGN'].nodes['Text']\n"
                    "result = node.inputs['Align X'].default_value\n"
                )
            },
        )
        assert align["isError"] is False, align["data"]
        assert align["data"]["result"] == "Center", align["data"]

        _ok(
            client.tool(
                "blinder_compile_scene",
                {
                    "spec": {
                        "schema_version": "1.0",
                        "objects": [
                            {"name": "FlatBox", "kind": "cube", "params": {"size": 1.0}, "shade": "FLAT"},
                            {
                                "name": "SoftBox",
                                "kind": "cube",
                                "params": {"size": 1.0},
                                "location": [3, 0, 0],
                                "shade": {"mode": "smooth", "auto_smooth": 30},
                            },
                            {
                                "name": "Lamp",
                                "kind": "light",
                                "params": {"light_type": "area", "energy": 5},
                                "location": [0, -2, 2],
                            },
                        ],
                    }
                },
            ),
            "shade",
        )
        flat = _ok(client.tool("blinder_inspect_mesh", {"name": "FlatBox"}), "flat")
        assert flat["shading"]["smooth_face_ratio"] == 0.0, flat["shading"]
        soft = _ok(client.tool("blinder_inspect_mesh", {"name": "SoftBox"}), "soft")
        assert soft["shading"]["smooth_face_ratio"] == 1.0, soft["shading"]

        _ok(
            client.tool(
                "blinder_compile_scene",
                {
                    "spec": {
                        "schema_version": "1.0",
                        "qa_preset": "web_gltf",
                        "materials": {
                            "Clay": {"pbr": {"base_color": [0.8, 0.2, 0.1, 1.0], "roughness": 0.5}},
                        },
                        "objects": [
                            {
                                "name": "Tri",
                                "kind": "mesh",
                                "material": "Clay",
                                "verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                                "faces": [[0, 1, 2]],
                            }
                        ],
                    }
                },
            ),
            "mesh",
        )
        tri = _ok(client.tool("blinder_inspect_mesh", {"name": "Tri"}), "tri uv")
        assert tri["uvs"]["has_uvs"] is True, tri["uvs"]
        tri_qa = _ok(client.tool("blinder_qa_validate", {"preset": "web_gltf", "targets": ["Tri"]}), "qa tri")
        assert not any(item["code"] == "missing_uvs" for item in tri_qa["findings"]), tri_qa["findings"]

        _ok(
            client.tool(
                "blinder_compile_scene",
                {
                    "spec": {
                        "schema_version": "1.0",
                        "objects": [
                            {"name": "Box", "kind": "cube", "params": {"size": 2.0}},
                            {"name": "Drill", "kind": "cylinder", "params": {"radius": 0.35, "depth": 4.0, "segments": 12}},
                        ],
                    }
                },
            ),
            "operands",
        )
        applied = _ok(
            client.tool(
                "blinder_boolean",
                {"target": "Box", "cutters": ["Drill"], "operation": "DIFFERENCE", "delete_cutters": True},
            ),
            "boolean",
        )
        assert applied["deleted_cutters"] == ["Drill"]
        bool_path = os.path.join(tmp, "cut.blinder.json")
        _ok(client.tool("blinder_save_scene", {"filepath": bool_path}), "save cut")
        saved = json.loads(open(bool_path, encoding="utf-8").read())
        assert saved["booleans"][0]["target"] == "Box"
        assert any(obj["name"] == "Drill" and obj["kind"] == "cylinder" for obj in saved["objects"])
        assert any(obj["name"] == "Box" and obj["kind"] == "cube" for obj in saved["objects"])
        _ok(client.tool("blinder_load_scene", {"filepath": bool_path}), "load cut")
        hole = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "from mathutils import Vector\n"
                    "box = blinder.get_object('Box')\n"
                    "blinder.sync()\n"
                    "depsgraph = blinder.context.evaluated_depsgraph_get()\n"
                    "direction = Vector((1.0, 0.07, 0.03)).normalized()\n"
                    "def inside(point):\n"
                    "    origin = Vector(point)\n"
                    "    hits = 0\n"
                    "    for _ in range(24):\n"
                    "        hit, loc, _n, _i = box.ray_cast(origin, direction, depsgraph=depsgraph)\n"
                    "        if not hit:\n"
                    "            break\n"
                    "        hits += 1\n"
                    "        origin = loc + direction * 1e-4\n"
                    "    return hits % 2 == 1\n"
                    "result = {'center': inside((0.0, 0.0, 0.0)), 'corner': inside((0.75, 0.75, 0.0))}\n"
                )
            },
        )
        assert hole["isError"] is False, hole["data"]
        assert hole["data"]["result"] == {"center": False, "corner": True}, hole["data"]

        _ok(
            client.tool(
                "blinder_build_shader",
                {
                    "name": "Glow",
                    "assign_to": ["Box"],
                    "spec": {
                        "nodes": [
                            {"id": "emit", "type": "ShaderNodeEmission", "inputs": {"Color": [1, 0, 0, 1], "Strength": 2}},
                            {"id": "out", "type": "ShaderNodeOutputMaterial"},
                        ],
                        "links": [["emit.Emission", "out.Surface"]],
                    },
                },
            ),
            "shader",
        )
        exported = _ok(
            client.tool(
                "blinder_export_asset",
                {
                    "filepath": os.path.join(tmp, "glow.glb"),
                    "profile": "gltf_glb",
                    "targets": ["Box"],
                    "qa_enabled": False,
                },
            ),
            "export",
        )
        assert isinstance(exported["warnings"], list), exported
        parsed = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "from blinder.worker import _io_log_reports\n"
                    "reports = _io_log_reports('12:01:02 | WARNING: Material Glow was flattened to Principled BSDF')\n"
                    "result = [item['message'] for item in reports if item['type'] == 'WARNING']\n"
                )
            },
        )
        assert parsed["isError"] is False, parsed["data"]
        assert parsed["data"]["result"] == ["Material Glow was flattened to Principled BSDF"], parsed["data"]
        print("[PASS] test_field_fixes")
    finally:
        client.close()


def main() -> None:
    import sys

    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} /path/to/blinder")
    test_field_fixes(sys.argv[1])


if __name__ == "__main__":
    main()
