#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural clips on biped, quadruped, and bird autorigs.

    python3 tests/blinder/anim_synth_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _mesh(name: str, kind: str):
    import blinder

    if kind == "biped":
        parts = [
            blinder.create_cylinder(name + "Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False),
            blinder.create_uv_sphere(name + "Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False),
            blinder.create_cylinder(name + "LegL", radius=0.04, depth=0.7, segments=6, location=(0.08, 0.0, 0.4), calc_uvs=False),
            blinder.create_cylinder(name + "LegR", radius=0.04, depth=0.7, segments=6, location=(-0.08, 0.0, 0.4), calc_uvs=False),
        ]
    elif kind == "quadruped":
        parts = [
            blinder.create_cube(name + "Body", size=1.0, location=(0.0, 0.45, 0.4), calc_uvs=False),
            blinder.create_uv_sphere(name + "Head", radius=0.12, segments=6, rings=4, location=(0.0, 0.95, 0.62), calc_uvs=False),
        ]
    else:
        parts = [
            blinder.create_uv_sphere(name + "Body", radius=0.16, segments=6, rings=4, location=(0.0, 0.4, 0.45), calc_uvs=False),
            blinder.create_cube(name + "WingL", size=0.4, location=(-0.28, 0.4, 0.5), calc_uvs=False),
            blinder.create_cube(name + "WingR", size=0.4, location=(0.28, 0.4, 0.5), calc_uvs=False),
        ]
    objects = [blinder.data.objects[item] if isinstance(item, str) else item for item in parts]
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = objects[0]
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = name
    if kind == "quadruped":
        body.scale = (0.28, 0.7, 0.28)
        blinder.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return body


def _rig(mesh_name: str, template: str, rig_name: str):
    from blinder.autorig import autorig

    created = autorig(action={"create": {
        "mesh": mesh_name,
        "template": template,
        "name": rig_name,
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created
    return created


def test_synth() -> None:
    import blinder
    from blinder.anim_synth import synthesize

    blinder.ops.wm.read_factory_settings(use_empty=True)
    cases = (("Biped", "biped", "walk"), ("Quad", "quadruped", "trot"), ("Bird", "bird", "idle"))
    for mesh_name, template, clip in cases:
        _mesh(mesh_name, template)
        _rig(mesh_name, template, mesh_name + "Rig")
        report = synthesize(mesh_name + "Rig", clip, fps=24, cycles=1, in_place=True, style="neutral")
        assert report["ok"] is True, report
        assert report["morphology"] == template
        assert report["frames"][1] > report["frames"][0]
        arm = blinder.data.objects[mesh_name + "Rig"]
        assert arm.animation_data and arm.animation_data.action
        start, end = report["frames"]
        blinder.context.scene.frame_set(start)
        blinder.context.view_layer.update()
        first = {
            bone.name: (bone.rotation_quaternion.copy(), bone.location.copy())
            for bone in arm.pose.bones
        }
        if clip in ("idle", "walk", "trot"):
            blinder.context.scene.frame_set(end)
            blinder.context.view_layer.update()
            for name, (quat, _loc) in first.items():
                other = arm.pose.bones[name].rotation_quaternion
                assert abs(quat.dot(other)) > 0.999, (mesh_name, name)
        mid = start + max(1, (end - start) // 4)
        blinder.context.scene.frame_set(mid)
        blinder.context.view_layer.update()
        moved = any(
            abs(bone.rotation_quaternion.dot(first[bone.name][0])) < 0.999
            or (bone.location - first[bone.name][1]).length > 1e-4
            for bone in arm.pose.bones
        )
        assert moved, mesh_name

    wave = synthesize("BipedRig", "wave", fps=24, cycles=1)
    assert wave["ok"] is True
    jump = synthesize("QuadRig", "jump", fps=24)
    assert jump["clip"] == "jump"

    with tempfile.TemporaryDirectory(prefix="blinder_anim_synth_") as tmp:
        glb = str(Path(tmp) / "clips.glb")
        usd = str(Path(tmp) / "clips.usda")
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
        assert "BipedRig" in text or "thigh_l" in text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_anim_synth_host_")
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
        if proc.returncode != 0 or "anim_synth_test:" not in proc.stdout:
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
            print("anim_synth_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("anim_synth_test: biped, quadruped, and bird clips passed")
        return 0
    test_synth()
    print("anim_synth_test: biped, quadruped, and bird clips passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"anim_synth_test FAILED: {exc}", file=sys.stderr)
        raise
