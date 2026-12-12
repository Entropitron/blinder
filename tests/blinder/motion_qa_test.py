#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Integration tests for live armature and skinned-mesh motion QA.

Usage:
    python3 tests/blinder/motion_qa_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap


_SCRIPT = r"""
import json
import math
import os

import blinder

blinder.__path__.insert(0, MODULE_DIR)
from blinder import motion_qa

loaded = os.path.realpath(motion_qa.__file__)
expect = os.path.realpath(os.path.join(MODULE_DIR, "motion_qa.py"))
assert loaded == expect, (loaded, expect)


def chain(name):
    verts = []
    for z in (0.0, 1.0, 2.0):
        verts += [[-0.1, -0.1, z], [0.1, -0.1, z], [0.1, 0.1, z], [-0.1, 0.1, z]]
    faces = []
    for base in (0, 4):
        faces += [
            [base, base + 1, base + 5, base + 4],
            [base + 1, base + 2, base + 6, base + 5],
            [base + 2, base + 3, base + 7, base + 6],
            [base + 3, base, base + 4, base + 7],
        ]
    return blinder.create_mesh(name, verts, faces)


def assign(obj, index, weights):
    for group in obj.vertex_groups:
        group.remove([index])
    for name, value in weights:
        obj.vertex_groups[name].add([index], float(value), "REPLACE")


def snap():
    scene = blinder.context.scene
    view = blinder.context.view_layer
    active = view.objects.active
    return {
        "frame": int(scene.frame_current),
        "selected": sorted(obj.name for obj in view.objects if obj.select_get()),
        "active": None if active is None else active.name,
        "mode": None if active is None else active.mode,
        "pose": blinder.data.objects["Arm"].data.pose_position,
        "objects": sorted(obj.name for obj in blinder.data.objects),
        "meshes": sorted(mesh.name for mesh in blinder.data.meshes),
        "actions": sorted(action.name for action in blinder.data.actions),
    }


def codes(report):
    return {item["code"] for item in report["findings"]}


def joint(report, sample, name):
    block = next(item for item in report["samples"] if item["name"] == sample)
    return next(item for item in block["joints"] if item["name"] == name)


def socket_at(report, sample):
    block = next(item for item in report["samples"] if item["name"] == sample)
    return next(item["position"] for item in block["sockets"] if item["name"] == "Socket")


blinder.clear_scene()
blinder.create_armature(
    "Arm",
    [
        {"name": "Root", "head": [0, 0, 0], "tail": [0, 0, 1]},
        {"name": "Tip", "head": [0, 0, 1], "tail": [0, 0, 2], "parent": "Root", "connected": True},
    ],
)
skin = chain("Skin")
blinder.bind_skinned(skin, "Arm", method="nearest_bone")
blinder.set_pose("Arm", {"Tip": {"rotation_degrees": [0, 0, 0]}}, frame=1)
blinder.set_pose("Arm", {"Tip": {"rotation_degrees": [45, 0, 0]}}, frame=10)
blinder.set_pose("Arm", {"Tip": {"rotation_degrees": [90, 0, 0]}}, frame=20)
arm = blinder.data.objects["Arm"]
sock = blinder.create_empty("Socket")
sock.parent = arm
sock.parent_type = "BONE"
sock.parent_bone = "Tip"
sock.location = (0.0, 1.0, 0.0)

bad = chain("Bad")
blinder.bind_skinned(bad, "Arm", method="nearest_bone")
assign(bad, 0, [("Root", 0.25)])
assign(bad, 1, [])
bad.vertex_groups.new(name="Ghost").add([2], 1.0, "REPLACE")

tear = chain("Tear")
blinder.bind_skinned(tear, "Arm", method="nearest_bone")
for index in range(12):
    assign(tear, index, [("Root", 1.0)])
assign(tear, 11, [("Tip", 1.0)])

nan_mesh = chain("Nan")
blinder.bind_skinned(nan_mesh, "Arm", method="nearest_bone")
nan_mesh.data.vertices[11].co.z = float("nan")

residual = chain("Residual")
blinder.bind_skinned(residual, "Arm", method="nearest_bone")
residual.shape_key_add(name="Basis")
bump = residual.shape_key_add(name="Bump")
bump.data[0].co.x += 0.4
residual.data.shape_keys.key_blocks["Bump"].value = 1.0

blinder.create_cube("Marker", size=0.2, location=(3.0, 0.0, 0.0))
blinder.create_cube("Loose", size=0.2, location=(4.0, 0.0, 0.0))
for obj in blinder.context.view_layer.objects:
    obj.select_set(obj.name == "Marker")
blinder.context.view_layer.objects.active = blinder.data.objects["Marker"]
blinder.context.scene.frame_set(4)
before = snap()

frames = {"bent": 20, "rest": 1, "mid": 10}


def run(**kwargs):
    report = motion_qa.inspect_motion(**kwargs)
    json.dumps(report)
    assert snap() == before, (snap(), before)
    return report


report = run(armature="Arm", meshes="Skin", frames=frames)
assert report["passed"] is True, report["findings"]
assert report["findings"] == []
assert [item["name"] for item in report["samples"]] == ["rest", "mid", "bent"]
weights = report["weights"][0]
assert weights["max_influences_seen"] == 2
assert weights["unweighted"] == 0 and weights["unnormalized"] == 0
assert weights["weight_sum"]["min"] == 1.0 and weights["weight_sum"]["max"] == 1.0
rest_tip = joint(report, "rest", "Tip")
mid_tip = joint(report, "mid", "Tip")
bent_tip = joint(report, "bent", "Tip")
assert abs(rest_tip["tail"][2] - 2.0) < 1e-3
assert math.dist(rest_tip["head"], bent_tip["head"]) < 1e-3
assert math.dist(joint(report, "rest", "Root")["tail"], joint(report, "bent", "Root")["tail"]) < 1e-3
mid_travel = math.dist(rest_tip["tail"], mid_tip["tail"])
bent_travel = math.dist(rest_tip["tail"], bent_tip["tail"])
assert mid_travel > 0.2 and bent_travel > mid_travel + 0.2
assert math.dist(socket_at(report, "rest"), socket_at(report, "bent")) > 0.5

current = run(meshes="Skin")
assert current["passed"] is True and current["armature"] == "Arm"
assert current["samples"][0]["name"] == "current" and current["samples"][0]["frame"] == 4

ok = run(
    armature="Arm",
    meshes="Skin",
    frames=frames,
    targets=[
        {"name": "Tip", "kind": "joint", "frame": "bent", "position": bent_tip["head"]},
        {"name": "Tip", "kind": "joint_tail", "frame": "bent", "position": bent_tip["tail"]},
        {"name": "Socket", "kind": "socket", "frame": "bent", "position": socket_at(report, "bent")},
    ],
)
assert ok["passed"] is True and all(item["passed"] and item["distance"] < 1e-4 for item in ok["targets"])
bad_target = run(
    armature="Arm",
    meshes="Skin",
    frames=frames,
    targets=[{"name": "Tip", "kind": "joint", "frame": "bent", "position": [9.0, 9.0, 9.0]}],
)
assert codes(bad_target) == {"target_mismatch"} and bad_target["passed"] is False

assert codes(run(armature="Arm", meshes="Bad", frames={"rest": 1})) == {
    "unnormalized_weights",
    "unweighted_vertices",
    "missing_group",
}
assert codes(run(armature="Arm", meshes="Skin", frames={"rest": 1}, max_influences=1)) == {"max_influences"}
step = run(armature="Arm", meshes="Skin", frames={"rest": 1, "bent": 20}, max_vertex_step=0.05)
assert {item["details"]["kind"] for item in step["findings"]} == {"vertex_step"}
assert codes(run(armature="Arm", meshes="Tear", frames={"rest": 1, "bent": 20})) == {"discontinuity"}
assert codes(run(armature="Arm", meshes="Nan", frames={"rest": 1})) == {"non_finite_geometry"}
assert codes(run(armature="Arm", meshes="Residual", frames={"rest": 1})) == {"bind_mismatch"}
assert codes(run(armature="Arm", meshes="Skin", frames={"rest": 1}, max_dimension=0.5, bounds_max=(0.2, 0.2, 0.2))) == {
    "bounds_exceeded"
}
assert codes(run(armature="Arm", meshes="Skin", frames={"rest": 20})) == {"rest_pose_offset"}
assert codes(run(armature="Arm", meshes="Loose", frames={"rest": 1})) == {"missing_armature"}


def expect_raise(exc, **kwargs):
    try:
        motion_qa.inspect_motion(**kwargs)
    except exc:
        return
    raise AssertionError(f"expected {exc.__name__} for {kwargs}")


try:
    motion_qa.inspect_motion("Arm")
except TypeError:
    pass
else:
    raise AssertionError("positional armature must be rejected")
expect_raise(ValueError, armature="Arm", max_influences=0)
expect_raise(TypeError, armature="Arm", max_influences=False)
expect_raise(ValueError, armature="Arm", frames={"rest": 1.5})
expect_raise(ValueError, armature="Arm", discontinuity=1.0)
expect_raise(KeyError, armature="Nope")
expect_raise(ValueError, meshes="Marker")
assert snap() == before

print("BLINDER_MOTION_JSON:" + json.dumps({"passed": True, "armature": report["armature"], "samples": 3}))
"""


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 tests/blinder/motion_qa_test.py /path/to/blinder")
    blinder_bin = sys.argv[1]
    if not os.path.isfile(blinder_bin):
        raise SystemExit(f"Blinder binary not found: {blinder_bin}")
    module_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder"))
    source = "MODULE_DIR = " + repr(module_dir) + "\n" + textwrap.dedent(_SCRIPT).lstrip("\n")
    with tempfile.TemporaryDirectory(prefix="blinder_motion_") as tmp:
        script_path = os.path.join(tmp, "motion_qa_test.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source)
        proc = subprocess.run([blinder_bin, "--python", script_path], capture_output=True, text=True)
    if proc.returncode != 0 or "BLINDER_MOTION_JSON:" not in proc.stdout:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(proc.returncode or 1)
    marker = next(line for line in proc.stdout.splitlines() if line.startswith("BLINDER_MOTION_JSON:"))
    print(marker)
    print("[PASS] motion_qa")


if __name__ == "__main__":
    main()
