#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Garment weight transfer, poke-through push-out, and hybrid sim export.

    python3 tests/blinder/garment_rig_test.py /path/to/blinder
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


def test_garment_rig() -> None:
    import blinder
    from blinder.garment_rig import fit

    with tempfile.TemporaryDirectory(prefix="blinder_garment_rig_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        _armature("Rig")
        body = _cylinder("Body", 0.16, 0.8, 1.4, segments=8, rings=5)
        _paint(body)
        garment = _cylinder("Shirt", 0.19, 0.82, 1.36, segments=8, rings=5)
        # One torso vertex starts inside the body.
        garment.data.vertices[8].co.x *= 0.4
        garment.data.vertices[8].co.y *= 0.4
        report = fit(tmp, garment="Shirt", body="Body", armature="Rig", simulated="hem", margin=0.01)
        assert report["ok"] is True, report
        assert set(report["bones"]) == {"pelvis", "chest"}, report
        assert report["weight_sum_error"] < 1e-4, report
        assert report["smoothness"] < 0.85, report
        assert report["pushed"] >= 1, report
        assert report["clearance"] >= -1e-4, report
        assert report["simulated"] > 0 and report["skinned"] > 0, report
        shirt = blinder.data.objects["Shirt"]
        assert shirt.parent is not None and shirt.parent.name == "Rig"
        assert shirt.modifiers.get("Armature") is not None
        assert shirt.vertex_groups.get("sim") is not None
        for key in ("glb", "usd"):
            assert Path(report["files"][key]).stat().st_size > 32, key
        from blinder.garment_rig import simulate
        draped = simulate("Shirt", "Body", frames=4, solver="numpy", self_collision=True)
        assert draped["ok"] is True, draped
        assert draped["sim_vertices"] > 0 and draped["skinned_vertices"] > 0, draped
        assert draped["solver"] in ("numpy", "xpbd"), draped


def _cylinder(name, radius, z0, z1, segments, rings):
    import blinder

    verts = []
    faces = []
    for ring in range(rings):
        z = z0 + (z1 - z0) * ring / (rings - 1)
        for index in range(segments):
            angle = index / segments * math.tau
            verts.append((radius * math.cos(angle), radius * math.sin(angle), z))
    for ring in range(rings - 1):
        for index in range(segments):
            a = ring * segments + index
            b = ring * segments + (index + 1) % segments
            c = (ring + 1) * segments + (index + 1) % segments
            d = (ring + 1) * segments + index
            faces.append((a, b, c, d))
    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _paint(obj):
    pelvis = obj.vertex_groups.new(name="pelvis")
    chest = obj.vertex_groups.new(name="chest")
    for vertex in obj.data.vertices:
        if vertex.co.z < 1.1:
            pelvis.add([vertex.index], 1.0, "REPLACE")
        else:
            chest.add([vertex.index], 1.0, "REPLACE")


def _armature(name):
    import blinder

    data = blinder.data.armatures.new(name)
    obj = blinder.data.objects.new(name, data)
    blinder.context.scene.collection.objects.link(obj)
    blinder.context.view_layer.objects.active = obj
    blinder.ops.object.mode_set(mode="EDIT")
    bones = {
        "pelvis": ((0.0, 0.0, 0.85), (0.0, 0.0, 1.05)),
        "chest": ((0.0, 0.0, 1.05), (0.0, 0.0, 1.35)),
        "forearm_l": ((-0.2, 0.0, 1.3), (-0.42, 0.0, 1.15)),
    }
    for bone_name, (head, tail) in bones.items():
        bone = data.edit_bones.new(bone_name)
        bone.head = head
        bone.tail = tail
    blinder.ops.object.mode_set(mode="OBJECT")
    return obj


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_garment_rig_host_")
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
        if proc.returncode != 0 or "garment_rig_test:" not in proc.stdout:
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
            print("garment_rig_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("garment_rig_test: weights, push-out, hybrid sim, and export passed")
        return 0
    test_garment_rig()
    print("garment_rig_test: weights, push-out, hybrid sim, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"garment_rig_test FAILED: {exc}", file=sys.stderr)
        raise
