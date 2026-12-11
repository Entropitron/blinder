#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""QA sees Geometry Nodes materials, export reports MaterialX logs, and indexed sockets resolve.

Usage:
    python3 tests/blinder/correctness_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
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

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        payload = json.loads(res["content"][0]["text"])
        if expect_error:
            assert res["isError"] is True, payload
        else:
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


def glb_material_count(path: str) -> int:
    raw = open(path, "rb").read()
    assert raw[:4] == b"glTF", path
    offset = 12
    doc = None
    while offset + 8 <= len(raw):
        length, chunk_type = struct.unpack_from("<II", raw, offset)
        chunk = raw[offset + 8 : offset + 8 + length]
        offset += 8 + length
        if chunk_type == 0x4E4F534A:
            doc = json.loads(chunk)
            break
    assert doc is not None, path
    return len(doc.get("materials") or [])


def test_correctness(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_correctness_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "correctness", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        refused = client.tool(
            "blinder_build_geometry_nodes",
            {
                "name": "CurveDrop",
                "spec": {
                    "nodes": [
                        {"id": "circle", "type": "GeometryNodeCurvePrimitiveCircle"},
                        {"id": "out", "type": "NodeGroupOutput"},
                    ],
                    "links": [["circle.Curve", "out.Geometry"]],
                },
            },
            expect_error=True,
        )
        assert "curves" in refused["error"], refused

        made = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "for obj in list(blinder.data.objects):\n"
                    "    if obj.type == 'MESH':\n"
                    "        blinder.data.objects.remove(obj, do_unlink=True)\n"
                    "blinder.ops.mesh.primitive_cube_add(size=2, calc_uvs=True, location=(0, 0, 0))\n"
                    "cube = blinder.context.active_object\n"
                    "cube.name = 'GnMat'\n"
                    "cube.data.materials.clear()\n"
                    "result = [slot.name for slot in cube.material_slots]\n"
                )
            },
        )
        assert made["ok"] is True and made["result"] == [], made

        client.tool("blinder_build_shader", {"name": "ProcMetal", "preset": "ceramic"})
        client.tool(
            "blinder_build_geometry_nodes",
            {
                "name": "AssignMetal",
                "target": "GnMat",
                "modifier_name": "SetMat",
                "spec": {
                    "interface": {
                        "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                        "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                    },
                    "nodes": [
                        {"id": "in", "type": "NodeGroupInput"},
                        {
                            "id": "set_mat",
                            "type": "GeometryNodeSetMaterial",
                            "inputs": {"Material": "ProcMetal"},
                        },
                        {"id": "out", "type": "NodeGroupOutput"},
                    ],
                    "links": [
                        ["in.Geometry", "set_mat.Geometry"],
                        ["set_mat.Geometry", "out.Geometry"],
                    ],
                },
            },
        )
        qa = client.tool("blinder_qa_validate", {"preset": "web_gltf", "targets": ["GnMat"]})
        assert qa["summary"]["material_count"] >= 1, qa["summary"]
        assert not any(finding["code"] == "missing_material" for finding in qa["findings"]), qa["findings"]

        glb_path = os.path.join(tmp, "gn_mat.glb")
        exported = client.tool(
            "blinder_export_asset",
            {"filepath": glb_path, "profile": "gltf_glb", "targets": ["GnMat"], "qa_strict": True},
        )
        assert exported["qa"]["passed"] is True, exported["qa"]
        assert glb_material_count(glb_path) >= 1, glb_path

        shaded = client.tool(
            "blinder_build_shader",
            {
                "name": "MathAdd",
                "spec": {
                    "nodes": [
                        {"id": "out", "type": "ShaderNodeOutputMaterial"},
                        {"id": "bsdf", "type": "ShaderNodeBsdfPrincipled"},
                        {
                            "id": "math",
                            "type": "ShaderNodeMath",
                            "properties": {"operation": "ADD"},
                            "inputs": {"Value[2]": 0.25},
                        },
                        {"id": "val", "type": "ShaderNodeValue", "inputs": {"Value": 0.5}},
                    ],
                    "links": [
                        ["val.Value", "math.Value"],
                        ["math.Value", "bsdf.Metallic"],
                        ["bsdf.BSDF", "out.Surface"],
                    ],
                },
            },
        )
        assert any("disabled" in msg and "Value[2]" in msg for msg in shaded["warnings"]), shaded["warnings"]

        client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "blinder.ops.mesh.primitive_cube_add(size=2, calc_uvs=True, location=(3, 0, 0))\n"
                    "host = blinder.context.active_object\n"
                    "host.name = 'VorHost'\n"
                    "result = host.name\n"
                )
            },
        )
        client.tool(
            "blinder_build_shader",
            {
                "name": "VoronoiMat",
                "assign_to": ["VorHost"],
                "spec": {
                    "nodes": [
                        {"id": "out", "type": "ShaderNodeOutputMaterial"},
                        {"id": "bsdf", "type": "ShaderNodeBsdfPrincipled"},
                        {"id": "2_vor", "type": "ShaderNodeTexVoronoi"},
                    ],
                    "links": [
                        ["2_vor.Color", "bsdf.Base Color"],
                        ["bsdf.BSDF", "out.Surface"],
                    ],
                },
            },
        )
        usd_path = os.path.join(tmp, "voronoi.usda")
        usd = client.tool(
            "blinder_export_asset",
            {
                "filepath": usd_path,
                "profile": "usd_ascii",
                "targets": ["VorHost"],
                "qa_enabled": False,
            },
        )
        materialx = [
            report
            for report in usd["reports"]
            if str(report.get("source", "")).startswith("io.materialx")
            and "Unsupported node" in str(report.get("message", ""))
        ]
        assert materialx, usd["reports"]
        print(
            f"[PASS] GN materials={qa['summary']['material_count']} "
            f"glb={glb_material_count(glb_path)} materialx={materialx[0]['message']}"
        )
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_correctness(args.blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
