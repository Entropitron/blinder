#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import an SVG logo written by the test as a curve and as a filled mesh.

Usage:
    python3 tests/blinder/svg_import_test.py /path/to/blinder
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


MARKER = "BLINDER_SVG_JSON:"
LOGO = """<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80" viewBox="0 0 100 80">
  <g transform="translate(0,0)">
    <rect x="10" y="10" width="30" height="20"/>
    <circle cx="70" cy="20" r="8"/>
    <path d="M10 50 C20 40 40 40 50 50 L50 70 L10 70 Z"/>
  </g>
</svg>
"""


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


def test_svg_import(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_svg_")
    try:
        logo_path = os.path.join(tmp, "logo.svg")
        script_path = os.path.join(tmp, "script.py")
        with open(logo_path, "w", encoding="utf-8") as handle:
            handle.write(LOGO)
        source = textwrap.dedent(
            f"""
            import json
            import blinder

            def span(obj):
                xs, ys = [], []
                if obj.type == "CURVE":
                    for spline in obj.data.splines:
                        for point in spline.points:
                            xs.append(point.co.x)
                            ys.append(point.co.y)
                else:
                    for vertex in obj.data.vertices:
                        xs.append(vertex.co.x)
                        ys.append(vertex.co.y)
                return min(xs), max(xs), min(ys), max(ys)

            blinder.clear_scene()
            curves = blinder.import_asset({logo_path!r}, format="SVG")
            curve = curves[0]
            curve_type = curve.type
            spline_count = len(curve.data.splines)
            cyclic = sum(1 for spline in curve.data.splines if spline.use_cyclic_u)
            cx0, cx1, cy0, cy1 = span(curve)
            blinder.clear_scene()
            meshes = blinder.import_asset({logo_path!r}, options={{"as_mesh": True, "scale": 0.01}})
            mesh = meshes[0]
            mx0, mx1, my0, my1 = span(mesh)
            print({MARKER!r} + json.dumps({{
                "curve_type": curve_type,
                "splines": spline_count,
                "cyclic": cyclic,
                "curve_span": [round(v, 4) for v in (cx0, cx1, cy0, cy1)],
                "mesh_type": mesh.type,
                "faces": len(mesh.data.polygons),
                "mesh_span": [round(v, 4) for v in (mx0, mx1, my0, my1)],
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
        assert data["curve_type"] == "CURVE", data
        assert data["splines"] == 3 and data["cyclic"] == 3, data
        x0, x1, y0, y1 = data["curve_span"]
        assert 0.09 < x0 < 0.11 and 0.77 < x1 < 0.79, data
        assert -0.71 < y0 < -0.69 and -0.11 < y1 < -0.09, data
        assert data["mesh_type"] == "MESH" and data["faces"] >= 3, data
        mx0, mx1, my0, my1 = data["mesh_span"]
        assert 0.05 < mx0 < 0.15 and 0.7 < mx1 < 0.85, data
        assert -0.75 < my0 < -0.4 and -0.2 < my1 < 0.0, data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the SVG logo import test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_svg_import(args.blinder_bin)
    print("[PASS] svg_import_test")


if __name__ == "__main__":
    main()
