#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Geometry-nodes workflow: empty-mesh kind, evaluated counts, modifier order, UVs, shared groups.

Usage:
    python3 tests/blinder/gn_workflow_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "180"],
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

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        payload = json.loads(res["content"][0]["text"])
        assert res["isError"] is False, payload
        return payload

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10)


_INTERFACE = {
    "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
    "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
}


def _shared_user(name: str, *, modifier: dict[str, Any] | None = None) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "name": name,
        "kind": "geometry_nodes",
        "geometry_nodes": [
            {
                "name": f"{name}_GN",
                "spec": {
                    "interface": _INTERFACE,
                    "nodes": [
                        {"id": "g", "type": "GeometryNodeGroup", "node_group": "SharedCube"},
                        {"id": "out", "type": "NodeGroupOutput"},
                    ],
                    "links": [["g.Geometry", "out.Geometry"]],
                },
            }
        ],
    }
    if modifier is not None:
        obj["modifiers"] = [modifier]
    return obj


def _by_name(summary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["name"]: entry for entry in summary["objects"]}


def test_gn_workflow(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_gn_workflow_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "gn-workflow", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        spec = {
            "schema_version": "1.0",
            "name": "GnWorkflow",
            "materials": {"Ceramic": {"preset": "ceramic"}},
            "node_groups": {
                "SharedCube": {
                    "interface": _INTERFACE,
                    "nodes": [
                        {"id": "cube", "type": "GeometryNodeMeshCube", "inputs": {"Size": [1.0, 1.0, 1.0]}},
                        {"id": "out", "type": "NodeGroupOutput"},
                    ],
                    "links": [["cube.Mesh", "out.Geometry"]],
                }
            },
            "objects": [
                _shared_user("SharedA"),
                _shared_user("SharedB"),
                _shared_user(
                    "BeforeSub",
                    modifier={"name": "Sub", "type": "SUBSURF", "params": {"levels": 1, "render_levels": 1}},
                ),
                _shared_user(
                    "AfterSub",
                    modifier={
                        "name": "Sub",
                        "type": "SUBSURF",
                        "params": {"levels": 1, "render_levels": 1},
                        "after_geometry_nodes": True,
                    },
                ),
                {
                    "name": "UvBox",
                    "kind": "geometry_nodes",
                    "material": "Ceramic",
                    "uv_project": "smart",
                    "geometry_nodes": [
                        {
                            "name": "UvBox_GN",
                            "spec": {
                                "interface": _INTERFACE,
                                "nodes": [
                                    {
                                        "id": "cube",
                                        "type": "GeometryNodeMeshCube",
                                        "inputs": {"Size": [1.0, 1.0, 1.0]},
                                    },
                                    {
                                        "id": "mat",
                                        "type": "GeometryNodeSetMaterial",
                                        "inputs": {"Material": "Ceramic"},
                                    },
                                    {"id": "out", "type": "NodeGroupOutput"},
                                ],
                                "links": [
                                    ["cube.Mesh", "mat.Geometry"],
                                    ["mat.Geometry", "out.Geometry"],
                                ],
                            },
                        }
                    ],
                },
                _shared_user("SharpBox"),
            ],
        }
        compiled = client.tool("blinder_compile_scene", {"spec": spec})
        assert set(compiled["objects_created"]) == {
            "SharedA",
            "SharedB",
            "BeforeSub",
            "AfterSub",
            "UvBox",
            "SharpBox",
        }, compiled

        summary = client.tool("blinder_scene_summary")
        objects = _by_name(summary)
        assert "BlinderUVProjector" not in objects, objects
        for name in ("SharedA", "SharedB", "BeforeSub", "AfterSub", "UvBox", "SharpBox"):
            assert objects[name]["vertices"] == 0, objects[name]
            assert objects[name]["polygons"] == 0, objects[name]
        for name in ("SharedA", "SharedB", "BeforeSub", "SharpBox", "UvBox"):
            assert objects[name]["evaluated_vertices"] == 8, objects[name]
            assert objects[name]["evaluated_polygons"] == 6, objects[name]
        # Subdivision before geometry nodes subdivides the empty mesh, then the
        # node group replaces it. Subdivision after the node group densifies the cube.
        assert objects["BeforeSub"]["evaluated_vertices"] == 8, objects["BeforeSub"]
        assert objects["AfterSub"]["evaluated_vertices"] > 8, objects["AfterSub"]
        assert objects["AfterSub"]["evaluated_polygons"] > 6, objects["AfterSub"]

        qa = client.tool("blinder_qa_validate", {"preset": "web_gltf", "targets": ["UvBox"]})
        assert not any(finding["code"] == "missing_uvs" for finding in qa["findings"]), qa["findings"]

        uv_probe = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "obj = blinder.data.objects['UvBox']\n"
                    "depsgraph = blinder.context.evaluated_depsgraph_get()\n"
                    "mesh = obj.evaluated_get(depsgraph).to_mesh()\n"
                    "result = len(mesh.uv_layers)\n"
                    "obj.evaluated_get(depsgraph).to_mesh_clear()\n"
                )
            },
        )
        assert uv_probe["ok"] is True and uv_probe["result"] >= 1, uv_probe

        ir_path = os.path.join(tmp, "gn_workflow.blinder.json")
        client.tool("blinder_save_scene", {"filepath": ir_path})
        with open(ir_path, encoding="utf-8") as fh:
            saved_ir = json.load(fh)
        assert "SharedCube" in saved_ir["node_groups"], saved_ir.keys()
        for obj_name in ("SharedA", "SharedB", "SharpBox"):
            saved_obj = next(obj for obj in saved_ir["objects"] if obj["name"] == obj_name)
            node_types = [node["type"] for node in saved_obj["geometry_nodes"][0]["spec"]["nodes"]]
            assert "GeometryNodeGroup" in node_types, saved_obj
            assert "GeometryNodeMeshCube" not in node_types, saved_obj
        after = next(obj for obj in saved_ir["objects"] if obj["name"] == "AfterSub")
        assert after["modifiers"][0].get("after_geometry_nodes") is True, after["modifiers"]
        client.tool("blinder_load_scene", {"filepath": ir_path})
        reloaded = _by_name(client.tool("blinder_scene_summary"))
        assert reloaded["SharedA"]["evaluated_vertices"] == 8, reloaded["SharedA"]
        assert reloaded["SharedB"]["evaluated_vertices"] == 8, reloaded["SharedB"]
        assert reloaded["AfterSub"]["evaluated_vertices"] > 8, reloaded["AfterSub"]
        assert reloaded["UvBox"]["vertices"] == 0, reloaded["UvBox"]

        shaded = client.tool(
            "blinder_set_normals",
            {"name": "SharpBox", "mode": "angle", "angle_deg": 30},
        )
        assert shaded["vertices"] == 8, shaded
        assert shaded["polygons"] == 6, shaded
        assert shaded["sharp_edges"] == 12, shaded
        assert shaded.get("evaluated") is True, shaded

        print("[PASS] test_gn_workflow: empty mesh, evaluated counts, modifier order, UVs, shared groups")
    finally:
        client.close()
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_gn_workflow(args.blinder)


if __name__ == "__main__":
    main()
