#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Atmosphere preset creation, node wiring, and export.

    python3 tests/blinder/fx_atmosphere_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_atmosphere() -> None:
    import blinder
    from blinder.fx_atmosphere import create

    presets = ("god_rays", "fog", "shield", "hologram", "rain", "snow", "sandstorm", "neon_haze")
    with tempfile.TemporaryDirectory(prefix="blinder_fx_atmosphere_") as tmp:
        for preset in presets:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, preview=(preset == "fog"), seed=2)
            assert report["ok"] is True, report
            assert report["objects"], report
            assert report["materials"], report
            assert Path(report["files"]["glb"]).stat().st_size > 64, preset
            assert Path(report["files"]["usd"]).is_file(), preset
            assert Path(report["files"]["usdz"]).is_file(), preset
            material = blinder.data.materials[report["materials"][0]]
            assert material.node_tree and material.node_tree.nodes, preset
            if preset in ("shield", "hologram", "neon_haze"):
                assert "ShaderNodeFresnel" in report["nodes"], report["nodes"]
            if preset in ("god_rays", "fog", "sandstorm", "neon_haze"):
                assert report["world_volume"] is True, report
            if preset == "fog":
                assert report["preview"] and Path(report["preview"]).is_file()
                assert Path(report["preview"]).stat().st_size > 32


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_fx_atmosphere_host_")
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
            timeout=300,
        )
        if proc.returncode != 0 or "fx_atmosphere_test:" not in proc.stdout:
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
            print("fx_atmosphere_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fx_atmosphere_test: presets, node wiring, and export passed")
        return 0
    test_atmosphere()
    print("fx_atmosphere_test: presets, node wiring, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fx_atmosphere_test FAILED: {exc}", file=sys.stderr)
        raise
