#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for the read-only blinder_sculpt_measure tool."""

from __future__ import annotations

import json
import math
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


SETUP = r"""
import hashlib
import math

import numpy as np

import blinder

def digest(obj):
    count = len(obj.data.vertices)
    coords = np.empty(count * 3, dtype=np.float32)
    if count:
        obj.data.vertices.foreach_get("co", coords)
    return hashlib.sha256(coords.tobytes()).hexdigest()

def duplicate(src_name, new_name):
    src = blinder.data.objects[src_name]
    copy = src.copy()
    copy.data = src.data.copy()
    copy.name = new_name
    for collection in src.users_collection:
        collection.objects.link(copy)
        break
    return copy

def positions(obj):
    count = len(obj.data.vertices)
    coords = np.empty((count, 3), dtype=np.float64)
    obj.data.vertices.foreach_get("co", coords.ravel())
    return coords

blinder.clear_scene()
dense = blinder.create_uv_sphere("Dense", segments=160, rings=80, radius=0.5, calc_uvs=False)
coarse = blinder.create_uv_sphere("Coarse", segments=32, rings=16, radius=0.5, calc_uvs=False)
ripple = duplicate("Dense", "Ripple")
same = duplicate("Coarse", "CoarseSame")
moved = duplicate("Coarse", "CoarseMoved")
asym = duplicate("Coarse", "CoarseAsym")
empty = blinder.create_empty("EmptyMarker")
box = blinder.create_cube("Box", size=1.0)

mesh = ripple.data
coords = positions(ripple)
radial = np.linalg.norm(coords, axis=1)
radial[radial == 0.0] = 1.0
direction = coords / radial[:, None]
cycles = 40
phi = np.arctan2(coords[:, 1], coords[:, 0])
coords = coords + direction * (0.001 * np.sin(cycles * phi))[:, None]
mesh.vertices.foreach_set("co", np.ascontiguousarray(coords, dtype=np.float32).ravel())
mesh.update()

coarse_pos = positions(coarse)
move_index = int(np.argmax(np.abs(coarse_pos[:, 0])))
asym_pos = positions(asym)
asym.data.vertices[move_index].co.x = asym.data.vertices[move_index].co.x + 0.005
asym.data.update()
asym_after = positions(asym)
expected_shift = float(np.linalg.norm(asym_after[move_index] - coarse_pos[move_index]))

compare_index = int(np.argmax(coarse_pos[:, 1]))
moved.data.vertices[compare_index].co.y = moved.data.vertices[compare_index].co.y + 0.003
moved.data.update()
moved_pos = positions(moved)
expected_compare = float(np.linalg.norm(moved_pos[compare_index] - coarse_pos[compare_index]))

torso = coarse.vertex_groups.new(name="torso")
cap = coarse.vertex_groups.new(name="cap")
torso_ids = [index for index in range(len(coarse_pos)) if coarse_pos[index, 0] > 0.0]
cap_ids = [index for index in range(len(coarse_pos)) if coarse_pos[index, 2] > 0.2]
torso.add(torso_ids, 1.0, "REPLACE")
cap.add(cap_ids, 1.0, "REPLACE")
coarse.data.attributes.new(".sculpt_mask_demo", "FLOAT", "POINT")

coarse.data.calc_loop_triangles()
triangle = coarse.data.loop_triangles[len(coarse.data.loop_triangles) // 3]
anchor = {
    "face": int(triangle.polygon_index),
    "triangle": int(triangle.index),
    "vertices": [int(index) for index in triangle.vertices],
    "loops": [int(index) for index in triangle.loops],
    "barycentric": [1.0, 0.0, 0.0],
}
anchor_point = coarse_pos[anchor["vertices"][0]]
anchor_radius = 0.12

def sphere_mask(center, radius):
    return np.linalg.norm(coarse_pos - np.array(center, dtype=np.float64), axis=1) <= radius

def half_mask(point, normal):
    direction = np.array(normal, dtype=np.float64)
    direction = direction / np.linalg.norm(direction)
    return (coarse_pos - np.array(point, dtype=np.float64)) @ direction <= 0.0

def box_mask(center, size):
    half = np.array(size, dtype=np.float64) * 0.5
    return np.all(np.abs(coarse_pos - np.array(center, dtype=np.float64)) <= half, axis=1)

def ellipsoid_mask(center, radii):
    scaled = (coarse_pos - np.array(center, dtype=np.float64)) / np.array(radii, dtype=np.float64)
    return np.sum(scaled * scaled, axis=1) <= 1.0

def capsule_mask(start, end, radius):
    a = np.array(start, dtype=np.float64)
    b = np.array(end, dtype=np.float64)
    segment = b - a
    length = float(np.linalg.norm(segment))
    if length == 0.0:
        distance = np.linalg.norm(coarse_pos - a, axis=1)
    else:
        direction = segment / length
        along = np.clip((coarse_pos - a) @ direction, 0.0, length)
        distance = np.linalg.norm(coarse_pos - (a + along[:, None] * direction), axis=1)
    return distance <= radius

cap_sphere = sphere_mask([0.0, 0.0, 0.35], 0.2)
half = half_mask([0.0, 0.0, 0.0], [1.0, 0.0, 0.0])
box_sel = box_mask([0.0, 0.0, 0.0], [0.6, 0.6, 1.2])
ell = ellipsoid_mask([0.0, 0.0, 0.0], [0.4, 0.6, 0.6])
cap_sel = capsule_mask([0.0, 0.0, -0.2], [0.0, 0.0, 0.2], 0.35)
torso_sel = coarse_pos[:, 0] > 0.0
cap_group = coarse_pos[:, 2] > 0.2
anchor_sel = np.linalg.norm(coarse_pos - anchor_point, axis=1) <= anchor_radius
both = np.logical_and(torso_sel, cap_group)
either = np.logical_or(torso_sel, cap_sphere)
outside = np.logical_not(cap_sphere)
removed = np.logical_and(torso_sel, np.logical_not(cap_group))

pair = (4, min(20, len(coarse_pos) - 1))
distance = float(np.linalg.norm(coarse_pos[pair[0]] - coarse_pos[pair[1]]))
low = coarse_pos.min(axis=0)
high = coarse_pos.max(axis=0)

import bmesh
open_box = blinder.create_cube("OpenBox", size=1.0)
bm = bmesh.new()
bm.from_mesh(open_box.data)
bm.faces.ensure_lookup_table()
bm.faces.remove(bm.faces[0])
bm.to_mesh(open_box.data)
bm.free()
open_box.data.update()

result = {
    "anchor": anchor,
    "anchor_radius": anchor_radius,
    "counts": {
        "sphere": int(cap_sphere.sum()),
        "half_space": int(half.sum()),
        "box": int(box_sel.sum()),
        "ellipsoid": int(ell.sum()),
        "capsule": int(cap_sel.sum()),
        "vertex_group": int(torso_sel.sum()),
        "part": int(cap_group.sum()),
        "anchor": int(anchor_sel.sum()),
        "and": int(both.sum()),
        "or": int(either.sum()),
        "not": int(outside.sum()),
        "sub": int(removed.sum()),
    },
    "distance_indices": [int(pair[0]), int(pair[1])],
    "distance_m": distance,
    "bbox_min": [float(value) for value in low],
    "bbox_max": [float(value) for value in high],
    "move_index": int(move_index),
    "expected_shift_m": expected_shift,
    "expected_compare_m": expected_compare,
    "digests": {
        "Dense": digest(dense),
        "Coarse": digest(coarse),
        "Ripple": digest(ripple),
        "CoarseAsym": digest(asym),
        "CoarseMoved": digest(moved),
    },
}
"""


def region_count(payload: dict[str, Any]) -> int:
    if payload.get("ok") is False:
        assert payload["error"]["code"] == "REGION_EMPTY", payload
        return 0
    assert payload["ok"] is True, payload
    return int(payload["region_stats"][0]["verts_nonzero"])


def test_sculpt_measure(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "sculpt-measure", "version": "1"},
            },
        )
        client.notify("notifications/initialized")
        tools = client.call("tools/list")["result"]["tools"]
        tool = next(item for item in tools if item["name"] == "blinder_sculpt_measure")
        assert tool["annotations"]["readOnlyHint"] is True
        assert tool["inputSchema"]["additionalProperties"] is False
        properties = tool["inputSchema"]["properties"]
        for key in ("object", "region_stats", "measure", "band_energy", "symmetry", "compare", "list_fields"):
            assert key in properties, key
        description = tool["description"]
        for token in (
            "vertex_group",
            "half_space",
            "ellipsoid",
            "capsule",
            "anchor",
            "smooth",
            "linear",
            "constant",
            "distance",
            "band_energy",
            "umbrella",
            "PART_NOT_FOUND",
            "COMPARE_TOPOLOGY_MISMATCH",
            "INVALID_PARAM",
        ):
            assert token in description, token

        fixture = client.python(SETUP)
        counts = fixture["counts"]
        for name, count in counts.items():
            assert count > 0, (name, count)

        radius = 0.5
        analytic_volume = 4.0 / 3.0 * math.pi * radius ** 3
        analytic_area = 4.0 * math.pi * radius ** 2
        measured = client.tool(
            "blinder_sculpt_measure",
            {
                "object": "Dense",
                "measure": [{"volume": {}}, {"area": {}}, {"width": {}}, {"height": {}}, {"depth": {}}],
                "region_stats": [{"all": True}],
            },
        )
        assert measured["ok"] is True, measured
        assert measured["mesh"]["closed"] is True
        volume = measured["measure"][0]
        area = measured["measure"][1]
        assert volume["unit"] == "m3" and volume["volume_valid"] is True
        assert abs(volume["value"] - analytic_volume) / analytic_volume < 0.005, volume
        assert area["unit"] == "m2"
        assert abs(area["value"] - analytic_area) / analytic_area < 0.01, area
        assert measured["region_stats"][0]["volume_valid"] is True
        assert abs(measured["region_stats"][0]["volume_m3"] - volume["value"]) < 1e-9
        extents = [item["value"] for item in measured["measure"][2:]]
        bbox = measured["mesh"]["bbox"]
        expected_extents = [bbox["max"][axis] - bbox["min"][axis] for axis in range(3)]
        for got, expect in zip(extents, expected_extents):
            assert abs(got - expect) < 1e-6, (got, expect)

        cap = {"volume": {"sphere": {"center": [0.0, 0.0, 0.35], "radius": 0.2}}}
        regions = [
            ("sphere", cap),
            ("half_space", {"volume": {"half_space": {"point": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]}}}),
            ("box", {"volume": {"box": {"center": [0.0, 0.0, 0.0], "size": [0.6, 0.6, 1.2]}}}),
            ("ellipsoid", {"volume": {"ellipsoid": {"center": [0.0, 0.0, 0.0], "radii": [0.4, 0.6, 0.6]}}}),
            ("capsule", {"volume": {"capsule": {"a": [0.0, 0.0, -0.2], "b": [0.0, 0.0, 0.2], "radius": 0.35}}}),
            ("vertex_group", {"vertex_group": "torso"}),
            ("part", {"part": "cap"}),
            ("anchor", {"anchor": fixture["anchor"], "radius": fixture["anchor_radius"]}),
            ("and", {"and": [{"vertex_group": "torso"}, {"part": "cap"}]}),
            ("or", {"or": [{"vertex_group": "torso"}, cap]}),
            ("not", {"not": cap}),
            ("sub", {"sub": [{"vertex_group": "torso"}, {"part": "cap"}]}),
        ]
        stats = client.tool(
            "blinder_sculpt_measure",
            {"object": "Coarse", "region_stats": [region for _name, region in regions]},
        )
        assert stats["ok"] is True, stats
        for index, (name, _region) in enumerate(regions):
            got = stats["region_stats"][index]["verts_nonzero"]
            assert got == counts[name], (name, got, counts[name])

        coarse = client.tool("blinder_sculpt_measure", {"object": "Coarse", "list_fields": True, "measure": [{"width": {}}]})
        mean_edge = coarse["mesh"]["mean_edge_m"]
        by = mean_edge * 1.5
        fields = coarse["fields"]
        assert "torso" in fields["vertex_groups"] and "cap" in fields["vertex_groups"]
        assert ".sculpt_mask_demo" in fields["sculpt_fields"]
        width = coarse["measure"][0]["value"]
        assert abs(width - (fixture["bbox_max"][0] - fixture["bbox_min"][0])) < 1e-6

        grown = {"grow": {"region": cap, "by": by}}
        closed = {"shrink": {"region": grown, "by": by}}
        original = counts["sphere"]
        left = region_count(
            client.tool("blinder_sculpt_measure", {"object": "Coarse", "region_stats": [{"sub": [cap, closed]}]})
        )
        right = region_count(
            client.tool("blinder_sculpt_measure", {"object": "Coarse", "region_stats": [{"sub": [closed, cap]}]})
        )
        assert left + right <= max(2, int(0.05 * original)), (left, right, original)

        blurred = client.tool(
            "blinder_sculpt_measure",
            {"object": "Coarse", "region_stats": [{"blur": {"region": cap, "radius": by}}]},
        )
        assert blurred["ok"] is True, blurred
        blur_stats = blurred["region_stats"][0]
        assert blur_stats["verts_full"] < original
        assert blur_stats["verts_nonzero"] > original

        distance = client.tool(
            "blinder_sculpt_measure",
            {
                "object": "Coarse",
                "measure": [
                    {"distance": [{"vertex": fixture["distance_indices"][0]}, {"vertex": fixture["distance_indices"][1]}]},
                    {"height": {}},
                    {"depth": {}},
                ],
            },
        )
        assert abs(distance["measure"][0]["value"] - fixture["distance_m"]) < 1e-6
        assert distance["measure"][0]["unit"] == "m"
        assert abs(distance["measure"][1]["value"] - (fixture["bbox_max"][1] - fixture["bbox_min"][1])) < 1e-6
        assert abs(distance["measure"][2]["value"] - (fixture["bbox_max"][2] - fixture["bbox_min"][2])) < 1e-6

        smooth = client.tool(
            "blinder_sculpt_measure",
            {
                "object": "Dense",
                "band_energy": [
                    {"region": {"all": True}, "cutoff_m": 0.001, "bands_m": [[0.0002, 0.0005]]}
                ],
            },
        )
        assert smooth["ok"] is True, smooth
        assert smooth["band_energy"][0]["rms_m"] < 5e-5
        assert smooth["band_energy"][0]["bands"][0]["rms_m"] < 5e-5

        ripple_mesh = client.tool("blinder_sculpt_measure", {"object": "Ripple", "measure": [{"area": {}}]})
        ripple_edge = ripple_mesh["mesh"]["mean_edge_m"]
        ripple = client.tool(
            "blinder_sculpt_measure",
            {
                "object": "Ripple",
                "band_energy": [
                    {
                        "region": {"all": True},
                        "cutoff_m": ripple_edge,
                        "bands_m": [[0.5 * ripple_edge, ripple_edge]],
                    }
                ],
            },
        )
        assert ripple["ok"] is True, ripple
        # First resolved umbrella band: n(0.5 * edge) = 0 and n(edge) = 1.
        # A 1 mm azimuthal ripple (four samples per cycle) keeps that RMS near 1 mm.
        # A cutoff below the edge rounds to 0 iterations, so a smooth sphere stays under 0.05 mm.
        ripple_rms = ripple["band_energy"][0]["bands"][0]["rms_m"]
        assert 0.0005 < ripple_rms < 0.0015, ripple_rms

        symmetric = client.tool("blinder_sculpt_measure", {"object": "Coarse", "symmetry": "x"})
        assert symmetric["ok"] is True, symmetric
        assert symmetric["symmetry"]["max_error_m"] < 1e-5, symmetric["symmetry"]
        assert symmetric["symmetry"]["unmatched"] == 0
        shifted = client.tool("blinder_sculpt_measure", {"object": "CoarseAsym", "symmetry": "x"})
        assert abs(shifted["symmetry"]["max_error_m"] - fixture["expected_shift_m"]) < 5e-4, shifted["symmetry"]
        assert shifted["symmetry"]["unmatched"] >= 1

        identical = client.tool("blinder_sculpt_measure", {"object": "Coarse", "compare": {"with": "CoarseSame"}})
        assert identical["compare"]["max_m"] == 0.0
        assert identical["compare"]["mean_m"] == 0.0
        assert identical["compare"]["verts_moved"] == 0
        changed = client.tool("blinder_sculpt_measure", {"object": "Coarse", "compare": {"with": "CoarseMoved"}})
        assert abs(changed["compare"]["max_m"] - fixture["expected_compare_m"]) < 1e-6
        assert changed["compare"]["verts_moved"] == 1

        mismatch = client.tool("blinder_sculpt_measure", {"object": "Coarse", "compare": {"with": "Box"}})
        assert mismatch["ok"] is False and mismatch["error"]["code"] == "COMPARE_TOPOLOGY_MISMATCH", mismatch

        opened = client.tool(
            "blinder_sculpt_measure",
            {"object": "OpenBox", "measure": [{"volume": {}}], "region_stats": [{"all": True}]},
        )
        assert opened["ok"] is True, opened
        assert opened["mesh"]["closed"] is False
        assert opened["measure"][0]["volume_valid"] is False
        assert opened["region_stats"][0]["volume_valid"] is False
        assert isinstance(opened["measure"][0]["value"], float)
        assert any(item.get("code") == "OPEN_VOLUME" for item in opened["warnings"])

        is_error, unknown = client.tool_raw(
            "blinder_sculpt_measure", {"object": "Coarse", "measure": [{"width": {}}], "nope": 1}
        )
        assert is_error is True, unknown
        assert "nope" in unknown["error"]

        bad_region = client.tool(
            "blinder_sculpt_measure", {"object": "Coarse", "region_stats": [{"blob": True}]}
        )
        assert bad_region["ok"] is False and bad_region["error"]["code"] == "INVALID_PARAM", bad_region
        assert "volume" in bad_region["error"]["details"]["valid_keys"]
        assert "vertex_group" in bad_region["error"]["details"]["valid_keys"]

        missing = client.tool("blinder_sculpt_measure", {"object": "NoSuch", "list_fields": True})
        assert missing["error"]["code"] == "OBJECT_NOT_FOUND"
        not_mesh = client.tool("blinder_sculpt_measure", {"object": "EmptyMarker", "list_fields": True})
        assert not_mesh["error"]["code"] == "NOT_A_MESH"
        empty_region = client.tool(
            "blinder_sculpt_measure",
            {"object": "Coarse", "region_stats": [{"not": {"all": True}}]},
        )
        assert empty_region["error"]["code"] == "REGION_EMPTY"
        assert empty_region["error"]["path"].startswith("region_stats")
        missing_part = client.tool(
            "blinder_sculpt_measure", {"object": "Coarse", "region_stats": [{"part": "no-such-part"}]}
        )
        assert missing_part["error"]["code"] == "PART_NOT_FOUND"
        assert "torso" in missing_part["error"]["details"]["vertex_groups_available"]
        assert "cap" in missing_part["error"]["details"]["vertex_groups_available"]
        missing_group = client.tool(
            "blinder_sculpt_measure",
            {"object": "Coarse", "region_stats": [{"vertex_group": "no-such-group"}]},
        )
        assert missing_group["error"]["code"] == "VERTEX_GROUP_NOT_FOUND"
        nothing = client.tool("blinder_sculpt_measure", {"object": "Coarse"})
        assert nothing["error"]["code"] == "INVALID_PARAM"
        bad_axis = client.tool("blinder_sculpt_measure", {"object": "Coarse", "symmetry": "w"})
        assert bad_axis["error"]["code"] == "INVALID_PARAM"
        assert bad_axis["error"]["details"]["valid_values"] == ["x", "y", "z"]
        bad_anchor = client.tool(
            "blinder_sculpt_measure",
            {
                "object": "Coarse",
                "region_stats": [
                    {
                        "anchor": {"face": 0, "triangle": 1000000000, "vertices": [0, 1, 2], "loops": [0, 1, 2], "barycentric": [1, 0, 0]},
                        "radius": 0.1,
                    }
                ],
            },
        )
        assert bad_anchor["error"]["code"] == "ANCHOR_INVALID", bad_anchor

        digests = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "def digest(name):\n"
            "    obj = blinder.data.objects[name]\n"
            "    coords = __import__('numpy').empty(len(obj.data.vertices) * 3, dtype=__import__('numpy').float32)\n"
            "    obj.data.vertices.foreach_get('co', coords)\n"
            "    return hashlib.sha256(coords.tobytes()).hexdigest()\n"
            "result = {name: digest(name) for name in ['Dense', 'Coarse', 'Ripple', 'CoarseAsym', 'CoarseMoved']}\n"
        )
        assert digests == fixture["digests"], digests
    finally:
        client.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: sculpt_measure_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_sculpt_measure(blinder_bin)
    print("[PASS] sculpt_measure_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
