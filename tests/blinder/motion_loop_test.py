#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Loop a baked armature action with a phase-matched crossfade.

    python3 tests/blinder/motion_loop_test.py /path/to/blinder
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
    body.name = "LoopBody"
    created = autorig(action={"create": {
        "mesh": "LoopBody",
        "template": "biped",
        "name": "LoopRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def _walk(arm, frames: int = 24) -> None:
    import blinder

    arm.animation_data_create()
    action = blinder.data.actions.new("LoopWalk")
    arm.animation_data.action = action
    thigh = arm.pose.bones["thigh_l"]
    pelvis = arm.pose.bones["pelvis"]
    thigh.rotation_mode = "XYZ"
    pelvis.rotation_mode = "XYZ"
    for frame in range(1, frames + 1):
        phase = ((frame - 1) / max(frames - 1, 1)) * math.tau
        thigh.rotation_euler = (0.35 * math.sin(phase), 0.0, 0.0)
        pelvis.location = (0.0, 0.02 * (frame - 1), 0.0)
        thigh.keyframe_insert("rotation_euler", frame=frame)
        pelvis.keyframe_insert("location", frame=frame)
        pelvis.keyframe_insert("rotation_euler", frame=frame)
    blinder.context.scene.frame_start = 1
    blinder.context.scene.frame_end = frames


def test_loop() -> None:
    import blinder
    from blinder.motion_loop import loop

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _rig()
    arm = blinder.data.objects["LoopRig"]
    _walk(arm, 24)
    report = loop(arm.name, blend_frames=6, fps=24.0)
    assert report["ok"] is True, report
    assert report["armature"] == "LoopRig"
    assert report["blend_frames"] == 6
    assert report["frames"][1] > report["frames"][0]
    assert report["seam_error"] <= 1e-3
    assert blinder.data.actions.get("LoopRig_loop") is not None
    blinder.context.scene.frame_set(report["frames"][0])
    blinder.context.view_layer.update()
    first = arm.pose.bones["thigh_l"].rotation_quaternion.copy()
    first_root = (arm.matrix_world @ arm.pose.bones["pelvis"].head).copy()
    blinder.context.scene.frame_set(report["frames"][1])
    blinder.context.view_layer.update()
    last = arm.pose.bones["thigh_l"].rotation_quaternion
    last_root = arm.matrix_world @ arm.pose.bones["pelvis"].head
    assert abs(first.dot(last)) > 0.999
    assert (first_root - last_root).length < 1e-3

    try:
        loop(arm.name, blend_frames=0)
    except ValueError as exc:
        assert "blend_frames" in str(exc)
    else:
        raise AssertionError("blend_frames 0 was accepted")

    _walk(arm, 8)
    try:
        loop(arm.name, blend_frames=6)
    except ValueError as exc:
        assert "at least" in str(exc)
    else:
        raise AssertionError("short clip was accepted")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_motion_loop_host_")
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
        if proc.returncode != 0 or "motion_loop_test:" not in proc.stdout:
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
            print("motion_loop_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("motion_loop_test: phase cut, crossfade, and seam match passed")
        return 0
    test_loop()
    print("motion_loop_test: phase cut, crossfade, and seam match passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"motion_loop_test FAILED: {exc}", file=sys.stderr)
        raise
