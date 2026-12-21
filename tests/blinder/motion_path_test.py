#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Path following and style transfer on a biped autorig.

    python3 tests/blinder/motion_path_test.py /path/to/blinder
"""

from __future__ import annotations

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
    body.name = "PathBody"
    created = autorig(action={"create": {
        "mesh": "PathBody",
        "template": "biped",
        "name": "PathRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def _root(arm):
    for name in ("root", "pelvis"):
        if name in arm.pose.bones:
            return name
    return arm.pose.bones[0].name


def test_path_and_style() -> None:
    import blinder
    from blinder.motion_path import follow
    from blinder.motion_style import restyle

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _rig()
    path = [
        [0.0, 0.0, 0.0],
        [0.0, 0.6, 0.08],
        [0.35, 1.1, 0.16],
        [0.7, 1.5, 0.22],
    ]
    report = follow("PathRig", path, clip="walk", speed=1.0, fps=24, stride=0.4)
    assert report["ok"] is True, report
    assert report["max_path_error_m"] < 0.08, report
    assert report["max_slope_rad"] > 0.05, report
    assert report["max_bank_rad"] > 0.02, report

    arm = blinder.data.objects["PathRig"]
    root = _root(arm)
    blinder.context.scene.frame_set(report["frames"][0])
    blinder.context.view_layer.update()
    start = (arm.matrix_world @ arm.pose.bones[root].head).copy()
    blinder.context.scene.frame_set(report["frames"][1])
    blinder.context.view_layer.update()
    end = arm.matrix_world @ arm.pose.bones[root].head
    assert (end - start).length > 0.4, (start, end)
    assert end.z > start.z + 0.05, (start.z, end.z)

    sneaky = restyle("PathRig", "sneaky", clip="walk", fps=24)
    heroic = restyle("PathRig", "heroic", clip="walk", fps=24)
    playful = restyle("PathRig", "playful", clip="walk", fps=24)
    exhausted = restyle("PathRig", "exhausted", clip="walk", fps=24)
    heavy = restyle("PathRig", "heavy", clip="walk", fps=24)
    for item in (sneaky, heroic, playful, exhausted, heavy):
        assert item["ok"] is True, item
    assert sneaky["com_drop_m"] > heroic["com_drop_m"], (sneaky, heroic)
    assert sneaky["swing_ratio"] < heroic["swing_ratio"], (sneaky, heroic)
    assert exhausted["frames"][1] > heroic["frames"][1]
    assert playful["cadence"] > heavy["cadence"]

    with tempfile.TemporaryDirectory(prefix="blinder_motion_path_") as tmp:
        glb = str(Path(tmp) / "path.glb")
        usd = str(Path(tmp) / "path.usda")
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
        assert "PathRig" in text or "thigh_l" in text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_motion_path_host_")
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
        if proc.returncode != 0 or "motion_path_test:" not in proc.stdout:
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
            print("motion_path_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("motion_path_test: path adherence, slope, style deltas, and export passed")
        return 0
    test_path_and_style()
    print("motion_path_test: path adherence, slope, style deltas, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"motion_path_test FAILED: {exc}", file=sys.stderr)
        raise
