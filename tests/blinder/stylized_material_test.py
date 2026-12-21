#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Analytic Cycles NPR graphs, ink hull, and stylized presets.

    python3 tests/blinder/stylized_material_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

_PRESETS = (
    "toon_ramp",
    "gouache",
    "halftone",
    "ink_outline",
    "dither",
    "ligne_claire",
    "ben_day_comic",
    "ukiyo_e",
    "impasto_oil",
    "noir_chiaroscuro",
    "cel_anime",
    "copperplate_crosshatch",
    "sumi_e",
)
_WINDOW = {"halftone", "dither", "ben_day_comic", "copperplate_crosshatch"}


def test_stylized_material() -> None:
    import blinder
    from blinder.stylized_material import create, outline_hull

    with tempfile.TemporaryDirectory(prefix="blinder_stylized_material_") as tmp:
        for preset in _PRESETS:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=32, seed=3, export=True, create_object=True)
            assert report["ok"] is True, report
            material = blinder.data.materials[report["material"]]
            nodes = {node.bl_idname for node in material.node_tree.nodes}
            for needed in (
                "ShaderNodeBsdfPrincipled",
                "ShaderNodeNewGeometry",
                "ShaderNodeAmbientOcclusion",
                "ShaderNodeLayerWeight",
                "ShaderNodeVectorMath",
            ):
                assert needed in nodes, (preset, needed, sorted(nodes))
            assert "ShaderNodeTexImage" not in nodes, (preset, sorted(nodes))
            dot = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeVectorMath")
            assert dot.operation == "DOT_PRODUCT", preset
            geometry = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeNewGeometry")
            assert geometry.outputs["Normal"].is_linked, preset
            if preset in _WINDOW:
                coord = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeTexCoord")
                assert coord.outputs["Window"].is_linked, preset
            if preset == "toon_ramp":
                assert 2 <= report["bands"] <= 4, report
                assert report["albedo_span"] > 0.2, report
            if preset == "gouache":
                assert report["albedo_span"] > 0.05, report
            if preset == "halftone":
                assert report["bands"] == 2, report
                assert report["albedo_span"] > 0.2, report
            if preset == "dither":
                assert report["binary"] is True, report
            if preset == "ink_outline":
                source = blinder.data.objects[report["object"]]
                outline = blinder.data.objects[report["outline"]]
                assert outline.dimensions.x > source.dimensions.x
                assert outline.dimensions.y > source.dimensions.y
                ink = outline.data.materials[0]
                ink_nodes = {node.bl_idname for node in ink.node_tree.nodes}
                assert "ShaderNodeNewGeometry" in ink_nodes, sorted(ink_nodes)
                assert "ShaderNodeBsdfTransparent" in ink_nodes, sorted(ink_nodes)
                assert "ShaderNodeMixShader" in ink_nodes, sorted(ink_nodes)
                geometry = next(node for node in ink.node_tree.nodes if node.bl_idname == "ShaderNodeNewGeometry")
                assert geometry.outputs["Backfacing"].is_linked
                mix = next(node for node in ink.node_tree.nodes if node.bl_idname == "ShaderNodeMixShader")
                assert mix.inputs["Fac"].is_linked
                transparent = next(node for node in ink.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfTransparent")
                assert transparent.outputs["BSDF"].is_linked
                helper = outline_hull(source, scale=1.08)
                helper_nodes = {node.bl_idname for node in helper.data.materials[0].node_tree.nodes}
                assert "ShaderNodeBsdfTransparent" in helper_nodes
                assert helper.dimensions.x > source.dimensions.x
            for key in ("albedo", "glb", "usd", "usdz"):
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)
        try:
            create(str(Path(tmp) / "bad"), preset="watercolor")
        except ValueError:
            pass
        else:
            raise AssertionError("unknown stylized preset must fail")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_stylized_material_host_")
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
        if proc.returncode != 0 or "stylized_material_test:" not in proc.stdout:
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
            print("stylized_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("stylized_material_test: analytic NPR graphs, ink hull, and presets passed")
        return 0
    test_stylized_material()
    print("stylized_material_test: analytic NPR graphs, ink hull, and presets passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"stylized_material_test FAILED: {exc}", file=sys.stderr)
        raise
