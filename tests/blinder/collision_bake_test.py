#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Collision proxies, geometry bakes, shape keys, and COLOR_0 / blend-shape export.

Usage:
    python3 tests/blinder/collision_bake_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_COLLISION_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 240) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_collision_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def glb_document(path: str) -> dict[str, Any]:
    data = open(path, "rb").read()
    chunk_len = struct.unpack_from("<I", data, 12)[0]
    assert data[16:20] == b"JSON", data[16:20]
    return json.loads(data[20 : 20 + chunk_len])


def test_proxies_bake_and_export(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_collision_out_")
    try:
        glb_path = os.path.join(tmp, "hero.glb")
        usda_path = os.path.join(tmp, "hero.usda")
        phys_glb_path = os.path.join(tmp, "phys.glb")
        phys_usda_path = os.path.join(tmp, "phys.usda")
        image_dir = os.path.join(tmp, "maps")
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import blinder
            from blinder.collision import make_collision_proxies
            from blinder.shape_keys import edit_shape_key
            from blinder.bake import bake_geometry

            blinder.ops.wm.read_factory_settings(use_empty=True)
            hero = blinder.create_cube("Hero", size=2.0)
            mat = blinder.data.materials.new("HeroMat")
            hero.data.materials.append(mat)
            positions = [list(vert.co) for vert in hero.data.vertices]
            positions[0] = [positions[0][0] + 0.4, positions[0][1], positions[0][2] + 0.3]
            keyed = edit_shape_key("Hero", "add", name="Pinch", value=1.0, positions=positions)
            assert any(item["name"] == "Pinch" and item["value"] == 1.0 for item in keyed["keys"]), keyed
            baked = bake_geometry("Hero", maps=["curvature", "thickness", "position"], destination="vertex_color")
            assert baked["maps"]["position"]["attribute"] == "displayColor"
            colors = hero.data.color_attributes["displayColor"]
            assert max(colors.data[0].color) > 0.0 or max(colors.data[1].color) > 0.0
            mat.use_nodes = True
            tree = mat.node_tree
            principled = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
            color_node = tree.nodes.new("ShaderNodeVertexColor")
            color_node.layer_name = "displayColor"
            tree.links.new(color_node.outputs["Color"], principled.inputs["Base Color"])
            image = bake_geometry("Hero", maps=["curvature"], destination="image", output_dir={image_dir!r}, width=8, height=8)
            assert os.path.getsize(image["maps"]["curvature"]["filepath"]) > 32

            proxies = make_collision_proxies("Hero")
            by_kind = {{item["kind"]: item for item in proxies["proxies"]}}
            assert proxies["islands"] == 1, proxies
            assert set(by_kind) == {{"hull", "box", "sphere", "capsule"}}
            assert by_kind["box"]["bounds_min"] == [-1.0, -1.0, -1.0], by_kind["box"]
            assert by_kind["sphere"]["radius"] > 1.7, by_kind["sphere"]
            assert by_kind["capsule"]["vertices"] > 8, by_kind["capsule"]
            assert blinder.get_object(by_kind["hull"]["name"]).hide_render is True
            assert blinder.get_object(by_kind["hull"]["name"])["blinder_collision"] == "hull"

            pair = blinder.create_mesh(
                "Pair",
                [(-2, -0.5, 0), (-1, -0.5, 0), (-1, 0.5, 0), (-2, 0.5, 0),
                 (1, -0.5, 0), (2, -0.5, 0), (2, 0.5, 0), (1, 0.5, 0)],
                [(0, 1, 2, 3), (4, 5, 6, 7)],
            )
            islands = make_collision_proxies("Pair", kinds=["hull"])
            assert islands["islands"] == 2, islands
            assert len(islands["proxies"]) == 2, islands

            glb = blinder.export_asset({glb_path!r}, profile="gltf_glb", targets=["Hero"], qa_enabled=False, auto_uv=False)
            usda = blinder.export_asset({usda_path!r}, profile="usd_ascii", targets=["Hero"], qa_enabled=False, auto_uv=False)
            tall = blinder.create_cube("Tall", size=1.0)
            for vert in tall.data.vertices:
                vert.co.z *= 4.0
            tall.data.update()
            phys = make_collision_proxies("Tall", kinds=["box", "sphere", "capsule", "hull"])
            phys_by = {{item["kind"]: item for item in phys["proxies"]}}
            assert abs(phys_by["box"]["mass"] - 4.0) < 1e-4, phys_by["box"]
            assert phys_by["capsule"]["shape"] == "capsule", phys_by["capsule"]
            assert phys_by["capsule"]["height"] > 2.0, phys_by["capsule"]
            proxy_names = [item["name"] for item in phys["proxies"]]
            phys_glb = blinder.export_asset({phys_glb_path!r}, profile="gltf_glb", targets=proxy_names, qa_enabled=False, auto_uv=False)
            phys_usda = blinder.export_asset({phys_usda_path!r}, profile="usd_ascii", targets=proxy_names, qa_enabled=False, auto_uv=False)
            print({MARKER!r} + json.dumps({{
                "glb": glb["filepath"],
                "usda": usda["filepath"],
                "phys_glb": phys_glb["filepath"],
                "phys_usda": phys_usda["filepath"],
                "box_mass": phys_by["box"]["mass"],
                "capsule_height": phys_by["capsule"]["height"],
                "capsule_radius": phys_by["capsule"]["radius"],
            }}))
            """,
        )
        document = glb_document(result["glb"])
        primitives = [
            prim
            for mesh in document.get("meshes", [])
            for prim in mesh.get("primitives", [])
        ]
        assert any("COLOR_0" in prim.get("attributes", {}) for prim in primitives), document.get("meshes")
        assert any(prim.get("targets") for prim in primitives), document.get("meshes")
        usda_text = open(result["usda"], encoding="utf-8").read()
        assert "displayColor" in usda_text, usda_text[:1500]
        assert "Pinch" in usda_text or "blendShape" in usda_text, usda_text[:1500]
        phys_doc = glb_document(result["phys_glb"])
        assert "KHR_implicit_shapes" in phys_doc["extensionsUsed"]
        assert "KHR_physics_rigid_bodies" in phys_doc["extensionsUsed"]
        shapes = phys_doc["extensions"]["KHR_implicit_shapes"]["shapes"]
        box_shape = next(item for item in shapes if item["type"] == "box")
        assert box_shape["box"]["size"][1] == 4.0, box_shape
        sphere_shape = next(item for item in shapes if item["type"] == "sphere")
        assert sphere_shape["sphere"]["radius"] > 1.0
        capsule_shape = next(item for item in shapes if item["type"] == "capsule")
        assert abs(capsule_shape["capsule"]["height"] - result["capsule_height"]) < 1e-4
        assert abs(capsule_shape["capsule"]["radiusBottom"] - result["capsule_radius"]) < 1e-4
        bodies = [
            node["extensions"]["KHR_physics_rigid_bodies"]
            for node in phys_doc["nodes"]
            if "KHR_physics_rigid_bodies" in node.get("extensions", {})
        ]
        assert len(bodies) == 4, phys_doc["nodes"]
        assert any(abs(body["motion"]["mass"] - 4.0) < 1e-4 for body in bodies), bodies
        assert any(body["collider"]["geometry"].get("convexHull") is True for body in bodies), bodies
        phys_usda = open(result["phys_usda"], encoding="utf-8").read()
        for token in (
            "PhysicsCollisionAPI",
            "PhysicsRigidBodyAPI",
            "PhysicsMassAPI",
            "PhysicsMeshCollisionAPI",
            "boundingCube",
            "boundingSphere",
            "convexHull",
            "physics:mass",
            "physics:diagonalInertia",
        ):
            assert token in phys_usda, token
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"[PASS] test_proxies_bake_and_export ({time.monotonic() - start:.3f}s)")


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
        return json.loads(line)

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def test_mcp(blinder_bin: str) -> None:
    start = time.monotonic()
    client = McpClient(blinder_bin)
    try:
        client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "collision", "version": "1"}},
        )
        client.notify("notifications/initialized")
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert {"blinder_collision", "blinder_shape_key", "blinder_bake_geometry"} <= names
        assert len(names) == 52, sorted(names)
        client.call(
            "tools/call",
            {
                "name": "blinder_compile_scene",
                "arguments": {
                    "clear": True,
                    "spec": {
                        "schema_version": "1.0",
                        "name": "Collision",
                        "units": "meters",
                        "objects": [{"name": "Box", "kind": "cube", "params": {"size": 2.0}}],
                    },
                },
            },
        )
        created = client.call(
            "tools/call",
            {"name": "blinder_collision", "arguments": {"name": "Box", "kinds": ["box"]}},
        )
        body = created["result"]
        assert body.get("isError") is False, body
        payload = json.loads(body["content"][0]["text"])
        assert payload["proxies"][0]["kind"] == "box"
    finally:
        client.close()
    print(f"[PASS] test_mcp ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder executable")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder)
    if not os.path.isfile(blinder_bin):
        print(f"blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 2
    test_proxies_bake_and_export(blinder_bin)
    test_mcp(blinder_bin)
    print("ALL COLLISION BAKE TESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
