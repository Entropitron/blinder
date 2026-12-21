#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Rips, scorch holes, wet cling, and looping wind.

    python3 tests/blinder/cloth_fx_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_cloth_fx() -> None:
    import blinder
    from blinder.cloth_fx import apply

    with tempfile.TemporaryDirectory(prefix="blinder_cloth_fx_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        report = apply(tmp, effect="all", frames=8, resolution=32, seed=4)
        assert report["ok"] is True, report
        assert report["effects"] == ["rip", "scorch", "wet", "wind"]
        assert report["rip_holes"] > 0.01, report
        assert report["fray_span"] > 0.3, report
        assert report["scorch_holes"] > 0.005, report
        assert report["wet_luma"] < report["dry_luma"] - 0.1, report
        assert report["wet_roughness"] < report["dry_roughness"] - 0.2, report
        assert report["wet_drop"] > report["dry_drop"] + 0.01, report
        assert report["wind_travel"] > 0.01, report
        assert report["loop_error"] < 1e-6, report
        cloth = blinder.data.objects[report["object"]]
        assert cloth.data.shape_keys is not None
        assert len(cloth.data.shape_keys.key_blocks) == 8
        for key in ("rip", "scorch", "wet", "wet_rough", "glb", "usd"):
            assert Path(report["files"][key]).stat().st_size > 32, key


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_cloth_fx_host_")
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
        if proc.returncode != 0 or "cloth_fx_test:" not in proc.stdout:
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
            print("cloth_fx_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("cloth_fx_test: rip, scorch, wet cling, and looping wind passed")
        return 0
    test_cloth_fx()
    print("cloth_fx_test: rip, scorch, wet cling, and looping wind passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"cloth_fx_test FAILED: {exc}", file=sys.stderr)
        raise
