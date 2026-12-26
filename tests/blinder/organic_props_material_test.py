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
        "wood_charred": "Coat Weight",
    }
    with tempfile.TemporaryDirectory(prefix="blinder_organic_props_material_") as tmp:
        for preset, socket in expected.items():
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=32, seed=3, export=True, create_object=True)
            assert report["ok"] is True, report
            assert report["displacement_mode"] == "BUMP", report
            mat = blinder.data.materials[report["material"]]
            assert mat.displacement_method == "BUMP", (preset, mat.displacement_method)
            out_node = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
            assert not out_node.inputs["Displacement"].is_linked, preset
            assert report["albedo_span"] > 0.04, report
            assert report["roughness_span"] > 0.01, report
            assert "ShaderNodeBsdfPrincipled" in report["nodes"]
            assert "ShaderNodeTexNoise" in report["nodes"]
            assert socket in report["inputs"], report
            if preset == "wood_charred":
                assert "ShaderNodeTexVoronoi" in report["nodes"]
                assert "ShaderNodeTexWave" in report["nodes"]
                assert "ShaderNodeBump" in report["nodes"]
                ramps = [n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeValToRGB"]
                bsdf = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
                base_ramp = bsdf.inputs["Base Color"].links[0].from_node
                assert base_ramp in ramps
                dark = base_ramp.color_ramp.elements[0].color
                warm = base_ramp.color_ramp.elements[-1].color
                # Dark alligator-charred obsidian to warm burnt sienna, never pale beige.
                assert max(dark[0], dark[1], dark[2]) < 0.05, list(dark)
                assert warm[0] < 0.2 and warm[0] > warm[1] > warm[2], list(warm)
            for key in ("albedo", "roughness", "metallic", "height", "ao", "normal", "glb", "usd", "usdz"):
                assert Path(report["files"][key]).is_file(), (preset, key)
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)
            usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
            assert "Organic_" in usd or preset in usd

        # Opt-in geometric displacement with scaled-down default.
        blinder.ops.wm.read_factory_settings(use_empty=True)
        opt_disp = create(
            str(Path(tmp) / "opt_disp"),
            preset="wood_charred",
            resolution=32,
            displacement_mode="BOTH",
        )
        assert opt_disp["displacement_mode"] == "BOTH", opt_disp
        opt_mat = blinder.data.materials[opt_disp["material"]]
        assert opt_mat.displacement_method == "BOTH"
        disp_node = next(n for n in opt_mat.node_tree.nodes if n.bl_idname == "ShaderNodeDisplacement")
        assert 0.0 < float(disp_node.inputs["Scale"].default_value) <= 0.01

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
