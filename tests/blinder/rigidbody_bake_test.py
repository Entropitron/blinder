#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bullet rigid-body bake: a built cube drops onto a built floor.

The cube is the active body. The floor is built by the tool. After the bake
the cube's world Z is lower, and location keyframes cover every simulated frame.

Usage:
    python3 tests/blinder/rigidbody_bake_test.py /path/to/blinder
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


MARKER = "BLINDER_RIGIDBODY_JSON:"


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


def test_rigidbody_bake(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_rb_")
    try:
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            """
            import json
            import blinder
            from blinder.api import create_cube
            from blinder.rigidbody import rigidbody_bake

            cube = create_cube("DropCube", size=1.0, location=(0.0, 0.0, 2.0))
            result = rigidbody_bake(cube.name, frames=16, shape="BOX")
            scene = blinder.context.scene
            scene.frame_set(1)
            z1 = cube.matrix_world.translation.z
            scene.frame_set(result["frame_end"])
            z_end = cube.matrix_world.translation.z
            action = cube.animation_data.action if cube.animation_data else None
            print(__MARKER__ + json.dumps({
                "result": result,
                "keyed_start_z": z1,
                "keyed_end_z": z_end,
                "has_action": action is not None,
                "bullet": bool(blinder.app.build_options.bullet),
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
        result = data["result"]
        assert data["bullet"] is True, data
        assert result["object"] == "DropCube", result
        assert result["built_floor"] is True, result
        assert result["frames"] == 16, result
        assert result["drop"] > 0.2, result
        assert data["has_action"] is True, data
        assert data["keyed_end_z"] < data["keyed_start_z"] - 0.2, data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the rigid-body bake test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_rigidbody_bake(args.blinder_bin)
    print("[PASS] rigidbody_bake_test")


if __name__ == "__main__":
    main()
