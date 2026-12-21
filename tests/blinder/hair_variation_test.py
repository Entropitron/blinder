#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hair jitter, root-to-tip bleach, gray, root AO, and wetness.

    python3 tests/blinder/hair_variation_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_hair_variation() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.hair_variation import apply

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    groom = groom_on_surface("Scalp", count=12, length=0.18, seed=4, points=6, groom_name="VaryGroom")
    with tempfile.TemporaryDirectory(prefix="blinder_hair_variation_") as tmp:
        dry = apply(
            groom["groom"],
            str(Path(tmp) / "dry"),
            melanin=0.55,
            jitter=0.18,
            bleach=0.45,
            gray=0.35,
            wetness=0.0,
            seed=5,
            resolution=32,
        )
        wet = apply(
            groom["groom"],
            str(Path(tmp) / "wet"),
            melanin=0.55,
            jitter=0.18,
            bleach=0.45,
            gray=0.35,
            wetness=1.0,
            seed=5,
            resolution=32,
        )
        assert dry["ok"] is True and wet["ok"] is True
        assert dry["strands"] == 12
        assert dry["melanin_std"] > 0.02, dry
        assert dry["tip_luma"] > dry["root_luma"], dry
        assert dry["root_ao"] < dry["tip_ao"], dry
        assert 0.0 < dry["gray_fraction"] < 1.0, dry
        assert wet["albedo_mean"] < dry["albedo_mean"] * 0.8, (dry, wet)
        assert wet["roughness"] < dry["roughness"], (dry, wet)
        assert wet["coat"] > dry["coat"], (dry, wet)
        assert wet["anisotropy"] > dry["anisotropy"], (dry, wet)
        curves = blinder.data.objects[groom["groom"]].data
        for attr in ("hair_albedo", "hair_melanin", "hair_ao", "hair_roughness"):
            assert attr in curves.attributes, attr
        hair = blinder.data.objects[groom["groom"]].data.materials[0]
        assert any(node.bl_idname == "ShaderNodeBsdfHairPrincipled" for node in hair.node_tree.nodes)
        assert any(node.attribute_name == "hair_melanin" for node in hair.node_tree.nodes if node.bl_idname == "ShaderNodeAttribute")
        for key in ("albedo", "roughness", "ao", "glb", "usd"):
            assert Path(wet["files"][key]).stat().st_size > 32, key
        usd = Path(wet["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
        assert "HairVariation" in usd or "VaryGroom" in usd


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_hair_variation_host_")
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
        if proc.returncode != 0 or "hair_variation_test:" not in proc.stdout:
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
            print("hair_variation_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("hair_variation_test: jitter, bleach, gray, AO, and wetness passed")
        return 0
    test_hair_variation()
    print("hair_variation_test: jitter, bleach, gray, AO, and wetness passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"hair_variation_test FAILED: {exc}", file=sys.stderr)
        raise
