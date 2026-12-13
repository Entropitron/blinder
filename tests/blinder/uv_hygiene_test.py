#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UV tools, UV quality checks, mesh repair, and Scene IR fields the loader already reads.

Usage:
    python3 tests/blinder/uv_hygiene_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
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
        self._stderr: list[str] = []
        self._next_id = 0

        def _out() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _err() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr.append(line)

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
            raise AssertionError(f"EOF during {method}\n{''.join(self._stderr)}")
        return json.loads(line)

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments})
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


def _compile_cube(client: StdioJsonRpcClient, name: str) -> None:
    _ok(
        client.tool(
            "blinder_compile_scene",
            {
                "spec": {
                    "schema_version": "1.0",
                    "name": name,
                    "objects": [{"name": name, "kind": "cube", "location": [0, 0, 0]}],
                }
            },
        ),
        name,
    )


def test_uv_hygiene(blinder_bin: str) -> None:
    client = StdioJsonRpcClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "uv", "version": "1"}},
        )
        assert "result" in init, init
        client.call("notifications/initialized", notify=True)
        names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
        assert "blinder_uv" in names, names

        _ok(client.tool("blinder_scene_reset", {}), "reset")
        _compile_cube(client, "UvBox")
        actions = [
            {"action": "smart_project", "target": "UvBox"},
            {"action": "unwrap", "target": "UvBox"},
            {"action": "cube_project", "target": "UvBox"},
            {"action": "cylinder_project", "target": "UvBox"},
            {"action": "sphere_project", "target": "UvBox"},
            {"action": "average_islands_scale", "target": "UvBox"},
            {"action": "minimize_stretch", "target": "UvBox", "iterations": 4},
            {"action": "pack", "target": "UvBox", "margin": 0.02},
            {"action": "seams_from_islands", "target": "UvBox"},
            {"action": "texel_density", "target": "UvBox", "density": 256, "texture_size": 256},
        ]
        for args in actions:
            data = _ok(client.tool("blinder_uv", args), args["action"])
            assert data.get("action") == args["action"] or args["action"] == "seams_from_islands" or "seam_edges" in data or "after" in data, data
        seams = _ok(client.tool("blinder_uv", {"action": "seams_from_islands", "target": "UvBox"}), "seams")
        assert seams["seam_edges"] > 0, seams
        density = _ok(
            client.tool("blinder_uv", {"action": "texel_density", "target": "UvBox", "density": 128, "texture_size": 256}),
            "density",
        )
        median = float(density["after"]["median"])
        assert abs(median - 128.0) / 128.0 < 0.2, density

        inspected = _ok(client.tool("blinder_inspect_mesh", {"name": "UvBox"}), "inspect")
        assert inspected["uvs"]["has_uvs"] is True, inspected["uvs"]
        assert "overlapping_uv_faces" in inspected["uvs"], inspected["uvs"]
        assert "stretch" in inspected["uvs"] and "texel_density" in inspected["uvs"]

        overlap_code = """
import blinder
from blinder.uv_islands import overlapping_uv_faces
tri = [(0, 0), (1, 0), (0, 1)]
assert overlapping_uv_faces([tri, [(1, 0), (1, 1), (0, 1)]]) == 0
assert overlapping_uv_faces([tri, tri[::-1], tri]) == 3
assert overlapping_uv_faces([tri, [(0, 0), (100000, 0), (0, 100000)]]) == 2
assert overlapping_uv_faces([tri, [(0, 0), (0, 0), (0, 0)]]) == 0
mesh = blinder.data.objects['UvBox'].data
uv = mesh.uv_layers.active.data
for poly in mesh.polygons:
    box = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    if poly.index == 1:
        box = ((0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75))
    elif poly.index > 1:
        origin = 3.0 + poly.index
        box = ((origin, 0.0), (origin + 0.2, 0.0), (origin + 0.2, 0.2), (origin, 0.2))
    for slot, loop_index in enumerate(poly.loop_indices):
        uv[loop_index].uv = box[slot % 4]
result = len(mesh.polygons)
"""
        stacked = _ok(client.tool("blinder_run_python", {"code": overlap_code}), "stack uvs")
        assert stacked["ok"] is True, stacked
        stacked_inspect = _ok(client.tool("blinder_inspect_mesh", {"name": "UvBox"}), "overlap inspect")
        assert stacked_inspect["uvs"]["overlapping_uv_faces"] > 0, stacked_inspect["uvs"]
        qa = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "preset": "raw_mesh",
                    "rules": {"disallow_overlapping_uvs": "error"},
                },
            ),
            "qa",
        )
        assert qa["passed"] is False, qa
        assert any(item["code"] == "overlapping_uvs" for item in qa["findings"]), qa["findings"]

        _ok(client.tool("blinder_scene_reset", {}), "reset")
        broken = """
import bmesh, blinder
mesh = blinder.data.meshes.new('Broken')
obj = blinder.data.objects.new('Broken', mesh)
blinder.context.scene.collection.objects.link(obj)
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0)
bm.faces.ensure_lookup_table()
bmesh.ops.delete(bm, geom=[bm.faces[0]], context='FACES')
verts = [bm.verts.new((3.0, 0.0, 0.0)), bm.verts.new((3.05, 0.0, 0.0)), bm.verts.new((3.0, 0.05, 0.0))]
bm.faces.new(verts)
for face in bm.faces:
    face.normal_flip()
bm.to_mesh(mesh)
bm.free()
mesh.update()
result = {'faces': len(mesh.polygons)}
"""
        made = _ok(client.tool("blinder_run_python", {"code": broken}), "broken")
        assert made["ok"] is True, made
        before = _ok(client.tool("blinder_inspect_mesh", {"name": "Broken", "evaluated": False}), "before repair")
        assert before["topology"]["boundary_edges"] > 0, before["topology"]
        assert before["topology"]["connected_components"] > 1, before["topology"]
        repaired = _ok(
            client.tool(
                "blinder_optimize_mesh",
                {
                    "action": "repair",
                    "target": "Broken",
                    "fill_holes": True,
                    "hole_sides": 4,
                    "min_island_faces": 6,
                    "fix_flipped": True,
                    "dissolve_degenerate": True,
                },
            ),
            "repair",
        )
        assert repaired["components_after"] == 1, repaired
        assert repaired["holes_filled"] > 0, repaired
        after = _ok(client.tool("blinder_inspect_mesh", {"name": "Broken", "evaluated": False}), "after repair")
        assert after["topology"]["boundary_edges"] == 0, after["topology"]
        assert after["topology"]["connected_components"] == 1, after["topology"]
        assert after["metrics"]["inverted_normals_suspected"] is False, after["metrics"]

        _ok(client.tool("blinder_scene_reset", {}), "reset")
        ir = _ok(
            client.tool(
                "blinder_compile_scene",
                {
                    "spec": {
                        "schema_version": "1.0",
                        "name": "IrFields",
                        "objects": [
                            {
                                "name": "Quad",
                                "kind": "mesh",
                                "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                                "faces": [[0, 1, 2, 3]],
                                "scale": [2, 2, 2],
                                "apply_scale": True,
                                "shade_smooth": True,
                                "uvs": [[0, 0], [1, 0], [1, 1], [0, 1]],
                            }
                        ],
                    }
                },
            ),
            "scene ir",
        )
        assert any(obj.get("name") == "Quad" for obj in ir.get("objects", []) ) or ir.get("ok", True) is not False
        quad = _ok(client.tool("blinder_inspect_mesh", {"name": "Quad", "evaluated": False}), "quad")
        assert quad["transform"]["scale"] == [1.0, 1.0, 1.0], quad["transform"]
        assert quad["shading"]["smooth_face_ratio"] == 1.0, quad["shading"]
        assert quad["uvs"]["has_uvs"] is True, quad["uvs"]
        print("[PASS] uv tools, overlap QA, repair, and scene IR uvs/apply_scale/shade_smooth")
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: missing {args.blinder_bin}", file=sys.stderr)
        return 2
    test_uv_hygiene(args.blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
