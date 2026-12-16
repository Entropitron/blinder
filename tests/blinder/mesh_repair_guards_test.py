#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for guarded decimate, local self-intersection fix, and denoise.

Takes the blinder binary as argv. run_suite.py appends this file and passes the
binary. It is not pure Python. There is no blinder binary in this checkout, so
py_compile is the local check. This file is not claimed to have run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any


# Unit cubes. A is [0,1]^3. B overlaps A in x by 0.5 and in y/z by 0.75.
# Overlap volume is 0.5 * 0.75 * 0.75. C sits at x=4 and does not touch them.
# Signed volume of each outward cube is 1, so the pair sum is 3 before the union.
_OVERLAP_M3 = 0.5 * 0.75 * 0.75
_VOLUME_BEFORE_M3 = 3.0
_VOLUME_AFTER_M3 = _VOLUME_BEFORE_M3 - _OVERLAP_M3
_MILD_BUDGET_M = 0.05
_RETRY_BUDGET_M = 0.12
_FAR_CORNERS = [
    (4.0, 0.0, 0.0),
    (5.0, 0.0, 0.0),
    (4.0, 1.0, 0.0),
    (5.0, 1.0, 0.0),
    (4.0, 0.0, 1.0),
    (5.0, 0.0, 1.0),
    (4.0, 1.0, 1.0),
    (5.0, 1.0, 1.0),
]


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
import numpy as np
import blinder

def cube(origin):
    x, y, z = origin
    verts = [(x + dx, y + dy, z + dz) for dz in (0.0, 1.0) for dy in (0.0, 1.0) for dx in (0.0, 1.0)]
    faces = [
        (0, 2, 3, 1),
        (4, 5, 7, 6),
        (0, 1, 5, 4),
        (2, 6, 7, 3),
        (0, 4, 6, 2),
        (1, 3, 7, 5),
    ]
    return verts, faces

def shifted(verts, faces, offset):
    return verts, [tuple(index + offset for index in face) for face in faces]

def stamp(name, modifier=True):
    obj = blinder.data.objects[name]
    if modifier:
        obj.modifiers.new(name="KeepMod", type="SUBSURF")
    group = obj.vertex_groups.new(name="keep_me")
    group.add([0], 1.0, "REPLACE")

def duplicate(name, copy_name):
    src = blinder.data.objects[name]
    mesh = src.data.copy()
    obj = blinder.data.objects.new(copy_name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.matrix_world = src.matrix_world.copy()

parts = [cube((0.0, 0.0, 0.0)), cube((0.5, 0.25, 0.25)), cube((4.0, 0.0, 0.0))]
verts = []
faces = []
for origin_verts, origin_faces in parts:
    extra_verts, extra_faces = shifted(origin_verts, origin_faces, len(verts))
    verts.extend(extra_verts)
    faces.extend(extra_faces)
blinder.create_mesh("Overlap", verts, faces)

blinder.create_uv_sphere("GuardSphere", radius=0.5, segments=24, rings=12)
blinder.create_uv_sphere("ScanSphere", radius=0.5, segments=16, rings=8)
blinder.create_uv_sphere("TopoSphere", radius=0.5, segments=12, rings=6)
duplicate("GuardSphere", "GuardSphereRef")

blinder.create_grid("Spike", x_segments=16, y_segments=16, size=1.0)
spike = blinder.data.objects["Spike"]
count = len(spike.data.vertices)
coords = np.empty(count * 3, dtype=np.float64)
spike.data.vertices.foreach_get("co", coords)
coords = coords.reshape(-1, 3)
center = int(np.argmin(np.abs(coords[:, 0]) + np.abs(coords[:, 1])))
coords[center, 2] = 0.4
spike.data.vertices.foreach_set("co", coords.reshape(-1))
spike.data.update()
duplicate("Spike", "SpikeRef")

blinder.create_grid("NoiseGrid", x_segments=8, y_segments=8, size=1.0)
grid = blinder.data.objects["NoiseGrid"]
gcount = len(grid.data.vertices)
gcoords = np.empty(gcount * 3, dtype=np.float64)
grid.data.vertices.foreach_get("co", gcoords)
gcoords = gcoords.reshape(-1, 3)
gcenter = int(np.argmin(np.abs(gcoords[:, 0]) + np.abs(gcoords[:, 1])))
corner = int(np.argmin(gcoords[:, 0] + gcoords[:, 1]))
gcoords[gcenter, 2] = 0.2
grid.data.vertices.foreach_set("co", gcoords.reshape(-1))
grid.data.update()

for name in ("GuardSphere", "Spike", "NoiseGrid", "Overlap", "ScanSphere", "TopoSphere"):
    stamp(name, modifier=name in ("GuardSphere", "Spike"))

mesh = blinder.data.objects["GuardSphere"].data
mesh.calc_loop_triangles()
result = {
    "guard_tris": len(mesh.loop_triangles),
    "spike_index": center,
    "noise_center": gcenter,
    "noise_corner": corner,
    "noise_spike_z": 0.2,
    "noise_corner_co": [float(v) for v in gcoords[corner]],
}
"""


_STACK = r"""
import blinder

obj = blinder.data.objects[NAME]
result = {
    "modifiers": [[mod.name, str(mod.type)] for mod in obj.modifiers],
    "groups": [group.name for group in obj.vertex_groups],
    "temps": [item.name for item in blinder.data.objects if item.name.startswith("_blinder")],
}
"""


_HAUSDORFF = r"""
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import blinder

def surface(name):
    obj = blinder.data.objects[name]
    mesh = obj.data
    mesh.calc_loop_triangles()
    count = len(mesh.vertices)
    coords = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", coords.ravel())
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    if count:
        homo = np.concatenate([coords, np.ones((count, 1), dtype=np.float64)], axis=1)
        world = (homo @ matrix.T)[:, :3]
    else:
        world = coords
    tris = [tuple(int(index) for index in tri.vertices) for tri in mesh.loop_triangles]
    return world, tris

def directed(points, target_pos, target_tris):
    if len(points) == 0:
        return 0.0
    vertices = [Vector((float(point[0]), float(point[1]), float(point[2]))) for point in target_pos]
    tree = BVHTree.FromPolygons(vertices, target_tris, all_triangles=True)
    worst = 0.0
    for point in points:
        found = tree.find_nearest((float(point[0]), float(point[1]), float(point[2])))
        if found is None or found[0] is None:
            return 1e9
        worst = max(worst, float(found[3]))
    return worst

left, left_tris = surface(LEFT)
right, right_tris = surface(RIGHT)
forward = directed(left, right, right_tris)
backward = directed(right, left, left_tris)
result = {"hausdorff_m": float(max(forward, backward)), "triangles": len(right_tris)}
"""


_PAIRS = r"""
import numpy as np
import blinder
from blinder.meshtools.selfx import intersect_report
from blinder.sculpt.mesh import fan_triangles

obj = blinder.data.objects["Overlap"]
mesh = obj.data
count = len(mesh.vertices)
coords = np.empty((count, 3), dtype=np.float64)
mesh.vertices.foreach_get("co", coords.ravel())
face_count = len(mesh.polygons)
starts = np.empty(face_count, dtype=np.int32)
totals = np.empty(face_count, dtype=np.int32)
mesh.polygons.foreach_get("loop_start", starts)
mesh.polygons.foreach_get("loop_total", totals)
loops = np.empty(len(mesh.loops), dtype=np.int32)
mesh.loops.foreach_get("vertex_index", loops)
triangles = fan_triangles(starts, totals, loops)
report = intersect_report(coords, triangles, mode="exact", max_pairs=1000000, ignore_adjacent=True)
corners = np.array(CORNERS, dtype=np.float64)
worst = 0.0
for corner in corners:
    worst = max(worst, float(np.linalg.norm(coords - corner, axis=1).min()))
result = {"pairs": int(report["pairs"]), "far_corner_error_m": worst, "verts": int(count)}
"""


_NOISE = r"""
import numpy as np
import blinder

obj = blinder.data.objects["NoiseGrid"]
count = len(obj.data.vertices)
coords = np.empty((count, 3), dtype=np.float64)
obj.data.vertices.foreach_get("co", coords.ravel())
coords = coords.reshape(-1, 3)
result = {
    "spike_z": float(coords[CENTER, 2]),
    "corner": [float(v) for v in coords[CORNER]],
}
"""


def _stack(client: McpClient, name: str) -> dict:
    return client.python(f"NAME = {name!r}\n" + _STACK)


def _hausdorff(client: McpClient, left: str, right: str) -> dict:
    return client.python(f"LEFT = {left!r}\nRIGHT = {right!r}\n" + _HAUSDORFF)


def _no_abort(payload: dict) -> None:
    tripped = payload.get("guards", {}).get("tripped", [])
    assert not any(item.get("action") == "aborted" for item in tripped), payload


def test_mesh_repair_guards(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "mesh-repair-guards-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        listed = next(tool for tool in tools if tool["name"] == "blinder_mesh_repair")
        description = listed["description"]
        assert "denoise calls sculpt detail_smooth" in description, description
        assert "decimate calls optimize._apply_decimate_modifier" in description, description
        assert "local_retriangulate" in description, description
        assert "remove_internal stays later" in description, description

        fixture = client.python(_SETUP)
        target = max(8, int(fixture["guard_tris"] * 0.8))
        sphere_before = _stack(client, "GuardSphere")
        spike_before = _stack(client, "Spike")
        assert sphere_before["modifiers"] == [["KeepMod", "SUBSURF"]], sphere_before
        assert sphere_before["groups"] == ["keep_me"]
        assert sphere_before["temps"] == []

        mild = client.tool("blinder_mesh_repair", {
            "object": "GuardSphere",
            "pipeline": [{"op": "decimate", "target_tris": target, "error_budget": _MILD_BUDGET_M}],
            "guards": {"require_silhouette_iou": {"min": 0.95, "cameras": "canonical6"}},
        })
        assert mild["ok"] is True and mild["committed"] is True, mild
        _no_abort(mild)
        mild_step = mild["steps"][0]
        assert mild_step["op"] == "decimate"
        assert mild_step["counts"]["hausdorff_m"] <= _MILD_BUDGET_M, mild_step
        assert mild_step["counts"]["faces_removed"] > 0, mild_step
        assert mild_step["triangles"] < fixture["guard_tris"], mild_step
        measured = _hausdorff(client, "GuardSphereRef", "GuardSphere")
        assert measured["hausdorff_m"] <= _MILD_BUDGET_M + 1e-6, measured
        assert measured["triangles"] < fixture["guard_tris"], measured
        assert _stack(client, "GuardSphere") == sphere_before

        retry = client.tool("blinder_mesh_repair", {
            "object": "Spike",
            "pipeline": [{"op": "decimate", "target_tris": 4, "error_budget": _RETRY_BUDGET_M, "quality": "balanced"}],
            "guards": {"require_silhouette_iou": {"min": 0.8, "cameras": "canonical6"}},
        })
        assert retry["ok"] is True and retry["committed"] is True, retry
        _no_abort(retry)
        retry_step = retry["steps"][0]
        attempts = retry_step["attempts"]
        assert len(attempts) >= 2, retry_step
        assert attempts[0]["within_budget"] is False, attempts
        assert attempts[-1]["within_budget"] is True, attempts
        assert attempts[-1]["ratio"] > attempts[0]["ratio"], attempts
        assert retry_step["counts"]["hausdorff_m"] <= _RETRY_BUDGET_M, retry_step
        assert any(item.get("action") == "retried" for item in retry["guards"]["tripped"]), retry["guards"]
        spike_measured = _hausdorff(client, "SpikeRef", "Spike")
        assert spike_measured["hausdorff_m"] <= _RETRY_BUDGET_M + 1e-6, spike_measured
        spike_after = _stack(client, "Spike")
        assert spike_after == spike_before, spike_after
        assert "_blinder_repair_guard" not in spike_after["groups"]
        assert "BlinderDecimate" not in [name for name, _kind in spike_after["modifiers"]]
        assert spike_after["temps"] == []

        fixed = client.tool("blinder_mesh_repair", {
            "object": "Overlap",
            "pipeline": [{"op": "fix_self_intersections", "method": "local_retriangulate"}],
        })
        assert fixed["ok"] is True and fixed["committed"] is True, fixed
        _no_abort(fixed)
        fix_step = fixed["steps"][0]
        assert fix_step["pairs_before"] > 0, fix_step
        assert fix_step["pairs_after"] == 0, fix_step
        assert fix_step["components_kept"] >= 1, fix_step
        assert fix_step["components_rebuilt"] >= 2, fix_step
        assert abs(fix_step["volume_before_m3"] - _VOLUME_BEFORE_M3) < 1e-3, fix_step
        assert abs(fix_step["volume_after_m3"] - _VOLUME_AFTER_M3) < 0.005 * (_VOLUME_BEFORE_M3 - 1.0 - _OVERLAP_M3), fix_step
        assert fix_step["volume_delta_m3"] < 0.0, fix_step
        assert abs(fix_step["volume_delta_m3"] - (fix_step["volume_after_m3"] - fix_step["volume_before_m3"])) < 1e-9
        recounted = client.python(f"CORNERS = {_FAR_CORNERS!r}\n" + _PAIRS)
        assert recounted["pairs"] == 0, recounted
        assert recounted["far_corner_error_m"] < 1e-5, recounted
        overlap_stack = _stack(client, "Overlap")
        assert overlap_stack["temps"] == []
        assert "BlinderRepairSelfX" not in [name for name, _kind in overlap_stack["modifiers"]]

        denoised = client.tool("blinder_mesh_repair", {
            "object": "NoiseGrid",
            "pipeline": [{
                "op": "denoise",
                "method": "frequency_split",
                "scale": 0.125,
                "strength": 1.0,
            }],
        })
        assert denoised["ok"] is True and denoised["committed"] is True, denoised
        _no_abort(denoised)
        denoise_step = denoised["steps"][0]
        assert denoise_step["op"] == "denoise"
        assert denoise_step["kernel"] == "detail_smooth"
        assert denoise_step["method"] == "frequency_split"
        assert denoise_step["counts"]["verts_moved"] > 0, denoise_step
        noise = client.python(
            f"CENTER = {fixture['noise_center']}\nCORNER = {fixture['noise_corner']}\n" + _NOISE
        )
        assert noise["spike_z"] < fixture["noise_spike_z"] * 0.5, noise
        corner_delta = max(abs(a - b) for a, b in zip(noise["corner"], fixture["noise_corner_co"]))
        assert corner_delta < 1e-8, noise
        bilateral = client.tool("blinder_mesh_repair", {
            "object": "NoiseGrid",
            "pipeline": [{"op": "denoise", "method": "bilateral"}],
        })
        assert bilateral["ok"] is False and bilateral["error"]["code"] == "INVALID_PARAM", bilateral
        assert "frequency_split" in bilateral["error"]["message"], bilateral

        scan = client.tool("blinder_mesh_repair", {
            "object": "ScanSphere",
            "preset": "scan",
            "dry_run": True,
        })
        assert scan["ok"] is True and scan["committed"] is False, scan
        scan_ops = [step["op"] for step in scan["pipeline"]["resolved"]]
        assert scan_ops == [
            "weld",
            "remove_floaters",
            "fix_non_manifold",
            "fill_holes",
            "fix_normals",
            "fix_self_intersections",
            "denoise",
            "decimate",
        ], scan_ops
        assert not any(warning["code"] == "STEP_LATER" for warning in scan["warnings"]), scan["warnings"]
        ran = next(step for step in scan["steps"] if step["op"] == "denoise")
        assert ran["kernel"] == "detail_smooth", ran

        topo = client.tool("blinder_sculpt_topology", {
            "object": "TopoSphere",
            "action": "fix",
            "pipeline": [{"op": "decimate", "ratio": 1.0, "error_budget": 0.5}],
        })
        assert topo["ok"] is True, topo

        for later in (
            "remove_internal",
            "voxel_remesh",
            "quad_remesh",
            "close_shell",
            "recenter",
            "triangulate",
            "quadify",
        ):
            refused = client.tool("blinder_mesh_repair", {
                "object": "ScanSphere",
                "pipeline": [{"op": later}],
            })
            assert refused["ok"] is False and refused["committed"] is False, refused
            assert refused["error"]["code"] == "INVALID_PARAM", refused
            assert "later" in refused["error"]["message"], refused
        unknown = client.tool("blinder_mesh_repair", {
            "object": "ScanSphere",
            "pipeline": [{"op": "not_an_op"}],
        })
        assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
        assert "decimate" in unknown["error"]["message"], unknown
        game = client.tool("blinder_mesh_repair", {"object": "ScanSphere", "preset": "game_ready"})
        assert game["ok"] is False and game["error"]["code"] == "INVALID_PARAM", game
        assert "later" in game["error"]["message"], game
    finally:
        client.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: mesh_repair_guards_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_mesh_repair_guards(blinder_bin)
    print("[PASS] mesh_repair_guards_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
