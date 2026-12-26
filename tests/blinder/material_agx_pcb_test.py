#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for PR M4: scaled displacement, AgX contrast alloys/minerals, and pcb_circuit.

    python3 tests/blinder/material_agx_pcb_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_agx_and_pcb() -> None:
    import blinder
    from blinder import (
        alloy_material,
        liquid_material,
        material_graph,
        mineral_material,
        scifi_retro_material,
        tech_material,
    )

    with tempfile.TemporaryDirectory(prefix="blinder_agx_pcb_") as tmp:
        # 1. Scaled-down default DISPLACEMENT_SCALE + displacement_mode="BUMP" opt-out.
        assert material_graph.DISPLACEMENT_SCALE["alloy_material"] <= 0.004
        assert material_graph.DISPLACEMENT_SCALE["liquid_material"] <= 0.005
        assert material_graph.DISPLACEMENT_SCALE["mineral_material"] <= 0.01

        for mod_name, fn, preset in (
            ("alloy_material", alloy_material.create, "cast_iron"),
            ("liquid_material", liquid_material.create, "oil"),
            ("mineral_material", mineral_material.create, "marble"),
        ):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            rep = fn(str(Path(tmp) / f"{mod_name}_bump"), preset=preset, resolution=32, displacement_mode="BUMP")
            mat = blinder.data.materials[rep["material"]]
            assert mat.displacement_method == "BUMP", (mod_name, mat.displacement_method)
            out = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
            assert not out.inputs["Displacement"].is_linked, mod_name

        # 2. AgX-calibrated alloy presets.
        for preset in ("cast_iron", "rose_gold", "blued_steel", "verdigris_copper", "anodized_titanium"):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            rep = alloy_material.create(
                str(Path(tmp) / f"alloy_{preset}"),
                preset=preset,
                resolution=32,
                export=True,
                create_object=True,
            )
            assert rep["ok"] is True, rep
            mat = blinder.data.materials[rep["material"]]
            nodes = {n.bl_idname for n in mat.node_tree.nodes}
            assert "ShaderNodeBsdfMetallic" in nodes, (preset, nodes)
            bsdf = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfMetallic")
            if preset == "cast_iron":
                col = bsdf.inputs["Base Color"].default_value
                assert max(col[0], col[1], col[2]) < 0.25, list(col)
                assert "ShaderNodeTexVoronoi" in nodes
            elif preset == "blued_steel":
                col = bsdf.inputs["Base Color"].default_value
                assert col[2] > col[0] and col[2] > col[1], list(col)
            elif preset == "verdigris_copper":
                assert "ShaderNodeMixShader" in nodes
                assert "ShaderNodeAmbientOcclusion" in nodes
                assert "ShaderNodeBsdfPrincipled" in nodes
            elif preset == "anodized_titanium":
                assert "ShaderNodeLayerWeight" in nodes
                assert bsdf.inputs["Base Color"].is_linked
                assert bsdf.inputs["Edge Tint"].is_linked

        # 3. AgX-calibrated mineral presets + travertine moss crevice mask.
        for preset in ("marble", "basalt", "terrazzo", "travertine"):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            kwargs = {"moss": True} if preset == "travertine" else {}
            rep = mineral_material.create(
                str(Path(tmp) / f"min_{preset}"),
                preset=preset,
                resolution=32,
                export=True,
                create_object=True,
                **kwargs,
            )
            assert rep["ok"] is True, rep
            mat = blinder.data.materials[rep["material"]]
            nodes = {n.bl_idname for n in mat.node_tree.nodes}
            assert "ShaderNodeBsdfPrincipled" in nodes
            if preset == "marble":
                assert "ShaderNodeTexWave" in nodes
                ramp = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeValToRGB")
                dark = ramp.color_ramp.elements[0].color
                light = ramp.color_ramp.elements[-1].color
                assert light[0] - dark[0] > 0.65, (list(dark), list(light))
            elif preset == "basalt":
                assert "ShaderNodeTexVoronoi" in nodes
                ramp = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeValToRGB")
                assert ramp.color_ramp.elements[-1].color[0] < 0.25
            elif preset == "terrazzo":
                assert "ShaderNodeTexVoronoi" in nodes
                assert rep["albedo_span"] > 0.5
            elif preset == "travertine":
                assert "ShaderNodeTexWave" in nodes
                assert "ShaderNodeAmbientOcclusion" in nodes

        # 4. Dedicated pcb_circuit preset with orthogonal Brick traces, via pads, trace_color & emission_strength.
        blinder.ops.wm.read_factory_settings(use_empty=True)
        pcb = tech_material.create(
            str(Path(tmp) / "pcb_circuit"),
            preset="pcb_circuit",
            resolution=32,
            create_object=True,
            export=True,
            trace_color=[0.1, 0.9, 0.95],
            emission_strength=3.5,
        )
        assert pcb["ok"] is True, pcb
        assert pcb["coordinates"] == "UV", pcb
        pcb_mat = blinder.data.materials[pcb["material"]]
        pcb_nodes = {n.bl_idname for n in pcb_mat.node_tree.nodes}
        assert "ShaderNodeTexBrick" in pcb_nodes, pcb_nodes
        assert "ShaderNodeTexVoronoi" in pcb_nodes, pcb_nodes
        coord = next(n for n in pcb_mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexCoord")
        assert coord.outputs["UV"].is_linked
        bsdf = next(n for n in pcb_mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        assert bsdf.inputs["Emission Color"].is_linked
        assert abs(float(bsdf.inputs["Emission Strength"].default_value) - 3.5) < 1e-5

        # 5. Patterned scifi_retro preset defaults to UV on UV-mapped mesh and converts 3D->2D.
        blinder.ops.wm.read_factory_settings(use_empty=True)
        sf = scifi_retro_material.create(
            str(Path(tmp) / "scifi_uv"),
            preset="fiber_optic",
            resolution=32,
            create_object=True,
        )
        assert sf["coordinates"] == "UV", sf
        sf_mat = blinder.data.materials[sf["material"]]
        sf_coord = next(n for n in sf_mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexCoord")
        assert sf_coord.outputs["UV"].is_linked
        for node in sf_mat.node_tree.nodes:
            if node.bl_idname == "ShaderNodeTexWave":
                assert node.bands_direction != "Z"
            if node.bl_idname == "ShaderNodeTexVoronoi":
                assert node.voronoi_dimensions == "2D"

        # Explicit OBJECT override works too.
        sf_obj = scifi_retro_material.create(
            str(Path(tmp) / "scifi_obj"),
            preset="fiber_optic",
            resolution=32,
            create_object=True,
            coordinates="OBJECT",
        )
        assert sf_obj["coordinates"] == "OBJECT", sf_obj


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_agx_pcb_host_")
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
        if proc.returncode != 0 or "material_agx_pcb_test:" not in proc.stdout:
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
            print("material_agx_pcb_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_agx_pcb_test: displacement, AgX alloys/minerals, and pcb_circuit passed")
        return 0
    test_agx_and_pcb()
    print("material_agx_pcb_test: displacement, AgX alloys/minerals, and pcb_circuit passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_agx_pcb_test FAILED: {exc}", file=sys.stderr)
        raise
