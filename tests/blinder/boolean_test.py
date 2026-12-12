#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless tests for mesh booleans, Scene IR baking, and the MCP/worker surface.

Usage:
    python3 tests/blinder/boolean_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

from blinder_client import BlinderClient  # noqa: E402


MARKER = "BLINDER_BOOLEAN_JSON:"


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


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_boolean_")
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


def test_difference_union_intersect_and_errors(blinder_bin: str) -> None:
    start = time.monotonic()
    result = launch_script(
        blinder_bin,
        f"""
        import json
        from mathutils import Vector
        import blinder

        def inside(obj, point):
            blinder.sync()
            depsgraph = __import__("blinder").context.evaluated_depsgraph_get()
            direction = Vector((1.0, 0.07, 0.03)).normalized()
            origin = Vector(point)
            hits = 0
            for _ in range(24):
                hit, loc, _normal, _index = obj.ray_cast(origin, direction, depsgraph=depsgraph)
                if not hit:
                    break
                hits += 1
                origin = loc + direction * 1e-4
            return hits % 2 == 1

        blinder.clear_scene()
        box = blinder.create_cube("Box", size=2.0)
        drill = blinder.create_cylinder("Drill", radius=0.3, depth=4.0, segments=16)
        selected_before = [obj.name for obj in __import__("blinder").context.selected_objects]
        diff = blinder.mesh_boolean(box, drill, "DIFFERENCE", solver="EXACT", hide_cutters=True)
        assert diff["operation"] == "DIFFERENCE"
        assert diff["solver"] == "EXACT"
        assert diff["vertices_after"] > diff["vertices_before"]
        assert diff["hidden_cutters"] == ["Drill"]
        assert drill.hide_render and drill.hide_viewport
        assert "BOOLEAN" not in {{mod.type for mod in box.modifiers}}
        assert [obj.name for obj in __import__("blinder").context.selected_objects] == selected_before
        assert inside(box, (0.0, 0.0, 0.0)) is False
        assert inside(box, (0.75, 0.75, 0.0)) is True
        assert bool(box.get("blinder_boolean_baked"))

        blinder.clear_scene()
        left = blinder.create_cube("Left", size=2.0, location=(-0.5, 0.0, 0.0))
        right = blinder.create_cube("Right", size=2.0, location=(0.5, 0.0, 0.0))
        # Float does not support overlapping operands, so the span check uses Exact.
        union = blinder.mesh_boolean(left, right, "UNION", solver="EXACT", delete_cutters=True)
        assert union["deleted_cutters"] == ["Right"]
        assert blinder.get_object("Left")
        try:
            blinder.get_object("Right")
            raise AssertionError("cutter should have been deleted")
        except KeyError:
            pass
        ubox = blinder.bounds("Left")
        assert ubox["min"][0] < -1.4 and ubox["max"][0] > 1.4, ubox

        blinder.clear_scene()
        a = blinder.create_cube("A", size=2.0, location=(0.0, 0.0, 0.0))
        b = blinder.create_cube("B", size=2.0, location=(1.0, 0.0, 0.0))
        inter = blinder.mesh_boolean(a, b, "INTERSECT", solver="EXACT")
        assert inter["faces_after"] > 0
        ibox = blinder.bounds("A")
        assert ibox["min"][0] > -0.05 and ibox["max"][0] < 1.05
        assert ibox["dimensions"][0] < 1.2

        blinder.clear_scene()
        host = blinder.create_cube("Host", size=1.0)
        raised = None
        try:
            blinder.mesh_boolean(host, host, "DIFFERENCE")
        except ValueError as exc:
            raised = str(exc)
        assert raised and "target" in raised

        other = blinder.create_cube("Other", size=0.6, location=(0.3, 0.0, 0.0))
        before = len(host.data.polygons)
        manifold = blinder.mesh_boolean(host, other, "DIFFERENCE", solver="MANIFOLD", delete_cutters=True)
        assert manifold["solver"] == "MANIFOLD"
        assert manifold["faces_after"] > before
        assert manifold["deleted_cutters"] == ["Other"]
        try:
            blinder.get_object("Other")
            raise AssertionError("manifold cutter should have been deleted")
        except KeyError:
            pass

        spare = blinder.create_cube("Spare", size=0.3, location=(2.0, 0.0, 0.0))
        bad_solver = None
        try:
            blinder.mesh_boolean(host, spare, solver="NOPE")
        except ValueError as exc:
            bad_solver = str(exc)
        assert bad_solver and "solver" in bad_solver

        print({MARKER!r} + json.dumps({{"ok": True, "union_span": ubox["dimensions"][0]}}))
        """,
    )
    assert result["ok"] is True
    print(f"[PASS] test_difference_union_intersect_and_errors ({time.monotonic() - start:.3f}s)")


def test_scene_ir_bakes_and_does_not_replay(blinder_bin: str) -> None:
    start = time.monotonic()
    result = launch_script(
        blinder_bin,
        f"""
        import json
        from mathutils import Vector
        import blinder
        from blinder.scene_ir import SCENE_IR_VERSION

        def inside(obj, point):
            blinder.sync()
            depsgraph = __import__("blinder").context.evaluated_depsgraph_get()
            direction = Vector((1.0, 0.07, 0.03)).normalized()
            origin = Vector(point)
            hits = 0
            for _ in range(24):
                hit, loc, _normal, _index = obj.ray_cast(origin, direction, depsgraph=depsgraph)
                if not hit:
                    break
                hits += 1
                origin = loc + direction * 1e-4
            return hits % 2 == 1

        spec = {{
            "schema_version": SCENE_IR_VERSION,
            "objects": [
                {{"name": "Box", "kind": "cube", "params": {{"size": 2.0}}}},
                {{"name": "Drill", "kind": "cylinder", "params": {{"radius": 0.3, "depth": 4.0, "segments": 16}}}},
            ],
            "booleans": [
                {{
                    "target": "Box",
                    "cutters": ["Drill"],
                    "operation": "DIFFERENCE",
                    "solver": "EXACT",
                    "delete_cutters": True,
                }}
            ],
        }}
        compiled = blinder.compile_scene_ir(spec)
        assert compiled["booleans_applied"][0]["deleted_cutters"] == ["Drill"]
        assert "Drill" not in [obj.name for obj in blinder.list_objects()]
        box = blinder.get_object("Box")
        assert inside(box, (0.0, 0.0, 0.0)) is False
        assert inside(box, (0.75, 0.75, 0.0)) is True
        extracted = blinder.extract_scene_ir()
        assert extracted["booleans"] and extracted["booleans"][0]["target"] == "Box"
        assert extracted["booleans"][0]["delete_cutters"] is True
        baked = next(obj for obj in extracted["objects"] if obj["name"] == "Box")
        assert baked["kind"] == "cube"
        drill = next(obj for obj in extracted["objects"] if obj["name"] == "Drill")
        assert drill["kind"] == "cylinder"
        blinder.compile_scene_ir(extracted)
        box = blinder.get_object("Box")
        assert inside(box, (0.0, 0.0, 0.0)) is False
        assert inside(box, (0.75, 0.75, 0.0)) is True

        bad = None
        try:
            blinder.validate_scene_ir({{
                "schema_version": SCENE_IR_VERSION,
                "objects": [{{"name": "Only", "kind": "cube", "params": {{"size": 1.0}}}}],
                "booleans": [{{"target": "Only", "cutters": ["Missing"]}}],
            }})
        except ValueError as exc:
            bad = str(exc)
        assert bad and "Missing" in bad

        patched = blinder.patch_scene_ir(
            spec,
            {{"set_booleans": None}},
            save=False,
            recompile=False,
        )
        assert patched["spec"]["booleans"] == []
        assert patched["diff"]["booleans_changed"] is True

        print({MARKER!r} + json.dumps({{"ok": True, "replayed": True}}))
        """,
    )
    assert result["ok"] is True
    assert result["replayed"] is True
    print(f"[PASS] test_scene_ir_boolean_replays ({time.monotonic() - start:.3f}s)")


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

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in resp, resp
        res = resp["result"]
        assert res.get("isError") is False, res
        return json.loads(res["content"][0]["text"])

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def test_worker_and_mcp(blinder_bin: str) -> None:
    start = time.monotonic()
    with BlinderClient(blinder_bin, timeout=60, default_timeout=30) as client:
        client.compile_scene(
            {
                "schema_version": "1.0",
                "name": "Boolean",
                "units": "meters",
                "objects": [
                    {"name": "Box", "kind": "cube", "params": {"size": 2.0}},
                    {"name": "Drill", "kind": "cylinder", "params": {"radius": 0.3, "depth": 4.0, "segments": 12}},
                ],
            },
            clear=True,
        )
        applied = client.mesh_boolean("Box", "Drill", operation="DIFFERENCE", solver="EXACT", delete_cutters=True)
        assert applied["deleted_cutters"] == ["Drill"]
        assert applied["vertices_after"] > applied["vertices_before"]
        summary = client.scene_summary()
        assert sorted(obj["name"] for obj in summary["objects"]) == ["Box"], summary

    client = McpClient(blinder_bin)
    try:
        client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "boolean", "version": "1"}},
        )
        client.notify("notifications/initialized")
        names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
        assert "blinder_boolean" in names
        assert len(names) == 56, sorted(names)
        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Boolean",
                    "units": "meters",
                    "objects": [
                        {"name": "McpBox", "kind": "cube", "params": {"size": 2.0}},
                        {"name": "McpBit", "kind": "cube", "params": {"size": 1.0}},
                    ],
                },
            },
        )
        result = client.tool(
            "blinder_boolean",
            {"target": "McpBox", "cutters": ["McpBit"], "operation": "DIFFERENCE", "solver": "FLOAT", "hide_cutters": True},
        )
        assert result["solver"] == "FLOAT"
        assert result["hidden_cutters"] == ["McpBit"]
        assert result["vertices_after"] != result["vertices_before"]
    finally:
        client.close()
    print(f"[PASS] test_worker_and_mcp ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder executable")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder)
    if not os.path.isfile(blinder_bin):
        print(f"blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 2
    test_difference_union_intersect_and_errors(blinder_bin)
    test_scene_ir_bakes_and_does_not_replay(blinder_bin)
    test_worker_and_mcp(blinder_bin)
    print("ALL BOOLEAN TESTS PASSED.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        raise SystemExit(1)
