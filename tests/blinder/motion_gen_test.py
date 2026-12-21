#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Text-to-motion dispatch, retarget, QA, and export.

    python3 tests/blinder/motion_gen_test.py /path/to/blinder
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
    body.name = "MotionBody"
    created = autorig(action={"create": {
        "mesh": "MotionBody",
        "template": "biped",
        "name": "MotionRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def test_generate() -> None:
    import blinder
    from blinder.motion_gen import generate
    from blinder.providers import motion_provider_names

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _rig()
    names = motion_provider_names()
    assert "mock" in names and "http" in names and "momask" in names
    report = generate("MotionRig", "walk forward", provider="mock", frames=16, fps=24, seed=3)
    assert report["ok"] is True, report
    assert report["provider"] == "mock"
    assert report["frames"][1] > report["frames"][0]
    assert "thigh_l" in report["mapping"] or "foot_l" in report["mapping"]
    assert "qa_ok" in report

    arm = blinder.data.objects["MotionRig"]
    blinder.context.scene.frame_set(report["frames"][0])
    blinder.context.view_layer.update()
    first = arm.pose.bones["thigh_l"].rotation_quaternion.copy()
    blinder.context.scene.frame_set(report["frames"][0] + 4)
    blinder.context.view_layer.update()
    mid = arm.pose.bones["thigh_l"].rotation_quaternion
    assert abs(first.dot(mid)) < 0.999

    from blinder.providers import MotionProvider, register_motion_provider

    class JsonWalk(MotionProvider):
        name = "jsonwalk"

        def generate(self, prompt, *, frames=24, fps=24.0, seed=0, endpoint=None):
            rotations = []
            for index in range(frames):
                angle = 15.0 if index % 2 else -15.0
                rotations.append([angle, 0.0, 0.0])
            return {
                "format": "json",
                "fps": fps,
                "provider": self.name,
                "joints": [
                    {"name": "Hips", "parent": None, "offset": [0.0, 0.9, 0.0], "rotations": [[0.0, 0.0, 0.0]] * frames, "positions": [[0.0, 0.9, 0.02 * index] for index in range(frames)]},
                    {"name": "LeftUpLeg", "parent": "Hips", "offset": [0.1, -0.1, 0.0], "rotations": rotations},
                    {"name": "LeftLeg", "parent": "LeftUpLeg", "offset": [0.0, -0.4, 0.0], "rotations": [[0.0, 0.0, 0.0]] * frames},
                    {"name": "LeftFoot", "parent": "LeftLeg", "offset": [0.0, -0.4, 0.0], "rotations": [[0.0, 0.0, 0.0]] * frames},
                ],
            }

    register_motion_provider(JsonWalk())
    json_report = generate("MotionRig", "walk from joints", provider="jsonwalk", frames=12, fps=24)
    assert json_report["provider"] == "jsonwalk"
    assert json_report["frames"][1] > json_report["frames"][0]

    try:
        generate("MotionRig", "walk", provider="missing")
    except ValueError as exc:
        assert "unknown motion provider" in str(exc)
    else:
        raise AssertionError("unknown provider was accepted")

    with tempfile.TemporaryDirectory(prefix="blinder_motion_gen_") as tmp:
        glb = str(Path(tmp) / "motion.glb")
        usd = str(Path(tmp) / "motion.usda")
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
        assert "MotionRig" in text or "thigh_l" in text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_motion_gen_host_")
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
        if proc.returncode != 0 or "motion_gen_test:" not in proc.stdout:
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
            print("motion_gen_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("motion_gen_test: dispatch, retarget, QA, and export passed")
        return 0
    test_generate()
    print("motion_gen_test: dispatch, retarget, QA, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"motion_gen_test FAILED: {exc}", file=sys.stderr)
        raise
