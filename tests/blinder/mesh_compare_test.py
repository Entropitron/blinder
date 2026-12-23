#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for the read-only blinder_mesh_compare tool.

There is no local blinder binary in the unit checkout. This file is the proof
the plan names; py_compile is the local check. It is not claimed to have run.
"""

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


# Float32 coordinate digests of the meshes this test compares. compare() must
# not write positions, so the digests stay bit-equal.
_DIGEST = r"""
import hashlib
import numpy as np
import blinder

def digest(name):
    obj = blinder.data.objects[name]
    count = len(obj.data.vertices)
    coords = np.empty(count * 3, dtype=np.float32)
    if count:
        obj.data.vertices.foreach_get("co", coords)
    return hashlib.sha256(coords.tobytes()).hexdigest()

names = ["Sphere", "SphereSub", "SphereShift"]
result = {name: digest(name) for name in names}
"""


_SETUP = r"""
import math

import numpy as np

import blinder

RADIUS = 0.5

def copy_mesh(src, name):
    mesh = src.data.copy()
    mesh.name = name + "_Mesh"
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.location = (0.0, 0.0, 0.0)
    obj.rotation_euler = (0.0, 0.0, 0.0)
    obj.scale = (1.0, 1.0, 1.0)
    return obj

def max_edge(obj):
    mesh = obj.data
    count = len(mesh.vertices)
    coords = np.empty(count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1, 3)
    edge_count = len(mesh.edges)
    edges = np.empty(edge_count * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges)
    edges = edges.reshape(-1, 2)
    lengths = np.linalg.norm(coords[edges[:, 0]] - coords[edges[:, 1]], axis=1)
    return float(lengths.max())

blinder.clear_scene()
blinder.create_empty("EmptyMarker")
sphere = blinder.create_uv_sphere("Sphere", radius=RADIUS, segments=32, rings=16, calc_uvs=False)
sphere.location = (0.0, 0.0, 0.0)
sphere.rotation_euler = (0.0, 0.0, 0.0)
sphere.scale = (1.0, 1.0, 1.0)
coarse_edge = max_edge(sphere)
half = coarse_edge * 0.5
# Chord sagitta: a new vertex projected from an edge midpoint back to the
# sphere is this far from the coarse edge. Longest edge, largest sagitta.
sagitta = RADIUS - math.sqrt(max(RADIUS * RADIUS - half * half, 0.0))

# One cut per coarse edge. New vertices are the edge midpoints projected back
# onto the sphere, so each one sits at most `sagitta` off the coarse surface.
# A face-center vertex from subdivide_edges can sit farther out than that.
def edge_split_sphere(src, name, radius):
    mesh = src.data
    count = len(mesh.vertices)
    coords = np.empty(count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1, 3)
    edge_count = len(mesh.edges)
    edges = np.empty(edge_count * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges)
    edges = edges.reshape(-1, 2)
    face_count = len(mesh.polygons)
    starts = np.empty(face_count, dtype=np.int32)
    totals = np.empty(face_count, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loops)
    edge_key = {}
    midpoints = []
    for a, b in edges.tolist():
        key = (a, b) if a < b else (b, a)
        if key in edge_key:
            continue
        mid = coords[key[0]] + coords[key[1]]
        norm = float(np.linalg.norm(mid))
        if norm > 0.0:
            mid = mid * (radius / norm)
        edge_key[key] = count + len(midpoints)
        midpoints.append((float(mid[0]), float(mid[1]), float(mid[2])))
    faces = []
    for start, total in zip(starts.tolist(), totals.tolist()):
        ring = [int(loops[int(start) + i]) for i in range(int(total))]
        mids = []
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            key = (a, b) if a < b else (b, a)
            mids.append(edge_key[key])
        if len(ring) == 4:
            a, b, c, d = ring
            ab, bc, cd, da = mids
            faces.append((a, ab, da))
            faces.append((b, bc, ab))
            faces.append((c, cd, bc))
            faces.append((d, da, cd))
            faces.append((ab, bc, cd, da))
        elif len(ring) == 3:
            a, b, c = ring
            ab, bc, ca = mids
            faces.append((a, ab, ca))
            faces.append((b, bc, ab))
            faces.append((c, ca, bc))
            faces.append((ab, bc, ca))
        else:
            raise RuntimeError(f"unexpected face size {len(ring)}")
    verts = [(float(p[0]), float(p[1]), float(p[2])) for p in coords] + midpoints
    blinder.create_mesh(name, verts, faces)
    return "edge_midpoint"

method = edge_split_sphere(sphere, "SphereSub", RADIUS)
sub = blinder.data.objects["SphereSub"]

shift = copy_mesh(sphere, "SphereShift")
count = len(shift.data.vertices)
coords = np.empty(count * 3, dtype=np.float32)
shift.data.vertices.foreach_get("co", coords)
coords = coords.reshape(-1, 3)
coords[:, 0] += np.float32(0.1)
shift.data.vertices.foreach_set("co", np.ascontiguousarray(coords, dtype=np.float32).ravel())
shift.data.update()

result = {
    "sagitta_m": sagitta,
    "max_edge_m": coarse_edge,
    "subdivide": method,
    "sphere_verts": len(sphere.data.vertices),
    "sub_verts": len(sub.data.vertices),
    "shift_verts": len(shift.data.vertices),
    "shift_location": [float(axis) for axis in shift.location],
}
"""


def test_mesh_compare(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "mesh-compare-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_mesh_stats" in names
        assert "blinder_mesh_compare" in names
        listed = next(tool for tool in tools if tool["name"] == "blinder_mesh_compare")
        description = listed["description"]
        for word in ("hausdorff", "chamfer", "closest"):
            assert word in description, description
        assert listed["annotations"]["readOnlyHint"] is True

        fixture = client.python(_SETUP)
        print(
            f"subdivide={fixture['subdivide']} sagitta_m={fixture['sagitta_m']} "
            f"max_edge_m={fixture['max_edge_m']} "
            f"verts {fixture['sphere_verts']} -> {fixture['sub_verts']}"
        )
        assert fixture["sub_verts"] != fixture["sphere_verts"]
        assert fixture["shift_location"] == [0.0, 0.0, 0.0]
        assert fixture["sagitta_m"] > 0.0
        before = client.python(_DIGEST)

        subdivided = client.tool("blinder_mesh_compare", {"a": "Sphere", "b": "SphereSub"})
        assert subdivided["ok"] is True
        assert subdivided["committed"] is False
        assert subdivided["device"]["used"] == "cpu"
        assert subdivided["device"]["name"] == "cpu"
        assert subdivided["device"]["queued_ms"] == 0
        assert subdivided["device"]["threads"] == 1
        assert subdivided["guards"]["tripped"] == []
        assert subdivided["determinism"]["base_hash"] == subdivided["determinism"]["result_hash"]
        distance = subdivided["stats"]["distance"]
        assert subdivided["stats"]["a"]["vertices"] != subdivided["stats"]["b"]["vertices"]
        assert distance["approximate"] is False
        hausdorff = distance["hausdorff_m"]
        print(f"hausdorff_m={hausdorff} bound_m={fixture['sagitta_m'] + 1e-6}")
        assert hausdorff > 0.0
        assert hausdorff <= fixture["sagitta_m"] + 1e-6
        assert distance["chamfer_m"] <= hausdorff + 1e-12
        for side in ("a_to_b", "b_to_a"):
            for key in ("mean", "rms", "max", "within_tol_pct"):
                assert key in distance[side]
        assert isinstance(subdivided["stats"]["volume"]["volume_valid"], bool)
        assert client.python(_DIGEST) == before

        shifted = client.tool("blinder_mesh_compare", {
            "a": "Sphere",
            "b": "SphereShift",
            "correspondence": "index",
            "seed": 7,
            "dry_run": True,
            "request_id": "shift-1",
        })
        assert shifted["ok"] is True
        assert shifted["committed"] is False
        assert shifted["device"]["used"] == "cpu"
        assert shifted["request_id"] == "shift-1"
        assert shifted["determinism"]["seed"] == 7
        assert shifted["determinism"]["base_hash"] == shifted["determinism"]["result_hash"]
        per_vertex = shifted["stats"]["per_vertex"]
        assert abs(per_vertex["max_m"] - 0.1) < 1e-6
        assert abs(shifted["stats"]["distance"]["hausdorff_m"] - 0.1) < 1e-6
        assert shifted["stats"]["distance"]["hausdorff_m"] == per_vertex["max_m"]
        assert shifted["stats"]["volume"]["volume_valid"] is True
        sculpt = client.tool("blinder_sculpt_measure", {
            "object": "Sphere",
            "compare": {"with": "SphereShift"},
        })
        assert sculpt["ok"] is True, sculpt
        reference = sculpt["compare"]
        for key in ("max_m", "mean_m", "p95_m", "verts_moved"):
            assert per_vertex[key] == reference[key], (key, per_vertex[key], reference[key])

        # Index pairing: every vertex was translated by the same baked offset,
        # so a half-space mean is that offset. Closest-point distance is not.
        region = client.tool("blinder_mesh_compare", {
            "a": "Sphere",
            "b": "SphereShift",
            "correspondence": "index",
            "regions": [{
                "name": "plus_x",
                "region": {
                    "volume": {
                        "half_space": {
                            "point": [0.0, 0.0, 0.0],
                            "normal": [-1.0, 0.0, 0.0],
                        },
                    },
                },
            }],
        })
        assert region["ok"] is True, region
        block = region["stats"]["per_region"][0]
        assert block["name"] == "plus_x"
        assert 0 < block["verts_a"] < region["stats"]["a"]["vertices"]
        assert abs(block["a_to_b_mean_m"] - 0.1) < 1e-4

        assert client.python(_DIGEST) == before

        mismatch = client.tool("blinder_mesh_compare", {
            "a": "Sphere",
            "b": "SphereSub",
            "correspondence": "index",
        })
        assert mismatch["ok"] is False
        assert mismatch["committed"] is False
        assert mismatch["error"]["code"] == "COMPARE_TOPOLOGY_MISMATCH"
        details = mismatch["error"]["details"]
        assert details["a_vertices"] != details["b_vertices"]
        assert details["a_vertices"] == fixture["sphere_verts"]
        assert details["b_vertices"] == fixture["sub_verts"]

        missing = client.tool("blinder_mesh_compare", {"a": "NoSuchMesh", "b": "Sphere"})
        assert missing["ok"] is False
        assert missing["error"]["code"] == "OBJECT_NOT_FOUND"
        empty = client.tool("blinder_mesh_compare", {"a": "EmptyMarker", "b": "Sphere"})
        assert empty["ok"] is False
        assert empty["error"]["code"] == "NOT_A_MESH"

        is_error, _payload = client.tool_raw(
            "blinder_mesh_compare",
            {"a": "Sphere", "b": "SphereShift", "not_a_field": 1},
        )
        assert is_error is True

        bad_align = client.tool("blinder_mesh_compare", {
            "a": "Sphere",
            "b": "SphereShift",
            "align": "icp_rigid",
        })
        assert bad_align["ok"] is False
        assert bad_align["committed"] is False
        assert bad_align["error"]["code"] == "INVALID_PARAM"
        assert "align" in bad_align["error"]["message"] or bad_align["error"]["path"] == "align"

        for key, value in (
            ("voxel", {"res": 32}),
            ("views", {"cameras": "canonical6"}),
            ("renders", [{"mode": "heatmap_a"}]),
            ("write_fields", {"a": "dist"}),
        ):
            is_error, payload = client.tool_raw(
                "blinder_mesh_compare",
                {"a": "Sphere", "b": "SphereShift", key: value},
            )
            if is_error:
                continue
            assert payload["ok"] is False, key
            assert payload["committed"] is False
            assert payload["error"]["code"] == "INVALID_PARAM"
            assert key in payload["error"]["message"]

        later_metric = client.tool("blinder_mesh_compare", {
            "a": "Sphere",
            "b": "SphereShift",
            "metrics": ["silhouette_iou"],
        })
        assert later_metric["ok"] is False
        assert later_metric["error"]["code"] == "INVALID_PARAM"
        assert "later" in later_metric["error"]["message"]

        filed = client.tool("blinder_mesh_compare", {"a": {"file": "box.obj"}, "b": "Sphere"})
        assert filed["ok"] is False
        assert filed["error"]["code"] == "INVALID_PARAM"
        assert "later" in filed["error"]["message"]
        world = client.tool("blinder_mesh_compare", {
            "a": {"object": "Sphere", "space": "world"},
            "b": "SphereShift",
        })
        assert world["ok"] is True, world
        assert world["committed"] is False
        assert world["stats"]["space"]["a"] == "world"
        local_shift = client.tool("blinder_mesh_compare", {"a": "Sphere", "b": "SphereShift"})
        assert abs(
            world["stats"]["distance"]["hausdorff_m"] - local_shift["stats"]["distance"]["hausdorff_m"]
        ) < 1e-6
        aligned = client.tool("blinder_mesh_compare", {
            "a": "Sphere",
            "b": "SphereShift",
            "align": "bbox",
        })
        assert aligned["ok"] is True, aligned
        assert aligned["stats"]["align"]["mode"] == "bbox"
        assert len(aligned["stats"]["align"]["matrix"]) == 4
        assert aligned["stats"]["distance"]["hausdorff_m"] < 1e-5

        assert client.python(_DIGEST) == before
    finally:
        client.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: mesh_compare_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_mesh_compare(blinder_bin)
    print("[PASS] mesh_compare_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
