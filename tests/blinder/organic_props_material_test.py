#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Organic prop material maps, shader wiring, and export.

    python3 tests/blinder/organic_props_material_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_organic_props_material() -> None:
    import blinder
    from blinder.organic_props_material import create

    expected = {
        "citrus_peel": "Subsurface Weight",
        "fruit_peel": "Subsurface Weight",
        "flower_petal": "Subsurface Weight",
        "mushroom_gills": "Subsurface Weight",
        "lichen": "Subsurface Weight",
        "coral": "Subsurface Weight",
        "sponge": "Subsurface Weight",
        "baked_crust": "Coat Weight",
        "chocolate": "Coat Weight",
        "caramel": "Transmission Weight",
        "marbled_raw": "Subsurface Weight",
        "seared": "Coat Weight",
    }
    with tempfile.TemporaryDirectory(prefix="blinder_organic_props_material_") as tmp:
        for preset, socket in expected.items():
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=32, seed=3, export=True, create_object=True)
            assert report["ok"] is True, report
            assert report["albedo_span"] > 0.04, report
            assert report["roughness_span"] > 0.01, report
            assert "ShaderNodeBsdfPrincipled" in report["nodes"]
            assert "ShaderNodeTexImage" in report["nodes"]
            assert socket in report["inputs"], report
            for key in ("albedo", "roughness", "metallic", "height", "ao", "normal", "glb", "usd", "usdz"):
                assert Path(report["files"][key]).is_file(), (preset, key)
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)
            usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
            assert "Organic_" in usd or preset in usd
        try:
            create(str(Path(tmp) / "bad"), preset="plastic")
        except ValueError:
            pass
        else:
            raise AssertionError("unknown organic preset must fail")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_organic_props_material_host_")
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
        if proc.returncode != 0 or "organic_props_material_test:" not in proc.stdout:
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
            print("organic_props_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("organic_props_material_test: maps, node wiring, and export passed")
        return 0
    test_organic_props_material()
    print("organic_props_material_test: maps, node wiring, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"organic_props_material_test FAILED: {exc}", file=sys.stderr)
        raise
