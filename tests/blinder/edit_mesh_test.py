#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless tests for blinder_edit_mesh selection, bmesh ops, and normalize.

Usage:
    python3 tests/blinder/edit_mesh_test.py /path/to/blinder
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
MARKER = "BLINDER_EDIT_JSON:"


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
    tmp = tempfile.mkdtemp(prefix="blinder_edit_")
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


def test_ops(blinder_bin: str) -> None:
    start = time.monotonic()
    result = launch_script(
        blinder_bin,
        f"""
        import json
        import blinder
        from blinder.edit import edit_mesh

        blinder.ops.wm.read_factory_settings(use_empty=True)
        cube = blinder.create_cube("Extrude", size=2.0)
        extruded = edit_mesh(
            "Extrude",
            "extrude",
            select={{"normal": [0, 0, 1], "normal_angle_deg": 1}},
            distance=0.5,
        )
        box = blinder.bounds("Extrude")
        assert extruded["after"]["faces"] > extruded["before"]["faces"], extruded
        assert box["max"][2] > 1.4, box

        inset = blinder.create_cube("Inset", size=2.0)
        inset_result = edit_mesh("Inset", "inset", thickness=0.2)
        assert inset_result["after"]["faces"] > 6, inset_result

        bevel = blinder.create_cube("Bevel", size=2.0)
        bevel_result = edit_mesh("Bevel", "bevel", offset=0.1, segments=1)
        assert bevel_result["after"]["vertices"] > 8, bevel_result

        bridge = blinder.create_mesh(
            "Bridge",
            [
                (-0.5, 0, 0), (0.5, 0, 0), (0.5, 0, 1), (-0.5, 0, 1),
                (-0.5, 2, 0), (0.5, 2, 0), (0.5, 2, 1), (-0.5, 2, 1),
            ],
            [(0, 1, 2, 3), (4, 5, 6, 7)],
        )
        bridge_result = edit_mesh("Bridge", "bridge")
        assert bridge_result["after"]["faces"] > 2, bridge_result

        grid = blinder.create_grid("Grid", x_segments=2, y_segments=2, size=2.0)
        dissolved = edit_mesh("Grid", "dissolve")
        assert dissolved["after"]["faces"] < dissolved["before"]["faces"], dissolved

        deleted = blinder.create_cube("Delete", size=2.0)
        delete_result = edit_mesh("Delete", "delete", select={{"normal": [0, 0, 1], "normal_angle_deg": 1}})
        assert delete_result["after"]["faces"] == 5, delete_result

        pair = blinder.create_mesh(
            "Islands",
            [(-1, -0.5, 0), (0, -0.5, 0), (0, 0.5, 0), (-1, 0.5, 0),
             (2, -0.5, 0), (3, -0.5, 0), (3, 0.5, 0), (2, 0.5, 0)],
            [(0, 1, 2, 3), (4, 5, 6, 7)],
        )
        split = edit_mesh("Islands", "split", split_mode="island")
        assert split["created"], split
        assert len(blinder.get_object("Islands").data.polygons) == 1
        assert len(blinder.get_object(split["created"][0]).data.polygons) == 1

        painted = blinder.create_cube("Painted", size=2.0)
        red = blinder.data.materials.new("Red")
        blue = blinder.data.materials.new("Blue")
        painted.data.materials.append(red)
        painted.data.materials.append(blue)
        for poly in painted.data.polygons:
            poly.material_index = 1 if poly.normal.z > 0.5 else 0
        material_split = edit_mesh("Painted", "split", split_mode="material")
        assert material_split["created"], material_split

        sided = blinder.create_cube("Sided", size=2.0)
        normal_split = edit_mesh("Sided", "split", split_mode="normal")
        assert len(normal_split["created"]) == 5, normal_split
        assert len(blinder.get_object("Sided").data.polygons) == 1

        mirrored = blinder.create_cube("Mirror", size=2.0, location=(2.0, 0.0, 0.0))
        mirror_result = edit_mesh("Mirror", "mirror", axis="X", merge_dist=0.0)
        assert mirror_result["after"]["vertices"] > mirror_result["before"]["vertices"], mirror_result

        half = blinder.create_cube("Half", size=2.0)
        edit_mesh("Half", "bisect", plane_co=[0, 0, 0], plane_no=[1, 0, 0], clear_outer=True)
        xs = [vert.co.x for vert in blinder.get_object("Half").data.vertices]
        assert xs and max(xs) <= 1e-4, max(xs)
        before_sym = len(blinder.get_object("Half").data.vertices)
        edit_mesh("Half", "symmetrize", direction="-X", merge_dist=1e-5)
        assert len(blinder.get_object("Half").data.vertices) > before_sym

        sized = blinder.create_cube("Sized", size=2.0, location=(3.0, 0.0, 1.0))
        normalized = edit_mesh("Sized", "normalize", max_size=1.0, origin="bottom_center", apply=True)
        bounds = normalized["bounds"]
        assert abs(max(bounds["dimensions"]) - 1.0) < 1e-4, bounds
        assert abs(bounds["min"][2]) < 1e-4, bounds
        assert abs(normalized["location"][0]) < 1e-4, normalized

        grouped = blinder.create_cube("Grouped", size=2.0)
        group = grouped.vertex_groups.new(name="Top")
        top = [vert.index for vert in grouped.data.vertices if vert.co.z > 0.5]
        group.add(top, 1.0, "REPLACE")
        grouped_result = edit_mesh("Grouped", "delete", select={{"group": "Top"}})
        assert grouped_result["after"]["faces"] == 5, grouped_result

        area = blinder.create_cube("Area", size=2.0)
        # Default cube faces have area 4. A high cutoff selects nothing.
        try:
            edit_mesh("Area", "delete", select={{"min_area": 100.0}})
        except ValueError as exc:
            assert "empty" in str(exc), exc
        else:
            raise AssertionError("empty selection should fail")

        local = blinder.create_cube("Local", size=2.0)
        local_result = edit_mesh(
            "Local",
            "delete",
            select={{"bbox_min": [-0.1, -0.1, 0.9], "bbox_max": [0.1, 0.1, 1.1]}},
        )
        assert local_result["after"]["faces"] == 5, local_result

        print({MARKER!r} + json.dumps({{"ok": True, "bridge_faces": bridge_result["after"]["faces"]}}))
        """,
    )
    assert result["ok"] is True
    print(f"[PASS] test_ops ({time.monotonic() - start:.3f}s): bridge faces {result['bridge_faces']}")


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
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "edit", "version": "1"}},
        )
        client.notify("notifications/initialized")
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_edit_mesh" in names
        assert len(names) == 55, sorted(names)
        schema = next(tool for tool in tools if tool["name"] == "blinder_edit_mesh")
        assert "normalize" in schema["inputSchema"]["properties"]["action"]["enum"]
        assert schema["inputSchema"]["additionalProperties"] is False
        client.call(
            "tools/call",
            {
                "name": "blinder_compile_scene",
                "arguments": {
                    "clear": True,
                    "spec": {
                        "schema_version": "1.0",
                        "name": "Edit",
                        "units": "meters",
                        "objects": [{"name": "Box", "kind": "cube", "params": {"size": 2.0}}],
                    },
                },
            },
        )
        edited = client.call(
            "tools/call",
            {
                "name": "blinder_edit_mesh",
                "arguments": {
                    "name": "Box",
                    "action": "extrude",
                    "select": {"normal": [0, 0, 1], "normal_angle_deg": 1},
                    "distance": 0.25,
                },
            },
        )
        body = edited["result"]
        assert body.get("isError") is False, body
        payload = json.loads(body["content"][0]["text"])
        assert payload["after"]["faces"] > payload["before"]["faces"], payload
        bad = client.call(
            "tools/call",
            {"name": "blinder_edit_mesh", "arguments": {"name": "Box", "action": "lathe"}},
        )
        assert bad["result"].get("isError") is True, bad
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
    test_ops(blinder_bin)
    test_mcp(blinder_bin)
    print("ALL EDIT MESH TESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
