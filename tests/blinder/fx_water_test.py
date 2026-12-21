#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Water displacement, loop continuity, maps, and export.

    python3 tests/blinder/fx_water_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_water() -> None:
    import blinder
    from blinder.fx_water import generate

    blinder.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory(prefix="blinder_fx_water_") as tmp:
        ocean = generate(str(Path(tmp) / "ocean"), mode="ocean", frames=8, resolution=8, size=2.0)
        assert ocean["ok"] is True
        assert ocean["displacement_m"] > 0.02, ocean
        assert ocean["loop_error_m"] < 1e-6, ocean
        assert ocean["tile_error_m"] < 1e-5, ocean
        assert ocean["foam_span"] > 0.05, ocean
        for key in ("glb", "usd", "usdz", "normal", "foam", "vat"):
            assert ocean["files"][key] and Path(ocean["files"][key]).is_file(), key
            assert Path(ocean["files"][key]).stat().st_size > 32
        image = blinder.data.images.load(ocean["files"]["normal"])
        pixels = list(image.pixels)
        assert max(pixels) - min(pixels) > 0.01

        blinder.ops.wm.read_factory_settings(use_empty=True)
        ripple = generate(str(Path(tmp) / "ripple"), mode="ripple", frames=8, resolution=8, seed=3, impacts=2)
        assert ripple["displacement_m"] > 0.01, ripple
        assert ripple["loop_error_m"] < 1e-6, ripple
        assert Path(ripple["files"]["foam"]).is_file()

        blinder.ops.wm.read_factory_settings(use_empty=True)
        fall = generate(str(Path(tmp) / "fall"), mode="waterfall", frames=8, resolution=8)
        assert fall["displacement_m"] > 0.01, fall
        assert fall["loop_error_m"] < 1e-6, fall
        assert Path(fall["files"]["glb"]).stat().st_size > 64
        assert Path(fall["files"]["usdz"]).is_file()

        pond = generate(str(Path(tmp) / "pond"), mode="pond", frames=6, resolution=6)
        assert pond["displacement_m"] > 0.005, pond
        assert pond["tile_error_m"] < 1e-5, pond


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_fx_water_host_")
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
        if proc.returncode != 0 or "fx_water_test:" not in proc.stdout:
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
            print("fx_water_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fx_water_test: displacement, loop, maps, and export passed")
        return 0
    test_water()
    print("fx_water_test: displacement, loop, maps, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fx_water_test FAILED: {exc}", file=sys.stderr)
        raise
