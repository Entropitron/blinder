#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Toon, gouache, halftone, ink hull, and dither export.

    python3 tests/blinder/stylized_material_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_stylized_material() -> None:
    import blinder
    from blinder.stylized_material import create

    with tempfile.TemporaryDirectory(prefix="blinder_stylized_material_") as tmp:
        for preset in ("toon_ramp", "gouache", "halftone", "ink_outline", "dither"):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=32, seed=3, export=True, create_object=True)
            assert report["ok"] is True, report
            if preset == "toon_ramp":
                assert 2 <= report["bands"] <= 4, report
                assert report["albedo_span"] > 0.2, report
            if preset == "gouache":
                assert report["albedo_span"] > 0.05, report
            if preset == "halftone":
                assert report["bands"] == 2, report
                assert report["albedo_span"] > 0.2, report
            if preset == "dither":
                assert report["binary"] is True, report
            if preset == "ink_outline":
                source = blinder.data.objects[report["object"]]
                outline = blinder.data.objects[report["outline"]]
                assert outline.dimensions.x > source.dimensions.x
                assert outline.dimensions.y > source.dimensions.y
                ink = outline.data.materials[0]
                shader = next(node for node in ink.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
                assert shader.inputs["Base Color"].default_value[0] < 0.05
            for key in ("albedo", "glb", "usd", "usdz"):
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_stylized_material_host_")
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
        if proc.returncode != 0 or "stylized_material_test:" not in proc.stdout:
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
            print("stylized_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("stylized_material_test: toon, paint, halftone, ink, and dither passed")
        return 0
    test_stylized_material()
    print("stylized_material_test: toon, paint, halftone, ink, and dither passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"stylized_material_test FAILED: {exc}", file=sys.stderr)
        raise
