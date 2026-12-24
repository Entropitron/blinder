#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Layer an overlay clip onto a base armature action.

    python3 tests/blinder/motion_layer_test.py /path/to/blinder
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


def _rig(name: str, body_name: str):
    import blinder
    from blinder.autorig import autorig

    parts = [
        blinder.create_cylinder(body_name + "Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False),
        blinder.create_uv_sphere(body_name + "Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False),
        blinder.create_cylinder(body_name + "LegL", radius=0.04, depth=0.7, segments=6, location=(0.08, 0.0, 0.4), calc_uvs=False),
        blinder.create_cylinder(body_name + "LegR", radius=0.04, depth=0.7, segments=6, location=(-0.08, 0.0, 0.4), calc_uvs=False),
    ]
    objects = [blinder.data.objects[item] if isinstance(item, str) else item for item in parts]
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = objects[0]
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = body_name
    created = autorig(action={"create": {
        "mesh": body_name,
        "template": "biped",
        "name": name,
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created
    return blinder.data.objects[name]


def _pose_clip(arm, action_name: str, frames: int, thigh_amp: float, arm_amp: float) -> None:
    arm.animation_data_create()
    action = __import__("blinder").data.actions.new(action_name)
    arm.animation_data.action = action
    thigh = arm.pose.bones["thigh_l"]
    upper = arm.pose.bones["upper_arm_l"]
    thigh.rotation_mode = "XYZ"
    upper.rotation_mode = "XYZ"
    for frame in range(1, frames + 1):
        phase = ((frame - 1) / max(frames - 1, 1)) * math.tau
        thigh.rotation_euler = (thigh_amp * math.sin(phase), 0.0, 0.0)
        upper.rotation_euler = (arm_amp * math.sin(phase + 0.4), 0.0, 0.0)
        thigh.keyframe_insert("rotation_euler", frame=frame)
        upper.keyframe_insert("rotation_euler", frame=frame)
    __import__("blinder").context.scene.frame_start = 1
    __import__("blinder").context.scene.frame_end = frames


def test_layer() -> None:
    import blinder
    from blinder.motion_layer import layer

    blinder.ops.wm.read_factory_settings(use_empty=True)
    base = _rig("LayerRig", "LayerBody")
    overlay = _rig("LayerOverlay", "OverlayBody")
    _pose_clip(base, "BaseWalk", 12, 0.25, 0.05)
    _pose_clip(overlay, "OverlayWave", 12, 0.05, 0.55)

    blinder.context.scene.frame_set(6)
    blinder.context.view_layer.update()
    before = base.pose.bones["upper_arm_l"].rotation_quaternion.copy()

    report = layer(base.name, overlay=overlay.name, bones=["upper_arm_l"], mode="override", weight=1.0)
    assert report["ok"] is True, report
    assert report["armature"] == "LayerRig"
    assert report["overlay"] == overlay.name
    assert report["mode"] == "override"
    assert report["bones"] == ["upper_arm_l"]
    assert blinder.data.actions.get("LayerRig_layer") is not None
    blinder.context.scene.frame_set(6)
    blinder.context.view_layer.update()
    after = base.pose.bones["upper_arm_l"].rotation_quaternion
    assert abs(before.dot(after)) < 0.999

    _pose_clip(base, "BaseWalk", 12, 0.25, 0.05)
    additive = layer(base.name, overlay=overlay.name, bones=["upper_arm_l"], mode="additive", weight=1.0)
    assert additive["ok"] is True
    assert additive["mode"] == "additive"

    try:
        layer(base.name, overlay=overlay.name, mode="blend")
    except ValueError as exc:
        assert "mode" in str(exc)
    else:
        raise AssertionError("unknown mode was accepted")

    try:
        layer(base.name, overlay=overlay.name, weight=1.5)
    except ValueError as exc:
        assert "weight" in str(exc)
    else:
        raise AssertionError("weight 1.5 was accepted")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_motion_layer_host_")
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
        if proc.returncode != 0 or "motion_layer_test:" not in proc.stdout:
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
            print("motion_layer_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("motion_layer_test: override, additive, and validation passed")
        return 0
    test_layer()
    print("motion_layer_test: override, additive, and validation passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"motion_layer_test FAILED: {exc}", file=sys.stderr)
        raise
