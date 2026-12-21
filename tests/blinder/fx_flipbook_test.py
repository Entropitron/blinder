#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Flipbook grid, coverage, flowmap, and file output.

    python3 tests/blinder/fx_flipbook_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_flipbook() -> None:
    import blinder
    from blinder.fx_flipbook import generate

    blinder.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory(prefix="blinder_fx_flipbook_") as tmp:
        fire = generate(tmp, preset="fire", grid=4, size=32, loop=True, normals=True, flowmap=True, billboard=True)
        burst = generate(tmp, preset="explosion", grid=8, size=16, loop=False, normals=False, flowmap=True, billboard=False)
        assert fire["ok"] is True and burst["ok"] is True
        assert fire["sheet_size"] == [128, 128], fire["sheet_size"]
        assert burst["sheet_size"] == [128, 128], burst["sheet_size"]
        assert fire["frames"] == 16 and burst["frames"] == 64
        assert all(item["alpha_max"] > 0.05 and item["rgb_max"] > 0.05 for item in fire["occupied"])
        assert all(item["alpha_max"] > 0.02 for item in burst["occupied"])
        assert fire["alpha_coverage"] > 0.02
        for key in ("sheet", "normal", "flowmap"):
            assert Path(fire["files"][key]).is_file(), key
            assert Path(fire["files"][key]).stat().st_size > 64
        assert Path(burst["files"]["flowmap"]).is_file()
        assert Path(fire["files"]["billboard"]["glb"]).stat().st_size > 64
        assert Path(fire["files"]["billboard"]["usda"]).is_file()

        image = blinder.data.images.load(fire["files"]["flowmap"])
        pixels = list(image.pixels)
        assert max(pixels) - min(pixels) > 0.01


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_fx_flipbook_host_")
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
        if proc.returncode != 0 or "fx_flipbook_test:" not in proc.stdout:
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
            print("fx_flipbook_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fx_flipbook_test: grid, coverage, flowmap, and files passed")
        return 0
    test_flipbook()
    print("fx_flipbook_test: grid, coverage, flowmap, and files passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fx_flipbook_test FAILED: {exc}", file=sys.stderr)
        raise
