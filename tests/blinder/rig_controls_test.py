#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless tests for IK, aim, copy constraints, and baking evaluated poses.

Usage:
    python3 tests/blinder/rig_controls_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_RIG_CONTROLS_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_rig_controls_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def dist(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((float(a[i]) - float(b[i])) ** 2 for i in range(3)))


def require_error(errors: dict[str, Any], label: str, exc_type: str, snippet: str) -> None:
    record = errors[label]
    assert record["type"] == exc_type, record
    assert snippet in record["message"], record


def test_controls(blinder_bin: str) -> None:
    report = launch_script(
        blinder_bin,
        r"""
        import json
        import math
        import os

        import blinder
        from mathutils import Vector

        from blinder import rig_controls as rig

        MARKER = "BLINDER_RIG_CONTROLS_JSON:"

        def tails(obj, names):
            blinder.sync()
            world = obj.matrix_world
            return {
                name: [round(float(v), 5) for v in (world @ Vector(obj.pose.bones[name].tail))]
                for name in names
            }

        def capture(fn):
            try:
                fn()
            except Exception as exc:
                return {"type": type(exc).__name__, "message": str(exc)}
            return {"type": None, "message": ""}

        blinder.clear_scene()
        marker = blinder.create_cube("Marker", size=0.2, location=(4.0, 0.0, 0.0))
        for obj in blinder.context.view_layer.objects:
            obj.select_set(obj == marker)
        blinder.context.view_layer.objects.active = marker

        bent = [
            {"name": "Upper", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.15, 1.0]},
            {"name": "Lower", "head": [0.0, 0.15, 1.0], "tail": [0.0, 0.0, 2.0], "parent": "Upper", "connected": True},
            {"name": "Ctrl", "head": [1.0, 0.0, 1.0], "tail": [1.0, 0.0, 1.2]},
        ]
        blinder.create_armature("Arm", bent)
        arm = blinder.data.objects["Arm"]
        target = blinder.create_empty("IKTarget", location=(1.0, 0.0, 1.0))
        pole = blinder.create_empty("IKPole", location=(0.0, -2.0, 1.0))
        zero = rig.add_ik(
            arm,
            "Lower",
            target,
            chain_count=2,
            pole_target=pole,
            pole_angle=0.0,
            use_stretch=False,
        )
        listed = rig.list_controls(arm, bone="Lower")
        pi = rig.add_ik(
            "Arm",
            "Lower",
            "IKTarget",
            chain_count=2,
            pole_target="IKPole",
            pole_angle=math.pi,
            use_stretch=False,
            name="BlinderIK",
        )
        degrees = rig.add_ik(
            arm,
            "Lower",
            target,
            chain_count=2,
            pole_target=pole,
            pole_angle_degrees=180,
            use_stretch=False,
        )
        sub = rig.add_ik(
            arm,
            "Lower",
            arm,
            chain_count=2,
            subtarget="Ctrl",
            pole_target=pole,
            pole_angle=0.4,
            use_stretch=False,
            name="BlinderIK",
        )
        straight = [
            {"name": "Upper", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 1.0]},
            {"name": "Lower", "head": [0.0, 0.0, 1.0], "tail": [0.0, 0.0, 2.0], "parent": "Upper", "connected": True},
        ]
        blinder.create_armature("Straight", straight)
        straight_pole = blinder.create_empty("StraightPole", location=(0.0, -2.0, 1.0))
        straight_target = blinder.create_empty("StraightTarget", location=(1.0, 0.0, 1.0))
        straight_ik = rig.add_ik(
            "Straight",
            "Lower",
            straight_target,
            chain_count=2,
            pole_target=straight_pole,
            use_stretch=False,
        )

        blinder.create_armature("AimArm", [{"name": "Look", "head": [0.0, 0.0, 0.0], "tail": [0.0, 1.0, 0.0]}])
        aim_target = blinder.create_empty("AimTarget", location=(1.0, 0.0, 0.0))
        damped = rig.add_aim("AimArm", aim_target, bone="Look", kind="damped_track", track_axis="TRACK_Y")
        tracked = rig.add_aim(
            "AimArm",
            "AimTarget",
            bone="Look",
            kind="track_to",
            track_axis="TRACK_Y",
            up_axis="UP_Z",
            name="BlinderAim",
        )
        locked = rig.add_aim(
            "AimArm",
            aim_target,
            bone="Look",
            kind="locked_track",
            track_axis="TRACK_Y",
            lock_axis="LOCK_Z",
            name="BlinderAim",
        )
        box = blinder.create_cube("AimBox", size=0.2, location=(0.0, 0.0, 0.0))
        box_target = blinder.create_empty("BoxTarget", location=(0.0, 2.0, 0.0))
        object_aim = rig.add_aim(box, box_target, track_axis="TRACK_Z")

        blinder.create_armature("CopyArm", [{"name": "Root", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 1.0]}])
        copy_arm = blinder.data.objects["CopyArm"]
        source = blinder.create_empty("CopySource", location=(2.0, 3.0, 4.0))
        copied_location = rig.add_copy(copy_arm, source, kind="location", bone="Root", owner_space="WORLD", target_space="WORLD")
        copied_x = rig.add_copy(
            copy_arm,
            source,
            kind="location",
            bone="Root",
            axes=["x"],
            owner_space="WORLD",
            target_space="WORLD",
            name="BlinderCopyLocation",
        )
        source.rotation_mode = "XYZ"
        source.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
        copied_rotation = rig.add_copy(
            copy_arm,
            source,
            kind="rotation",
            bone="Root",
            mix_mode="REPLACE",
            owner_space="WORLD",
            target_space="WORLD",
            name="CopyRot",
        )
        basis_euler = [round(float(v), 5) for v in copy_arm.pose.bones["Root"].rotation_euler]
        source.scale = (2.0, 3.0, 4.0)
        scaled = blinder.create_cube("Scaled", size=1.0, location=(1.0, 0.0, 0.0))
        copied_scale = rig.add_copy(scaled, source, kind="scale", owner_space="WORLD", target_space="WORLD")
        moved = blinder.create_cube("Moved", size=0.2, location=(0.0, 0.0, 0.0))
        source.location = (5.0, 6.0, 7.0)
        copied_transforms = rig.add_copy(moved, source, kind="transforms", mix_mode="REPLACE")

        bake_bones = [
            {"name": "Upper", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.2, 1.0]},
            {"name": "Lower", "head": [0.0, 0.2, 1.0], "tail": [0.0, 0.0, 2.0], "parent": "Upper", "connected": True},
        ]
        blinder.create_armature("BakeArm", bake_bones)
        bake_arm = blinder.data.objects["BakeArm"]
        bake_target = blinder.create_empty("BakeTarget", location=(0.8, 0.2, 1.0))
        bake_pole = blinder.create_empty("BakePole", location=(0.0, -1.5, 1.0))
        bake_target.keyframe_insert(data_path="location", frame=1)
        bake_target.location = (0.2, 0.9, 0.6)
        bake_target.keyframe_insert(data_path="location", frame=4)
        rig.add_ik(
            bake_arm,
            "Lower",
            bake_target,
            chain_count=2,
            pole_target=bake_pole,
            pole_angle=0.4,
            use_stretch=False,
        )
        before = {}
        for frame in (1, 2, 3, 4):
            blinder.context.scene.frame_set(frame)
            before[str(frame)] = tails(bake_arm, ("Upper", "Lower"))
        blinder.context.scene.frame_set(7)
        for obj in blinder.context.view_layer.objects:
            obj.select_set(False)
        marker.select_set(True)
        blinder.context.view_layer.objects.active = marker
        baked = rig.bake_pose(bake_arm, 1, 4, interpolation="LINEAR")
        baked_active = blinder.context.view_layer.objects.active
        baked_selected = bool(marker.select_get())
        after = {}
        for frame in (1, 2, 3, 4):
            blinder.context.scene.frame_set(frame)
            after[str(frame)] = tails(bake_arm, ("Upper", "Lower"))
        blinder.context.scene.frame_set(7)
        interpolations = []
        anim = bake_arm.animation_data
        slot = anim.action_slot
        for layer in anim.action.layers:
            for strip in layer.strips:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    if not str(fcurve.data_path).startswith("pose.bones["):
                        continue
                    interpolations.extend(str(key.interpolation) for key in fcurve.keyframe_points)
        kept_arm_data = [
            {"name": "Root", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 1.0]},
        ]
        blinder.create_armature("KeepArm", kept_arm_data)
        keep_source = blinder.create_empty("KeepSource", location=(1.5, 0.0, 0.4))
        rig.add_copy("KeepArm", keep_source, kind="location", bone="Root")
        kept = rig.bake_pose("KeepArm", 1, 2, clear_constraints=False, channels=["location", "rotation"])
        stepped = rig.bake_pose(bake_arm, 1, 5, step=3, bones=["Lower"])

        errors = {
            "missing_bone": capture(lambda: rig.add_ik(arm, "Missing", target, chain_count=1)),
            "both_angles": capture(
                lambda: rig.add_ik(arm, "Lower", target, chain_count=2, pole_angle=0.2, pole_angle_degrees=10)
            ),
            "bad_kind": capture(lambda: rig.add_aim(box, box_target, kind="look_at")),
            "same_up": capture(
                lambda: rig.add_aim("AimArm", aim_target, bone="Look", kind="track_to", track_axis="TRACK_Y", up_axis="UP_Y")
            ),
            "copy_axes": capture(lambda: rig.add_copy(moved, source, kind="transforms", axes=["x"])),
            "frame_order": capture(lambda: rig.bake_pose(bake_arm, 4, 1)),
            "channels": capture(lambda: rig.bake_pose(bake_arm, 1, 2, channels=[])),
            "self_target": capture(lambda: rig.add_ik(arm, "Lower", arm, chain_count=2)),
            "short_chain": capture(lambda: rig.add_ik(arm, "Lower", target, chain_count=5)),
        }

        report = {
            "zero": zero,
            "pi": pi,
            "degrees": degrees,
            "sub": sub,
            "straight": straight_ik,
            "listed_types": [item["type"] for item in listed["bones"][0]["constraints"]],
            "damped": damped,
            "tracked": tracked,
            "locked": locked,
            "object_aim": object_aim,
            "copied_location": copied_location,
            "copied_x": copied_x,
            "copied_rotation": copied_rotation,
            "basis_euler": basis_euler,
            "copied_scale": copied_scale,
            "copied_transforms": copied_transforms,
            "before": before,
            "after": after,
            "baked": baked,
            "interpolations": sorted(set(interpolations)),
            "kept_types": [item["type"] for item in rig.list_controls("KeepArm", bone="Root")["bones"][0]["constraints"]],
            "kept_keys": kept["keyframe_count"],
            "kept_clear": kept["clear_constraints"],
            "step_frames": stepped["frames"],
            "marker_selected": baked_selected,
            "marker_active": baked_active is not None and baked_active.name == "Marker",
            "marker_mode": None if baked_active is None else baked_active.mode,
            "errors": errors,
        }
        print(MARKER + json.dumps(report))
        """,
    )

    zero = report["zero"]
    pi = report["pi"]
    assert zero["type"] == "IK"
    assert zero["chain"] == ["Upper", "Lower"]
    assert zero["chain_count"] == 2
    assert zero["pole_target"] == "IKPole"
    assert zero["use_stretch"] is False
    assert zero["warnings"] == []
    assert "IK" in report["listed_types"]
    assert dist(zero["evaluated"]["world_tail"], [1.0, 0.0, 1.0]) < 0.02
    assert dist(pi["evaluated"]["world_tail"], [1.0, 0.0, 1.0]) < 0.02
    assert zero["evaluated"]["world_head"][1] < -0.1
    assert pi["evaluated"]["world_head"][1] > 0.1
    assert abs(pi["pole_angle"] - math.pi) < 1e-4
    degrees = report["degrees"]
    assert abs(degrees["pole_angle_degrees"] - 180.0) < 1e-3
    assert dist(degrees["evaluated"]["world_head"], pi["evaluated"]["world_head"]) < 1e-3
    sub = report["sub"]
    assert sub["subtarget"] == "Ctrl"
    assert dist(sub["evaluated"]["world_tail"], [1.0, 0.0, 1.0]) < 0.05
    assert report["straight"]["warnings"]
    assert "straight" in report["straight"]["warnings"][0]

    damped_axis = report["damped"]["evaluated"]["aim_axis"]
    assert dist(damped_axis, [1.0, 0.0, 0.0]) < 0.02
    assert dist(report["tracked"]["evaluated"]["aim_axis"], [1.0, 0.0, 0.0]) < 0.02
    assert report["tracked"]["up_axis"] == "UP_Z"
    assert dist(report["locked"]["evaluated"]["aim_axis"], [1.0, 0.0, 0.0]) < 0.05
    assert dist(report["object_aim"]["evaluated"]["aim_axis"], [0.0, 1.0, 0.0]) < 0.02
    assert report["object_aim"]["bone"] is None

    assert dist(report["copied_location"]["evaluated"]["world_head"], [2.0, 3.0, 4.0]) < 1e-4
    assert report["copied_x"]["axes"] == ["x"]
    copied_x = report["copied_x"]["evaluated"]["world_head"]
    assert abs(copied_x[0] - 2.0) < 1e-4
    assert abs(copied_x[1]) < 1e-4
    assert abs(copied_x[2]) < 1e-4
    assert abs(report["copied_rotation"]["evaluated"]["world_euler"][0] - math.pi / 2.0) < 1e-3
    assert dist(report["basis_euler"], [0.0, 0.0, 0.0]) < 1e-4
    assert dist(report["copied_scale"]["evaluated"]["world_scale"], [2.0, 3.0, 4.0]) < 1e-4
    assert dist(report["copied_transforms"]["evaluated"]["world_location"], [5.0, 6.0, 7.0]) < 1e-4

    baked = report["baked"]
    assert baked["frames"] == [1, 2, 3, 4]
    assert baked["clear_constraints"] is True
    assert baked["interpolation"] == "LINEAR"
    assert baked["frame_current"] == 7
    assert baked["keyframe_count"] == 72
    assert {item["type"] for item in baked["cleared_constraints"]} == {"IK"}
    assert report["interpolations"] == ["LINEAR"]
    for frame in ("1", "2", "3", "4"):
        for bone in ("Upper", "Lower"):
            assert dist(report["before"][frame][bone], report["after"][frame][bone]) < 1e-3, (frame, bone)
            pose = next(item for item in baked["poses"] if item["frame"] == int(frame))
            assert dist(pose["bones"][bone]["world_tail"], report["before"][frame][bone]) < 1e-3
    assert report["step_frames"] == [1, 4, 5]
    assert "COPY_LOCATION" in report["kept_types"]
    assert report["kept_clear"] is False
    assert report["kept_keys"] > 0
    assert report["marker_selected"] is True
    assert report["marker_active"] is True
    assert report["marker_mode"] == "OBJECT"

    errors = report["errors"]
    require_error(errors, "missing_bone", "KeyError", "Missing")
    require_error(errors, "both_angles", "ValueError", "not both")
    require_error(errors, "bad_kind", "ValueError", "kind")
    require_error(errors, "same_up", "ValueError", "different axes")
    require_error(errors, "copy_axes", "ValueError", "transforms")
    require_error(errors, "frame_order", "ValueError", "frame_end")
    require_error(errors, "channels", "ValueError", "channels")
    require_error(errors, "self_target", "ValueError", "subtarget")
    require_error(errors, "short_chain", "ValueError", "chain_count")
    print("rig controls ok")


def test_foot_roll(blinder_bin: str) -> None:
    report = launch_script(
        blinder_bin,
        r"""
        import json
        import blinder
        from blinder import rig_controls as rig

        MARKER = "BLINDER_RIG_CONTROLS_JSON:"
        blinder.clear_scene()
        bones = [
            {"name": "foot_l", "head": [0.08, 0.0, 0.08], "tail": [0.08, -0.12, 0.02]},
            {"name": "toe_l", "head": [0.08, -0.12, 0.02], "tail": [0.08, -0.18, 0.02], "parent": "foot_l"},
        ]
        blinder.create_armature("Feet", bones)
        arm = blinder.data.objects["Feet"]
        added = rig.add_foot_roll(arm, "l", roll=0.2, toe=0.1)
        posed = rig.set_foot_roll(arm, "l", roll=-0.15, toe=0.05)
        print(MARKER + json.dumps({"added": added, "posed": posed, "roll": float(arm.pose.bones["foot_l"].rotation_euler[0])}))
        """,
    )
    assert report["added"]["foot"] == "foot_l"
    assert report["added"]["toe"] == "toe_l"
    assert abs(report["posed"]["roll"] + 0.15) < 1e-6
    assert abs(report["roll"] + 0.15) < 1e-5


def test_control_mcp(binary):
    from agent_e2e_test import McpClient
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        spec = {"schema_version": "1.0", "objects": [
            {"name": "Goal", "kind": "empty", "location": [.8, .2, 1.]},
            {"name": "Skin", "kind": "cylinder", "params": {"depth": 2, "radius": .1}, "location": [0, 0, 1]},
        ], "rigs": [{"name": "Arm", "bones": [
            {"name": "Upper", "head": [0, 0, 0], "tail": [0, .2, 1]},
            {"name": "Lower", "head": [0, .2, 1], "tail": [0, 0, 2], "parent": "Upper", "connected": True},
        ], "bindings": [{"mesh": "Skin", "method": "diffusion", "max_influences": 2}]}]}
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
        client.tool("blinder_add_ik", {"armature": "Arm", "bone": "Lower", "target": "Goal"})
        listed, _ = client.tool("blinder_list_controls", {"owner": "Arm", "bone": "Lower"})
        assert listed["bones"][0]["constraints"][0]["type"] == "IK"
        baked, _ = client.tool("blinder_bake_pose", {"armature": "Arm", "frame_start": 1, "frame_end": 3})
        assert baked["frames"] == [1, 2, 3] and len(baked["cleared_constraints"]) == 1
        target = {"frame": "reach", "kind": "joint_tail", "name": "Lower", "position": [.8, .2, 1.]}
        check = {"armature": "Arm", "meshes": ["Skin"], "frames": {"reach": 3}, "targets": [target]}
        report, _ = client.tool("blinder_inspect_motion", check)
        assert report["passed"], report
        target["position"][0] += .1
        broken, _ = client.tool("blinder_inspect_motion", check)
        assert not broken["passed"], broken
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blinder", help="Path to the blinder executable")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder)
    if not os.path.isfile(blinder_bin):
        raise SystemExit(f"blinder binary not found: {blinder_bin}")
    test_controls(blinder_bin)
    test_foot_roll(blinder_bin)
    test_control_mcp(blinder_bin)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.stderr.write("rig controls test failed\n")
        raise
