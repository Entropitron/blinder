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
from typing import Any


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


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: gravity_destruction_test.py /path/to/blinder", file=sys.stderr)
        return 1
    binary = sys.argv[1]
    tmp = Path(tempfile.mkdtemp(prefix="blinder_gravity_"))
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        # Zero-impulse crumble: pieces stay put until release, top first.
        _scene(client)
        client.python(
            """
import blinder
blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)
result = True
"""
        )
        out = tmp / "crumble"
        report = client.tool(
            "blinder_fx_destruction",
            {
                "name": "Crate",
                "output_dir": str(out),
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
    rows.append({
        "name": name,
        "release": release,
        "z": center_z,
        "moved_before": (before - start).length,
    })
floors = [obj.name for obj in blinder.data.objects if "Floor" in obj.name]
scene.frame_set(24)
blinder.context.view_layer.update()
min_z = min(min((obj.matrix_world @ v.co).z for v in obj.data.vertices) for obj in blinder.data.objects if obj.name in releases)
result = {"rows": rows, "floors": floors, "min_z": min_z}
"""
            % json.dumps(report["releases"])
        )
        assert held["floors"] == [], held
        assert all(row["moved_before"] < 1e-4 for row in held["rows"]), held
        order = sorted(held["rows"], key=lambda row: (-row["z"], row["name"]))
        releases = [row["release"] for row in order]
        assert releases == sorted(releases), held
        assert held["min_z"] > -0.05, held
        sunk = client.python(
            """
import blinder
from blinder.rigidbody import overlap_report
names = %s
scene = blinder.context.scene
worst = 0.0
for frame in range(1, 25):
    scene.frame_set(frame)
    blinder.context.view_layer.update()
    report = overlap_report(names, tolerance=0.0)
    if report["pairs"]:
        worst = max(worst, report["pairs"][0]["depth"])
result = worst
"""
            % json.dumps(report["shards"])
        )
        assert sunk < 0.03, sunk
        shard_name = report["shards"][0]
        before = client.python(
            """
import blinder
scene = blinder.context.scene
scene.frame_set(24)
blinder.context.view_layer.update()
body = blinder.data.objects[%r]
result = [body.matrix_world.translation.x, body.matrix_world.translation.y, body.matrix_world.translation.z]
"""
            % shard_name
        )
        glb = tmp / "crumble.glb"
        usd = tmp / "crumble.usda"
        client.tool(
            "blinder_export_asset",
            {
                "filepath": str(glb),
                "profile": "gltf_glb",
                "qa_enabled": False,
                "options": {"export_animations": True},
            },
        )
        client.tool(
            "blinder_export_asset",
            {
                "filepath": str(usd),
                "profile": "usd_ascii",
                "qa_enabled": False,
                "options": {"export_animation": True},
            },
        )
        assert glb.stat().st_size > 64
        text = usd.read_text(encoding="utf-8", errors="replace")
        assert shard_name in text or "fracture" in text, text[:400]
        assert "timeSamples" in text or "xformOp" in text, text[:400]
        client.python(
            """
import blinder
blinder.ops.wm.read_factory_settings(use_empty=True)
result = True
"""
        )
        client.tool("blinder_import_asset", {"filepath": str(glb)})
        imported = client.python(
            """
import blinder
scene = blinder.context.scene
shard = next(obj for obj in blinder.data.objects if obj.type == "MESH" and %r in obj.name)
scene.frame_set(24)
blinder.context.view_layer.update()
result = [shard.matrix_world.translation.x, shard.matrix_world.translation.y, shard.matrix_world.translation.z]
"""
            % shard_name
        )
        assert max(abs(a - b) for a, b in zip(before, imported)) < 0.02, (before, imported)
        client.python(
            """
import blinder
blinder.ops.wm.read_factory_settings(use_empty=True)
result = True
"""
        )
        client.tool("blinder_import_asset", {"filepath": str(usd)})
        imported_usd = client.python(
            """
import blinder
scene = blinder.context.scene
shard = next(obj for obj in blinder.data.objects if obj.type == "MESH" and %r in obj.name)
scene.frame_set(24)
blinder.context.view_layer.update()
result = [shard.matrix_world.translation.x, shard.matrix_world.translation.y, shard.matrix_world.translation.z]
"""
            % shard_name
        )
        assert max(abs(a - b) for a, b in zip(before, imported_usd)) < 0.02, (before, imported_usd)

        # Same inputs, same releases and travel.
        _scene(client)
        client.python(
            """
import blinder
blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)
result = True
"""
        )
        again = client.tool(
            "blinder_fx_destruction",
            {
                "name": "Crate",
                "output_dir": str(tmp / "crumble2"),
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
        assert again["releases"] == report["releases"], (again["releases"], report["releases"])
        assert again["tracks"] == report["tracks"], "same inputs must bake the same tracks"

        # Explicit release frames, and a bake longer than 48 frames starting away from 1.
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
        assert baked["frames"] == 60, baked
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

        # Overlap report: clean Voronoi pieces touch, a pushed piece overlaps.
        _scene(client)
        client.python(
            """
import blinder
blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 0.6), calc_uvs=False)
result = True
"""
        )
        fractured = client.tool("blinder_fracture", {"name": "Crate", "count": 6, "seed": 3, "timeout_s": 60})
        names = [piece["name"] for piece in fractured["pieces"]]
        clean = client.python(
            """
import blinder
from blinder.rigidbody import overlap_report
result = overlap_report(%s)
"""
            % json.dumps(names)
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
        assert dirty["pairs"][0]["depth"] > dirty["pairs"][0]["tolerance"], dirty
        stopped = client.tool_raw(
            "blinder_rigidbody_bake",
            {
                "bodies": names,
                "frames": 4,
                "frame_start": 1,
                "shape": "CONVEX_HULL",
                "overlap": "stop",
            },
        )
        assert stopped[0] is True, stopped
        assert "overlap" in str(stopped[1]).lower() or "overlap" in str(stopped[1]), stopped

        # Compound body follows a carrier, then keeps velocity at release.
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
        bound = client.tool(
            "blinder_collision",
            {"name": "Shard", "kinds": ["box"], "bind": True, "release_frame": 8},
        )
        assert bound["compound"]["shape"] == "COMPOUND", bound
        client.tool(
            "blinder_rigidbody_bake",
            {
                "bodies": ["Shard"],
                "colliders": ["Floor"],
                "frames": 16,
                "frame_start": 1,
                "shape": "COMPOUND",
                "overlap": "off",
            },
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

        # Moving collider: a released piece must not pass through it.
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
result = {"min_gap": min(gaps), "end_gap": gaps[-1]}
"""
        )
        assert blocked["min_gap"] > -0.05, blocked

        # Timeout leaves no partial bake state.
        _scene(client)
        client.python(
            """
import blinder
blinder.create_cube("Floor", size=1.0, location=(0.0, 0.0, -0.05), scale=(4.0, 4.0, 0.1), calc_uvs=False)
blinder.create_cube("Drop", size=0.4, location=(0.0, 0.0, 2.0), calc_uvs=False)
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
floor = blinder.data.objects["Floor"]
result = {
    "drop_body": drop.rigid_body is not None,
    "floor_body": floor.rigid_body is not None,
    "action": bool(drop.animation_data and drop.animation_data.action),
}
"""
        )
        assert leftover["drop_body"] is False, leftover
        assert leftover["floor_body"] is False, leftover
    finally:
        client.close()
    print("gravity_destruction_test: crumble, bake, overlap, compound release, and export passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
