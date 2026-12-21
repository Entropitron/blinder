#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pattern panels, seam closure, body clearance, and autorig sizing.

    python3 tests/blinder/garment_sew_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_garment_sew() -> None:
    import blinder
    from blinder.garment_sew import sew

    with tempfile.TemporaryDirectory(prefix="blinder_garment_sew_") as tmp:
        widths = {}
        for garment in ("shirt", "hoodie", "pants", "skirt", "jacket", "dress", "cloak"):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            _body("Body", 0.16, 1.6)
            report = sew(str(Path(tmp) / garment), garment=garment, body="Body", resolution=4)
            assert report["ok"] is True, report
            assert report["seam_pairs"] > 0, report
            assert report["seam_gap"] < 1e-6, report
            assert report["clearance"] >= -1e-4, report
            pattern = json.loads(Path(report["files"]["pattern"]).read_text(encoding="utf-8"))
            assert pattern["panels"], pattern
            assert pattern["seams"], pattern
            for key in ("glb", "usd"):
                assert Path(report["files"][key]).stat().st_size > 32, (garment, key)
            widths[garment] = report["width"]

        blinder.ops.wm.read_factory_settings(use_empty=True)
        _body("Body", 0.24, 1.8)
        bigger = sew(str(Path(tmp) / "shirt_big"), garment="shirt", body="Body", resolution=4)
        assert bigger["width"] > widths["shirt"] + 0.05, (bigger["width"], widths["shirt"])

        blinder.ops.wm.read_factory_settings(use_empty=True)
        _armature("Rig", shoulder=0.22)
        sized = sew(str(Path(tmp) / "shirt_rig"), garment="shirt", armature="Rig", resolution=4)
        assert sized["size"]["source"] == "armature", sized
        assert abs(sized["size"]["chest"] - 0.44) < 1e-4, sized


def _body(name, radius, height):
    import blinder

    segments = 12
    verts = []
    faces = []
    for ring, z in enumerate((0.0, height)):
        for index in range(segments):
            angle = index / segments * math.tau
            verts.append((radius * math.cos(angle), radius * math.sin(angle), z))
    for index in range(segments):
        nxt = (index + 1) % segments
        faces.append((index, nxt, segments + nxt, segments + index))
    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _armature(name, shoulder):
    import blinder

    data = blinder.data.armatures.new(name)
    obj = blinder.data.objects.new(name, data)
    blinder.context.scene.collection.objects.link(obj)
    blinder.context.view_layer.objects.active = obj
    blinder.ops.object.mode_set(mode="EDIT")
    bones = {
        "pelvis": ((0.0, 0.0, 0.9), (0.0, 0.0, 1.0)),
        "chest": ((0.0, 0.0, 1.2), (0.0, 0.0, 1.32)),
        "shoulder_l": ((-shoulder, 0.0, 1.36), (-shoulder - 0.08, 0.0, 1.36)),
        "shoulder_r": ((shoulder, 0.0, 1.36), (shoulder + 0.08, 0.0, 1.36)),
        "head": ((0.0, 0.0, 1.5), (0.0, 0.0, 1.62)),
    }
    for bone_name, (head, tail) in bones.items():
        bone = data.edit_bones.new(bone_name)
        bone.head = head
        bone.tail = tail
    blinder.ops.object.mode_set(mode="OBJECT")
    return obj


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_garment_sew_host_")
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
        if proc.returncode != 0 or "garment_sew_test:" not in proc.stdout:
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
            print("garment_sew_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("garment_sew_test: patterns, seams, clearance, and sizing passed")
        return 0
    test_garment_sew()
    print("garment_sew_test: patterns, seams, clearance, and sizing passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"garment_sew_test FAILED: {exc}", file=sys.stderr)
        raise
