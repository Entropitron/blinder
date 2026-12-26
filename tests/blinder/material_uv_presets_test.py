#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for UV coordinates default, 3D->2D conversion, and BUMP-default displacement.

    python3 tests/blinder/material_uv_presets_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_uv_presets_host_")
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
        if proc.returncode != 0 or "material_uv_presets_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _make_mesh(name: str, *, with_uv: bool):
    import blinder

    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [],
        [(0, 1, 2, 3)],
    )
    if with_uv:
        mesh.uv_layers.new(name="UVMap")
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _coord_source(material) -> str:
    for node in material.node_tree.nodes:
        if node.bl_idname == "ShaderNodeTexCoord":
            if node.outputs["UV"].is_linked:
                return "UV"
            if node.outputs["Object"].is_linked:
                return "OBJECT"
    return ""


def _disp_linked(material) -> bool:
    for node in material.node_tree.nodes:
        if node.bl_idname == "ShaderNodeOutputMaterial":
            return bool(node.inputs["Displacement"].is_linked)
    return False


def _disp_scale(material) -> float:
    for node in material.node_tree.nodes:
        if node.bl_idname == "ShaderNodeDisplacement":
            return float(node.inputs["Scale"].default_value)
    return 0.0


def test_uv_presets_and_displacement() -> None:
    import blinder
    from blinder import (
        architectural_tile_material,
        creature_material,
        textile_weave_material,
    )

    with tempfile.TemporaryDirectory(prefix="blinder_uv_presets_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        uv_obj = _make_mesh("WithUV", with_uv=True)
        no_uv_obj = _make_mesh("NoUV", with_uv=False)

        # 1. Textile weave: UV default on UV mesh, OBJECT on UV-less mesh, explicit override
        r_tex_uv = textile_weave_material.create(
            os.path.join(tmp, "tex_uv"),
            preset="denim_twill_2x2",
            name=uv_obj.name,
            resolution=16,
        )
        assert r_tex_uv["coordinates"] == "UV", r_tex_uv
        assert _coord_source(blinder.data.materials[r_tex_uv["material"]]) == "UV"

        r_tex_nouv = textile_weave_material.create(
            os.path.join(tmp, "tex_nouv"),
            preset="linen_plain",
            name=no_uv_obj.name,
            resolution=16,
        )
        assert r_tex_nouv["coordinates"] == "OBJECT", r_tex_nouv
        assert _coord_source(blinder.data.materials[r_tex_nouv["material"]]) == "OBJECT"

        r_tex_explicit = textile_weave_material.create(
            os.path.join(tmp, "tex_explicit"),
            preset="tweed_herringbone",
            name=uv_obj.name,
            coordinates="OBJECT",
            resolution=16,
        )
        assert r_tex_explicit["coordinates"] == "OBJECT", r_tex_explicit
        assert _coord_source(blinder.data.materials[r_tex_explicit["material"]]) == "OBJECT"

        # 2. Architectural tile: UV default + 2D hex Voronoi Randomness=0.55 + BUMP default displacement
        r_hex_uv = architectural_tile_material.create(
            os.path.join(tmp, "hex_uv"),
            preset="hexagon_mosaic",
            name=uv_obj.name,
            resolution=16,
        )
        assert r_hex_uv["coordinates"] == "UV", r_hex_uv
        assert r_hex_uv["displacement_mode"] == "BUMP", r_hex_uv
        mat_hex = blinder.data.materials[r_hex_uv["material"]]
        assert _coord_source(mat_hex) == "UV"
        assert not _disp_linked(mat_hex), "tile default should be BUMP-only (unlinked Displacement)"
        vors = [n for n in mat_hex.node_tree.nodes if n.bl_idname == "ShaderNodeTexVoronoi"]
        assert vors, "hexagon_mosaic must use Voronoi"
        assert vors[0].voronoi_dimensions == "2D", vors[0].voronoi_dimensions
        assert float(vors[0].inputs["Randomness"].default_value) >= 0.4, (
            "2D hex Voronoi needs Randomness >= 0.4 to avoid square waffle collapse"
        )

        # Explicit OBJECT on hex mosaic keeps 3D Voronoi
        r_hex_obj = architectural_tile_material.create(
            os.path.join(tmp, "hex_obj"),
            preset="hexagon_mosaic",
            name=uv_obj.name,
            coordinates="OBJECT",
            resolution=16,
        )
        mat_hex_obj = blinder.data.materials[r_hex_obj["material"]]
        vors_obj = [n for n in mat_hex_obj.node_tree.nodes if n.bl_idname == "ShaderNodeTexVoronoi"]
        assert vors_obj[0].voronoi_dimensions == "3D"

        # Opt-in displacement_mode="BOTH" uses scaled-down default displacement_scale (<= 0.01)
        r_tile_both = architectural_tile_material.create(
            os.path.join(tmp, "tile_both"),
            preset="subway_running",
            name=uv_obj.name,
            displacement_mode="BOTH",
            resolution=16,
        )
        assert r_tile_both["displacement_mode"] == "BOTH", r_tile_both
        mat_tile_both = blinder.data.materials[r_tile_both["material"]]
        assert _disp_linked(mat_tile_both)
        assert 0.0 < _disp_scale(mat_tile_both) <= 0.01, _disp_scale(mat_tile_both)

        # 3. Creature material: patterned presets default UV + 3D->2D conversion; solid presets stay OBJECT
        r_scales = creature_material.create(
            os.path.join(tmp, "scales"),
            preset="reptile_scales",
            name=uv_obj.name,
            resolution=16,
        )
        assert r_scales["coordinates"] == "UV", r_scales
        assert r_scales["displacement_mode"] == "BUMP", r_scales
        mat_scales = blinder.data.materials[r_scales["material"]]
        assert _coord_source(mat_scales) == "UV"
        assert not _disp_linked(mat_scales)
        for node in mat_scales.node_tree.nodes:
            if node.bl_idname == "ShaderNodeTexWave":
                assert node.bands_direction != "Z", node.bands_direction
            if node.bl_idname == "ShaderNodeTexVoronoi":
                assert node.voronoi_dimensions == "2D", node.voronoi_dimensions

        r_feathers = creature_material.create(
            os.path.join(tmp, "feathers"),
            preset="feathers",
            name=uv_obj.name,
            resolution=16,
        )
        assert r_feathers["coordinates"] == "UV", r_feathers
        mat_feathers = blinder.data.materials[r_feathers["material"]]
        for node in mat_feathers.node_tree.nodes:
            if node.bl_idname == "ShaderNodeTexWave":
                assert node.bands_direction != "Z", node.bands_direction

        # Solid/volumetric creature presets keep OBJECT default even on UV mesh
        r_bone = creature_material.create(
            os.path.join(tmp, "bone"),
            preset="bone",
            name=uv_obj.name,
            resolution=16,
        )
        assert r_bone["coordinates"] == "OBJECT", r_bone
        assert _coord_source(blinder.data.materials[r_bone["material"]]) == "OBJECT"

        # Opt-in displacement_mode="DISPLACEMENT" on creature material
        r_creature_disp = creature_material.create(
            os.path.join(tmp, "creature_disp"),
            preset="dragon_scales",
            name=uv_obj.name,
            displacement_mode="DISPLACEMENT",
            resolution=16,
        )
        assert r_creature_disp["displacement_mode"] == "DISPLACEMENT", r_creature_disp
        mat_cd = blinder.data.materials[r_creature_disp["material"]]
        assert _disp_linked(mat_cd)
        assert 0.0 < _disp_scale(mat_cd) <= 0.01, _disp_scale(mat_cd)

        # 4. Validation errors
        for bad_call in (
            lambda: textile_weave_material.create(tmp, preset="linen_plain", coordinates="TRIPLANAR", resolution=16),
            lambda: architectural_tile_material.create(tmp, preset="subway_running", coordinates="WORLD", resolution=16),
            lambda: architectural_tile_material.create(tmp, preset="subway_running", displacement_mode="INVALID", resolution=16),
            lambda: creature_material.create(tmp, preset="reptile_scales", coordinates="GENERATED", resolution=16),
            lambda: creature_material.create(tmp, preset="reptile_scales", displacement_mode="NONE", resolution=16),
        ):
            try:
                bad_call()
            except ValueError:
                pass
            else:
                raise AssertionError("invalid coordinates/displacement_mode must raise ValueError")


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("material_uv_presets_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    test_uv_presets_and_displacement()
    print("material_uv_presets_test: UV defaults, 3D->2D conversion, and BUMP-default displacement passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_uv_presets_test FAILED: {exc}", file=sys.stderr)
        raise
