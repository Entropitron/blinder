#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Assemble a character without requiring GNM weights.

    python3 tests/blinder/assemble_character_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_assemble() -> None:
    import blinder
    from blinder.assemble_character import assemble_character
    from blinder.gnm.arkit import map_arkit

    blinder.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory(prefix="blinder_assemble_") as tmp:
        report = assemble_character(tmp, name="Hero", groom=True, cards=False, merge_armatures=False)
        assert report["ok"] is True, report
        assert report["weights_required"] is False
        assert blinder.data.objects.get(report["face"]) is not None
        assert blinder.data.objects.get(report["body"]) is not None
        assert blinder.data.objects.get(report["body_rig"]) is not None
        assert report["merged"] is False
        assert Path(report["manifest"]).is_file()
        mapped = map_arkit(["jaw_drop", "eyes_closed_l", "tongue_out"])
        assert mapped["mapped"]["jawOpen"] == "jaw_drop"
        assert "mouthSmileLeft" in mapped["unmapped"]

        blinder.ops.wm.read_factory_settings(use_empty=True)
        merged = assemble_character(tmp, name="Merged", merge_armatures=True, groom=False)
        assert merged["ok"] is True and merged["merged"] is True, merged
        assert merged["face_armature"] == merged["body_rig"]


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_assemble_host_")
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
        if proc.returncode != 0 or "assemble_character_test:" not in proc.stdout:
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
            print("assemble_character_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("assemble_character_test: stand-in assemble without weights passed")
        return 0
    test_assemble()
    print("assemble_character_test: stand-in assemble without weights passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"assemble_character_test FAILED: {exc}", file=sys.stderr)
        raise
