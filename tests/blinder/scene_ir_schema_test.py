#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The published Scene IR JSON Schema accepts the test scenes and rejects bad ones.

Usage:
    python3 tests/blinder/scene_ir_schema_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import subprocess
import sys
from typing import Any


def _load_schema_module():
    path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder", "scene_ir_schema.py")
    )
    spec = importlib.util.spec_from_file_location("blinder_scene_ir_schema", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCHEMA_MOD = _load_schema_module()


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


def _literal_test_scenes() -> list[tuple[str, dict[str, Any]]]:
    root = os.path.dirname(__file__)
    found: list[tuple[str, dict[str, Any]]] = []
    for dirpath, _, files in os.walk(root):
        for filename in files:
            if not filename.endswith(".py") or filename == "scene_ir_schema_test.py":
                continue
            path = os.path.join(dirpath, filename)
            tree = ast.parse(open(path, encoding="utf-8").read())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Dict):
                    continue
                keys: list[str] = []
                literal = True
                for key in node.keys:
                    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                        literal = False
                        break
                    keys.append(key.value)
                if not literal or "schema_version" not in keys:
                    continue
                try:
                    spec = ast.literal_eval(node)
                except Exception:
                    continue
                if isinstance(spec, dict) and spec.get("schema_version") == "1.0":
                    found.append((os.path.relpath(path, root), spec))
    return found


def _feature_scenes() -> list[tuple[str, dict[str, Any]]]:
    sys.path.insert(0, os.path.dirname(__file__))
    import scene_ir_mesh_test as mesh_test

    materials = {
        "Red": mesh_test._pbr([0.8, 0.1, 0.1, 1.0]),
        "Green": mesh_test._pbr([0.1, 0.7, 0.2, 1.0]),
        "Blue": mesh_test._pbr([0.1, 0.2, 0.8, 1.0]),
        "Gray": mesh_test._pbr([0.6, 0.6, 0.6, 1.0]),
        "Glow": {
            "graph": {
                "nodes": [
                    {"id": "emit", "type": "ShaderNodeEmission", "inputs": {"Strength": 4.0}},
                    {"id": "out", "type": "ShaderNodeOutputMaterial"},
                ],
                "links": [["emit.Emission", "out.Surface"]],
            }
        },
        "Wood": {"preset": "wood", "params": {"scale": 5.0}},
    }
    interface = {
        "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
        "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
    }
    return [
        (
            "mesh surface",
            {
                "schema_version": "1.0",
                "name": "MeshSurface",
                "materials": materials,
                "objects": [
                    mesh_test._mesh_object(
                        "Box",
                        mesh_test.BOX_VERTS,
                        mesh_test.BOX_FACES,
                        material="Red",
                        material_slots=mesh_test.BOX_SLOTS,
                        face_materials=mesh_test.BOX_FACE_MATERIALS,
                        groups=mesh_test.BOX_GROUPS,
                    ),
                    mesh_test._mesh_object(
                        "SharpCube",
                        mesh_test.BOX_VERTS,
                        mesh_test.BOX_FACES,
                        material="Gray",
                        sharp_angle_deg=50,
                    ),
                ],
            },
        ),
        (
            "geometry nodes and shared groups",
            {
                "schema_version": "1.0",
                "name": "GnWorkflow",
                "materials": {"Ceramic": {"preset": "ceramic"}},
                "node_groups": {
                    "SharedCube": {
                        "interface": interface,
                        "nodes": [
                            {"id": "cube", "type": "GeometryNodeMeshCube"},
                            {"id": "out", "type": "NodeGroupOutput"},
                        ],
                        "links": [["cube.Mesh", "out.Geometry"]],
                    }
                },
                "objects": [
                    {
                        "name": "Shared",
                        "kind": "geometry_nodes",
                        "material": "Ceramic",
                        "geometry_nodes": [
                            {
                                "name": "Shared_GN",
                                "spec": {
                                    "interface": interface,
                                    "nodes": [
                                        {"id": "g", "type": "GeometryNodeGroup", "node_group": "SharedCube"},
                                        {"id": "out", "type": "NodeGroupOutput"},
                                    ],
                                    "links": [["g.Geometry", "out.Geometry"]],
                                },
                            }
                        ],
                        "modifiers": [
                            {
                                "name": "Sub",
                                "type": "SUBSURF",
                                "params": {"levels": 1},
                                "after_geometry_nodes": True,
                            }
                        ],
                    }
                ],
            },
        ),
    ]


def _expect_reject(schema: dict[str, Any], spec: dict[str, Any]) -> None:
    try:
        SCHEMA_MOD.validate_instance(spec, schema)
    except SCHEMA_MOD.SceneIRSchemaError:
        return
    raise AssertionError(f"schema accepted an invalid spec: {spec}")


def test_scene_ir_schema(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "scene-ir-schema", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        compile_tool = next(tool for tool in tools if tool["name"] == "blinder_compile_scene")
        patch_tool = next(tool for tool in tools if tool["name"] == "blinder_patch_scene")
        intro_tool = next(tool for tool in tools if tool["name"] == "blinder_introspect")
        assert "scene_ir" in compile_tool["description"], compile_tool["description"]
        assert "scene_ir" in patch_tool["description"], patch_tool["description"]
        assert "scene_ir" in compile_tool["inputSchema"]["properties"]["spec"]["description"]
        assert "scene_ir" in patch_tool["inputSchema"]["properties"]["spec"]["description"]
        assert "scene_ir" in intro_tool["inputSchema"]["properties"]["kind"]["enum"]

        published = client.tool("blinder_introspect", {"kind": "scene_ir"})
        schema = published["schema"]
        assert schema == SCHEMA_MOD.load_scene_ir_schema(), "introspect schema drifted from scene_ir.schema.json"
        assert schema["$schema"].startswith("https://json-schema.org/draft/2020-12/")
        assert "geometry_nodes" in schema["$defs"]["object"]["properties"]["kind"]["enum"]
        assert "node_groups" in schema["properties"]
        assert "material_slots" in schema["$defs"]["object"]["properties"]

        scenes = _literal_test_scenes() + _feature_scenes()
        assert len(scenes) >= 20, len(scenes)
        for label, spec in scenes:
            try:
                SCHEMA_MOD.validate_instance(spec, schema)
            except SCHEMA_MOD.SceneIRSchemaError as exc:
                raise AssertionError(f"{label} rejected: {exc}") from exc

        _expect_reject(
            schema,
            {
                "schema_version": "1.0",
                "materials": {"Both": {"preset": "wood", "pbr": {"roughness": 0.2}}},
                "objects": [],
            },
        )
        _expect_reject(
            schema,
            {
                "schema_version": "1.0",
                "objects": [{"name": "Nope", "kind": "not_a_kind"}],
            },
        )
        _expect_reject(
            schema,
            {
                "schema_version": "1.0",
                "objects": [{"name": "EmptyGN", "kind": "geometry_nodes"}],
            },
        )
        _expect_reject(
            schema,
            {
                "schema_version": "1.0",
                "materials": {"Red": {"pbr": {"roughness": 0.4}}},
                "objects": [
                    {
                        "name": "SlottedCube",
                        "kind": "cube",
                        "material_slots": ["Red"],
                    }
                ],
            },
        )
        print(f"[PASS] test_scene_ir_schema: {len(scenes)} scenes match the published schema")
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_scene_ir_schema(args.blinder)


if __name__ == "__main__":
    main()
