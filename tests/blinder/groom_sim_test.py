#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Groom wind deflection, capsule clearance, and animated export.

    python3 tests/blinder/groom_sim_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_groom_sim() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.groom_sim import bake

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    groom = groom_on_surface("Scalp", count=6, length=0.16, seed=3, points=5, groom_name="ScalpGroom")
    with tempfile.TemporaryDirectory(prefix="blinder_groom_sim_") as tmp:
        # Strand tips on this seed reach x≈0.66. A capsule through that tip
        # starts inside the rest hair, so the solver has to push it back out.
        report = bake(
            groom["groom"],
            tmp,
            frames=10,
            wind=[1.0, 0.0, 0.0],
            wind_strength=2.5,
            motion=0.05,
            capsule_radius=0.08,
            capsule_center=[0.62, -0.19, 0.40],
            capsule_height=0.35,
        )
        assert report["ok"] is True, report
        assert report["strands"] == 6
        assert report["tip_travel_m"] > 0.01, report
        assert report["capsule_clearance_m"] + 1e-5 >= report["capsule_radius_m"], report
        assert report["capsule_clearance_m"] <= report["capsule_radius_m"] + 1e-4, report
        cards = blinder.data.objects[report["cards"]]
        assert cards.data.shape_keys and len(cards.data.shape_keys.key_blocks) == 11
        tip_index = 9
        blinder.context.scene.frame_set(1)
        blinder.context.view_layer.update()
        start = cards.evaluated_get(blinder.context.evaluated_depsgraph_get()).data.vertices[tip_index].co.copy()
        blinder.context.scene.frame_set(6)
        blinder.context.view_layer.update()
        end = cards.evaluated_get(blinder.context.evaluated_depsgraph_get()).data.vertices[tip_index].co.copy()
        assert (end - start).length > 0.01, (start, end)
        assert Path(report["files"]["glb"]).stat().st_size > 64
        usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
        assert "GroomSimCards" in usd or "ScalpGroom" in usd


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_sim_host_")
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
        if proc.returncode != 0 or "groom_sim_test:" not in proc.stdout:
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
            print("groom_sim_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("groom_sim_test: deflection, capsule clearance, and export passed")
        return 0
    test_groom_sim()
    print("groom_sim_test: deflection, capsule clearance, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"groom_sim_test FAILED: {exc}", file=sys.stderr)
        raise
