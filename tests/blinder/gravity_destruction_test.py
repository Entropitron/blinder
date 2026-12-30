#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Gravity destruction, multi-body bake, overlap, and export.

    python3 tests/blinder/gravity_destruction_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable


class McpClient:
    def __init__(self, blinder_bin: str, timeout: str = "300") -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", timeout],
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

    def python(self, code: str, timeout_s: float = 120) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": timeout_s})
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


def _scene(client: McpClient) -> None:
    client.python(
        """
import blinder
blinder.ops.wm.read_factory_settings(use_empty=True)
result = True
"""
    )


def test_zero_impulse_crumble(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python(
        """
import blinder
blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)
result = True
"""
    )
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "crumble"),
            "count": 6,
            "seed": 3,
            "frames": 24,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "height",
            "release_start": 4,
        },
    )
    assert report["ok"] is True, report
    held = client.python(
        """
import blinder
from blinder.rigidbody import overlap_report
scene = blinder.context.scene
releases = %s
rows = []
for name, release in releases.items():
    obj = blinder.data.objects[name]
    scene.frame_set(1)
    blinder.context.view_layer.update()
    start = obj.matrix_world.translation.copy()
    corners = [obj.matrix_world @ __import__("mathutils").Vector(corner) for corner in obj.bound_box]
    center_z = sum(corner.z for corner in corners) / len(corners)
    scene.frame_set(max(release - 1, 1))
    blinder.context.view_layer.update()
    before = obj.matrix_world.translation.copy()
    rows.append({"name": name, "release": release, "z": center_z, "moved_before": (before - start).length})
floors = [obj.name for obj in blinder.data.objects if "Floor" in obj.name]
worst = 0.0
names = list(releases)
for frame in range(1, 25):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    overlap = overlap_report(names, tolerance=0.0)
    if overlap["pairs"]:
        worst = max(worst, overlap["pairs"][0]["depth"])
scene.frame_set(24)
blinder.context.view_layer.update()
min_z = min(min((obj.matrix_world @ v.co).z for v in obj.data.vertices) for obj in blinder.data.objects if obj.name in releases)
paths = []
for name in releases:
    obj = blinder.data.objects[name]
    action = obj.animation_data.action if obj.animation_data else None
    paths.append(bool(action))
result = {"rows": rows, "floors": floors, "min_z": min_z, "worst": worst}
"""
        % json.dumps(report["releases"])
    )
    assert held["floors"] == [], held
    assert all(row["moved_before"] < 1e-4 for row in held["rows"]), held
    order = sorted(held["rows"], key=lambda row: (-row["z"], row["name"]))
    releases = [row["release"] for row in order]
    assert releases == sorted(releases), held
    assert held["min_z"] > -0.05, held
    assert held["worst"] < 0.03, held


def test_default_call_does_not_blast(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "default"),
            "count": 6,
            "seed": 3,
            "frames": 12,
        },
    )
    assert report["ok"] is True, report
    motion = client.python(
        """
tracks = %s
rows = []
for name, track in tracks.items():
    start = track[0]["location"]
    end = track[-1]["location"]
    horiz = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
    rows.append({"name": name, "drop": start[2] - end[2], "horiz": horiz, "travel": ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2 + (end[2] - start[2]) ** 2) ** 0.5})
result = rows
"""
        % json.dumps(report["tracks"])
    )
    assert all(row["drop"] > 0.2 for row in motion), motion
    assert max(row["horiz"] for row in motion) < 0.8, motion
    assert max(row["travel"] for row in motion) < 1.6, motion


def test_frame_start_release_falls(client: McpClient, tmp: Path) -> None:
    _scene(client)
    rest = client.python(
        """
import blinder
blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)
result = True
"""
    )
    del rest
    fractured = client.tool("blinder_fracture", {"name": "Crate", "count": 6, "seed": 3, "timeout_s": 60})
    held = client.python(
        """
import blinder
names = %s
# Destroy recenters each shard on its bounds before the bake. Record that
# rest height, not the fracture origin shared with the source cube.
for name in names:
    obj = blinder.data.objects[name]
    for other in blinder.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    blinder.context.view_layer.objects.active = obj
    blinder.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")
blinder.context.view_layer.update()
result = {name: blinder.data.objects[name].matrix_world.translation.z for name in names}
"""
        % json.dumps([piece["name"] for piece in fractured["pieces"]])
    )
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "frame_start"),
            "count": 6,
            "seed": 3,
            "frames": 8,
            "mode": "radial",
            "strength": 0,
            "spin": 0,
        },
    )
    dropped = client.python(
        """
import blinder
scene = blinder.context.scene
held = %s
rows = []
for name, z_held in held.items():
    obj = blinder.data.objects[name]
    scene.frame_set(1)
    blinder.context.view_layer.update()
    z_release = obj.matrix_world.translation.z
    scene.frame_set(2)
    blinder.context.view_layer.update()
    z_next = obj.matrix_world.translation.z
    rows.append({
        "name": name,
        "z_held": z_held,
        "z_release": z_release,
        "z_next": z_next,
        "drop_on_release": z_held - z_release,
        "drop_after": z_release - z_next,
    })
result = rows
"""
        % json.dumps(held)
    )
    assert all(row["drop_on_release"] > 0.002 for row in dropped), dropped
    assert all(row["drop_after"] > 0.002 for row in dropped), dropped


def test_crumble_contact_limits(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "contact"),
            "count": 6,
            "seed": 3,
            "frames": 16,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "height",
            "release_start": 1,
            "floor": 0.0,
        },
    )
    measured = client.python(
        """
import blinder
from blinder.rigidbody import overlap_report
scene = blinder.context.scene
names = %s
worst_overlap = 0.0
worst_floor = 0.0
for frame in range(1, 17):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    overlap = overlap_report(names, tolerance=0.0)
    if overlap["pairs"]:
        worst_overlap = max(worst_overlap, overlap["pairs"][0]["depth"])
    min_z = min(min((blinder.data.objects[name].matrix_world @ v.co).z for v in blinder.data.objects[name].data.vertices) for name in names)
    worst_floor = max(worst_floor, -min_z)
result = {"worst_overlap": worst_overlap, "worst_floor": worst_floor}
"""
        % json.dumps(report["shards"])
    )
    assert measured["worst_overlap"] < 0.01, measured
    assert measured["worst_floor"] < 0.01, measured
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    landed = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "contact_default"),
            "count": 6,
            "seed": 3,
            "frames": 16,
            "floor": 0.0,
        },
    )
    settled = client.python(
        """
import blinder
from blinder.rigidbody import overlap_report
scene = blinder.context.scene
names = %s
worst_overlap = 0.0
worst_floor = 0.0
for frame in range(1, 17):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    overlap = overlap_report(names, tolerance=0.0)
    if overlap["pairs"]:
        worst_overlap = max(worst_overlap, overlap["pairs"][0]["depth"])
    min_z = min(min((blinder.data.objects[name].matrix_world @ v.co).z for v in blinder.data.objects[name].data.vertices) for name in names)
    worst_floor = max(worst_floor, -min_z)
result = {"worst_overlap": worst_overlap, "worst_floor": worst_floor}
"""
        % json.dumps(landed["shards"])
    )
    assert settled["worst_overlap"] < 0.01, settled
    assert settled["worst_floor"] < 0.01, settled


def test_same_inputs_repeat(client: McpClient, tmp: Path) -> None:
    args = {
        "name": "Crate",
        "count": 6,
        "seed": 3,
        "frames": 24,
        "mode": "gravity",
        "strength": 0,
        "spin": 0,
        "release": "height",
        "release_start": 4,
    }
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    first = client.tool("blinder_fx_destruction", {**args, "output_dir": str(tmp / "repeat_a")})
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    second = client.tool("blinder_fx_destruction", {**args, "output_dir": str(tmp / "repeat_b")})
    assert second["releases"] == first["releases"], (second["releases"], first["releases"])
    assert second["tracks"] == first["tracks"], "same inputs must bake the same tracks"


def test_direction_release(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "direction"),
            "count": 6,
            "seed": 3,
            "frames": 16,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "direction",
            "direction": [1.0, 0.0, 0.0],
            "release_start": 2,
        },
    )
    rows = client.python(
        """
import blinder
releases = %s
rows = []
for name, release in releases.items():
    obj = blinder.data.objects[name]
    corners = [obj.matrix_world @ __import__("mathutils").Vector(corner) for corner in obj.bound_box]
    center_x = sum(corner.x for corner in corners) / len(corners)
    rows.append({"release": release, "x": center_x})
result = rows
"""
        % json.dumps(report["releases"])
    )
    ordered = sorted(rows, key=lambda row: (-row["x"], row["release"]))
    frames = [row["release"] for row in ordered]
    assert frames == sorted(frames), rows


def test_long_bake_other_start(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python(
        """
import blinder
blinder.context.scene.frame_start = 10
blinder.context.scene.gravity = (0.0, 0.0, -9.81)
blinder.create_cube("Floor", size=1.0, location=(0.0, 0.0, -0.05), scale=(8.0, 8.0, 0.1), calc_uvs=False)
blinder.create_cube("A", size=0.4, location=(-0.4, 0.0, 1.4), calc_uvs=False)
blinder.create_cube("B", size=0.4, location=(0.4, 0.0, 1.8), calc_uvs=False)
result = True
"""
    )
    baked = client.tool(
        "blinder_rigidbody_bake",
        {
            "bodies": ["A", "B"],
            "colliders": ["Floor"],
            "frames": 60,
            "frame_start": 10,
            "shape": "BOX",
            "releases": {"A": 20, "B": 12},
            "overlap": "stop",
        },
    )
    assert baked["frame_start"] == 10, baked
    assert baked["frame_end"] == 69, baked
    settled = client.python(
        """
import blinder
scene = blinder.context.scene
def z(name, frame):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    return blinder.data.objects[name].matrix_world.translation.z
result = {
    "a_hold": abs(z("A", 19) - z("A", 10)),
    "b_hold": abs(z("B", 11) - z("B", 10)),
    "a_end": z("A", 69),
    "b_end": z("B", 69),
    "a_late": abs(z("A", 69) - z("A", 64)),
    "gravity": list(scene.gravity),
    "start": scene.frame_start,
}
"""
    )
    assert settled["a_hold"] < 1e-4, settled
    assert settled["b_hold"] < 1e-4, settled
    assert settled["a_end"] < 0.4 and settled["b_end"] < 0.4, settled
    assert settled["a_late"] < 0.02, settled
    assert settled["gravity"][2] < -9.0, settled
    assert settled["start"] == 10, settled


def test_overlap_voronoi_and_concave(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 0.6), calc_uvs=False)\nresult = True\n")
    fractured = client.tool("blinder_fracture", {"name": "Crate", "count": 6, "seed": 3, "timeout_s": 60})
    names = [piece["name"] for piece in fractured["pieces"]]
    clean = client.python(
        "import blinder\nfrom blinder.rigidbody import overlap_report\nresult = overlap_report(%s)\n" % json.dumps(names)
    )
    assert clean["pairs"] == [], clean
    dirty = client.python(
        """
import blinder
from blinder.rigidbody import overlap_report
left = blinder.data.objects[%r]
right = blinder.data.objects[%r]
def center(obj):
    corners = [obj.matrix_world @ __import__("mathutils").Vector(corner) for corner in obj.bound_box]
    acc = corners[0].copy()
    for corner in corners[1:]:
        acc += corner
    return acc / len(corners)
delta = center(left) - center(right)
right.location = right.location + delta * 0.85
blinder.context.view_layer.update()
result = overlap_report([left.name, right.name])
"""
        % (names[0], names[1])
    )
    assert dirty["pairs"], dirty
    stopped = client.tool_raw(
        "blinder_rigidbody_bake",
        {"bodies": names, "frames": 4, "frame_start": 1, "shape": "CONVEX_HULL", "overlap": "stop"},
    )
    assert stopped[0] is True, stopped

    _scene(client)
    gap = client.python(
        """
import bmesh, blinder
from blinder.rigidbody import overlap_report
mesh = blinder.data.meshes.new("Channel")
bm = bmesh.new()
def box(loc, scale):
    geom = bmesh.ops.create_cube(bm, size=1.0)
    for vert in geom["verts"]:
        vert.co.x = vert.co.x * scale[0] + loc[0]
        vert.co.y = vert.co.y * scale[1] + loc[1]
        vert.co.z = vert.co.z * scale[2] + loc[2]
box((0.0, 0.0, 0.0), (2.0, 1.0, 0.2))
box((-0.9, 0.0, 0.6), (0.2, 1.0, 1.0))
box((0.9, 0.0, 0.6), (0.2, 1.0, 1.0))
bm.to_mesh(mesh)
bm.free()
channel = blinder.data.objects.new("Channel", mesh)
blinder.context.scene.collection.objects.link(channel)
blinder.create_cube("Pellet", size=0.3, location=(0.0, 0.0, 0.45), calc_uvs=False)
blinder.context.view_layer.update()
result = overlap_report(["Pellet", "Channel"])
"""
    )
    assert gap["pairs"] == [], gap

    compound = client.python(
        """
import blinder
from blinder.rigidbody import overlap_report
parent = blinder.create_cube("Rig", size=0.2, location=(0.0, 0.0, 1.0), calc_uvs=False)
left = blinder.create_cube("Rig_L", size=0.4, location=(-1.0, 0.0, 1.0), calc_uvs=False)
right = blinder.create_cube("Rig_R", size=0.4, location=(1.0, 0.0, 1.0), calc_uvs=False)
for child in (left, right):
    world = child.matrix_world.copy()
    child.parent = parent
    child.matrix_world = world
blinder.ops.rigidbody.world_add()
blinder.context.view_layer.objects.active = parent
parent.select_set(True)
blinder.ops.rigidbody.object_add(type="ACTIVE")
parent.rigid_body.collision_shape = "COMPOUND"
left.matrix_world = __import__("mathutils").Matrix.Translation((-1.0, 0.0, 1.0))
right.matrix_world = __import__("mathutils").Matrix.Translation((1.0, 0.0, 1.0))
blinder.create_cube("Gap", size=0.2, location=(0.0, 0.0, 1.0), calc_uvs=False)
blinder.context.view_layer.update()
result = overlap_report(["Rig", "Gap"])
"""
    )
    assert compound["pairs"] == [], compound


def test_compound_release_velocity(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python(
        """
import blinder
carrier = blinder.create_cube("Carrier", size=0.6, location=(0.0, 0.0, 1.5), calc_uvs=False)
body = blinder.create_cube("Shard", size=0.4, location=(0.0, 0.0, 1.5), calc_uvs=False)
world = body.matrix_world.copy()
body.parent = carrier
body.matrix_world = world
blinder.create_cube("Floor", size=1.0, location=(0.0, 0.0, -0.05), scale=(6.0, 6.0, 0.1), calc_uvs=False)
carrier.location = (0.0, 0.0, 1.5)
carrier.keyframe_insert("location", frame=1)
carrier.location = (1.2, 0.0, 1.5)
carrier.keyframe_insert("location", frame=8)
result = True
"""
    )
    bound = client.tool("blinder_collision", {"name": "Shard", "kinds": ["box"], "bind": True, "release_frame": 8})
    assert bound["compound"]["shape"] == "COMPOUND", bound
    client.tool(
        "blinder_rigidbody_bake",
        {"bodies": ["Shard"], "colliders": ["Floor"], "frames": 16, "frame_start": 1, "shape": "COMPOUND", "overlap": "off"},
    )
    carried = client.python(
        """
import blinder
scene = blinder.context.scene
body = blinder.data.objects["Shard"]
def pose(frame):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    return [body.matrix_world.translation.x, body.matrix_world.translation.z]
result = {"f7": pose(7), "f8": pose(8), "f10": pose(10)}
"""
    )
    assert carried["f7"][0] > 0.5, carried
    assert carried["f8"][0] > carried["f7"][0], carried
    assert carried["f10"][0] > carried["f8"][0], carried
    assert carried["f10"][1] < carried["f8"][1], carried


def test_moving_collider(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python(
        """
import blinder
mover = blinder.create_cube("Mover", size=1.0, location=(0.0, 0.0, 0.4), scale=(2.0, 2.0, 0.2), calc_uvs=False)
mover.location = (0.0, 0.0, 0.4)
mover.keyframe_insert("location", frame=1)
mover.location = (0.0, 0.0, 0.8)
mover.keyframe_insert("location", frame=20)
blinder.create_cube("Drop", size=0.3, location=(0.0, 0.0, 1.6), calc_uvs=False)
result = True
"""
    )
    client.tool(
        "blinder_rigidbody_bake",
        {
            "bodies": ["Drop"],
            "colliders": ["Mover"],
            "frames": 20,
            "frame_start": 1,
            "shape": "BOX",
            "shapes": {"Mover": "BOX"},
            "overlap": "off",
        },
    )
    blocked = client.python(
        """
import blinder
scene = blinder.context.scene
drop = blinder.data.objects["Drop"]
mover = blinder.data.objects["Mover"]
gaps = []
for frame in range(1, 21):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    drop_bottom = min((drop.matrix_world @ v.co).z for v in drop.data.vertices)
    mover_top = max((mover.matrix_world @ v.co).z for v in mover.data.vertices)
    gaps.append(drop_bottom - mover_top)
result = {"min_gap": min(gaps)}
"""
    )
    assert blocked["min_gap"] > -0.05, blocked


def test_export_round_trip(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "export"),
            "count": 4,
            "seed": 3,
            "frames": 12,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "height",
            "release_start": 2,
        },
    )
    shard_name = report["shards"][0]
    before = client.python(
        """
import blinder
scene = blinder.context.scene
scene.frame_set(12)
blinder.context.view_layer.update()
body = blinder.data.objects[%r]
result = [body.matrix_world.translation.x, body.matrix_world.translation.y, body.matrix_world.translation.z]
"""
        % shard_name
    )
    glb = tmp / "crumble.glb"
    usd = tmp / "crumble.usda"
    client.tool("blinder_export_asset", {"filepath": str(glb), "profile": "gltf_glb", "qa_enabled": False, "options": {"export_animations": True}})
    client.tool("blinder_export_asset", {"filepath": str(usd), "profile": "usd_ascii", "qa_enabled": False, "options": {"export_animation": True}})
    for path in (glb, usd):
        _scene(client)
        client.tool("blinder_import_asset", {"filepath": str(path)})
        imported = client.python(
            """
import blinder
scene = blinder.context.scene
shard = next(obj for obj in blinder.data.objects if obj.type == "MESH" and %r in obj.name)
scene.frame_set(12)
blinder.context.view_layer.update()
result = [shard.matrix_world.translation.x, shard.matrix_world.translation.y, shard.matrix_world.translation.z]
"""
            % shard_name
        )
        assert max(abs(a - b) for a, b in zip(before, imported)) < 0.02, (path.name, before, imported)


def test_timeout_cleanup(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python(
        """
import blinder
blinder.create_cube("Floor", size=1.0, location=(0.0, 0.0, -0.05), scale=(4.0, 4.0, 0.1), calc_uvs=False)
body = blinder.create_cube("Drop", size=0.4, location=(0.0, 0.0, 2.0), calc_uvs=False)
body.location = (0.0, 0.0, 2.0)
body.keyframe_insert("location", frame=1)
body.location = (0.4, 0.0, 2.0)
body.keyframe_insert("location", frame=8)
result = True
"""
    )
    timed = client.tool_raw(
        "blinder_rigidbody_bake",
        {
            "bodies": ["Drop"],
            "colliders": ["Floor"],
            "frames": 4000,
            "frame_start": 1,
            "shape": "BOX",
            "overlap": "off",
            "timeout_s": 0.2,
        },
    )
    assert timed[0] is True, timed
    leftover = client.python(
        """
import blinder
drop = blinder.data.objects["Drop"]
scene = blinder.context.scene
scene.frame_set(8)
blinder.context.view_layer.update()
result = {
    "drop_body": drop.rigid_body is not None,
    "floor_body": blinder.data.objects["Floor"].rigid_body is not None,
    "x": drop.matrix_world.translation.x,
}
"""
    )
    assert leftover["drop_body"] is False, leftover
    assert leftover["floor_body"] is False, leftover
    assert abs(leftover["x"] - 0.4) < 1e-4, leftover


def test_carrier_follow_and_impulse(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python(
        """
import blinder
carrier = blinder.create_cube("Carrier", size=1.0, location=(0.0, 0.0, 1.4), scale=(2.0, 2.0, 0.1), calc_uvs=False)
blinder.context.view_layer.objects.active = carrier
carrier.select_set(True)
blinder.ops.object.transform_apply(location=False, rotation=False, scale=True)
carrier.rotation_mode = "XYZ"
carrier.location = (0.0, 0.0, 1.4)
carrier.rotation_euler = (0.0, 0.0, 0.0)
carrier.keyframe_insert("location", frame=1)
carrier.keyframe_insert("rotation_euler", frame=1)
carrier.location = (1.0, 0.2, 1.4)
carrier.rotation_euler = (0.0, 0.0, 0.9)
carrier.keyframe_insert("location", frame=12)
carrier.keyframe_insert("rotation_euler", frame=12)
source = blinder.create_cube("Crate", size=0.5, location=(0.0, 0.0, 1.7), calc_uvs=False)
source.rotation_mode = "XYZ"
source.rotation_euler = (0.3, 0.2, 0.5)
source.scale = (1.2, 0.8, 1.0)
blinder.context.scene.frame_set(1)
blinder.context.view_layer.update()
world = source.matrix_world.copy()
source.parent = carrier
source.matrix_world = world
blinder.context.view_layer.update()
result = True
"""
    )
    quiet = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "carrier_quiet"),
            "count": 4,
            "seed": 2,
            "frames": 12,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "carrier": "Carrier",
            "release": "height",
            "release_start": 6,
        },
    )
    followed = client.python(
        """
import blinder
scene = blinder.context.scene
releases = %s
carrier = blinder.data.objects["Carrier"]
rows = []
for name, release in releases.items():
    obj = blinder.data.objects[name]
    scene.frame_set(1)
    blinder.context.view_layer.update()
    start = carrier.matrix_world.inverted() @ obj.matrix_world.translation
    scene.frame_set(max(release - 1, 1))
    blinder.context.view_layer.update()
    held = carrier.matrix_world.inverted() @ obj.matrix_world.translation
    scene.frame_set(release)
    blinder.context.view_layer.update()
    before = obj.matrix_world.to_quaternion()
    rows.append({"drift": (held - start).length, "release_dot": abs(before.dot(obj.matrix_world.to_quaternion()))})
result = rows
"""
        % json.dumps(quiet["releases"])
    )
    assert all(row["drift"] < 0.02 for row in followed), followed
    landed = client.python(
        """
import blinder
scene = blinder.context.scene
scene.frame_set(scene.frame_end)
blinder.context.view_layer.update()
names = %s
result = min(min((blinder.data.objects[name].matrix_world @ v.co).z for v in blinder.data.objects[name].data.vertices) for name in names)
"""
        % json.dumps(list(quiet["releases"]))
    )
    assert landed > -0.05, landed
    leftover = client.python(
        """
import blinder
from blinder.animation import _action_fcurves
names = %s
left = []
for name in names:
    obj = blinder.data.objects[name]
    for curve in _action_fcurves(obj):
        if curve.data_path == "rigid_body.kinematic" and curve.keyframe_points:
            left.append(name)
result = left
"""
        % json.dumps(list(quiet["releases"]))
    )
    assert leftover == [], leftover

    _scene(client)
    client.python(
        """
import blinder
carrier = blinder.create_cube("Carrier", size=1.0, location=(0.0, 0.0, 1.4), scale=(2.0, 2.0, 0.1), calc_uvs=False)
blinder.context.view_layer.objects.active = carrier
carrier.select_set(True)
blinder.ops.object.transform_apply(location=False, rotation=False, scale=True)
carrier.rotation_mode = "XYZ"
carrier.location = (0.0, 0.0, 1.4)
carrier.rotation_euler = (0.0, 0.0, 0.0)
carrier.keyframe_insert("location", frame=1)
carrier.keyframe_insert("rotation_euler", frame=1)
carrier.location = (1.0, 0.2, 1.4)
carrier.rotation_euler = (0.0, 0.0, 0.9)
carrier.keyframe_insert("location", frame=12)
carrier.keyframe_insert("rotation_euler", frame=12)
source = blinder.create_cube("Crate", size=0.5, location=(0.0, 0.0, 1.7), calc_uvs=False)
source.rotation_mode = "XYZ"
source.rotation_euler = (0.3, 0.2, 0.5)
source.scale = (1.2, 0.8, 1.0)
blinder.context.scene.frame_set(1)
blinder.context.view_layer.update()
world = source.matrix_world.copy()
source.parent = carrier
source.matrix_world = world
blinder.context.view_layer.update()
result = True
"""
    )
    pushed = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "carrier_push"),
            "count": 4,
            "seed": 2,
            "frames": 12,
            "fps": 24,
            "mode": "radial",
            "strength": 2.0,
            "spin": 1.0,
            "carrier": "Carrier",
            "release": "height",
            "release_start": 6,
        },
    )
    jumps = client.python(
        """
import blinder
scene = blinder.context.scene
releases = %s
rows = []
for name, release in releases.items():
    obj = blinder.data.objects[name]
    scene.frame_set(max(release - 2, 1))
    blinder.context.view_layer.update()
    earlier = obj.matrix_world.translation.copy()
    scene.frame_set(max(release - 1, 1))
    blinder.context.view_layer.update()
    before = obj.matrix_world.copy()
    scene.frame_set(release)
    blinder.context.view_layer.update()
    after = obj.matrix_world.copy()
    before_q = before.to_quaternion()
    after_q = after.to_quaternion()
    held_step = before.to_translation() - earlier
    release_step = after.to_translation() - before.to_translation()
    align = 0.0
    if held_step.length > 1e-6 and release_step.length > 1e-6:
        align = held_step.normalized().dot(release_step.normalized())
    rows.append({
        "jump": release_step.length,
        "dot": abs(before_q.dot(after_q)),
        "align": align,
        "held": held_step.length,
    })
result = rows
"""
        % json.dumps(pushed["releases"])
    )
    # The outward key finishes on the last held frame, so the release frame
    # keeps moving instead of snapping back onto the carrier.
    assert all(row["jump"] > 0.04 for row in jumps), jumps
    assert all(row["dot"] > 0.75 for row in jumps), jumps


def test_parented_body_without_release(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python(
        """
import blinder
parent = blinder.create_cube("Mover", size=0.3, location=(2.0, 0.0, 0.0), calc_uvs=False)
parent.location = (2.0, 0.0, 0.0)
parent.keyframe_insert("location", frame=1)
parent.location = (3.0, 0.0, 0.0)
parent.keyframe_insert("location", frame=8)
body = blinder.create_cube("Held", size=0.3, location=(2.0, 0.0, 1.2), calc_uvs=False)
world = body.matrix_world.copy()
body.parent = parent
body.matrix_world = world
blinder.create_cube("Floor", size=1.0, location=(2.5, 0.0, -0.05), scale=(6.0, 6.0, 0.1), calc_uvs=False)
result = True
"""
    )
    client.tool(
        "blinder_rigidbody_bake",
        {"bodies": ["Held"], "colliders": ["Floor"], "frames": 8, "frame_start": 1, "shape": "BOX", "shapes": {"Floor": "BOX"}, "overlap": "off"},
    )
    posed = client.python(
        """
import blinder
scene = blinder.context.scene
scene.frame_set(8)
blinder.context.view_layer.update()
held = blinder.data.objects["Held"]
result = {"world_x": held.matrix_world.translation.x, "parent": held.parent.name if held.parent else None}
"""
    )
    assert posed["parent"] == "Mover", posed
    assert abs(posed["world_x"] - 3.0) < 0.05, posed


def test_failed_bake_restores_setup(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python(
        """
import blinder
body = blinder.create_cube("Path", size=0.3, location=(0.0, 0.0, 1.5), calc_uvs=False)
body.location = (0.0, 0.0, 1.5)
body.keyframe_insert("location", frame=1)
body.location = (0.5, 0.0, 1.5)
body.keyframe_insert("location", frame=8)
blinder.ops.rigidbody.world_add()
blinder.context.view_layer.objects.active = body
body.select_set(True)
blinder.ops.rigidbody.object_add(type="ACTIVE")
body.rigid_body.collision_shape = "SPHERE"
body.rigid_body.kinematic = True
blinder.create_cube("Other", size=0.3, location=(0.05, 0.0, 1.5), calc_uvs=False)
blinder.create_cube("Floor", size=1.0, location=(0.0, 0.0, -0.05), scale=(4.0, 4.0, 0.1), calc_uvs=False)
result = True
"""
    )
    failed = client.tool_raw(
        "blinder_rigidbody_bake",
        {"bodies": ["Path", "Other"], "colliders": ["Floor"], "frames": 8, "frame_start": 1, "shape": "BOX", "shapes": {"Floor": "BOX"}, "overlap": "stop"},
    )
    assert failed[0] is True, failed
    restored = client.python(
        """
import blinder
scene = blinder.context.scene
scene.frame_set(8)
blinder.context.view_layer.update()
body = blinder.data.objects["Path"]
result = {
    "x": body.matrix_world.translation.x,
    "shape": body.rigid_body.collision_shape if body.rigid_body else None,
    "kinematic": body.rigid_body.kinematic if body.rigid_body else None,
}
"""
    )
    assert abs(restored["x"] - 0.5) < 1e-4, restored
    assert restored["shape"] == "SPHERE", restored
    assert restored["kinematic"] is True, restored


def test_existing_world_survives(client: McpClient, tmp: Path) -> None:
    del tmp
    _scene(client)
    client.python(
        """
import blinder
keeper = blinder.create_cube("Keeper", size=0.3, location=(3.0, 0.0, 2.0), calc_uvs=False)
blinder.ops.rigidbody.world_add()
blinder.context.view_layer.objects.active = keeper
keeper.select_set(True)
blinder.ops.rigidbody.object_add(type="ACTIVE")
blinder.create_cube("Drop", size=0.3, location=(0.0, 0.0, 1.5), calc_uvs=False)
blinder.create_cube("Floor", size=1.0, location=(0.0, 0.0, -0.05), scale=(4.0, 4.0, 0.1), calc_uvs=False)
result = True
"""
    )
    client.tool(
        "blinder_rigidbody_bake",
        {"bodies": ["Drop"], "colliders": ["Floor"], "frames": 6, "frame_start": 1, "shape": "BOX", "shapes": {"Floor": "BOX"}, "overlap": "off"},
    )
    kept = client.python(
        """
import blinder
scene = blinder.context.scene
world = scene.rigidbody_world
names = [] if world is None or world.collection is None else [obj.name for obj in world.collection.objects]
scene.frame_set(1)
blinder.context.view_layer.update()
z1 = blinder.data.objects["Keeper"].matrix_world.translation.z
for frame in range(1, 7):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
z6 = blinder.data.objects["Keeper"].matrix_world.translation.z
result = {"names": names, "fell": 2.0 - z6, "z1": z1, "z6": z6}
"""
    )
    assert "Keeper" in kept["names"], kept
    assert kept["fell"] > 0.05, kept


def test_destroy_failure_cleans_shards(client: McpClient, tmp: Path) -> None:
    _scene(client)
    before = client.python(
        """
import blinder
from blinder.animation import _action_fcurves
blinder.context.scene.render.fps = 30
crate = blinder.create_cube("Crate", size=0.5, location=(0.0, 0.0, 1.2), calc_uvs=False)
crate.keyframe_insert("location", frame=1)
crate.location = (0.2, 0.0, 1.2)
crate.keyframe_insert("location", frame=6)
curve = next(item for item in _action_fcurves(crate) if item.data_path == "location" and item.array_index == 0)
curve.keyframe_points[0].interpolation = "BEZIER"
curve.keyframe_points[0].handle_left_type = "FREE"
curve.keyframe_points[0].handle_right_type = "FREE"
curve.keyframe_points[0].handle_left = (0.2, -0.3)
curve.keyframe_points[0].handle_right = (1.8, 0.3)
result = {
    "handle": list(curve.keyframe_points[0].handle_right),
    "value": curve.keyframe_points[0].co[1],
    "interp": curve.keyframe_points[0].interpolation,
}
"""
    )
    failed = client.tool_raw(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "missing"),
            "count": 4,
            "seed": 1,
            "frames": 6,
            "fps": 12,
            "release": "frames",
            "release_frames": [1, 1, 1, 99],
        },
    )
    assert failed[0] is True, failed
    leftover = client.python(
        """
import blinder
from blinder.animation import _action_fcurves
crate = blinder.data.objects["Crate"]
curve = next(item for item in _action_fcurves(crate) if item.data_path == "location" and item.array_index == 0)
result = {
    "shards": [obj.name for obj in blinder.data.objects if "fracture" in obj.name],
    "fps": blinder.context.scene.render.fps,
    "source": "Crate" in blinder.data.objects,
    "vat": "DestructionVAT" in blinder.data.objects,
    "handle": list(curve.keyframe_points[0].handle_right),
    "value": curve.keyframe_points[0].co[1],
    "interp": curve.keyframe_points[0].interpolation,
    "type": curve.keyframe_points[0].handle_right_type,
}
"""
    )
    assert leftover["shards"] == [], leftover
    assert leftover["fps"] == 30, leftover
    assert leftover["source"] is True, leftover
    assert leftover["vat"] is False, leftover
    assert leftover["interp"] == "BEZIER", leftover
    assert leftover["type"] == "FREE", leftover
    assert abs(leftover["handle"][0] - before["handle"][0]) < 1e-4, (before, leftover)
    assert abs(leftover["value"] - before["value"]) < 1e-5, (before, leftover)


def test_radial_impulse(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 2.0), calc_uvs=False)\nresult = True\n")
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "impulse"),
            "count": 6,
            "seed": 3,
            "frames": 6,
            "fps": 24,
            "mode": "radial",
            "strength": 4.0,
            "spin": 0.0,
            "gravity": 0.0,
            "floor": -10.0,
        },
    )
    motion = client.python(
        """
import math
from mathutils import Vector
tracks = %s
origin = Vector((0.0, 0.0, 2.0))
rows = []
for name, track in tracks.items():
    start = Vector(track[0]["location"])
    later = Vector(track[2]["location"])
    speed = (later - Vector(track[1]["location"])).length * 24.0
    outward = (later - start).dot((start - origin).normalized())
    rows.append({"name": name, "speed": speed, "outward": outward})
result = rows
"""
        % json.dumps(report["tracks"])
    )
    assert all(row["outward"] > 0.05 for row in motion), motion
    speeds = [row["speed"] for row in motion]
    assert min(speeds) > 3.2, motion
    assert max(speeds) < 4.8, motion

    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=1.0, location=(0.0, 0.0, 2.0), calc_uvs=False)\nresult = True\n")
    spun = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "spin"),
            "count": 6,
            "seed": 3,
            "frames": 6,
            "fps": 24,
            "mode": "radial",
            "strength": 0.0,
            "spin": 6.0,
            "gravity": 0.0,
            "floor": -10.0,
        },
    )
    angles = client.python(
        """
import math
tracks = %s
angles = []
for track in tracks.values():
    q0 = track[0]["quaternion"]
    q1 = track[4]["quaternion"]
    dot = min(1.0, abs(sum(a * b for a, b in zip(q0, q1))))
    angles.append(2.0 * math.acos(dot))
result = angles
"""
        % json.dumps(spun["tracks"])
    )
    assert min(angles) > 0.25, angles


def test_bounce_restitution(client: McpClient, tmp: Path) -> None:
    peaks = []
    for bounce, folder in ((0.0, "bounce0"), (1.0, "bounce1")):
        _scene(client)
        client.python("import blinder\nblinder.create_cube('Crate', size=0.4, location=(0.0, 0.0, 1.5), calc_uvs=False)\nresult = True\n")
        report = client.tool(
            "blinder_fx_destruction",
            {
                "name": "Crate",
                "output_dir": str(tmp / folder),
                "count": 2,
                "seed": 1,
                "frames": 24,
                "mode": "gravity",
                "strength": 0,
                "spin": 0,
                "bounce": bounce,
                "release": "height",
                "release_start": 1,
                "floor": 0.0,
            },
        )
        peak = client.python(
            """
tracks = %s
peak = 0.0
for track in tracks.values():
    zs = [sample["location"][2] for sample in track]
    low = min(range(len(zs)), key=lambda index: zs[index])
    if low + 1 < len(zs):
        peak = max(peak, max(zs[low:]) - zs[low])
result = peak
"""
            % json.dumps(report["tracks"])
        )
        peaks.append(peak)
    assert peaks[1] > peaks[0] + 0.05, peaks


def test_success_keeps_requested_fps(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python(
        """
import blinder
blinder.context.scene.render.fps = 24
blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)
result = True
"""
    )
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "fps30"),
            "count": 4,
            "seed": 3,
            "frames": 12,
            "fps": 30,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "height",
            "release_start": 2,
        },
    )
    shard = report["shards"][0]
    state = client.python(
        """
import blinder
scene = blinder.context.scene
scene.frame_set(12)
blinder.context.view_layer.update()
body = blinder.data.objects[%r]
result = {"fps": scene.render.fps, "z": body.matrix_world.translation.z}
"""
        % shard
    )
    assert state["fps"] == 30, state
    glb = tmp / "fps30.glb"
    usd = tmp / "fps30.usda"
    client.tool("blinder_export_asset", {"filepath": str(glb), "profile": "gltf_glb", "qa_enabled": False, "options": {"export_animations": True}})
    client.tool("blinder_export_asset", {"filepath": str(usd), "profile": "usd_ascii", "qa_enabled": False, "options": {"export_animation": True}})
    for path in (glb, usd):
        _scene(client)
        client.tool("blinder_import_asset", {"filepath": str(path)})
        imported = client.python(
            """
import blinder
scene = blinder.context.scene
scene.frame_set(12)
blinder.context.view_layer.update()
names = [obj.name for obj in blinder.data.objects if "fracture" in obj.name]
body = blinder.data.objects[names[0]]
result = {"fps": scene.render.fps, "z": body.matrix_world.translation.z, "count": len(names)}
"""
        )
        assert imported["count"] >= 1, imported
        assert abs(imported["z"] - state["z"]) < 0.05, (path.name, imported, state)


def test_failed_bake_keeps_handles(client: McpClient, tmp: Path) -> None:
    _scene(client)
    before = client.python(
        """
import blinder
from blinder.animation import _action_fcurves
path = blinder.create_cube("Path", size=0.4, location=(0.0, 0.0, 1.0), calc_uvs=False)
other = blinder.create_cube("Other", size=0.4, location=(0.1, 0.0, 1.0), calc_uvs=False)
parent = blinder.create_cube("Parent", size=0.2, location=(0.0, 0.0, 0.0), calc_uvs=False)
path.parent = parent
path.matrix_parent_inverse[0][3] = 0.25
path.rotation_mode = "XYZ"
path.keyframe_insert("location", frame=1)
path.location = (0.4, 0.0, 1.0)
path.keyframe_insert("location", frame=8)
curve = next(item for item in _action_fcurves(path) if item.data_path == "location" and item.array_index == 0)
curve.keyframe_points[0].interpolation = "BEZIER"
curve.keyframe_points[0].handle_left_type = "FREE"
curve.keyframe_points[0].handle_right_type = "FREE"
curve.keyframe_points[0].handle_left = (0.2, -0.4)
curve.keyframe_points[0].handle_right = (1.8, 0.4)
curve.extrapolation = "LINEAR"
driver = path.driver_add("rotation_euler", 2)
driver.driver.expression = "0.0"
path.animation_data.action.name = "PathAction"
track = path.animation_data.nla_tracks.new()
track.name = "Hold"
result = {
    "handle": list(curve.keyframe_points[0].handle_right),
    "type": curve.keyframe_points[0].handle_right_type,
    "inverse": path.matrix_parent_inverse[0][3],
    "action": path.animation_data.action.name,
}
"""
    )
    failed = client.tool_raw(
        "blinder_rigidbody_bake",
        {
            "bodies": ["Path", "Other"],
            "frames": 6,
            "overlap": "stop",
            "shape": "BOX",
        },
    )
    assert failed[0] is True, failed
    after = client.python(
        """
import blinder
from blinder.animation import _action_fcurves
path = blinder.data.objects["Path"]
curve = next(item for item in _action_fcurves(path) if item.data_path == "location" and item.array_index == 0)
result = {
    "handle": list(curve.keyframe_points[0].handle_right),
    "type": curve.keyframe_points[0].handle_right_type,
    "interp": curve.keyframe_points[0].interpolation,
    "extrap": curve.extrapolation,
    "inverse": path.matrix_parent_inverse[0][3],
    "drivers": len(path.animation_data.drivers),
    "nla": len(path.animation_data.nla_tracks),
    "action": path.animation_data.action.name,
}
"""
    )
    assert after["type"] == "FREE", (before, after)
    assert after["interp"] == "BEZIER", after
    assert abs(after["handle"][0] - before["handle"][0]) < 1e-4, (before, after)
    values = client.python(
        """
import blinder
from blinder.animation import _action_fcurves
path = blinder.data.objects["Path"]
curve = next(item for item in _action_fcurves(path) if item.data_path == "location" and item.array_index == 0)
result = [curve.keyframe_points[0].co[1], curve.keyframe_points[1].co[1]]
"""
    )
    assert abs(values[0] - 0.0) < 1e-4, values
    assert abs(values[1] - 0.4) < 1e-4, values
    assert abs(after["inverse"] - 0.25) < 1e-5, after
    assert after["drivers"] == 1, after
    assert after["nla"] == 1, after
    assert after["action"] == "PathAction", after


def test_vat_matches_baked_vertices(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python(
        """
import blinder
from mathutils import Euler
carrier = blinder.create_cube("Carrier", size=0.4, location=(0.0, 0.0, 1.5), calc_uvs=False)
carrier.rotation_mode = "XYZ"
carrier.keyframe_insert("location", frame=1)
carrier.location = (1.2, 0.3, 1.8)
carrier.rotation_euler = (0.2, 0.4, 0.1)
carrier.keyframe_insert("location", frame=12)
carrier.keyframe_insert("rotation_euler", frame=12)
source = blinder.create_cube("Crate", size=0.6, location=(0.0, 0.0, 1.5), calc_uvs=False)
source.rotation_mode = "XYZ"
source.rotation_euler = Euler((0.3, -0.5, 0.7), "XYZ")
source.scale = (1.4, 0.8, 1.1)
blinder.context.scene.frame_set(5)
blinder.context.view_layer.update()
result = True
"""
    )
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "vat"),
            "count": 4,
            "seed": 3,
            "frames": 12,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "height",
            "release_start": 2,
            "carrier": "Carrier",
        },
    )
    checked = client.python(
        """
import json
import blinder
import numpy as np
report = json.loads(%r)
meta = json.loads(open(report["vat"]["metadata"], encoding="utf-8").read())
image = blinder.data.images.load(report["vat"]["position_texture"])
width, height = image.size
pixels = np.array(image.pixels[:], dtype=np.float64).reshape(height, width, 4)
rgb = pixels[::-1, :, :3]
low = np.array(meta["position_bounds"]["min"])
high = np.array(meta["position_bounds"]["max"])
offsets = rgb * np.maximum(high - low, 1e-8) + low
vat = blinder.data.objects["DestructionVAT"]
rest = np.array([list(vert.co) for vert in vat.data.vertices], dtype=np.float64)
scene = blinder.context.scene
worst = 0.0
for frame in (1, 4, 8, 12):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    decoded = rest + offsets[frame - 1]
    baked = []
    for name in report["shards"]:
        obj = blinder.data.objects[name]
        for vert in obj.data.vertices:
            baked.append(np.array(obj.matrix_world @ vert.co))
    baked = np.array(baked)
    for point in decoded:
        worst = max(worst, float(np.linalg.norm(baked - point, axis=1).min()))
# Scalar reference: rotate each rest vertex by the rotation relative to frame 1.
uv = vat.data.uv_layers["UV2"]
shard_of = [0] * len(rest)
for poly in vat.data.polygons:
    for loop_index in poly.loop_indices:
        vert_index = vat.data.loops[loop_index].vertex_index
        shard_of[vert_index] = int(uv.data[loop_index].uv[0] * len(report["shards"]))
reference = 0.0
for frame in (1, 4, 8, 12):
    for index, point in enumerate(rest):
        name = report["shards"][shard_of[index]]
        track = report["tracks"][name]
        pivot0 = np.array(track[0]["location"])
        quat0 = track[0]["quaternion"]
        sample = track[frame - 1]
        local = point - pivot0
        # conjugate of first quaternion, then current * conjugate
        cw, cx, cy, cz = quat0[0], -quat0[1], -quat0[2], -quat0[3]
        qw, qx, qy, qz = sample["quaternion"]
        rw = qw * cw - qx * cx - qy * cy - qz * cz
        rx = qw * cx + qx * cw + qy * cz - qz * cy
        ry = qw * cy - qx * cz + qy * cw + qz * cx
        rz = qw * cz + qx * cy - qy * cx + qz * cw
        # rotate local by relative quaternion
        tx = 2.0 * (ry * local[2] - rz * local[1])
        ty = 2.0 * (rz * local[0] - rx * local[2])
        tz = 2.0 * (rx * local[1] - ry * local[0])
        spun = local + rw * np.array([tx, ty, tz]) + np.cross([rx, ry, rz], [tx, ty, tz])
        expect = np.array(sample["location"]) + spun
        reference = max(reference, float(np.linalg.norm((point + offsets[frame - 1][index]) - expect)))
result = {"worst": worst, "reference": reference, "decode_error": report["vat"]["decode_error"]}
"""
        % json.dumps(report)
    )
    assert checked["worst"] < 0.01, checked
    assert checked["reference"] < 0.01, checked


def test_failed_destroy_keeps_earlier_vat(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=0.5, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    first = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "vat_keep"),
            "count": 4,
            "seed": 1,
            "frames": 6,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "height",
            "release_start": 1,
        },
    )
    assert first["ok"] is True, first
    before = client.python(
        """
import blinder
blinder.create_cube("Crate", size=0.5, location=(2.0, 0.0, 1.2), calc_uvs=False)
result = {"vat": "DestructionVAT" in blinder.data.objects, "fps": blinder.context.scene.render.fps}
"""
    )
    assert before["vat"] is True, before
    failed = client.tool_raw(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "vat_fail"),
            "count": 4,
            "seed": 1,
            "frames": 6,
            "fps": 12,
            "release": "frames",
            "release_frames": [1, 1],
        },
    )
    assert failed[0] is True, failed
    kept = client.python(
        """
import blinder
result = {
    "vat": "DestructionVAT" in blinder.data.objects,
    "fps": blinder.context.scene.render.fps,
}
"""
    )
    assert kept["vat"] is True, kept
    assert kept["fps"] == before["fps"], (before, kept)


def test_release_frames_by_index(client: McpClient, tmp: Path) -> None:
    _scene(client)
    client.python("import blinder\nblinder.create_cube('Crate', size=0.6, location=(0.0, 0.0, 1.2), calc_uvs=False)\nresult = True\n")
    report = client.tool(
        "blinder_fx_destruction",
        {
            "name": "Crate",
            "output_dir": str(tmp / "indexed"),
            "count": 4,
            "seed": 1,
            "frames": 8,
            "mode": "gravity",
            "strength": 0,
            "spin": 0,
            "release": "frames",
            "release_frames": [2, 3, 4, 5],
        },
    )
    assert sorted(report["releases"].values()) == [2, 3, 4, 5], report["releases"]
    assert all(name.startswith("Crate_fracture_") for name in report["releases"]), report["releases"]


CASES: list[tuple[str, Callable]] = [
    ("zero_impulse_crumble", test_zero_impulse_crumble),
    ("default_call_does_not_blast", test_default_call_does_not_blast),
    ("frame_start_release_falls", test_frame_start_release_falls),
    ("crumble_contact_limits", test_crumble_contact_limits),
    ("same_inputs_repeat", test_same_inputs_repeat),
    ("direction_release", test_direction_release),
    ("long_bake_other_start", test_long_bake_other_start),
    ("overlap_voronoi_and_concave", test_overlap_voronoi_and_concave),
    ("compound_release_velocity", test_compound_release_velocity),
    ("moving_collider", test_moving_collider),
    ("export_round_trip", test_export_round_trip),
    ("timeout_cleanup", test_timeout_cleanup),
    ("carrier_follow_and_impulse", test_carrier_follow_and_impulse),
    ("parented_body_without_release", test_parented_body_without_release),
    ("failed_bake_restores_setup", test_failed_bake_restores_setup),
    ("existing_world_survives", test_existing_world_survives),
    ("destroy_failure_cleans_shards", test_destroy_failure_cleans_shards),
    ("release_frames_by_index", test_release_frames_by_index),
    ("radial_impulse", test_radial_impulse),
    ("bounce_restitution", test_bounce_restitution),
    ("success_keeps_requested_fps", test_success_keeps_requested_fps),
    ("failed_bake_keeps_handles", test_failed_bake_keeps_handles),
    ("vat_matches_baked_vertices", test_vat_matches_baked_vertices),
    ("failed_destroy_keeps_earlier_vat", test_failed_destroy_keeps_earlier_vat),
]


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: gravity_destruction_test.py /path/to/blinder", file=sys.stderr)
        return 1
    binary = sys.argv[1]
    tmp = Path(tempfile.mkdtemp(prefix="blinder_gravity_"))
    client = McpClient(binary)
    failed = []
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        for name, case in CASES:
            try:
                case(client, tmp)
            except Exception as exc:
                failed.append(name)
                print(f"FAIL {name}: {exc}", file=sys.stderr)
            else:
                print(f"PASS {name}")
    finally:
        client.close()
    if failed:
        print("gravity_destruction_test failed: " + ", ".join(failed), file=sys.stderr)
        return 1
    print("gravity_destruction_test: named cases passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
