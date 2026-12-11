#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Curve geometry nodes and curve-mapping socket config.

Usage:
    python3 tests/blinder/curves_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import subprocess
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


def test_curves(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "curves", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        made = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "for obj in list(blinder.data.objects):\n"
                    "    if obj.type == 'MESH':\n"
                    "        blinder.data.objects.remove(obj, do_unlink=True)\n"
                    "for name in ('Lathe', 'TextMesh'):\n"
                    "    blinder.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0))\n"
                    "    blinder.context.active_object.name = name\n"
                    "result = sorted(obj.name for obj in blinder.data.objects if obj.type == 'MESH')\n"
                )
            },
        )
        assert made["ok"] is True and made["result"] == ["Lathe", "TextMesh"], made

        client.tool(
            "blinder_build_geometry_nodes",
            {
                "name": "LatheSweep",
                "target": "Lathe",
                "modifier_name": "Sweep",
                "spec": {
                    "interface": {
                        "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                        "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                    },
                    "nodes": [
                        {"id": "path", "type": "GeometryNodeCurvePrimitiveLine", "inputs": {"End": [0.0, 0.0, 2.0]}},
                        {"id": "profile", "type": "GeometryNodeCurvePrimitiveCircle", "inputs": {"Radius": 0.3, "Resolution": 16}},
                        {"id": "sweep", "type": "GeometryNodeCurveToMesh"},
                        {
                            "id": "gain",
                            "type": "ShaderNodeFloatCurve",
                            "curve_mapping": {"points": [[0.0, 0.0], [0.25, 0.8], [1.0, 1.0]]},
                        },
                        {"id": "out", "type": "NodeGroupOutput"},
                    ],
                    "links": [
                        ["path.Curve", "sweep.Curve"],
                        ["profile.Curve", "sweep.Profile Curve"],
                        ["sweep.Mesh", "out.Geometry"],
                    ],
                },
            },
        )
        client.tool(
            "blinder_build_geometry_nodes",
            {
                "name": "TextSolid",
                "target": "TextMesh",
                "modifier_name": "Text",
                "spec": {
                    "interface": {
                        "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                        "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                    },
                    "nodes": [
                        {"id": "text", "type": "GeometryNodeStringToCurves", "inputs": {"String": "A", "Size": 1.0}},
                        {"id": "realize", "type": "GeometryNodeRealizeInstances"},
                        {"id": "fill", "type": "GeometryNodeFillCurve"},
                        {"id": "extrude", "type": "GeometryNodeExtrudeMesh", "inputs": {"Offset": [0.0, 0.0, 0.2]}},
                        {"id": "out", "type": "NodeGroupOutput"},
                    ],
                    "links": [
                        ["text.Curve Instances", "realize.Geometry"],
                        ["realize.Geometry", "fill.Curve"],
                        ["fill.Mesh", "extrude.Mesh"],
                        ["extrude.Mesh", "out.Geometry"],
                    ],
                },
            },
        )
        counts = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "deps = blinder.context.evaluated_depsgraph_get()\n"
                    "out = {}\n"
                    "for name in ('Lathe', 'TextMesh'):\n"
                    "    obj = blinder.data.objects[name]\n"
                    "    ev = obj.evaluated_get(deps).to_mesh()\n"
                    "    out[name] = {'verts': len(ev.vertices), 'faces': len(ev.polygons)}\n"
                    "    obj.evaluated_get(deps).to_mesh_clear()\n"
                    "group = blinder.data.node_groups['LatheSweep']\n"
                    "curve = group.nodes['gain'].mapping.curves[0]\n"
                    "out['points'] = [[round(p.location[0], 4), round(p.location[1], 4)] for p in curve.points]\n"
                    "result = out\n"
                )
            },
        )
        assert counts["ok"] is True, counts
        data = counts["result"]
        assert data["Lathe"]["verts"] >= 16 and data["Lathe"]["faces"] > 0, data
        assert data["TextMesh"]["verts"] > 0 and data["TextMesh"]["faces"] > 0, data
        ys = [point[1] for point in data["points"]]
        assert any(abs(y - 0.8) < 1e-3 for y in ys), data["points"]
        print(f"[PASS] lathe={data['Lathe']} text={data['TextMesh']} points={data['points']}")
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_curves(args.blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
