#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Grounding polish: flip repair, spike clamp, limits, and foot snap.

    python3 tests/blinder/motion_ground_test.py /path/to/blinder
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _rig():
    import blinder
    from blinder.autorig import autorig

    parts = [
        blinder.create_cylinder("Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False),
        blinder.create_uv_sphere("Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False),
        blinder.create_cylinder("LegL", radius=0.04, depth=0.7, segments=6, location=(0.08, 0.0, 0.4), calc_uvs=False),
        blinder.create_cylinder("LegR", radius=0.04, depth=0.7, segments=6, location=(-0.08, 0.0, 0.4), calc_uvs=False),
    ]
    objects = [blinder.data.objects[item] if isinstance(item, str) else item for item in parts]
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = objects[0]
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = "GroundBody"
    created = autorig(action={"create": {
        "mesh": "GroundBody",
        "template": "biped",
        "name": "GroundRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def _stairs():
    import blinder

    for obj in blinder.context.view_layer.objects:
        obj.select_set(False)
    steps = []
    for index, height in enumerate((0.0, 0.08, 0.16)):
        name = f"Step{index}"
        blinder.create_cube(name, size=1.0, location=(0.0, 0.25 * index, height * 0.5), calc_uvs=False)
        step = blinder.data.objects[name]
        step.scale = (0.4, 0.25, max(height, 0.02))
        blinder.context.view_layer.objects.active = step
        step.select_set(True)
        blinder.ops.object.transform_apply(location=False, rotation=False, scale=True)
        step.select_set(False)
        steps.append(step)
    for step in steps:
        step.select_set(True)
    blinder.context.view_layer.objects.active = steps[0]
    blinder.ops.object.join()
    stairs = blinder.context.view_layer.objects.active
    stairs.name = "Stairs"
    return stairs


def _corrupt(arm) -> None:
    import blinder

    start = int(blinder.context.scene.frame_start)
    end = int(blinder.context.scene.frame_end)
    mid = start + max(1, (end - start) // 2)
    blinder.context.scene.frame_set(mid)
    blinder.context.view_layer.update()
    thigh = arm.pose.bones["thigh_l"]
    quat = thigh.rotation_quaternion
    thigh.rotation_quaternion = (-quat.w, -quat.x, -quat.y, -quat.z)
    thigh.keyframe_insert("rotation_quaternion", frame=mid)
    root = arm.pose.bones["root"] if "root" in arm.pose.bones else arm.pose.bones["pelvis"]
    root.location = (root.location.x + 2.5, root.location.y, root.location.z)
    root.keyframe_insert("location", frame=mid)
    shin = arm.pose.bones["shin_l"]
    shin.rotation_mode = "QUATERNION"
    shin.rotation_quaternion = (math.cos(1.4), math.sin(1.4), 0.0, 0.0)
    shin.keyframe_insert("rotation_quaternion", frame=mid)
    for name in ("foot_l", "foot_r"):
        bone = arm.pose.bones[name]
        # Leave the feet floating so the snap pass has work to do.
        pass
    blinder.context.scene.frame_set(start)
    blinder.context.view_layer.update()
    for name in ("foot_l", "foot_r"):
        head = arm.matrix_world @ arm.pose.bones[name].head
        assert head.z > -1.0


def test_ground() -> None:
    import blinder
    from blinder.anim_synth import synthesize
    from blinder.motion_ground import polish
    from blinder.motion_qa import inspect_motion

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _rig()
    _stairs()
    baked = synthesize("GroundRig", "walk", fps=24, cycles=1, in_place=False)
    arm = blinder.data.objects["GroundRig"]
    _corrupt(arm)

    mid = baked["frames"][0] + max(1, (baked["frames"][1] - baked["frames"][0]) // 2)
    blinder.context.scene.frame_set(mid - 1)
    blinder.context.view_layer.update()
    before = arm.pose.bones["thigh_l"].rotation_quaternion.copy()
    blinder.context.scene.frame_set(mid)
    blinder.context.view_layer.update()
    flipped = arm.pose.bones["thigh_l"].rotation_quaternion
    assert before.dot(flipped) < 0.0

    report = polish(
        "GroundRig",
        terrain="Stairs",
        ground=0.0,
        fps=24,
        max_speed=4.0,
        max_accel=40.0,
        joint_limit=1.6,
        frames={"start": baked["frames"][0], "end": baked["frames"][1]},
    )
    assert report["flips_repaired"] >= 1, report
    assert report["spikes_clamped"] >= 1, report
    assert report["limits_enforced"] >= 1, report
    assert report["max_snap_error_m"] < 0.05, report
    assert report["qa_ok"] is True, report
    assert report["actions"]

    blinder.context.scene.frame_set(mid - 1)
    blinder.context.view_layer.update()
    left = arm.pose.bones["thigh_l"].rotation_quaternion.copy()
    blinder.context.scene.frame_set(mid)
    blinder.context.view_layer.update()
    right = arm.pose.bones["thigh_l"].rotation_quaternion
    assert left.dot(right) > 0.0

    blinder.context.scene.frame_set(mid)
    blinder.context.view_layer.update()
    angle = 2.0 * math.acos(max(-1.0, min(1.0, abs(float(arm.pose.bones["shin_l"].rotation_quaternion.w)))))
    assert angle <= 1.6 + 1e-3, angle

    lows = []
    for frame in range(report["frames"][0], report["frames"][1] + 1):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        for name in ("foot_l", "foot_r"):
            lows.append(float((arm.matrix_world @ arm.pose.bones[name].head).z))
    assert min(lows) > -0.05, min(lows)
    assert min(lows) < 0.22, min(lows)

    qa = inspect_motion(armature="GroundRig", frames={"start": report["frames"][0], "end": report["frames"][1]})
    assert qa.get("passed") is True, qa


def _quad_rig():
    import blinder
    from blinder.autorig import autorig

    parts = [
        blinder.create_cube("QuadBody", size=1.0, location=(0.0, 0.45, 0.4), calc_uvs=False),
        blinder.create_uv_sphere("QuadHead", radius=0.12, segments=6, rings=4, location=(0.0, 0.95, 0.62), calc_uvs=False),
    ]
    objects = [blinder.data.objects[item] if isinstance(item, str) else item for item in parts]
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = objects[0]
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = "QuadGroundBody"
    body.scale = (0.28, 0.7, 0.28)
    blinder.ops.object.transform_apply(location=False, rotation=False, scale=True)
    created = autorig(action={"create": {
        "mesh": "QuadGroundBody",
        "template": "quadruped",
        "name": "QuadGroundRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def test_quadruped_ground() -> None:
    import blinder
    from blinder.anim_synth import synthesize
    from blinder.motion_ground import _LEGS, _leg_chains, polish

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _quad_rig()
    arm = blinder.data.objects["QuadGroundRig"]
    for name in ("carpus_l", "carpus_r", "hock_l", "hock_r", "paw_l", "hind_paw_l"):
        assert name in arm.pose.bones, name
    assert ("shoulder_l", "elbow_l", "carpus_l", "paw_l") in _LEGS
    assert ("hip_l", "stifle_l", "hock_l", "hind_paw_l") in _LEGS
    chains = {chain[-1]: chain for chain in _leg_chains(arm)}
    assert chains["paw_l"] == ("shoulder_l", "elbow_l", "carpus_l", "paw_l"), chains
    assert chains["hind_paw_r"] == ("hip_r", "stifle_r", "hock_r", "hind_paw_r"), chains

    baked = synthesize("QuadGroundRig", "walk", fps=24, cycles=1, in_place=True)
    start, end = baked["frames"]
    paw_names = ("paw_l", "paw_r", "hind_paw_l", "hind_paw_r")
    blinder.context.scene.frame_set(start)
    blinder.context.view_layer.update()
    rest_z = {
        name: float((arm.matrix_world @ arm.pose.bones[name].head).z)
        for name in paw_names
    }
    mid = start + max(1, (end - start) // 2)
    blinder.context.scene.frame_set(mid)
    blinder.context.view_layer.update()
    for name in paw_names:
        bone = arm.pose.bones[name]
        bone.location = (bone.location.x, bone.location.y, bone.location.z + 0.04)
        bone.keyframe_insert("location", frame=mid)

    report = polish(
        "QuadGroundRig",
        ground=0.0,
        fps=24,
        frames={"start": start, "end": end},
    )
    assert report["max_snap_error_m"] < 0.05, report
    assert set(report["feet"]) >= set(paw_names), report

    for frame in range(report["frames"][0], report["frames"][1] + 1):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        for name in paw_names:
            height = float((arm.matrix_world @ arm.pose.bones[name].head).z)
            # Snap targets rest paw clearance, which sits above the floor on this rig.
            assert height > rest_z[name] - 0.08, (name, height, rest_z[name])
            assert height < rest_z[name] + 0.12, (name, height, rest_z[name])


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_motion_ground_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "motion_ground_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("motion_ground_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("motion_ground_test: flip repair, snap, limits, and motion_qa passed")
        return 0
    test_ground()
    test_quadruped_ground()
    print("motion_ground_test: flip repair, snap, limits, and motion_qa passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"motion_ground_test FAILED: {exc}", file=sys.stderr)
        raise
