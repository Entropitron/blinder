#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Soft-body bake loop seam, finite bounds, GLB/USDZ roundtrip, and VAT size.

    python3 tests/blinder/softbody_bake_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import zipfile
from pathlib import Path


def test_softbody_bake() -> None:
    import numpy as np
    import blinder
    from blinder.softbody_bake import bake
    from blinder.softbody_rig import setup

    with tempfile.TemporaryDirectory(prefix="blinder_softbody_bake_") as tmp:
        root = Path(tmp)
        blinder.ops.wm.read_factory_settings(use_empty=True)
        mesh, arm = _character()
        setup(str(root / "rig"), mesh=mesh.name, armature=arm.name, preset="fat_soft", mode="jiggle_bones", frames=8)
        baked = bake(
            str(root / "baked"),
            mesh=mesh.name,
            armature=arm.name,
            mode="baked_bones",
            frames=8,
            preroll=6,
            loop=True,
        )
        assert baked["ok"] is True, baked
        assert baked["loop_seam_delta"] < 0.08, baked
        _assert_bounds(baked["bounds"])
        assert not any(obj.get("blinder_softbody_proxy") for obj in blinder.data.objects)
        assert arm.animation_data is not None and arm.animation_data.action is not None
        _roundtrip(baked["files"])

        blinder.ops.wm.read_factory_settings(use_empty=True)
        mesh, arm = _character()
        setup(str(root / "rig_runtime"), mesh=mesh.name, armature=arm.name, mode="jiggle_bones", frames=6)
        runtime = bake(
            str(root / "runtime"),
            mesh=mesh.name,
            armature=arm.name,
            mode="runtime_rig",
            frames=6,
            preroll=4,
        )
        assert runtime["ok"] is True, runtime
        _assert_bounds(runtime["bounds"])
        meta = json.loads(Path(runtime["files"]["metadata"]).read_text(encoding="utf-8"))
        assert meta["engines"]["vrm"]["springs"], meta
        assert meta["engines"]["unreal"]["type"] == "AnimDynamics", meta
        assert meta["engines"]["unity"]["type"] == "SpringBone", meta
        assert meta["engines"]["godot"]["type"] == "SpringBoneSimulator3D", meta
        _roundtrip(runtime["files"])

        blinder.ops.wm.read_factory_settings(use_empty=True)
        mesh, arm = _character()
        setup(str(root / "rig_vat"), mesh=mesh.name, armature=arm.name, mode="jiggle_bones", frames=6)
        vat = bake(
            str(root / "vat"),
            mesh=mesh.name,
            armature=arm.name,
            mode="vat",
            frames=8,
            preroll=4,
            loop=True,
        )
        assert vat["ok"] is True, vat
        assert vat["loop_seam_delta"] < 0.08, vat
        _assert_bounds(vat["bounds"])
        meta = json.loads(Path(vat["files"]["vat_meta"]).read_text(encoding="utf-8"))
        assert meta["frames"] == 8, meta
        assert meta["vertices"] == len(mesh.data.vertices), meta
        assert np.isfinite(meta["min"]).all() and np.isfinite(meta["max"]).all(), meta
        image = blinder.data.images.load(vat["files"]["vat"])
        try:
            assert tuple(image.size) == (meta["vertices"], meta["frames"]), tuple(image.size)
        finally:
            blinder.data.images.remove(image)
        cache = Path(vat["files"]["cache"]).read_text(encoding="utf-8")
        assert "points.timeSamples" in cache
        _roundtrip(vat["files"])


def _assert_bounds(bounds) -> None:
    import numpy as np

    low = np.asarray(bounds["min"], dtype=np.float64)
    high = np.asarray(bounds["max"], dtype=np.float64)
    assert low.shape == (3,) and high.shape == (3,), bounds
    assert np.isfinite(low).all() and np.isfinite(high).all(), bounds
    assert np.all(high >= low), bounds


def _roundtrip(files) -> None:
    import blinder

    glb = Path(files["glb"])
    usdz = Path(files["usdz"])
    assert glb.stat().st_size > 64, glb
    assert usdz.stat().st_size > 64, usdz
    with zipfile.ZipFile(usdz) as archive:
        assert any(name.endswith((".usd", ".usda", ".usdc")) for name in archive.namelist()), archive.namelist()
    before = set(blinder.data.objects)
    blinder.ops.import_scene.gltf(filepath=str(glb))
    imported = [obj for obj in blinder.data.objects if obj not in before]
    assert imported, "GLB roundtrip imported no objects"
    result = blinder.ops.wm.usd_import(filepath=str(usdz))
    assert "FINISHED" in result, result


def _character():
    import math
    import blinder

    bpy_mesh = blinder.data.meshes.new("SoftBodyBody")
    verts = []
    faces = []
    rings = ((0.00, 0.05), (0.28, 0.07), (0.55, 0.09), (0.82, 0.10), (1.05, 0.08), (1.22, 0.07))
    for z, radius in rings:
        for step in range(8):
            angle = step * 0.78539816339
            verts.append((radius * math.cos(angle), radius * math.sin(angle), z))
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
    tmp = tempfile.mkdtemp(prefix="blinder_softbody_bake_host_")
    try:
        script_path = os.path.join(tmp, "inner.py")
        Path(script_path).write_text(
            textwrap.dedent(
                """
                import sys
                sys.path.insert(0, %r)
                from softbody_bake_test import test_softbody_bake
                test_softbody_bake()
                print("softbody_bake_test: loop, bounds, roundtrip, and VAT passed")
                """
            )
            % os.path.dirname(os.path.abspath(__file__)),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or "softbody_bake_test:" not in proc.stdout:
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
            print("softbody_bake_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("softbody_bake_test: loop, bounds, roundtrip, and VAT passed")
        return 0
    test_softbody_bake()
    print("softbody_bake_test: loop, bounds, roundtrip, and VAT passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"softbody_bake_test FAILED: {exc}", file=sys.stderr)
        raise
