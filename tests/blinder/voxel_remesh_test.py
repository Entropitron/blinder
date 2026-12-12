#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Voxel remesh through the operator and the Remesh modifier.

Both subjects are cubes built in the test. Each result must be a closed
mesh with more faces than the source cube.

Usage:
    python3 tests/blinder/voxel_remesh_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_VOXEL_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def test_voxel_remesh(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_voxel_")
    try:
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            """
            import json
            import blinder
            from blinder.api import create_cube

            def activate(obj):
                view_layer = blinder.context.view_layer
                for other in list(view_layer.objects):
                    if other.select_get():
                        other.select_set(False)
                obj.select_set(True)
                view_layer.objects.active = obj

            operator_cube = create_cube("OperatorCube", size=2.0, location=(0.0, 0.0, 0.0))
            activate(operator_cube)
            operator_cube.data.remesh_voxel_size = 0.3
            before_operator = len(operator_cube.data.polygons)
            blinder.ops.object.voxel_remesh()
            operator_faces = len(operator_cube.data.polygons)
            operator_verts = len(operator_cube.data.vertices)

            modifier_cube = create_cube("ModifierCube", size=2.0, location=(4.0, 0.0, 0.0))
            activate(modifier_cube)
            before_modifier = len(modifier_cube.data.polygons)
            modifier = modifier_cube.modifiers.new("Voxel", "REMESH")
            modifier.mode = "VOXEL"
            modifier.voxel_size = 0.3
            blinder.ops.object.modifier_apply(modifier="Voxel")
            modifier_faces = len(modifier_cube.data.polygons)
            modifier_verts = len(modifier_cube.data.vertices)

            print(__MARKER__ + json.dumps({
                "openvdb": bool(blinder.app.build_options.openvdb),
                "before_operator": before_operator,
                "operator_faces": operator_faces,
                "operator_verts": operator_verts,
                "before_modifier": before_modifier,
                "modifier_faces": modifier_faces,
                "modifier_verts": modifier_verts,
                "modifiers_left": len(modifier_cube.modifiers),
            }))
            """
        ).replace("__MARKER__", repr(MARKER))
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source.lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = extract_json_marker(proc.stdout)
        assert data["openvdb"] is True, data
        assert data["before_operator"] == 6, data
        assert data["operator_faces"] > data["before_operator"], data
        assert data["operator_verts"] > 8, data
        assert data["before_modifier"] == 6, data
        assert data["modifier_faces"] > data["before_modifier"], data
        assert data["modifier_verts"] > 8, data
        assert data["modifiers_left"] == 0, data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the voxel remesh test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_voxel_remesh(args.blinder_bin)
    print("[PASS] voxel_remesh_test")


if __name__ == "__main__":
    main()
