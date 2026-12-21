#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Soft-body rig weights, hinge locks, and bounce displacement.

    python3 tests/blinder/softbody_rig_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_softbody_rig() -> None:
    import blinder
    from blinder.softbody_rig import setup

    with tempfile.TemporaryDirectory(prefix="blinder_softbody_rig_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        mesh, arm = _character()
        report = setup(
            str(Path(tmp) / "jiggle"),
            mesh=mesh.name,
            armature=arm.name,
            preset="fat_soft",
            mode="jiggle_bones",
            frames=10,
        )
        assert report["ok"] is True, report
        assert report["weight_sum_error"] <= 1e-5, report
        assert report["influences_max"] <= 4, report
        assert report["joint_lock_min"] >= 0.99, report
        assert 1e-4 < report["bounce_displacement"] < 2.0, report
        assert report["jiggle_bones"], report
        driven = [
            name
            for name in report["jiggle_bones"]
            if any(constraint.name == "SoftbodySpring" for constraint in arm.pose.bones[name].constraints)
        ]
        assert driven == report["jiggle_bones"], driven
        meta = json.loads(Path(report["files"]["metadata"]).read_text(encoding="utf-8"))
        assert meta["springs"], meta
        assert Path(report["files"]["glb"]).stat().st_size > 64

        blinder.ops.wm.read_factory_settings(use_empty=True)
        mesh, arm = _character()
        goal = setup(
            str(Path(tmp) / "goal"),
            mesh=mesh.name,
            armature=arm.name,
            preset="cartoon_squash",
            mode="vertex_goal",
            frames=8,
        )
        assert goal["ok"] is True, goal
        assert goal["joint_lock_min"] >= 0.99, goal
        assert 1e-4 < goal["bounce_displacement"] < 2.0, goal
        group = mesh.vertex_groups.get("softbody_goal")
        assert group is not None


def _character():
    import blinder

    bpy_mesh = blinder.data.meshes.new("SoftBodyBody")
    verts = []
    faces = []
    # A coarse torso, head, arms, and legs so hinge and soft zones both exist.
    rings = (
        (0.00, 0.05),
        (0.28, 0.07),
        (0.55, 0.09),
        (0.82, 0.10),
        (1.05, 0.08),
        (1.22, 0.07),
    )
    for z, radius in rings:
        for step in range(8):
            angle = step * 0.78539816339
            verts.append((radius * __import__("math").cos(angle), radius * __import__("math").sin(angle), z))
    for ring in range(len(rings) - 1):
        for step in range(8):
            a = ring * 8 + step
            b = ring * 8 + (step + 1) % 8
            c = (ring + 1) * 8 + (step + 1) % 8
            d = (ring + 1) * 8 + step
            faces.append((a, b, c, d))
    bpy_mesh.from_pydata(verts, [], faces)
    bpy_mesh.update()
    mesh = blinder.data.objects.new("SoftBodyBody", bpy_mesh)
    blinder.context.scene.collection.objects.link(mesh)

    data = blinder.data.armatures.new("SoftBodyRig")
    arm = blinder.data.objects.new("SoftBodyRig", data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        bones = (
            ("root", (0.0, 0.0, 0.00), (0.0, 0.0, 0.12), None),
            ("pelvis", (0.0, 0.0, 0.12), (0.0, 0.0, 0.32), "root"),
            ("spine", (0.0, 0.0, 0.32), (0.0, 0.0, 0.58), "pelvis"),
            ("chest", (0.0, 0.0, 0.58), (0.0, 0.0, 0.86), "spine"),
            ("neck", (0.0, 0.0, 0.86), (0.0, 0.0, 1.00), "chest"),
            ("head", (0.0, 0.0, 1.00), (0.0, 0.0, 1.22), "neck"),
            ("thigh_l", (-0.06, 0.0, 0.28), (-0.06, 0.0, 0.08), "pelvis"),
            ("shin_l", (-0.06, 0.0, 0.08), (-0.06, 0.0, 0.02), "thigh_l"),
            ("foot_l", (-0.06, 0.0, 0.02), (-0.06, 0.08, 0.02), "shin_l"),
            ("thigh_r", (0.06, 0.0, 0.28), (0.06, 0.0, 0.08), "pelvis"),
            ("shin_r", (0.06, 0.0, 0.08), (0.06, 0.0, 0.02), "thigh_r"),
            ("foot_r", (0.06, 0.0, 0.02), (0.06, 0.08, 0.02), "shin_r"),
            ("upper_arm_l", (-0.10, 0.0, 0.82), (-0.22, 0.0, 0.82), "chest"),
            ("forearm_l", (-0.22, 0.0, 0.82), (-0.34, 0.0, 0.82), "upper_arm_l"),
            ("hand_l", (-0.34, 0.0, 0.82), (-0.40, 0.0, 0.82), "forearm_l"),
            ("upper_arm_r", (0.10, 0.0, 0.82), (0.22, 0.0, 0.82), "chest"),
            ("forearm_r", (0.22, 0.0, 0.82), (0.34, 0.0, 0.82), "upper_arm_r"),
            ("hand_r", (0.34, 0.0, 0.82), (0.40, 0.0, 0.82), "forearm_r"),
        )
        created = {}
        for name, head, tail, parent in bones:
            bone = data.edit_bones.new(name)
            bone.head = head
            bone.tail = tail
            if parent:
                bone.parent = created[parent]
            created[name] = bone
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")

    mesh.parent = arm
    modifier = mesh.modifiers.new("Armature", "ARMATURE")
    modifier.object = arm
    segments = {bone.name: (bone.head_local, bone.tail_local) for bone in arm.data.bones}
    for bone_name in segments:
        mesh.vertex_groups.new(name=bone_name)
    for vert in mesh.data.vertices:
        nearest = min(segments, key=lambda name: _segment_distance(vert.co, segments[name]))
        mesh.vertex_groups[nearest].add([vert.index], 1.0, "REPLACE")
    return mesh, arm


def _segment_distance(point, segment) -> float:
    head, tail = segment
    span = tail - head
    length2 = span.length_squared
    if length2 <= 1e-12:
        return (point - head).length
    t = max(0.0, min(1.0, (point - head).dot(span) / length2))
    return (point - (head + span * t)).length


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_softbody_rig_host_")
    try:
        script_path = os.path.join(tmp, "inner.py")
        Path(script_path).write_text(
            textwrap.dedent(
                """
                import sys
                sys.path.insert(0, %r)
                from softbody_rig_test import test_softbody_rig
                test_softbody_rig()
                print("softbody_rig_test: weights, locks, and bounce passed")
                """
            )
            % os.path.dirname(os.path.abspath(__file__)),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "softbody_rig_test:" not in proc.stdout:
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
            print("softbody_rig_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("softbody_rig_test: weights, locks, and bounce passed")
        return 0
    test_softbody_rig()
    print("softbody_rig_test: weights, locks, and bounce passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"softbody_rig_test FAILED: {exc}", file=sys.stderr)
        raise
