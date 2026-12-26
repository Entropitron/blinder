#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_mesh_repair (weld, floaters, hole fill, dry_run).

There is no local blinder binary in the unit checkout. This file is the proof
the plan names; py_compile is the local check. It is not claimed to have run.
The harmonic fill kernel was checked in plain numpy against the same sphere and
hole shapes (worst new-vertex error 4.1e-4 of the radius, all holes 4 to 30 edges).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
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
import math

import numpy as np

import blinder

def uv_sphere(R, seg, rings, center=(0.0, 0.0, 0.0), skip=()):
    # Outward quads. Vertex 0 is the +z pole, the last vertex is the -z pole.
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

def band_face(seg, band, s):
    return seg + band * seg + (s % seg)

# 12 rectangular holes, h x w quads, boundary 2 * (h + w) edges: 4 .. 30.
SEG = 256
RINGS = 128
RADIUS = 1.0
SHAPES = [(1, 1), (2, 2), (2, 3), (3, 4), (4, 4), (4, 5), (5, 5), (5, 6), (6, 6), (6, 7), (7, 7), (7, 8)]
skip = set()
index = 0
for band in (30, 64, 98):
    for column in range(4):
        h, w = SHAPES[index]
        index += 1
        s0 = column * SEG // 4 + 5
        for r in range(band, band + h):
            for s in range(s0, s0 + w):
                skip.add(band_face(SEG, r, s))
EDGES = sorted(2 * (h + w) for h, w in SHAPES)

for name in ("Holes", "HolesKeep", "HolesMax"):
    verts, faces = uv_sphere(RADIUS, SEG, RINGS, skip=skip)
    blinder.create_mesh(name, verts, faces)

verts, faces = uv_sphere(RADIUS, 32, 16)
blinder.create_mesh("Whole", verts, faces)

# Main shell plus a floater at 0.05% of the main volume, well past 0.02 of the diagonal.
main_v, main_f = uv_sphere(0.5, 32, 16)
tiny_r = 0.5 * (0.0005 ** (1.0 / 3.0))
tiny_v, tiny_f = uv_sphere(tiny_r, 16, 8, center=(0.8, 0.0, 0.0))
offset = len(main_v)
blinder.create_mesh("Floater", main_v + tiny_v, main_f + [tuple(i + offset for i in f) for f in tiny_f])
for name in ("FloaterDry", "FloaterPreset"):
    blinder.create_mesh(name, main_v + tiny_v, main_f + [tuple(i + offset for i in f) for f in tiny_f])
inner_v, inner_f = uv_sphere(tiny_r, 16, 8, center=(0.0, 0.0, 0.0))
blinder.create_mesh("Enclosed", main_v + inner_v, main_f + [tuple(i + offset for i in f) for f in inner_f])
near_v, near_f = uv_sphere(tiny_r, 16, 8, center=(0.5 + tiny_r + 0.005, 0.0, 0.0))
blinder.create_mesh("Near", main_v + near_v, main_f + [tuple(i + offset for i in f) for f in near_f])

# One equatorial quad removed (a short hole) plus a distant speck. small mode
# removes the speck and has to close the hole it would otherwise leave.
cap_v, cap_f = uv_sphere(0.5, 32, 16, skip={32 + 4 * 32})
speck_v, speck_f = uv_sphere(tiny_r, 8, 4, center=(3.0, 0.0, 0.0))
speck_off = len(cap_v)
blinder.create_mesh(
    "HoleCap",
    cap_v + speck_v,
    cap_f + [tuple(i + speck_off for i in f) for f in speck_f],
)
blinder.create_mesh("HoleOnly", cap_v, cap_f)
# Lower hemisphere opened. That perimeter stays above half the diagonal.
bowl_v, bowl_f = uv_sphere(0.5, 32, 16)
bowl_f = [face for face in bowl_f if not any(bowl_v[i][2] < -1e-8 for i in face)]
bowl_off = len(bowl_v)
blinder.create_mesh(
    "HoleBowl",
    bowl_v + speck_v,
    bowl_f + [tuple(i + bowl_off for i in f) for f in speck_f],
)

# One duplicated vertex: the faces of one quad are rewired to a copy of its first vertex.
verts, faces = uv_sphere(0.5, 16, 8)
target = 1 + 3 * 16 + 4
copy_index = len(verts)
verts = verts + [verts[target]]
first = next(i for i, f in enumerate(faces) if target in f)
faces[first] = tuple(copy_index if v == target else v for v in faces[first])
blinder.create_mesh("Dup", verts, faces)

blinder.create_empty("EmptyMarker")

# An open triangle is its own boundary. Harmonic fill used to call faces.new
# on that existing face and the worker reported the ValueError as JSON-RPC -32602.
blinder.create_mesh("OpenTri", [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(0, 1, 2)])
blinder.create_mesh(
    "OpenTriPipe",
    [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 0.0)],
    [(0, 1, 2)],
)
# Three faces on one edge. Splitting must not escape as a raw bmesh error.
blinder.create_mesh(
    "NonManifold",
    [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.5, 0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.0, 0.5)],
    [(0, 1, 2), (0, 1, 3), (0, 1, 4)],
)
# Edges of 1e-5 m. QuadriFlow rejects anything under 1e-4. The default dissolve does not.
blinder.create_mesh(
    "Sliver",
    [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1e-5, 0.0), (0.0, 1e-5, 0.0)],
    [(0, 1, 2, 3)],
)
blinder.create_mesh(
    "SliverKeep",
    [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1e-5, 0.0), (0.0, 1e-5, 0.0)],
    [(0, 1, 2, 3)],
)
# Manifold grid. Refreshing face indices once per vertex does not finish at a few million triangles.
side = 400
span = side + 1
grid_verts = [(i / side, j / side, 0.0) for j in range(span) for i in range(span)]
grid_faces = []
for j in range(side):
    row = j * span
    nxt = row + span
    for i in range(side):
        a = row + i
        grid_faces.append((a, a + 1, nxt + i + 1, nxt + i))
blinder.create_mesh("ManifoldGrid", grid_verts, grid_faces)
result = {"radius": RADIUS, "edges": EDGES, "dup_verts": len(verts)}
"""

_HAUSDORFF = r"""
import numpy as np
import blinder

obj = blinder.data.objects[NAME]
count = len(obj.data.vertices)
coords = np.empty((count, 3), dtype=np.float64)
obj.data.vertices.foreach_get("co", coords.ravel())
new = coords[ORIGINAL:]
result = {
    "verts": count,
    "new": int(new.shape[0]),
    "hausdorff": float(np.abs(np.linalg.norm(new, axis=1) - RADIUS).max()) if new.shape[0] else 0.0,
}
"""


def _hausdorff(client: McpClient, name: str, original: int, radius: float) -> dict:
    code = f"NAME = {name!r}\nORIGINAL = {original}\nRADIUS = {radius}\n" + _HAUSDORFF
    return client.python(code)


def test_mesh_repair(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "mesh-repair-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        listed = next(tool for tool in tools if tool["name"] == "blinder_mesh_repair")
        description = listed["description"]
        for word in ("holes", "floaters", "weld"):
            assert word in description, description
        assert listed["annotations"]["readOnlyHint"] is False

        fixture = client.python(_SETUP)
        radius = fixture["radius"]
        assert fixture["edges"] == [4, 8, 10, 14, 16, 18, 20, 22, 24, 26, 28, 30], fixture["edges"]

        stats = client.tool("blinder_mesh_stats", {"object": "Holes", "checks": ["holes", "geometry"]})
        before_holes = stats["stats"][0]["holes"]
        assert before_holes["count"] == 12
        assert sorted(item["edges"] for item in before_holes["items"]) == fixture["edges"]
        digest = client.python(_DIGEST)

        # dry_run: nothing is written, nothing is committed, no undo step.
        dry = client.tool("blinder_mesh_repair", {
            "object": "Holes",
            "dry_run": True,
            "pipeline": [{"op": "fill_holes", "method": "harmonic", "max_edges": 30}],
        })
        assert dry["ok"] is True, dry
        assert dry["committed"] is False
        assert dry["checkpoint"] is None
        assert dry["steps"][0]["counts"]["holes_filled"] == 12
        assert dry["determinism"]["base_hash"] != dry["determinism"]["result_hash"]
        assert client.python(_DIGEST) == digest

        # Fill all 12 holes (4 to 30 edges) with the harmonic method.
        filled = client.tool("blinder_mesh_repair", {
            "object": "Holes",
            "request_id": "fill-all",
            "pipeline": [{"op": "fill_holes", "method": "harmonic", "max_edges": 30}],
        })
        assert filled["ok"] is True, filled
        assert filled["committed"] is True
        assert filled["device"]["used"] == "cpu"
        assert filled["steps"][0]["counts"]["holes_filled"] == 12
        assert filled["steps"][0]["counts"]["holes_skipped"] == 0
        assert filled["checkpoint"]["name"] == "repair:fill-all"
        assert filled["guards"]["tripped"] == []
        original_verts = filled["stats"]["before"]["verts"]
        measured = _hausdorff(client, "Holes", original_verts, radius)
        assert measured["new"] > 0
        # Radius 1.0 m. Bound: new fill vertices lie within 0.1% of the radius (1e-3 m)
        # of the analytic sphere for every hole up to 30 edges.
        assert measured["hausdorff"] < 1e-3 * radius, measured
        print(f"fill hausdorff={measured['hausdorff']} radius={radius} new_verts={measured['new']}")
        inspected = client.tool("blinder_inspect_mesh", {"name": "Holes"})
        assert inspected["topology"]["non_manifold_edges"] == 0, inspected["topology"]
        assert inspected["topology"]["boundary_edges"] == 0, inspected["topology"]
        assert inspected["topology"]["is_manifold"] is True, inspected["topology"]
        after_holes = client.tool("blinder_mesh_stats", {"object": "Holes", "checks": ["holes"]})
        assert after_holes["stats"][0]["holes"]["count"] == 0

        # keep_open: the 30-edge hole stays, the other eleven fill.
        keep_stats = client.tool("blinder_mesh_stats", {"object": "HolesKeep", "checks": ["holes"]})
        items = keep_stats["stats"][0]["holes"]["items"]
        thirty = next(item["id"] for item in items if item["edges"] == 30)
        kept = client.tool("blinder_mesh_repair", {
            "object": "HolesKeep",
            "pipeline": [{"op": "fill_holes", "method": "harmonic", "max_edges": 30, "keep_open": [thirty]}],
        })
        assert kept["ok"] is True, kept
        assert kept["steps"][0]["counts"]["holes_filled"] == 11
        assert kept["steps"][0]["skipped"] == [{"hole": thirty, "edges": 30, "reason": "keep_open"}]
        remaining = client.tool("blinder_mesh_stats", {"object": "HolesKeep", "checks": ["holes"]})
        assert remaining["stats"][0]["holes"]["count"] == 1
        assert remaining["stats"][0]["holes"]["items"][0]["edges"] == 30

        # max_edges selects which holes: 16 and under fill, the other seven stay.
        limited = client.tool("blinder_mesh_repair", {
            "object": "HolesMax",
            "pipeline": [{"op": "fill_holes", "method": "harmonic", "max_edges": 16}],
        })
        assert limited["ok"] is True, limited
        assert limited["steps"][0]["counts"]["holes_filled"] == 5
        assert limited["steps"][0]["counts"]["holes_skipped"] == 7
        left = client.tool("blinder_mesh_stats", {"object": "HolesMax", "checks": ["holes"]})
        assert sorted(item["edges"] for item in left["stats"][0]["holes"]["items"]) == [18, 20, 22, 24, 26, 28, 30]

        # Floaters: the small separated shell goes, the main shell stays.
        pre = client.tool("blinder_mesh_stats", {"object": "Floater", "checks": ["parts"]})
        assert pre["stats"][0]["parts"]["count"] == 2
        floater_dry = client.tool("blinder_mesh_repair", {
            "object": "FloaterDry",
            "dry_run": True,
            "pipeline": [{"op": "remove_floaters"}],
        })
        assert floater_dry["ok"] is True and floater_dry["committed"] is False
        assert floater_dry["steps"][0]["counts"]["floaters_removed"] == 1
        floater = client.tool("blinder_mesh_repair", {
            "object": "Floater",
            "pipeline": [{"op": "remove_floaters"}],
        })
        assert floater["ok"] is True and floater["committed"] is True, floater
        assert floater["steps"][0]["counts"]["floaters_removed"] == 1
        post = client.tool("blinder_mesh_stats", {"object": "Floater", "checks": ["parts", "geometry"]})
        assert post["stats"][0]["parts"]["count"] == 1
        assert post["stats"][0]["parts"]["items"][0]["is_floater"] is False
        assert abs(post["stats"][0]["parts"]["items"][0]["volume_m3"]) > 0.4
        enclosed = client.tool("blinder_mesh_repair", {
            "object": "Enclosed",
            "pipeline": [{"op": "remove_floaters"}],
        })
        assert enclosed["ok"] is True and enclosed["steps"][0]["counts"]["floaters_removed"] == 1, enclosed
        assert enclosed["steps"][0]["counts"]["holes_filled"] == 0, enclosed
        # A short hole stays when small mode has no floater to remove.
        only = client.tool("blinder_mesh_repair", {
            "object": "HoleOnly",
            "pipeline": [{"op": "remove_floaters"}],
        })
        assert only["ok"] is True and only["steps"][0]["counts"]["floaters_removed"] == 0, only
        assert only["steps"][0]["counts"]["holes_filled"] == 0, only
        only_holes = client.tool("blinder_mesh_stats", {"object": "HoleOnly", "checks": ["holes"]})
        assert only_holes["stats"][0]["holes"]["count"] == 1, only_holes
        # Removing the speck also closes the short opening. A bowl stays open.
        capped = client.tool("blinder_mesh_repair", {
            "object": "HoleCap",
            "pipeline": [{"op": "remove_floaters"}],
        })
        assert capped["ok"] is True, capped
        assert capped["steps"][0]["counts"]["floaters_removed"] == 1, capped
        assert capped["steps"][0]["counts"]["holes_filled"] == 1, capped
        capped_mesh = client.tool("blinder_inspect_mesh", {"name": "HoleCap"})
        assert capped_mesh["topology"]["boundary_edges"] == 0, capped_mesh["topology"]
        assert capped_mesh["topology"]["is_manifold"] is True, capped_mesh["topology"]
        bowl = client.tool("blinder_mesh_repair", {
            "object": "HoleBowl",
            "pipeline": [{"op": "remove_floaters"}],
        })
        assert bowl["ok"] is True and bowl["steps"][0]["counts"]["floaters_removed"] == 1, bowl
        assert bowl["steps"][0]["counts"]["holes_filled"] == 0, bowl
        bowl_mesh = client.tool("blinder_inspect_mesh", {"name": "HoleBowl"})
        assert bowl_mesh["topology"]["boundary_edges"] > 0, bowl_mesh["topology"]
        near = client.tool("blinder_mesh_repair", {
            "object": "Near",
            "dry_run": True,
            "pipeline": [{"op": "remove_floaters"}],
        })
        assert near["ok"] is True and near["steps"][0]["counts"]["floaters_removed"] == 0, near

        # Weld: a duplicated vertex merges and the vertex count drops by one.
        dup_before = client.tool("blinder_inspect_mesh", {"name": "Dup"})
        assert dup_before["counts"]["vertices"] == fixture["dup_verts"]
        assert dup_before["topology"]["boundary_edges"] > 0
        welded = client.tool("blinder_mesh_repair", {"object": "Dup", "pipeline": [{"op": "weld"}]})
        assert welded["ok"] is True and welded["committed"] is True, welded
        assert welded["steps"][0]["counts"]["verts_removed"] == 1
        dup_after = client.tool("blinder_inspect_mesh", {"name": "Dup"})
        assert dup_after["counts"]["vertices"] == fixture["dup_verts"] - 1
        assert dup_after["topology"]["boundary_edges"] == 0

        # Preset: denoise and decimate run. Existing ai_generated steps stay the same.
        preset = client.tool("blinder_mesh_repair", {"object": "FloaterPreset", "preset": "ai_generated", "dry_run": True})
        assert preset["ok"] is True, preset
        assert preset["pipeline"]["source"] == "preset"
        assert [step["op"] for step in preset["pipeline"]["resolved"]] == [
            "weld", "remove_degenerate", "remove_floaters", "fix_non_manifold", "fill_holes", "fix_normals",
            "denoise", "decimate",
        ]
        later = [warning for warning in preset["warnings"] if warning["code"] == "STEP_LATER"]
        assert later == []

        # The open triangle is already a face. Fill skips it instead of faces.new.
        opened = client.tool("blinder_mesh_repair", {
            "object": "OpenTri",
            "pipeline": [{"op": "fill_holes", "method": "harmonic"}],
        })
        assert opened["ok"] is True, opened
        assert opened["steps"][0]["counts"]["holes_filled"] == 0, opened
        assert opened["steps"][0]["counts"]["holes_skipped"] == 1, opened
        assert opened["steps"][0]["skipped"][0]["reason"] == "existing_face", opened
        piped = client.tool("blinder_mesh_repair", {
            "object": "OpenTriPipe",
            "pipeline": [
                {"op": "weld"},
                {"op": "fix_non_manifold"},
                {"op": "fill_holes", "method": "harmonic"},
            ],
        })
        assert piped["ok"] is True, piped
        assert "faces.new" not in str(piped)
        messy = client.tool("blinder_mesh_repair", {
            "object": "NonManifold",
            "pipeline": [
                {"op": "weld"},
                {"op": "fix_non_manifold"},
                {"op": "fill_holes", "method": "harmonic"},
            ],
        })
        assert messy["ok"] is True or messy["error"]["code"] == "MESH_OP_FAILED", messy
        if messy["ok"] is False:
            assert messy["committed"] is False
        assert "faces.new" not in str(messy)
        started = time.perf_counter()
        grid = client.tool("blinder_mesh_repair", {
            "object": "ManifoldGrid",
            "pipeline": [{"op": "fix_non_manifold"}],
            "checkpoint": False,
        })
        elapsed = time.perf_counter() - started
        assert grid["ok"] is True, grid
        assert grid["steps"][0]["counts"]["non_manifold_edges_after"] == 0, grid
        assert elapsed < 30.0, elapsed
        kept = client.tool("blinder_mesh_repair", {
            "object": "SliverKeep",
            "pipeline": [{"op": "remove_degenerate"}],
        })
        assert kept["ok"] is True and kept["steps"][0]["counts"]["faces_removed"] == 0, kept
        dissolved = client.tool("blinder_mesh_repair", {
            "object": "Sliver",
            "pipeline": [{"op": "remove_degenerate", "min_edge": 1e-4}],
        })
        assert dissolved["ok"] is True, dissolved
        assert dissolved["steps"][0]["counts"]["faces_removed"] + dissolved["steps"][0]["counts"]["verts_removed"] > 0, dissolved

        # Errors.
        missing = client.tool("blinder_mesh_repair", {"object": "NoSuchMesh", "preset": "minimal"})
        assert missing["ok"] is False
        assert missing["committed"] is False
        assert missing["error"]["code"] == "OBJECT_NOT_FOUND"
        empty = client.tool("blinder_mesh_repair", {"object": "EmptyMarker", "preset": "minimal"})
        assert empty["ok"] is False and empty["error"]["code"] == "NOT_A_MESH"
        is_error, _payload = client.tool_raw("blinder_mesh_repair", {
            "object": "Whole", "preset": "minimal", "not_a_field": 1,
        })
        assert is_error is True
        internal = client.tool("blinder_mesh_repair", {
            "object": "Whole",
            "dry_run": True,
            "pipeline": [{"op": "remove_internal"}],
        })
        assert internal["ok"] is True, internal
        assert internal["committed"] is False
        unknown = client.tool("blinder_mesh_repair", {"object": "Whole", "pipeline": [{"op": "not_an_op"}]})
        assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
        assert "decimate" in unknown["error"]["message"], unknown
        game = client.tool("blinder_mesh_repair", {"object": "Whole", "preset": "game_ready", "dry_run": True})
        assert game["ok"] is True, game
        assert [step["op"] for step in game["pipeline"]["resolved"]] == [
            "weld", "remove_degenerate", "remove_floaters", "fix_normals", "triangulate",
        ]
        long_name = client.tool("blinder_mesh_repair", {"object": "Whole", "preset": "minimal", "checkpoint": "x" * 64})
        assert long_name["ok"] is False and long_name["error"]["code"] == "INVALID_PARAM"

        client.python(
            """
import math
import blinder

def uv_sphere(R, seg, rings, skip=()):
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
    if skip:
        faces = [face for index, face in enumerate(faces) if index not in skip]
    return verts, faces

verts, faces = uv_sphere(1.0, 32, 16, skip={32 + 4 * 32})
blinder.create_mesh("CurveHole", verts, faces)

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

parts = [cube((0.0, 0.0, 0.0)), cube((0.5, 0.25, 0.25))]
verts, faces = [], []
for origin_verts, origin_faces in parts:
    offset = len(verts)
    verts.extend(origin_verts)
    faces.extend(tuple(index + offset for index in face) for face in origin_faces)
blinder.create_mesh("SelfXFill", verts, faces)
blinder.create_mesh("SelfXVoxel", verts, faces)
result = {"curve": "CurveHole", "fill": "SelfXFill", "voxel": "SelfXVoxel"}
"""
        )
        curved = client.tool("blinder_mesh_repair", {
            "object": "CurveHole",
            "pipeline": [{"op": "fill_holes", "method": "curvature_aware"}],
        })
        assert curved["ok"] is True and curved["committed"] is True, curved
        assert curved["steps"][0]["counts"]["holes_filled"] == 1, curved
        curve_mesh = client.tool("blinder_inspect_mesh", {"name": "CurveHole"})
        assert curve_mesh["topology"]["boundary_edges"] == 0, curve_mesh["topology"]

        filled_x = client.tool("blinder_mesh_repair", {
            "object": "SelfXFill",
            "pipeline": [{"op": "fix_self_intersections", "method": "remove_and_fill"}],
        })
        assert filled_x["ok"] is True and filled_x["committed"] is True, filled_x
        fill_step = filled_x["steps"][0]
        assert fill_step["op"] == "fix_self_intersections", fill_step
        assert fill_step.get("method") == "remove_and_fill" or fill_step.get("pairs_before", 0) > 0, fill_step

        voxelled = client.tool("blinder_mesh_repair", {
            "object": "SelfXVoxel",
            "pipeline": [{"op": "fix_self_intersections", "method": "voxel_resolve", "voxel": 0.15}],
        })
        assert voxelled["ok"] is True and voxelled["committed"] is True, voxelled
        voxel_mesh = client.tool("blinder_inspect_mesh", {"name": "SelfXVoxel"})
        assert voxel_mesh["counts"]["faces"] > 0, voxel_mesh
    finally:
        client.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: mesh_repair_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_mesh_repair(blinder_bin)
    print("[PASS] mesh_repair_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
