#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hair-card and fur-shell topology, atlases, and export.

    python3 tests/blinder/groom_cards_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_groom_cards() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.groom_cards import fur_shells, to_cards

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    groom = groom_on_surface("Scalp", count=8, length=0.12, seed=2, points=4, groom_name="ScalpGroom")
    with tempfile.TemporaryDirectory(prefix="blinder_groom_cards_") as tmp:
        cards = to_cards(groom["groom"], str(Path(tmp) / "cards"), width=0.01, lod_levels=1, resolution=32)
        assert cards["ok"] is True, cards
        assert cards["faces"] > 0 and cards["ribbons"] > 0, cards
        mesh = blinder.data.objects[cards["cards"]]
        assert mesh.type == "MESH" and len(mesh.data.polygons) == cards["faces"]
        for key in ("albedo", "alpha", "normal", "depth", "root_to_tip", "flow", "glb", "usd", "usdz"):
            assert cards["files"][key] and Path(cards["files"][key]).is_file(), key
            assert Path(cards["files"][key]).stat().st_size > 32

        shells = fur_shells("Scalp", str(Path(tmp) / "shells"), layers=3, thickness=0.03, resolution=32, seed=1)
        assert shells["ok"] is True, shells
        assert shells["layers"] == 3
        assert shells["faces"] > 0 and shells["vertices"] > 0
        shell = blinder.data.objects[shells["shells"]]
        assert len(shell.data.polygons) == shells["faces"]
        assert shell.data.uv_layers
        for key in ("strand_dot", "alpha", "height", "density", "glb", "usd", "usdz"):
            assert shells["files"][key] and Path(shells["files"][key]).is_file(), key
            assert Path(shells["files"][key]).stat().st_size > 32


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_cards_host_")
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
        if proc.returncode != 0 or "groom_cards_test:" not in proc.stdout:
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
            print("groom_cards_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("groom_cards_test: card and shell topology, atlases, and export passed")
        return 0
    test_groom_cards()
    print("groom_cards_test: card and shell topology, atlases, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"groom_cards_test FAILED: {exc}", file=sys.stderr)
        raise
