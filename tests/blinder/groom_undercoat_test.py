#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Undercoat bleed onto parted skin.

    python3 tests/blinder/groom_undercoat_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_groom_undercoat() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.groom_undercoat import bake

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    import bmesh

    scalp = blinder.data.objects["Scalp"]
    mesh = bmesh.new()
    mesh.from_mesh(scalp.data)
    bmesh.ops.subdivide_edges(mesh, edges=mesh.edges[:], cuts=1, use_grid_fill=True)
    mesh.to_mesh(scalp.data)
    mesh.free()
    scalp.data.update()
    groom = groom_on_surface("Scalp", count=24, length=0.12, seed=2, points=4, groom_name="UnderGroom")
    with tempfile.TemporaryDirectory(prefix="blinder_groom_undercoat_") as tmp:
        report = bake(
            "Scalp",
            groom["groom"],
            tmp,
            coat=[0.22, 0.10, 0.05],
            skin_color=[0.82, 0.66, 0.55],
            radius=0.28,
            part=0.1,
            resolution=48,
            seed=1,
        )
        assert report["ok"] is True, report
        assert report["density_span"] > 0.4, report
        assert report["covered_luma"] < report["parted_luma"] - 0.05, report
        assert report["covered_roughness"] > report["parted_roughness"] + 0.05, report
        scalp = blinder.data.objects["Scalp"]
        assert scalp.data.materials[0].name == "UndercoatBleed"
        for key in ("albedo", "roughness", "density", "glb", "usd"):
            assert Path(report["files"][key]).stat().st_size > 32, key
        usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
        assert "UndercoatBleed" in usd or "Scalp" in usd


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_undercoat_host_")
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
        if proc.returncode != 0 or "groom_undercoat_test:" not in proc.stdout:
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
            print("groom_undercoat_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("groom_undercoat_test: density bleed, part, and export passed")
        return 0
    test_groom_undercoat()
    print("groom_undercoat_test: density bleed, part, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"groom_undercoat_test FAILED: {exc}", file=sys.stderr)
        raise
