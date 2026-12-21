#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Garment trims and wrinkle normal/displacement maps.

    python3 tests/blinder/garment_detail_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_garment_detail() -> None:
    import blinder
    from blinder.garment_detail import detail

    with tempfile.TemporaryDirectory(prefix="blinder_garment_detail_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        _garment("Shirt")
        report = detail(tmp, garment="Shirt", resolution=32, seed=2)
        assert report["ok"] is True, report
        assert report["trims"] == [
            "topstitch", "hem", "cuff", "pleat", "pocket", "button", "zipper", "drawstring",
        ]
        names = set(report["objects"])
        for prefix in (
            "Trim_topstitch_", "Trim_hem", "Trim_cuff_", "Trim_pleat_", "Trim_pocket",
            "Trim_button_", "Trim_zipper", "Trim_drawstring",
        ):
            assert any(name.startswith(prefix) for name in names), prefix
            assert any(obj.name.startswith(prefix) for obj in blinder.data.objects), prefix
        assert report["normal_span"] > 0.05, report
        assert report["displacement_span"] > 0.05, report
        button = blinder.data.objects["Trim_button_0"]
        button_z = [float((button.matrix_world @ vertex.co).z) for vertex in button.data.vertices]
        assert min(button_z) > 0.5
        assert max(button_z) < 1.4
        for key in ("normal", "displacement", "glb", "usd"):
            assert Path(report["files"][key]).stat().st_size > 32, key


def _garment(name):
    import blinder

    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(
        [(-0.22, -0.04, 0.75), (0.22, -0.04, 0.75), (0.22, -0.04, 1.28), (-0.22, -0.04, 1.28)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_garment_detail_host_")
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
        if proc.returncode != 0 or "garment_detail_test:" not in proc.stdout:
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
            print("garment_detail_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("garment_detail_test: trims and wrinkle maps passed")
        return 0
    test_garment_detail()
    print("garment_detail_test: trims and wrinkle maps passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"garment_detail_test FAILED: {exc}", file=sys.stderr)
        raise
