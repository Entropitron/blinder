#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless tests for articulated armatures, rigid binds, skinning, and Scene IR rigs.

Usage:
    python3 tests/blinder/rigging_test.py /path/to/blinder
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
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

from blinder_client import BlinderClient  # noqa: E402


MARKER = "BLINDER_RIG_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 300) -> tuple[dict[str, Any], float]:
    tmp = tempfile.mkdtemp(prefix="blinder_rig_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(f"OUTDIR = {tmp!r}\n" + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "120"],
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
        resp = json.loads(line)
        assert resp.get("id") == self._id, resp
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        assert res.get("isError") is False, f"Tool {name} failed: {res['content'][0]['text']}"
        return json.loads(res["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=20)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


SCRIPT = r'''
import json
import math
import os

import bmesh
import blinder
from mathutils import Vector

import blinder

MARKER = "BLINDER_RIG_JSON:"


def world_positions(obj):
    blinder.sync()
    deps = blinder.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(deps)
    mesh = ev.to_mesh()
    matrix = ev.matrix_world.copy()
    points = [matrix @ vert.co.copy() for vert in mesh.vertices]
    ev.to_mesh_clear()
    return points


def rot_x(point, pivot, degrees):
    angle = math.radians(degrees)
    ca, sa = math.cos(angle), math.sin(angle)
    x = point.x - pivot.x
    y = point.y - pivot.y
    z = point.z - pivot.z
    return Vector((pivot.x + x, pivot.y + y * ca - z * sa, pivot.z + y * sa + z * ca))


def max_rotation_error(obj, rest, pivot, degrees):
    posed = world_positions(obj)
    assert len(posed) == len(rest)
    return max((rot_x(before, pivot, degrees) - after).length for before, after in zip(rest, posed))


def parse_glb(path):
    data = open(path, "rb").read()
    assert data[:4] == b"glTF", data[:8]
    offset = 12
    document = None
    while offset + 8 <= len(data):
        chunk_len = int.from_bytes(data[offset : offset + 4], "little")
        chunk_type = data[offset + 4 : offset + 8]
        chunk = data[offset + 8 : offset + 8 + chunk_len]
        offset += 8 + chunk_len
        if chunk_type == b"JSON":
            document = json.loads(chunk.decode("utf-8"))
    assert document is not None
    return document


# Edit-mode caller state must survive armature creation.
marker = blinder.create_cube("Marker", size=0.2, location=(4.0, 0.0, 0.1))
other = blinder.create_cube("Other", size=0.2, location=(4.5, 0.0, 0.1))
for obj in blinder.context.view_layer.objects:
    obj.select_set(False)
marker.select_set(True)
other.select_set(True)
blinder.context.view_layer.objects.active = marker
blinder.ops.object.mode_set(mode="EDIT")
assert marker.mode == "EDIT"
mode_arm = blinder.create_armature(
    "ModeArm",
    [{"name": "Root", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 0.4]}],
)
assert mode_arm["armature"] == "ModeArm"
assert blinder.context.view_layer.objects.active.name == "Marker"
assert marker.mode == "EDIT"
assert marker.select_get() and other.select_get()
assert blinder.data.objects["ModeArm"].select_get() is False
blinder.ops.object.mode_set(mode="OBJECT")

blinder.clear_scene()

# Rigid bone-parent hinge, then identity reset.
blinder.create_armature(
    "Hinge",
    [{"name": "Leaf", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 0.6], "rotation_mode": "XYZ"}],
)
door = blinder.create_cube("Door", size=0.2, location=(0.25, 0.0, 0.3))
parented = blinder.bind_rigid(door, "Hinge", "Leaf", method="bone_parent")
assert parented["method"] == "bone_parent"
door_rest = world_positions(door)
blinder.set_pose("Hinge", {"Leaf": {"rotation_degrees": [90.0, 0.0, 0.0]}})
door_swing = max((after - before).length for before, after in zip(door_rest, world_positions(door)))
assert door_swing > 0.2, door_swing
blinder.reset_pose("Hinge")
door_reset = max((after - before).length for before, after in zip(door_rest, world_positions(door)))
assert door_reset < 1e-4, door_reset
hinge_info = blinder.inspect_rig("Hinge")
assert hinge_info["bound_meshes"] == [{"mesh": "Door", "bone": "Leaf", "method": "bone_parent"}]

blinder.clear_scene()

bones = [
    {
        "name": "BaseLink",
        "head": [0.0, 0.0, 0.0],
        "tail": [0.0, 0.0, 0.25],
        "limits": {"use_limit_z": True, "min_z_deg": -5.0, "max_z_deg": 5.0},
    },
    {
        "name": "UpperArm",
        "head": [0.0, 0.0, 0.25],
        "tail": [0.0, 0.0, 1.05],
        "parent": "BaseLink",
        "connected": True,
        "limits": {"use_limit_x": True, "min_x_deg": -10.0, "max_x_deg": 120.0},
    },
    {
        "name": "Forearm",
        "head": [0.0, 0.0, 1.05],
        "tail": [0.0, 0.0, 1.75],
        "parent": "UpperArm",
        "connected": True,
        "rotation_mode": "XYZ",
        "limits": {"use_limit_x": True, "min_x_deg": -120.0, "max_x_deg": 120.0},
    },
]
arm = blinder.create_armature("RobotArm", bones, location=(0.0, 0.0, 0.0))
assert [bone["name"] for bone in sorted(arm["bones"], key=lambda item: item["name"])] == [
    "BaseLink",
    "Forearm",
    "UpperArm",
]
assert abs(next(bone["length"] for bone in arm["bones"] if bone["name"] == "UpperArm") - 0.8) < 1e-5

base = blinder.create_cube("BaseLink", size=0.18, location=(0.12, 0.0, 0.12))
upper = blinder.create_cube("UpperArm", size=0.14, location=(0.12, 0.0, 0.65))
fore = blinder.create_cube("Forearm", size=0.12, location=(0.10, 0.0, 1.40))
assert blinder.bind_rigid(base, "RobotArm", "BaseLink")["method"] == "weights"
assert blinder.bind_rigid(upper, "RobotArm", "UpperArm", method="weights")["bone"] == "UpperArm"
assert blinder.bind_rigid(fore, "RobotArm", "Forearm")["method"] == "weights"

pivot = Vector((0.0, 0.0, 0.25))
base_rest = world_positions(base)
upper_rest = world_positions(upper)
fore_rest = world_positions(fore)
blinder.set_pose("RobotArm", {"UpperArm": {"rotation_degrees": [90.0, 0.0, 0.0]}})
err90_upper = max_rotation_error(upper, upper_rest, pivot, 90.0)
err90_fore = max_rotation_error(fore, fore_rest, pivot, 90.0)
err90_base = max((after - before).length for before, after in zip(base_rest, world_positions(base)))
assert err90_upper < 0.02, err90_upper
assert err90_fore < 0.02, err90_fore
assert err90_base < 1e-3, err90_base

blinder.set_pose("RobotArm", {"UpperArm": {"rotation_degrees": [0.0, 0.0, 0.0]}}, frame=1, interpolation="LINEAR")
blinder.set_pose("RobotArm", {"UpperArm": {"rotation_degrees": [90.0, 0.0, 0.0]}}, frame=20, interpolation="LINEAR")
blinder.context.scene.frame_set(10)
blinder.sync()
# Keys sit on frames 1 and 20, so frame 10 is 9/19 of the way (~42.6°, about 45°).
linear_deg = 90.0 * 9.0 / 19.0
err45 = max_rotation_error(upper, upper_rest, pivot, linear_deg)
assert err45 < 0.008, err45
blinder.context.scene.frame_set(1)

glb_path = os.path.join(OUTDIR, "robot_arm.glb")
exported = blinder.export_asset(
    glb_path,
    profile="gltf_glb",
    targets=["RobotArm", "BaseLink", "UpperArm", "Forearm"],
    qa_enabled=False,
)
assert exported["size_bytes"] > 500
glb = parse_glb(glb_path)
assert glb.get("skins"), glb.keys()
assert glb.get("animations"), glb.keys()
joint_names = set()
for skin in glb["skins"]:
    for index in skin.get("joints", []):
        joint_names.add(glb["nodes"][index].get("name"))
assert {"BaseLink", "UpperArm", "Forearm"} <= joint_names, joint_names

inspected = blinder.inspect_rig("RobotArm")
upper_info = next(bone for bone in inspected["bones"] if bone["name"] == "UpperArm")
assert upper_info["parent"] == "BaseLink"
assert upper_info["constraints"] and upper_info["constraints"][0]["type"] == "LIMIT_ROTATION"
assert upper_info["constraints"][0]["limits"]["use_limit_x"] is True
assert {item["mesh"] for item in inspected["bound_meshes"]} == {"BaseLink", "UpperArm", "Forearm"}

extracted = blinder.extract_scene_ir()
assert len(extracted["rigs"]) == 1
rig = extracted["rigs"][0]
assert rig["name"] == "RobotArm"
assert {bone["name"] for bone in rig["bones"]} == {"BaseLink", "UpperArm", "Forearm"}
assert {binding["mesh"]: binding["method"] for binding in rig["bindings"]} == {
    "BaseLink": "weights",
    "UpperArm": "weights",
    "Forearm": "weights",
}
frames = sorted(pose["frame"] for pose in rig["poses"])
assert frames == [1, 20], frames
recompiled = blinder.compile_scene_ir(extracted)
assert recompiled["rigs"][0]["armature"] == "RobotArm"
blinder.context.scene.frame_set(10)
blinder.sync()
upper_again = blinder.data.objects["UpperArm"]
# Rest capture must happen at frame 1, where the joint is identity.
blinder.context.scene.frame_set(1)
blinder.sync()
upper_rest_rt = world_positions(upper_again)
blinder.context.scene.frame_set(10)
blinder.sync()
err45_rt = max_rotation_error(upper_again, upper_rest_rt, pivot, linear_deg)
assert err45_rt < 0.008, err45_rt

patched = blinder.patch_scene_ir(extracted, {"set_rigs": None}, recompile=True)
assert patched["diff"]["rigs_changed"] is True
assert patched["spec"]["rigs"] == []
assert blinder.data.objects.get("RobotArm") is None

blinder.clear_scene()

# Subdivided cylinder skinned across two bones bends smoothly instead of staying rigid.
hose = blinder.create_cylinder("Hose", radius=0.08, depth=2.0, location=(0.0, 0.0, 0.0), segments=12)
mesh = hose.data
bm = bmesh.new()
bm.from_mesh(mesh)
vertical = [edge for edge in bm.edges if abs(edge.verts[0].co.z - edge.verts[1].co.z) > 1e-6]
bmesh.ops.subdivide_edges(bm, edges=vertical, cuts=8)
bm.to_mesh(mesh)
bm.free()
mesh.update()
blinder.create_armature(
    "Spine",
    [
        {"name": "Lower", "head": [0.0, 0.0, -1.0], "tail": [0.0, 0.0, 0.0]},
        {"name": "Upper", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 1.0], "parent": "Lower"},
    ],
)
skinned = blinder.bind_skinned(hose, "Spine", method="nearest_bone", falloff=1.0)
assert skinned["vertex_count"] > 40
assert set(skinned["vertex_groups"]) == {"Lower", "Upper"}
rest_pts = world_positions(hose)
blinder.set_pose("Spine", {"Upper": {"rotation_degrees": [70.0, 0.0, 0.0]}})
posed_pts = world_positions(hose)


def travel(predicate):
    deltas = [(after - before).length for before, after in zip(rest_pts, posed_pts) if predicate(before)]
    assert deltas, "no vertices matched"
    return max(deltas)


base_travel = travel(lambda point: point.z < -0.75)
mid_travel = travel(lambda point: abs(point.z) < 0.16)
tip_travel = travel(lambda point: point.z > 0.75)
assert base_travel < 0.12, base_travel
assert tip_travel > 0.45, tip_travel
assert base_travel < mid_travel < tip_travel * 0.8, (base_travel, mid_travel, tip_travel)

envelope = blinder.bind_skinned(hose, "Spine", method="envelope", falloff=1.0)
assert envelope["method"] == "envelope"
blinder.reset_pose("Spine")
blinder.set_pose("Spine", {"Upper": {"rotation_degrees": [70.0, 0.0, 0.0]}})
env_posed = world_positions(hose)
env_tip = max((after - before).length for before, after in zip(rest_pts, env_posed) if before.z > 0.75)
assert env_tip > 0.45, env_tip

blinder.reset_pose("Spine")
blinder.bind_skinned(hose, "Spine", method="diffusion", falloff=.75, max_influences=2)
assert any(len(v.groups) == 2 for v in mesh.vertices)
assert all(abs(sum(g.weight for g in v.groups) - 1) < 1e-6 for v in mesh.vertices)
from blinder.rigging import extract_rigs, normalize_rigs
spine = next(r for r in normalize_rigs(extract_rigs()) if r["name"] == "Spine")
assert spine["bindings"] == [{"method": "diffusion", "mesh": "Hose", "falloff": .75, "max_influences": 2}]
def rows():
    return [{hose.vertex_groups[g.group].name: g.weight for g in v.groups} for v in mesh.vertices]

automatic = rows()
locks = [{"vertices": [1, 3], "weights": {"Lower": .25, "Upper": .75}},
         {"vertices": [0], "weights": {"Upper": 1}}]
blinder.bind_skinned(hose, "Spine", method="diffusion", falloff=.75, max_influences=2, weight_locks=locks)
expected = automatic.copy()
expected[1] = expected[3] = locks[0]["weights"]
expected[0] = locks[1]["weights"]
assert rows() == expected
assert normalize_rigs(extract_rigs())[0]["bindings"][0]["weight_locks"] == locks
for invalid in (locks[:1], [locks[1], locks[1]], [{"vertices": [1], "weights": {"Missing": 1}}],
                [{"vertices": [len(mesh.vertices)], "weights": {"Upper": 1}}],
                [{"vertices": [1], "weights": {"Upper": .4}}]):
    try:
        blinder.bind_skinned(hose, "Spine", max_influences=1, weight_locks=invalid)
    except ValueError:
        assert rows() == expected
    else:
        raise AssertionError(invalid)
blinder.bind_skinned(hose, "Spine", method="diffusion", max_influences=1)
assert all(len(v.groups) == 1 and v.groups[0].weight == 1 for v in mesh.vertices)

# Fixed end rings on an open strip of the cylinder yield a linear field.
ends = [{"vertices": [v.index for v in mesh.vertices if sign * v.co.z > .99], "weights": {name: 1}}
        for sign, name in ((-1, "Lower"), (1, "Upper"))]
blinder.bind_skinned(hose, "Spine", method="harmonic", weight_locks=ends, max_influences=2)
field = rows()
for v, row in zip(mesh.vertices, field):
    assert abs(row.get("Upper", 0) - (v.co.z + 1) / 2) < 1e-5, (v.co.z, row)
binding = normalize_rigs(extract_rigs())[0]["bindings"][0]
assert binding["method"] == "harmonic" and binding["weight_locks"] == ends
for settings in ({}, {"weight_locks": ends, "falloff": 2}):
    try:
        blinder.bind_skinned(hose, "Spine", method="harmonic", **settings)
    except ValueError:
        assert rows() == field
    else:
        raise AssertionError(settings)

print(MARKER + json.dumps({
    "ok": True,
    "err90_upper": err90_upper,
    "err90_fore": err90_fore,
    "err90_base": err90_base,
    "err45": err45,
    "err45_roundtrip": err45_rt,
    "door_swing": door_swing,
    "glb_bytes": exported["size_bytes"],
    "joints": sorted(joint_names),
    "animation_count": len(glb["animations"]),
    "skin_count": len(glb["skins"]),
    "base_travel": base_travel,
    "mid_travel": mid_travel,
    "tip_travel": tip_travel,
    "envelope_tip": env_tip,
    "skinned_verts": skinned["vertex_count"],
}))
'''


def test_armature_pose_skin_and_scene_ir(blinder_bin: str) -> None:
    start = time.monotonic()
    result, _elapsed = launch_script(blinder_bin, SCRIPT)
    assert result["ok"] is True
    assert result["err90_upper"] < 0.02
    assert result["err45"] < 0.008
    assert result["err45_roundtrip"] < 0.008
    assert result["skin_count"] >= 1 and result["animation_count"] >= 1
    assert {"BaseLink", "UpperArm", "Forearm"} <= set(result["joints"])
    assert result["tip_travel"] > result["mid_travel"] > result["base_travel"]
    print(
        f"[PASS] test_armature_pose_skin_and_scene_ir ({time.monotonic() - start:.3f}s): "
        f"90° err {result['err90_upper']:.4f}, frame10 err {result['err45']:.4f}, "
        f"glb {result['glb_bytes']}B, skin bend tip {result['tip_travel']:.3f}"
    )


def test_mcp_rig_tool(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "rig", "version": "1"}},
        )["result"]
        client.notify("notifications/initialized")
        assert "blinder_rig" in init["instructions"]
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_rig" in names
        schema = next(tool for tool in tools if tool["name"] == "blinder_rig")
        assert schema["inputSchema"]["properties"]["action"]["enum"] == [
            "create",
            "bind_rigid",
            "bind_skinned",
            "set_pose",
            "reset_pose",
            "inspect",
        ]

        client.tool("blinder_scene_reset")
        created = client.tool(
            "blinder_rig",
            {
                "action": "create",
                "name": "McpArm",
                "bones": [
                    {"name": "Base", "head": [0, 0, 0], "tail": [0, 0, 0.2]},
                    {
                        "name": "Link",
                        "head": [0, 0, 0.2],
                        "tail": [0, 0, 1.0],
                        "parent": "Base",
                        "connected": True,
                        "limits": {"use_limit_x": True, "min_x_deg": -5, "max_x_deg": 100},
                    },
                ],
            },
        )
        assert created["armature"] == "McpArm" and len(created["bones"]) == 2
        client.tool(
            "blinder_compile_scene",
            {
                "clear": False,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Rig",
                    "units": "meters",
                    "objects": [
                        {"name": "LinkMesh", "kind": "cube", "params": {"size": 0.16}, "location": [0.16, 0.0, 0.6]}
                    ],
                },
            },
        )
        bound = client.tool(
            "blinder_rig",
            {
                "action": "bind_rigid",
                "mesh": "LinkMesh",
                "armature": "McpArm",
                "bone": "Link",
                "method": "weights",
            },
        )
        assert bound["method"] == "weights" and bound["bone"] == "Link"
        client.tool(
            "blinder_rig",
            {
                "action": "set_pose",
                "armature": "McpArm",
                "frame": 1,
                "interpolation": "LINEAR",
                "poses": {"Link": {"rotation_degrees": [0, 0, 0]}},
            },
        )
        posed = client.tool(
            "blinder_rig",
            {
                "action": "set_pose",
                "armature": "McpArm",
                "frame": 20,
                "interpolation": "LINEAR",
                "poses": {"Link": {"rotation_degrees": [90, 0, 0]}},
            },
        )
        assert posed["frame"] == 20 and "Link" in posed["posed_bones"]
        inspected = client.tool("blinder_rig", {"action": "inspect", "armature": "McpArm"})
        assert inspected["bound_meshes"][0]["mesh"] == "LinkMesh"
        link_pose = posed["posed_bones"]["Link"]["rotation_euler"]
        assert abs(link_pose[0] - (90.0 * 3.141592653589793 / 180.0)) < 1e-3, posed
        reset = client.tool("blinder_rig", {"action": "reset_pose", "armature": "McpArm"})
        assert "Link" in reset["bones"] and "Base" in reset["bones"]
        rebound = client.tool("blinder_rig", {
            "action": "bind_skinned", "mesh": "LinkMesh", "armature": "McpArm",
            "method": "diffusion", "max_influences": 1,
            "weight_locks": [{"vertices": [0, 1], "weights": {"Link": 1}}],
        })
        assert rebound["method"] == "diffusion" and rebound["locked_vertices"] == 2
        fitted = client.tool("blinder_rig", {
            "action": "bind_skinned", "mesh": "LinkMesh", "armature": "McpArm",
            "method": "harmonic", "max_influences": 2,
            "weight_locks": [{"vertices": [0], "weights": {"Link": 1}},
                             {"vertices": [1], "weights": {"Base": 1}}],
        })
        assert fitted["method"] == "harmonic" and fitted["locked_vertices"] == 2
        assert client.close() == 0
        print(f"[PASS] test_mcp_rig_tool ({time.monotonic() - start:.3f}s): Link posed to 90 degrees")
    finally:
        client.force_close()


def test_client_rig_rpcs(blinder_bin: str) -> None:
    start = time.monotonic()
    with BlinderClient(blinder_bin, transport="stdio", timeout=120) as client:
        client.call("scene.reset")
        created = client.create_armature(
            "SdkArm",
            [
                {"name": "Lower", "head": [0, 0, 0], "tail": [0, 0, 0.5]},
                {"name": "Upper", "head": [0, 0, 0.5], "tail": [0, 0, 1.0], "parent": "Lower"},
            ],
        )
        assert created["armature"] == "SdkArm"
        client.compile_scene(
            {
                "schema_version": "1.0",
                "name": "Rig",
                "units": "meters",
                "objects": [
                    {
                        "name": "SdkHose",
                        "kind": "cylinder",
                        "params": {"radius": 0.05, "depth": 1.0, "segments": 8},
                        "location": [0.0, 0.0, 0.5],
                    }
                ],
            },
            clear=False,
        )
        skinned = client.bind_skinned("SdkHose", "SdkArm", method="envelope", falloff=1.0)
        assert skinned["method"] == "envelope" and skinned["vertex_count"] > 0
        posed = client.set_pose("SdkArm", {"Upper": {"rotation_degrees": [30, 0, 0]}}, frame=5)
        assert posed["frame"] == 5
        assert abs(posed["posed_bones"]["Upper"]["rotation_euler"][0] - (30.0 * 3.141592653589793 / 180.0)) < 1e-3
        client.reset_pose("SdkArm")
        info = client.inspect_rig("SdkArm")
        assert info["bound_meshes"][0]["mesh"] == "SdkHose"
        assert {bone["name"] for bone in info["bones"]} == {"Lower", "Upper"}
    print(f"[PASS] test_client_rig_rpcs ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder articulated rigging tests.")
    parser.add_argument("blinder_bin", help="Path to the blinder executable")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2
    test_armature_pose_skin_and_scene_ir(args.blinder_bin)
    test_mcp_rig_tool(args.blinder_bin)
    test_client_rig_rpcs(args.blinder_bin)
    print("All Blinder rigging tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
