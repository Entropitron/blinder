#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bio material maps, node wiring, and export.

    python3 tests/blinder/bio_material_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_bio_material() -> None:
    import blinder
    from blinder.bio_material import create

    expected = {
        "skin": "Subsurface Weight",
        "eyes": "Coat Weight",
        "feathers": "Sheen Weight",
        "carapace": "Coat Weight",
        "metallic_flake": "Metallic",
    }
    with tempfile.TemporaryDirectory(prefix="blinder_bio_material_") as tmp:
        for preset, socket in expected.items():
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=32, seed=3, export=True, create_object=True)
            assert report["ok"] is True, report
            assert report["albedo_span"] > 0.05, report
            assert report["roughness_span"] > 0.01, report
            assert "ShaderNodeBsdfPrincipled" in report["nodes"]
            assert "ShaderNodeTexImage" in report["nodes"]
            assert socket in report["inputs"], report
            for key in ("albedo", "roughness", "normal", "glb", "usd"):
                assert Path(report["files"][key]).is_file(), (preset, key)
                assert Path(report["files"][key]).stat().st_size > 32
            usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
            assert "Bio_" in usd or preset in usd


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_bio_material_host_")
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
        if proc.returncode != 0 or "bio_material_test:" not in proc.stdout:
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
            print("bio_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("bio_material_test: maps, node wiring, and export passed")
        return 0
    test_bio_material()
    print("bio_material_test: maps, node wiring, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"bio_material_test FAILED: {exc}", file=sys.stderr)
        raise
