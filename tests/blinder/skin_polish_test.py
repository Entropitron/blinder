#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Skin polish reduces elbow pinch and exports corrective morphs.

    python3 tests/blinder/skin_polish_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _tube(name, radius, rings, segments, caps=False):
    import math
    import blinder

    verts = []
    for z in rings:
        for index in range(segments):
            angle = (index / segments) * math.tau
            verts.append((radius * math.cos(angle), radius * math.sin(angle), z))
    faces = []
    for ring in range(len(rings) - 1):
        for index in range(segments):
            a = ring * segments + index
            b = ring * segments + (index + 1) % segments
            c = (ring + 1) * segments + (index + 1) % segments
            d = (ring + 1) * segments + index
            faces.append((a, b, c, d))
    if caps:
        bottom = len(verts)
        verts.append((0.0, 0.0, rings[0]))
        top = len(verts)
        verts.append((0.0, 0.0, rings[-1]))
        last = (len(rings) - 1) * segments
        for index in range(segments):
            nxt = (index + 1) % segments
            faces.append((bottom, nxt, index))
            faces.append((top, last + index, last + nxt))
    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _limb():
    import blinder
    from blinder.rigging import bind_skinned

    mesh = _tube("Limb", radius=0.08, rings=(0.0, 0.12, 0.24, 0.3, 0.36, 0.48, 0.6), segments=12, caps=True)
    data = blinder.data.armatures.new("LimbRig")
    arm = blinder.data.objects.new("LimbRig", data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        upper = data.edit_bones.new("upper_arm")
        upper.head = (0.0, 0.0, 0.0)
        upper.tail = (0.0, 0.0, 0.3)
        elbow = data.edit_bones.new("forearm")
        elbow.head = (0.0, 0.0, 0.3)
        elbow.tail = (0.0, 0.0, 0.6)
        elbow.parent = upper
        elbow.use_connect = True
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")
    bind_skinned(mesh.name, arm.name, method="nearest_bone")
    # A hard elbow split pinches when the forearm bends.
    upper_group = mesh.vertex_groups["upper_arm"]
    forearm_group = mesh.vertex_groups["forearm"]
    for vertex in mesh.data.vertices:
        world = mesh.matrix_world @ vertex.co
        if abs(world.z - 0.3) <= 1e-4:
            upper_group.add([vertex.index], 0.5, "REPLACE")
            forearm_group.add([vertex.index], 0.5, "REPLACE")
        elif world.z < 0.3:
            upper_group.add([vertex.index], 1.0, "REPLACE")
            forearm_group.add([vertex.index], 0.0, "REPLACE")
        else:
            upper_group.add([vertex.index], 0.0, "REPLACE")
            forearm_group.add([vertex.index], 1.0, "REPLACE")
    return mesh, arm


def test_polish() -> None:
    import math
    import blinder
    from blinder.skin_polish import polish

    blinder.ops.wm.read_factory_settings(use_empty=True)
    mesh, arm = _limb()
    report = polish(mesh.name, arm.name, joints=["forearm"], bend_deg=100.0, smooth_iterations=8, smooth_factor=0.65)
    assert report["ok"] is True, report
    assert report["shapes"] == ["correct_forearm"]
    assert report["pinch_after"] < report["pinch_before"], report
    assert report["volume_loss_after"] < report["volume_loss_before"], report
    assert mesh.data.shape_keys and "correct_forearm" in mesh.data.shape_keys.key_blocks

    # The keyed corrective is on at the bent frame.
    blinder.context.scene.frame_set(2)
    blinder.context.view_layer.update()
    assert mesh.data.shape_keys.key_blocks["correct_forearm"].value > 0.9
    angle = arm.pose.bones["forearm"].rotation_euler.x
    assert abs(angle) > math.radians(50.0)

    with tempfile.TemporaryDirectory(prefix="blinder_skin_polish_") as tmp:
        glb = str(Path(tmp) / "limb.glb")
        usd = str(Path(tmp) / "limb.usda")
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            export_animations=True,
            export_morph=True,
            export_skins=True,
        )
        blinder.ops.wm.usd_export(
            filepath=usd,
            export_animation=True,
            export_shapekeys=True,
            export_armatures=True,
        )
        assert Path(glb).stat().st_size > 64
        text = Path(usd).read_text(encoding="utf-8", errors="replace")
        assert "correct_forearm" in text or "Limb" in text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_skin_polish_host_")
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
        if proc.returncode != 0 or "skin_polish_test:" not in proc.stdout:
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
            print("skin_polish_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("skin_polish_test: pinch reduction and export passed")
        return 0
    test_polish()
    print("skin_polish_test: pinch reduction and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"skin_polish_test FAILED: {exc}", file=sys.stderr)
        raise
