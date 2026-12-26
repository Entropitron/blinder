#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Export a built cube's UV layout to PNG and SVG.

Usage:
    python3 tests/blinder/uv_layout_test.py /path/to/blinder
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


MARKER = "BLINDER_UV_LAYOUT_JSON:"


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


def test_uv_layout(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_uv_layout_")
    try:
        png_path = os.path.join(tmp, "layout.png")
        svg_path = os.path.join(tmp, "layout.svg")
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            f"""
            import json
            import blinder

            blinder.clear_scene()
            cube = blinder.create_cube("UvCube", size=2.0)
            blinder.uv_smart_project(cube)
            png = blinder.export_uv_layout(cube, {png_path!r}, mode="PNG", size=64, opacity=0.8)
            svg = blinder.export_uv_layout(cube, {svg_path!r}, mode="SVG", size=64, opacity=0.8)
            udim_png = {png_path!r}.replace("layout.png", "layout_udim.png")
            layer = cube.data.uv_layers.active
            for poly in cube.data.polygons:
                if poly.index < 3:
                    continue
                for loop_index in poly.loop_indices:
                    u, v = layer.data[loop_index].uv
                    layer.data[loop_index].uv = (float(u) + 1.0, float(v))
            udim = blinder.export_uv_layout(cube, udim_png, mode="PNG", size=64, opacity=0.8)
            print({MARKER!r} + json.dumps({{"png": png, "svg": svg, "udim": udim}}))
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
        assert data["png"]["mode"] == "PNG", data
        assert data["png"]["faces"] >= 6, data
        assert data["png"]["udim_tiles"] == [1001], data["png"]
        assert data["svg"]["mode"] == "SVG" and data["svg"]["faces"] >= 6, data
        assert 1002 in data["udim"]["udim_tiles"], data["udim"]
        assert data["udim"]["udim_columns"] >= 2, data["udim"]
        with open(png_path, "rb") as handle:
            header = handle.read(8)
        assert header == b"\x89PNG\r\n\x1a\n", header
        assert os.path.getsize(png_path) > 80
        svg_text = open(svg_path, encoding="utf-8").read()
        assert svg_text.count("<polygon ") >= 6, svg_text[:400]
        assert 'fill-opacity="0.8"' in svg_text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the UV layout export test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_uv_layout(args.blinder_bin)
    print("[PASS] uv_layout_test")


if __name__ == "__main__":
    main()
