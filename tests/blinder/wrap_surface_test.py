#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shrinkwrap text and a flat decal onto a sphere built in the test.

Usage:
    python3 tests/blinder/wrap_surface_test.py /path/to/blinder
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


MARKER = "BLINDER_WRAP_JSON:"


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


def test_wrap_surface(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_wrap_")
    try:
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            f"""
            import json
            import blinder

            def radii(name):
                obj = blinder.get_object(name)
                values = []
                for vertex in obj.data.vertices:
                    co = obj.matrix_world @ vertex.co
                    values.append((co.x * co.x + co.y * co.y + co.z * co.z) ** 0.5)
                return sum(values) / len(values), min(values), max(values)

            blinder.clear_scene()
            blinder.create_uv_sphere("Globe", radius=1.0, segments=24, rings=12)
            text = blinder.wrap_on_surface("Globe", text="Hi", text_size=0.3)
            text_mean, text_min, text_max = radii(text["object"])
            blinder.create_plane("Decal", size=0.45, location=(0.0, 0.0, 1.6))
            decal = blinder.wrap_on_surface("Globe", source="Decal", method="PROJECT")
            decal_mean, decal_min, decal_max = radii("Decal")
            print({MARKER!r} + json.dumps({{
                "text_faces": text["faces"],
                "text_verts": text["vertices"],
                "text_mean": round(text_mean, 4),
                "text_min": round(text_min, 4),
                "text_max": round(text_max, 4),
                "decal_faces": decal["faces"],
                "decal_mean": round(decal_mean, 4),
                "decal_min": round(decal_min, 4),
                "decal_max": round(decal_max, 4),
                "modifiers": len(blinder.get_object("Decal").modifiers),
            }}))
            """
        )
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source.lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = extract_json_marker(proc.stdout)
        assert data["text_faces"] > 0 and data["text_verts"] > 3, data
        assert 0.7 < data["text_min"] and data["text_max"] < 1.35, data
        assert data["decal_faces"] == 1, data
        assert 0.85 < data["decal_min"] and data["decal_max"] < 1.2, data
        assert data["modifiers"] == 0, data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the surface wrap test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_wrap_surface(args.blinder_bin)
    print("[PASS] wrap_surface_test")


if __name__ == "__main__":
    main()
