#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for repair presets/ops added for 2.0 and compare world/align."""

from __future__ import annotations

import json
import os
import subprocess
import sys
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
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            request["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        return json.loads(line)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        is_error, payload = self.tool_raw(name, arguments)
        assert is_error is False, payload
        return payload

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

    def python(self, code: str) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": 180})
        assert payload["ok"] is True, payload
        return payload["result"]

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)


_SETUP = r"""
import math
import numpy as np
import blinder

def uv_sphere(R, seg, rings, center=(0.0, 0.0, 0.0), skip=()):
    verts = [(0.0, 0.0, R)]
    for r in range(1, rings):
        th = math.pi * r / rings
        for s in range(seg):
            ph = 2.0 * math.pi * s / seg
            verts.append((R * math.sin(th) * math.cos(ph), R * math.sin(th) * math.sin(ph), R * math.cos(th)))
    verts.append((0.0, 0.0, -R))
    last = len(verts) - 1
    faces = []
    for s in range(seg):
        faces.append((0, 1 + s, 1 + (s + 1) % seg))
    for r in range(rings - 2):
        for s in range(seg):
            a = 1 + r * seg + s
            b = 1 + r * seg + (s + 1) % seg
            faces.append((a, a + seg, b + seg, b))
    for s in range(seg):
        base = 1 + (rings - 2) * seg
        faces.append((last, base + (s + 1) % seg, base + s))
    verts = [(x + center[0], y + center[1], z + center[2]) for x, y, z in verts]
    if skip:
        faces = [face for index, face in enumerate(faces) if index not in skip]
    return verts, faces

blinder.clear_scene()
verts, faces = uv_sphere(0.5, 16, 8)
blinder.create_mesh("Clean", verts, faces)
# Open sphere: drop one equatorial quad.
open_v, open_f = uv_sphere(0.5, 16, 8, skip={16 + 3 * 16})
blinder.create_mesh("Open", open_v, open_f)
# Offset cube for recenter.
cube_v = [(2.0 + dx, 3.0 + dy, 4.0 + dz) for dz in (0.0, 1.0) for dy in (0.0, 1.0) for dx in (0.0, 1.0)]
cube_f = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
blinder.create_mesh("OffsetCube", cube_v, cube_f)
blinder.create_mesh("TriCube", cube_v, cube_f)
blinder.create_mesh("QuadCube", cube_v, cube_f)
blinder.create_mesh("Cad", verts, faces)
blinder.create_mesh("Game", verts, faces)
blinder.create_mesh("Print", open_v, open_f)
blinder.create_mesh("Auto", open_v, open_f)
blinder.create_mesh("Voxel", verts, faces)
blinder.create_mesh("Quad", verts, faces)
# Closed cube plus a separate quad floating inside the volume.
part_v = [
    (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0),
    (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0), (1.0, 1.0, 1.0),
    (0.25, 0.25, 0.5), (0.75, 0.25, 0.5), (0.25, 0.75, 0.5), (0.75, 0.75, 0.5),
]
part_f = [
    (0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5),
    (8, 9, 11, 10),
]
blinder.create_mesh("Internal", part_v, part_f)

sphere = blinder.create_uv_sphere("SphereA", radius=0.5, segments=16, rings=8, calc_uvs=False)
copy = sphere.data.copy()
obj_b = blinder.data.objects.new("SphereB", copy)
blinder.context.scene.collection.objects.link(obj_b)
obj_b.location = (0.25, 0.0, 0.0)
# Same local mesh, different world location.
copy2 = sphere.data.copy()
obj_c = blinder.data.objects.new("SphereC", copy2)
blinder.context.scene.collection.objects.link(obj_c)
obj_c.location = (0.0, 0.0, 0.0)
obj_c.rotation_euler = (0.0, 0.0, math.radians(35.0))

result = {
    "clean_faces": len(blinder.data.objects["Clean"].data.polygons),
    "open_boundary_hint": True,
}
"""

_BOUNDS = r"""
import numpy as np
import blinder
obj = blinder.data.objects[NAME]
count = len(obj.data.vertices)
coords = np.empty((count, 3), dtype=np.float64)
obj.data.vertices.foreach_get("co", coords.ravel())
result = {
    "min": coords.min(axis=0).tolist(),
    "max": coords.max(axis=0).tolist(),
    "mean": coords.mean(axis=0).tolist(),
    "faces": len(obj.data.polygons),
    "tris": int(sum(1 for poly in obj.data.polygons if len(poly.vertices) == 3)),
    "quads": int(sum(1 for poly in obj.data.polygons if len(poly.vertices) == 4)),
    "ngons": int(sum(1 for poly in obj.data.polygons if len(poly.vertices) > 4)),
}
"""


def _bounds(client: McpClient, name: str) -> dict:
    return client.python(f"NAME = {name!r}\n" + _BOUNDS)


def test_presets_and_align(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "mesh-repair-presets-compare-align-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        repair = next(tool for tool in tools if tool["name"] == "blinder_mesh_repair")
        compare = next(tool for tool in tools if tool["name"] == "blinder_mesh_compare")
        assert "print_ready" in repair["description"]
        assert "game_ready" in repair["inputSchema"]["properties"]["preset"]["enum"]
        assert "align" in compare["inputSchema"]["properties"]
        assert "voxel" not in compare["inputSchema"]["properties"]
        assert "later" not in compare["description"]

        client.python(_SETUP)

        cad = client.tool("blinder_mesh_repair", {"object": "Cad", "preset": "cad_import", "dry_run": True})
        assert cad["ok"] is True, cad
        assert [step["op"] for step in cad["pipeline"]["resolved"]] == [
            "weld", "remove_degenerate", "fix_normals", "remove_floaters", "fix_non_manifold",
        ]

        game = client.tool("blinder_mesh_repair", {"object": "Game", "preset": "game_ready"})
        assert game["ok"] is True and game["committed"] is True, game
        game_mesh = _bounds(client, "Game")
        assert game_mesh["tris"] == game_mesh["faces"], game_mesh
        assert game_mesh["quads"] == 0, game_mesh

        printed = client.tool("blinder_mesh_repair", {"object": "Print", "preset": "print_ready"})
        assert printed["ok"] is True, printed
        assert [step["op"] for step in printed["pipeline"]["resolved"]] == [
            "weld", "remove_floaters", "fix_non_manifold", "close_shell", "fill_holes",
            "fix_normals", "recenter",
        ]
        printed_mesh = client.tool("blinder_inspect_mesh", {"name": "Print"})
        assert printed_mesh["topology"]["boundary_edges"] == 0, printed_mesh["topology"]
        printed_bounds = _bounds(client, "Print")
        assert abs(printed_bounds["min"][2]) < 1e-5, printed_bounds
        cx = 0.5 * (printed_bounds["min"][0] + printed_bounds["max"][0])
        cy = 0.5 * (printed_bounds["min"][1] + printed_bounds["max"][1])
        assert abs(cx) < 1e-5 and abs(cy) < 1e-5, printed_bounds

        auto = client.tool("blinder_mesh_repair", {"object": "Auto", "preset": "auto", "dry_run": True})
        assert auto["ok"] is True, auto
        auto_ops = [step["op"] for step in auto["pipeline"]["resolved"]]
        assert "weld" in auto_ops and "fill_holes" in auto_ops, auto_ops
        diagnosis = next(item for item in auto["warnings"] if item["code"] == "AUTO_DIAGNOSIS")
        assert diagnosis["details"]["holes"] is True, diagnosis

        closed = client.tool("blinder_mesh_repair", {
            "object": "Open",
            "pipeline": [{"op": "close_shell"}],
        })
        assert closed["ok"] is True, closed
        assert closed["steps"][0]["counts"]["holes_filled"] >= 1, closed
        open_after = client.tool("blinder_inspect_mesh", {"name": "Open"})
        assert open_after["topology"]["boundary_edges"] == 0, open_after["topology"]

        recentered = client.tool("blinder_mesh_repair", {
            "object": "OffsetCube",
            "pipeline": [{"op": "recenter", "mode": "ground"}],
        })
        assert recentered["ok"] is True, recentered
        cube = _bounds(client, "OffsetCube")
        assert abs(cube["min"][2]) < 1e-6, cube
        assert abs(0.5 * (cube["min"][0] + cube["max"][0])) < 1e-6, cube
        centroid = client.tool("blinder_mesh_repair", {
            "object": "OffsetCube",
            "pipeline": [{"op": "recenter", "mode": "centroid"}],
        })
        assert centroid["ok"] is True, centroid
        cube_c = _bounds(client, "OffsetCube")
        assert max(abs(v) for v in cube_c["mean"]) < 1e-6, cube_c

        triangulated = client.tool("blinder_mesh_repair", {
            "object": "TriCube",
            "pipeline": [{"op": "triangulate"}],
        })
        assert triangulated["ok"] is True, triangulated
        tri = _bounds(client, "TriCube")
        assert tri["tris"] == tri["faces"] and tri["faces"] == 12, tri

        quadified = client.tool("blinder_mesh_repair", {
            "object": "QuadCube",
            "pipeline": [{"op": "triangulate"}, {"op": "quadify"}],
        })
        assert quadified["ok"] is True, quadified
        quads = _bounds(client, "QuadCube")
        assert quads["quads"] >= 1, quads

        internal = client.tool("blinder_mesh_repair", {
            "object": "Internal",
            "pipeline": [{"op": "remove_internal"}],
        })
        assert internal["ok"] is True, internal
        assert internal["steps"][0]["counts"]["faces_removed"] >= 1, internal

        voxel = client.tool("blinder_mesh_repair", {
            "object": "Voxel",
            "pipeline": [{"op": "voxel_remesh", "voxel_size": 0.12}],
        })
        assert voxel["ok"] is True, voxel
        assert voxel["steps"][0]["voxel_size"] == 0.12, voxel
        voxel_mesh = client.tool("blinder_inspect_mesh", {"name": "Voxel"})
        assert voxel_mesh["counts"]["faces"] > 0, voxel_mesh

        quad = client.tool("blinder_mesh_repair", {
            "object": "Quad",
            "pipeline": [{"op": "quad_remesh", "target_faces": 80}],
        })
        assert quad["ok"] is True or quad["error"]["code"] == "MESH_OP_FAILED", quad
        if quad["ok"] is True:
            assert quad["steps"][0]["quads"] >= 1, quad

        local = client.tool("blinder_mesh_compare", {"a": "SphereA", "b": "SphereB"})
        assert local["ok"] is True, local
        # Local coordinates match; object locations differ.
        assert local["stats"]["distance"]["hausdorff_m"] < 1e-6, local
        world = client.tool("blinder_mesh_compare", {
            "a": {"object": "SphereA", "space": "world"},
            "b": {"object": "SphereB", "space": "world"},
        })
        assert world["ok"] is True, world
        assert world["stats"]["space"] == {"a": "world", "b": "world"}
        assert abs(world["stats"]["distance"]["hausdorff_m"] - 0.25) < 1e-4, world

        bbox = client.tool("blinder_mesh_compare", {
            "a": {"object": "SphereA", "space": "world"},
            "b": {"object": "SphereB", "space": "world"},
            "align": "bbox",
        })
        assert bbox["ok"] is True, bbox
        assert bbox["stats"]["align"]["mode"] == "bbox"
        assert bbox["stats"]["distance"]["hausdorff_m"] < 1e-4, bbox
        matrix = bbox["stats"]["align"]["matrix"]
        assert abs(matrix[0][3] + 0.25) < 1e-4, matrix

        icp = client.tool("blinder_mesh_compare", {
            "a": {"object": "SphereA", "space": "world"},
            "b": {"object": "SphereC", "space": "world"},
            "align": {"mode": "icp", "max_iterations": 30, "tolerance": 1e-7},
        })
        assert icp["ok"] is True, icp
        assert icp["stats"]["align"]["mode"] == "icp"
        assert "converged" in icp["stats"]["align"]
        assert "residual" in icp["stats"]["align"]
        assert icp["stats"]["distance"]["hausdorff_m"] < 0.05, icp

        explicit = client.tool("blinder_mesh_compare", {
            "a": {"object": "SphereA", "space": "world"},
            "b": {"object": "SphereB", "space": "world"},
            "align": [
                [1.0, 0.0, 0.0, -0.25],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
                [0.0, 0.0, 0.0, 1.0],
            ],
        })
        assert explicit["ok"] is True, explicit
        assert explicit["stats"]["align"]["mode"] == "matrix"
        assert explicit["stats"]["distance"]["hausdorff_m"] < 1e-4, explicit

        none = client.tool("blinder_mesh_compare", {
            "a": "SphereA",
            "b": "SphereC",
            "align": "none",
        })
        assert none["ok"] is True, none
        default = client.tool("blinder_mesh_compare", {"a": "SphereA", "b": "SphereC"})
        assert abs(
            none["stats"]["distance"]["hausdorff_m"] - default["stats"]["distance"]["hausdorff_m"]
        ) < 1e-9
    finally:
        client.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: mesh_repair_presets_compare_align_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_presets_and_align(blinder_bin)
    print("[PASS] mesh_repair_presets_compare_align_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
