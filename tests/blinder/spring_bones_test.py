#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Spring-bone loop continuity, collision clearance, and export.

    python3 tests/blinder/spring_bones_test.py /path/to/blinder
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

    data = blinder.data.armatures.new("SpringRig")
    arm = blinder.data.objects.new("SpringRig", data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        spine = data.edit_bones.new("spine")
        spine.head = (0.0, 0.0, 0.45)
        spine.tail = (0.0, 0.0, 0.85)
        previous = spine
        heads = (
            ((0.0, -0.04, 0.62), (0.0, -0.24, 0.50)),
            ((0.0, -0.24, 0.50), (0.0, -0.40, 0.38)),
            ((0.0, -0.40, 0.38), (0.0, -0.52, 0.26)),
        )
        for index, (head, tail) in enumerate(heads, start=1):
            bone = data.edit_bones.new(f"tail_{index}")
            bone.head = head
            bone.tail = tail
            bone.parent = previous
            bone.use_connect = index > 1
            previous = bone
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")
    arm.animation_data_create()
    action = blinder.data.actions.new("SpringSwing")
    arm.animation_data.action = action
    spine_pose = arm.pose.bones["spine"]
    spine_pose.rotation_mode = "XYZ"
    scene = blinder.context.scene
    scene.render.fps = 24
    scene.frame_start = 1
    scene.frame_end = 25
    for frame in range(1, 26):
        phase = ((frame - 1) / 24.0) * math.tau
        spine_pose.rotation_euler = (0.7 * math.sin(phase), 0.0, 0.0)
        spine_pose.keyframe_insert("rotation_euler", frame=frame)
    return arm


def test_spring() -> None:
    import blinder
    from blinder.spring_bones import solve

    blinder.ops.wm.read_factory_settings(use_empty=True)
    arm = _rig()
    ground = 0.16
    report = solve(
        "SpringRig",
        [["tail_1", "tail_2", "tail_3"]],
        stiffness=16.0,
        damping=0.25,
        gravity=9.81,
        drag=0.15,
        inertia=1.0,
        loop=True,
        ground=ground,
        capsules=[{"start": [-0.2, -0.34, 0.28], "end": [0.2, -0.34, 0.28], "radius": 0.05}],
        frames={"start": 1, "end": 25},
        radius=0.02,
    )
    assert report["ok"] is True, report
    assert report["loop"] is True
    assert report["min_tip_height"] is not None
    assert report["min_tip_height"] + 1e-4 >= ground

    blinder.context.scene.frame_set(1)
    blinder.context.view_layer.update()
    first = {name: arm.pose.bones[name].rotation_quaternion.copy() for name in report["bones"]}
    first_tip = (arm.matrix_world @ arm.pose.bones["tail_3"].tail).copy()
    blinder.context.scene.frame_set(7)
    blinder.context.view_layer.update()
    mid_tip = arm.matrix_world @ arm.pose.bones["tail_3"].tail
    assert (mid_tip - first_tip).length > 0.02
    blinder.context.scene.frame_set(25)
    blinder.context.view_layer.update()
    for name, quat in first.items():
        other = arm.pose.bones[name].rotation_quaternion
        assert abs(quat.dot(other)) > 0.98, name

    for frame in range(1, 26):
        blinder.context.scene.frame_set(frame)
        blinder.context.view_layer.update()
        for name in report["bones"]:
            tip = arm.matrix_world @ arm.pose.bones[name].tail
            assert tip.z + 1e-4 >= ground, (frame, name, tip.z)
            closest_y = tip.y + 0.34
            dist = math.sqrt(tip.x * tip.x + closest_y * closest_y + (tip.z - 0.28) ** 2)
            if abs(tip.x) <= 0.2:
                assert dist + 1e-3 >= 0.05, (frame, name, dist)

    with tempfile.TemporaryDirectory(prefix="blinder_spring_bones_") as tmp:
        glb = str(Path(tmp) / "spring.glb")
        usd = str(Path(tmp) / "spring.usda")
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            export_animations=True,
            export_skins=True,
        )
        blinder.ops.wm.usd_export(
            filepath=usd,
            export_animation=True,
            export_armatures=True,
        )
        assert Path(glb).stat().st_size > 64
        text = Path(usd).read_text(encoding="utf-8", errors="replace")
        assert "SpringRig" in text or "tail_1" in text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_spring_bones_host_")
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
        if proc.returncode != 0 or "spring_bones_test:" not in proc.stdout:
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
            print("spring_bones_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("spring_bones_test: loop, collision, and export passed")
        return 0
    test_spring()
    print("spring_bones_test: loop, collision, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"spring_bones_test FAILED: {exc}", file=sys.stderr)
        raise
