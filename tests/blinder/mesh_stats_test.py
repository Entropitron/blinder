#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for the read-only blinder_mesh_stats tool.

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


_DIGEST = r"""
import hashlib
import numpy as np
import blinder

names = sorted(obj.name for obj in blinder.data.objects)
name_hash = hashlib.sha256("\n".join(names).encode()).hexdigest()
positions = []
for obj in sorted(blinder.data.objects, key=lambda item: item.name):
    if obj.type != "MESH" or obj.data is None:
        continue
    count = len(obj.data.vertices)
    coords = np.empty(count * 3, dtype=np.float32)
    if count:
        obj.data.vertices.foreach_get("co", coords)
    positions.append([obj.name, hashlib.sha256(coords.tobytes()).hexdigest()])
result = {"names": name_hash, "positions": positions}
"""


_SETUP = r"""
import hashlib
import math

import bmesh
import numpy as np

import blinder

def local_coords(obj):
    count = len(obj.data.vertices)
    coords = np.empty((count, 3), dtype=np.float64)
    if count:
        obj.data.vertices.foreach_get("co", coords.ravel())
    # Identity rotation and scale: baking location into the coordinates keeps
    # component volume (object space) equal to inspect volume (world space).
    return coords + np.asarray(obj.location, dtype=np.float64)

def polygons(obj):
    return [[int(index) for index in poly.vertices] for poly in obj.data.polygons]

def join(name, objects):
    vertices = []
    faces = []
    for obj in objects:
        base = len(vertices)
        vertices.extend(local_coords(obj).tolist())
        for face in polygons(obj):
            faces.append([index + base for index in face])
    return blinder.create_mesh(name, vertices, faces)

def remove(name):
    obj = blinder.data.objects[name]
    mesh = obj.data
    blinder.data.objects.remove(obj, do_unlink=True)
    if mesh is not None and mesh.users == 0:
        blinder.data.meshes.remove(mesh)

def make_torus():
    if hasattr(bmesh.ops, "create_torus"):
        mesh = blinder.data.meshes.new("Torus_Mesh")
        bm = bmesh.new()
        built = False
        try:
            try:
                bmesh.ops.create_torus(
                    bm,
                    major_segments=16,
                    minor_segments=8,
                    major_radius=1.0,
                    minor_radius=0.25,
                    calc_uvs=False,
                )
            except TypeError:
                bm.clear()
                bmesh.ops.create_torus(
                    bm,
                    major_segments=16,
                    minor_segments=8,
                    major_radius=1.0,
                    minor_radius=0.25,
                )
            if len(bm.verts) > 0:
                bm.to_mesh(mesh)
                built = True
        except Exception:
            built = False
        bm.free()
        if built:
            obj = blinder.data.objects.new("Torus", mesh)
            blinder.context.scene.collection.objects.link(obj)
            obj.location = (0.0, 0.0, 0.0)
            obj.rotation_euler = (0.0, 0.0, 0.0)
            obj.scale = (1.0, 1.0, 1.0)
            return "create_torus"
        if mesh.users == 0:
            blinder.data.meshes.remove(mesh)
    major, minor = 1.0, 0.25
    nu, nv = 12, 8
    verts = []
    for i in range(nu):
        theta = 2.0 * math.pi * i / nu
        for j in range(nv):
            phi = 2.0 * math.pi * j / nv
            ring = major + minor * math.cos(phi)
            verts.append((ring * math.cos(theta), ring * math.sin(theta), minor * math.sin(phi)))
    faces = []
    for i in range(nu):
        for j in range(nv):
            a = i * nv + j
            b = i * nv + (j + 1) % nv
            c = ((i + 1) % nu) * nv + (j + 1) % nv
            d = ((i + 1) % nu) * nv + j
            faces.append((a, b, c, d))
    blinder.create_mesh("Torus", verts, faces)
    return "parametric"

blinder.clear_scene()
blinder.create_uv_sphere("Sphere", radius=0.5, segments=64, rings=32, calc_uvs=False)
blinder.create_uv_sphere("Curvature", radius=0.5, segments=32, rings=16, calc_uvs=False)
blinder.create_empty("EmptyMarker")
blinder.create_cube("Solid", size=1.0, calc_uvs=False)

radii = [0.5, 0.35, 0.25]
centers = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (4.0, 0.0, 0.0)]
sources = []
for index, (radius, center) in enumerate(zip(radii, centers)):
    sources.append(
        blinder.create_uv_sphere(
            f"Part{index}",
            radius=radius,
            segments=160,
            rings=80,
            location=center,
            calc_uvs=False,
        )
    )
join("Parts", sources)
for src in sources:
    remove(src.name)

# 0.05% of the main volume, not touching. A 1 cm gap is below 0.02 * the
# bounding-box diagonal of an r=0.5 sphere (about 3.6 cm), so step the gap
# up from 1 cm until the floater rule is satisfied.
main_r = 0.5
frac = 0.0005
tiny_r = main_r * (frac ** (1.0 / 3.0))
main = blinder.create_uv_sphere("FloaterMain", radius=main_r, segments=64, rings=32, calc_uvs=False)
tiny = blinder.create_uv_sphere("FloaterTiny", radius=tiny_r, segments=64, rings=32, calc_uvs=False)
main_co = local_coords(main)
tiny_co = local_coords(tiny)
main_max_x = float(main_co[:, 0].max())
tiny_min_x = float(tiny_co[:, 0].min())

def diagonal(gap):
    delta = main_max_x + gap - tiny_min_x
    moved = tiny_co + np.array([delta, 0.0, 0.0])
    stacked = np.vstack([main_co, moved])
    return float(np.linalg.norm(stacked.max(axis=0) - stacked.min(axis=0)))

gap = 0.01
while gap <= 0.02 * diagonal(gap) + 1e-9:
    gap += 0.01
    if gap > 1.0:
        break
tiny.location = (main_max_x + gap - tiny_min_x, 0.0, 0.0)
join("Floater", [main, tiny])
remove(main.name)
remove(tiny.name)

inner = blinder.create_uv_sphere("Inner", radius=tiny_r, segments=16, rings=8, calc_uvs=False)
enclosed_main = blinder.create_uv_sphere("EnclosedMain", radius=main_r, segments=32, rings=16, calc_uvs=False)
join("Enclosed", [enclosed_main, inner])
remove(enclosed_main.name)
remove(inner.name)

near_tiny = blinder.create_uv_sphere("NearTiny", radius=tiny_r, segments=16, rings=8, calc_uvs=False)
near_main = blinder.create_uv_sphere("NearMain", radius=main_r, segments=32, rings=16, calc_uvs=False)
near_gap = 0.005
near_tiny.location = (
    float(local_coords(near_main)[:, 0].max()) + near_gap - float(local_coords(near_tiny)[:, 0].min()),
    0.0,
    0.0,
)
join("Near", [near_main, near_tiny])
remove(near_main.name)
remove(near_tiny.name)

collapsed = blinder.create_uv_sphere("Collapsed", radius=0.5, segments=16, rings=8, calc_uvs=False)
bm = bmesh.new()
bm.from_mesh(collapsed.data)
bm.faces.ensure_lookup_table()
tri = next(face for face in bm.faces if len(face.verts) == 3)
verts = list(tri.verts)
verts[2].co = verts[0].co.copy()
bm.to_mesh(collapsed.data)
collapsed.data.update()
bm.free()

torus_method = make_torus()

holes = blinder.create_cube("Holes", size=1.0, calc_uvs=False)
bm = bmesh.new()
bm.from_mesh(holes.data)
bm.faces.ensure_lookup_table()
chosen = None
face_list = list(bm.faces)
for i in range(len(face_list)):
    for j in range(i + 1, len(face_list)):
        shared = any(edge in face_list[j].edges for edge in face_list[i].edges)
        if not shared:
            chosen = (face_list[i], face_list[j])
            break
    if chosen is not None:
        break
if chosen is None:
    raise RuntimeError("cube has no pair of faces that do not share an edge")
bmesh.ops.delete(bm, geom=list(chosen), context="FACES")
bm.to_mesh(holes.data)
holes.data.update()
bm.free()

pen_a = blinder.create_cube("PenA", size=1.0, calc_uvs=False)
pen_b = blinder.create_cube("PenB", size=1.0, location=(0.5, 0.25, 0.1), calc_uvs=False)
join("Penetrating", [pen_a, pen_b])
remove(pen_a.name)
remove(pen_b.name)

result = {
    "radii": radii,
    "tiny_r": tiny_r,
    "floater_gap_m": gap,
    "torus_method": torus_method,
    "analytic": [4.0 / 3.0 * math.pi * radius ** 3 for radius in radii],
}
"""


def _relative(actual: float, expected: float) -> float:
    return abs(actual - expected) / max(abs(expected), 1e-12)


def test_mesh_stats(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "mesh-stats-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        listed = next(tool for tool in tools if tool["name"] == "blinder_mesh_stats")
        description = listed["description"]
        for word in ("parts", "holes", "self_intersection", "curvature"):
            assert word in description, description
        assert listed["annotations"]["readOnlyHint"] is True

        fixture = client.python(_SETUP)
        print(
            f"floater gap_m={fixture['floater_gap_m']} tiny_r={fixture['tiny_r']} "
            f"torus={fixture['torus_method']}"
        )
        before = client.python(_DIGEST)

        sphere = client.tool("blinder_mesh_stats", {"object": "Sphere"})
        assert sphere["ok"] is True
        assert sphere["committed"] is False
        assert sphere["device"]["used"] == "cpu"
        assert sphere["device"]["name"] == "cpu"
        assert sphere["device"]["queued_ms"] == 0
        assert sphere["device"]["threads"] == 1
        assert sphere["determinism"]["seed"] == 0
        assert sphere["determinism"]["base_hash"] == sphere["determinism"]["result_hash"]
        assert sphere["guards"]["tripped"] == []
        report = sphere["stats"][0]
        assert report["object"] == "Sphere"
        assert report["epoch"] == 0
        assert report["geometry"]["euler"] == 2
        assert report["geometry"]["is_closed"] is True
        assert report["geometry"]["volume_valid"] is True
        assert report["parts"]["count"] == 1
        assert report["parts"]["items"][0]["is_floater"] is False
        inspected = client.tool("blinder_inspect_mesh", {"name": "Sphere"})
        assert _relative(report["geometry"]["volume_m3"], inspected["metrics"]["signed_volume"]) < 1e-6
        assert _relative(report["geometry"]["area_m2"], inspected["metrics"]["surface_area"]) < 1e-6
        assert client.python(_DIGEST) == before

        parts = client.tool("blinder_mesh_stats", {"object": "Parts"})
        part_block = parts["stats"][0]["parts"]
        assert part_block["count"] == 3
        assert all(item["is_floater"] is False for item in part_block["items"])
        measured = sorted(abs(item["volume_m3"]) for item in part_block["items"])
        analytic = sorted(fixture["analytic"])
        for got, expected in zip(measured, analytic):
            assert _relative(got, expected) < 0.01, (got, expected, measured, analytic)

        floater = client.tool("blinder_mesh_stats", {"object": "Floater"})
        floater_items = floater["stats"][0]["parts"]["items"]
        assert floater["stats"][0]["parts"]["count"] == 2
        assert sum(1 for item in floater_items if item["is_floater"]) == 1
        assert sum(1 for item in floater_items if not item["is_floater"]) == 1
        assert report["verdict"] in ("clean", "minor"), report.get("verdict")

        enclosed = client.tool("blinder_mesh_stats", {"object": "Enclosed", "checks": ["parts", "degenerate"]})
        enclosed_items = enclosed["stats"][0]["parts"]["items"]
        assert enclosed["stats"][0]["parts"]["count"] == 2
        assert sum(1 for item in enclosed_items if item["is_floater"]) == 1, enclosed_items
        assert any(item["is_floater"] and item["gap_to_main_m"] == 0.0 for item in enclosed_items), enclosed_items

        near = client.tool("blinder_mesh_stats", {"object": "Near", "checks": ["parts"]})
        near_items = near["stats"][0]["parts"]["items"]
        assert near["stats"][0]["parts"]["count"] == 2
        assert all(item["is_floater"] is False for item in near_items), near_items
        assert any(item["gap_to_main_m"] > 0.0 for item in near_items), near_items

        collapsed_report = client.tool("blinder_mesh_stats", {"object": "Collapsed"})
        collapsed_stats = collapsed_report["stats"][0]
        assert collapsed_stats["degenerate"]["zero_area"] > 0, collapsed_stats["degenerate"]
        assert collapsed_stats["verdict"] == "triangle_quality", collapsed_stats["verdict_reasons"]

        torus = client.tool("blinder_mesh_stats", {"object": "Torus", "checks": ["geometry"]})
        assert torus["stats"][0]["geometry"]["euler"] == 0

        holes = client.tool("blinder_mesh_stats", {"object": "Holes", "checks": ["holes"]})
        hole_items = holes["stats"][0]["holes"]["items"]
        assert holes["stats"][0]["holes"]["count"] == 2
        assert sorted(item["edges"] for item in hole_items) == [4, 4]

        solid = client.tool("blinder_mesh_stats", {
            "object": "Solid",
            "checks": ["self_intersection"],
            "self_intersection": {"mode": "exact", "ignore_adjacent": True},
        })
        solid_pairs = solid["stats"][0]["self_intersection"]
        assert solid_pairs["pairs"] == 0
        assert solid_pairs["exact"] is True
        assert solid_pairs["scope"] == "all"

        penetrating = client.tool("blinder_mesh_stats", {
            "object": "Penetrating",
            "checks": ["self_intersection"],
            "self_intersection": {"mode": "exact", "ignore_adjacent": True},
        })
        assert penetrating["stats"][0]["self_intersection"]["pairs"] > 0
        assert penetrating["stats"][0]["self_intersection"]["exact"] is True

        sampled = client.tool("blinder_mesh_stats", {
            "object": "Penetrating",
            "checks": ["self_intersection"],
            "self_intersection": {"mode": "sampled", "ignore_adjacent": True},
        })
        sampled_block = sampled["stats"][0]["self_intersection"]
        assert sampled_block["exact"] is False
        assert sampled_block["pairs"] > 0

        curvature = client.tool("blinder_mesh_stats", {"object": "Curvature", "checks": ["curvature"]})
        curve = curvature["stats"][0]["curvature"][0]
        p50 = float(curve["mean"]["p50"])
        # r=0.5, reported mean is k1+k2, about 2/radius.
        target = 2.0 / 0.5
        print(f"mean curvature p50={p50} target={target} scale_m={curve['scale_m']}")
        print(f"curvature convention: {curve['convention']}")
        assert p50 > 0.0, p50
        assert _relative(p50, target) < 0.25, (p50, target)

        missing = client.tool("blinder_mesh_stats", {"object": "NoSuchMesh"})
        assert missing["ok"] is False
        assert missing["committed"] is False
        assert missing["error"]["code"] == "OBJECT_NOT_FOUND"
        empty = client.tool("blinder_mesh_stats", {"object": "EmptyMarker"})
        assert empty["ok"] is False
        assert empty["error"]["code"] == "NOT_A_MESH"
        is_error, _payload = client.tool_raw("blinder_mesh_stats", {"object": "Sphere", "not_a_field": 1})
        assert is_error is True

        assert client.python(_DIGEST) == before
    finally:
        client.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: mesh_stats_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_mesh_stats(blinder_bin)
    print("[PASS] mesh_stats_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
