#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shader-ball lookdev renders, references, and export.

    python3 tests/blinder/material_ball_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_material_ball() -> None:
    import blinder
    from blinder.material_ball import create

    with tempfile.TemporaryDirectory(prefix="blinder_material_ball_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        report = create(
            str(Path(tmp) / "ceramic"),
            module="ceramic_material",
            preset="cracked_porcelain",
            resolution=16,
            samples=4,
            size=64,
            seed=3,
            export=True,
        )
        assert report["ok"] is True, report
        assert report["object"] == "ShaderBall", report
        assert report["references"] == ["LookdevChrome", "LookdevMatte"], report
        assert "ShaderNodeBsdfPrincipled" in report["nodes"]
        for key in ("studio", "outdoor", "glb", "usd", "usdz", "albedo", "roughness", "normal"):
            assert Path(report["files"][key]).is_file(), key
            assert Path(report["files"][key]).stat().st_size > 32, key
        for key in ("studio", "outdoor"):
            path = Path(report["files"][key])
            assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
            image = blinder.data.images.load(str(path))
            pixels = list(image.pixels)
            values = pixels[0::4] + pixels[1::4] + pixels[2::4]
            assert max(values) - min(values) > 0.15, (key, max(values), min(values))
        usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
        assert "ShaderBall" in usd or "Ceramic_" in usd

        blinder.ops.wm.read_factory_settings(use_empty=True)
        liquid = create(
            str(Path(tmp) / "liquid"),
            module="liquid_material",
            preset="honey",
            resolution=16,
            samples=4,
            size=64,
            seed=1,
            export=True,
        )
        assert liquid["ok"] is True, liquid
        assert Path(liquid["files"]["studio"]).is_file()
        try:
            create(str(Path(tmp) / "bad"), module="not_a_material")
        except ValueError:
            pass
        else:
            raise AssertionError("unknown lookdev module must fail")
        try:
            create(str(Path(tmp) / "missing"), material="NoSuchMaterial")
        except ValueError:
            pass
        else:
            raise AssertionError("a missing lookdev material must fail")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_ball_host_")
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
        if proc.returncode != 0 or "material_ball_test:" not in proc.stdout:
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
            print("material_ball_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_ball_test: maps, node wiring, and export passed")
        return 0
    test_material_ball()
    print("material_ball_test: maps, node wiring, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_ball_test FAILED: {exc}", file=sys.stderr)
        raise
