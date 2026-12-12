#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Place a render camera with look_at and distance, or an existing camera.

The subject is a cube built in the test. Front view at distance 4 from the
origin sits on the -Y axis.

Usage:
    python3 tests/blinder/render_lookat_test.py /path/to/blinder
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


MARKER = "BLINDER_LOOKAT_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 240) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def test_render_lookat(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_lookat_")
    try:
        png_path = os.path.join(tmp, "lookat.png")
        cam_path = os.path.join(tmp, "camera.png")
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            f"""
            import json
            import blinder

            blinder.clear_scene()
            blinder.create_cube("Subject", size=1.0, location=(0.0, 0.0, 0.0))
            view = blinder.render_view(
                {png_path!r},
                targets="Subject",
                view="front",
                look_at=(0.0, 0.0, 0.0),
                distance=4.0,
                resolution=(32, 32),
                samples=1,
                use_denoising=False,
                auto_light=True,
            )
            partial = None
            try:
                blinder.render_view({png_path!r}, look_at=(0.0, 0.0, 0.0), resolution=(32, 32), samples=1)
            except ValueError as exc:
                partial = str(exc)

            cam = blinder.create_camera("Held", location=(0.0, -2.0, 1.0), look_at_point=(0.0, 0.0, 0.0))
            before = [round(float(v), 6) for v in cam.location]
            held = blinder.render_view(
                {cam_path!r},
                targets="Subject",
                camera="Held",
                resolution=(32, 32),
                samples=1,
                use_denoising=False,
                auto_light=False,
            )
            after = [round(float(v), 6) for v in blinder.get_object("Held").location]
            print({MARKER!r} + json.dumps({{
                "location": view["view"]["camera_location"],
                "distance": view["view"]["distance"],
                "look_at": view["view"]["look_at"],
                "framed": view["view"]["framed"],
                "bytes": view["view"]["bytes"],
                "partial": partial or "",
                "before": before,
                "after": after,
                "held_location": held["view"]["camera_location"],
                "held_framed": held["view"]["framed"],
                "held_bytes": held["view"]["bytes"],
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
        assert data["framed"] is False, data
        assert data["look_at"] == [0.0, 0.0, 0.0], data
        assert abs(data["distance"] - 4.0) < 1e-4, data
        loc = data["location"]
        assert abs(loc[0]) < 1e-4 and abs(loc[1] + 4.0) < 1e-4 and abs(loc[2]) < 1e-4, data
        assert data["bytes"] > 32, data
        assert "together" in data["partial"], data
        assert data["before"] == data["after"] == [0.0, -2.0, 1.0], data
        assert data["held_location"] == [0.0, -2.0, 1.0], data
        assert data["held_framed"] is False, data
        assert data["held_bytes"] > 32, data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the render look-at test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_render_lookat(args.blinder_bin)
    print("[PASS] render_lookat_test")


if __name__ == "__main__":
    main()
