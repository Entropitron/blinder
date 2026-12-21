#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Particle bounds, bounce, ribbon continuity, and export.

    python3 tests/blinder/fx_particles_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_particles() -> None:
    import blinder
    from blinder.fx_particles import bake

    blinder.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory(prefix="blinder_fx_particles_") as tmp:
        rain_dir = str(Path(tmp) / "rain")
        rain = bake(rain_dir, preset="rain", count=12, frames=16, fps=24, seed=2, floor=0.0, bounce=0.2)
        assert rain["ok"] is True and rain["kind"] == "particles"
        assert rain["count"] == 12
        assert rain["travel_m"] > 0.05, rain
        assert rain["min_z"] >= -1e-4, rain
        assert rain["bounce_events"] > 0, rain
        span = [rain["bounds"]["max"][i] - rain["bounds"]["min"][i] for i in range(3)]
        assert all(math_finite(v) for v in rain["bounds"]["min"] + rain["bounds"]["max"])
        assert max(span) < 8.0, span
        assert Path(rain["files"]["glb"]).stat().st_size > 64
        assert Path(rain["files"]["usd"]).is_file()

        blinder.ops.wm.read_factory_settings(use_empty=True)
        blinder.create_cube("Block", size=2.0, location=(0.0, 0.0, 0.0), calc_uvs=False)
        hit = bake(
            str(Path(tmp) / "hit"),
            preset="rain",
            count=8,
            frames=12,
            seed=4,
            origin=[0.0, 0.0, 1.4],
            floor=-2.0,
            bounce=0.3,
            collider="Block",
        )
        assert hit["bounce_events"] > 0, hit
        assert hit["min_z"] > 0.9, hit

        blinder.ops.wm.read_factory_settings(use_empty=True)
        ribbon = bake(str(Path(tmp) / "slash"), preset="slash_ribbon", frames=10, samples=8, seed=1)
        info = ribbon["ribbon"]
        assert ribbon["kind"] == "ribbon"
        assert info["samples"] == 8
        assert info["vertices"] == 16
        assert info["faces"] == 7
        assert info["uv_span"] > 0.99
        assert info["uv_monotonic"] is True
        assert info["min_segment_m"] > 1e-4
        assert info["max_segment_m"] < 1.0
        assert info["shape_keys"] == 10
        mesh = blinder.data.objects[ribbon["objects"][0]].data
        assert mesh.uv_layers
        us = [mesh.uv_layers.active.data[loop.index].uv[0] for loop in mesh.loops]
        assert max(us) - min(us) > 0.99
        assert Path(ribbon["files"]["glb"]).stat().st_size > 64
        usd = Path(ribbon["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
        assert "slash_ribbon" in usd

        bolt = bake(str(Path(tmp) / "bolt"), preset="lightning_arc", frames=8, samples=10, seed=5)
        assert bolt["ribbon"]["faces"] == 9
        assert bolt["ribbon"]["uv_monotonic"] is True
        assert Path(bolt["files"]["glb"]).stat().st_size > 64


def math_finite(value: float) -> bool:
    return value == value and abs(value) < 1e6


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_fx_particles_host_")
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
        if proc.returncode != 0 or "fx_particles_test:" not in proc.stdout:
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
            print("fx_particles_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fx_particles_test: bounds, bounce, ribbon continuity, and export passed")
        return 0
    test_particles()
    print("fx_particles_test: bounds, bounce, ribbon continuity, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fx_particles_test FAILED: {exc}", file=sys.stderr)
        raise
