#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for the 5 new procedural material generators (PR 3).

Covers:
1. alloy_material (ShaderNodeBsdfMetallic PHYSICAL_CONDUCTOR + Gabor/Radial finish)
2. architectural_tile_material (Brick/Voronoi bond graphs + grout/bevel/variation params)
3. trim_sheet_material (horizontal UV band metadata + emission + Cycles bands)
4. terrain_material (world-space slope Normal.Z & altitude Position.Z blending)
5. textile_weave_material (yarn interlacing + Sheen Weight + warp/weft color)
6. material_search indexing + Scene IR `"family:preset"` resolution + glTF/USD/USDZ export

    python3 tests/blinder/material_new_generators_test.py /path/to/blinder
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
    tmp = tempfile.mkdtemp(prefix="blinder_mat_new_gen_host_")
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
        if proc.returncode != 0 or "material_new_generators_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_new_generators() -> None:
    import blinder
    from blinder import (
        alloy_material,
        architectural_tile_material,
        material_search,
        scene_ir,
        terrain_material,
        textile_weave_material,
        trim_sheet_material,
    )

    with tempfile.TemporaryDirectory(prefix="blinder_mat_new_gen_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)

        # 1. Alloy material: Metallic BSDF PHYSICAL_CONDUCTOR + Gabor brushed finish
        alloy = alloy_material.create(
            os.path.join(tmp, "alloy"),
            preset="gold_24k",
            finish="brushed",
            anisotropy=0.72,
            resolution=32,
            seed=7,
            export=True,
            create_object=True,
        )
        assert alloy["ok"] is True, alloy
        assert alloy["finish"] == "brushed", alloy
        assert len(alloy["ior"]) == 3 and len(alloy["extinction"]) == 3, alloy
        mat_alloy = blinder.data.materials[alloy["material"]]
        node_types = {n.bl_idname for n in mat_alloy.node_tree.nodes}
        assert "ShaderNodeBsdfMetallic" in node_types, node_types
        metallic = next(n for n in mat_alloy.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfMetallic")
        assert metallic.fresnel_type == "PHYSICAL_CONDUCTOR"
        assert "ShaderNodeTexGabor" in node_types, node_types
        for key in ("glb", "usd", "usdz"):
            assert Path(alloy["files"][key]).is_file(), (key, alloy["files"])

        # Turned alloy should use Radial Tiling
        turned = alloy_material.create(
            os.path.join(tmp, "alloy_turned"),
            preset="stainless_316l",
            finish="turned",
            resolution=16,
            seed=3,
        )
        assert turned["ok"] is True
        mat_turned = blinder.data.materials[turned["material"]]
        assert "ShaderNodeRadialTiling" in {n.bl_idname for n in mat_turned.node_tree.nodes}

        # 2. Architectural tile material: subway + hex mosaic + export
        tile = architectural_tile_material.create(
            os.path.join(tmp, "tile"),
            preset="herringbone_oak",
            grout_width=0.04,
            bevel=0.06,
            tile_variation=0.45,
            resolution=32,
            seed=5,
            export=True,
            create_object=True,
        )
        assert tile["ok"] is True, tile
        assert tile["pattern"] == "herringbone", tile
        mat_tile = blinder.data.materials[tile["material"]]
        tile_nodes = {n.bl_idname for n in mat_tile.node_tree.nodes}
        assert "ShaderNodeTexBrick" in tile_nodes, tile_nodes
        assert Path(tile["files"]["glb"]).is_file()

        hex_tile = architectural_tile_material.create(
            os.path.join(tmp, "hex"),
            preset="hexagon_mosaic",
            resolution=16,
            seed=2,
        )
        assert hex_tile["ok"] is True
        mat_hex = blinder.data.materials[hex_tile["material"]]
        assert "ShaderNodeTexVoronoi" in {n.bl_idname for n in mat_hex.node_tree.nodes}

        # 3. Trim sheet material: exact band layout + emission + export
        trim = trim_sheet_material.create(
            os.path.join(tmp, "trim"),
            preset="scifi_hull",
            resolution=32,
            seed=4,
            export=True,
            create_object=True,
        )
        assert trim["ok"] is True, trim
        assert len(trim["bands"]) >= 4, trim["bands"]
        assert abs(trim["bands"][0]["v_min"] - 0.0) < 1e-6
        assert abs(trim["bands"][-1]["v_max"] - 1.0) < 1e-6
        assert "emission" in trim["files"] and Path(trim["files"]["emission"]).is_file()
        assert Path(trim["files"]["glb"]).is_file()

        # 4. Terrain material: slope Normal.Z + altitude Position.Z world-space graph
        terrain = terrain_material.create(
            os.path.join(tmp, "terrain"),
            preset="alpine_rock_snow",
            slope_threshold=0.65,
            snow_altitude=12.0,
            world_scale=0.25,
            resolution=32,
            seed=9,
            export=True,
            create_object=True,
        )
        assert terrain["ok"] is True, terrain
        mat_terrain = blinder.data.materials[terrain["material"]]
        terrain_nodes = {n.bl_idname for n in mat_terrain.node_tree.nodes}
        assert "ShaderNodeNewGeometry" in terrain_nodes, terrain_nodes
        assert "ShaderNodeSeparateXYZ" in terrain_nodes, terrain_nodes
        assert Path(terrain["files"]["glb"]).is_file()

        # 5. Textile weave material: warp/weft + Sheen Weight + export
        textile = textile_weave_material.create(
            os.path.join(tmp, "textile"),
            preset="denim_twill_2x2",
            warp_color=[0.10, 0.20, 0.36],
            weft_color=[0.84, 0.82, 0.78],
            thread_density=32,
            yarn_twist=0.6,
            resolution=32,
            seed=11,
            export=True,
            create_object=True,
        )
        assert textile["ok"] is True, textile
        assert textile["weave"] == "twill", textile
        mat_textile = blinder.data.materials[textile["material"]]
        bsdf = next(n for n in mat_textile.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        assert float(bsdf.inputs["Sheen Weight"].default_value) > 0.2
        assert Path(textile["files"]["glb"]).is_file()

        # 6. Search index & Scene IR integration for all 5 new families
        records = material_search.index()
        families = {r["family"] for r in records}
        for fam in ("alloy", "tile", "trim", "terrain", "textile"):
            assert fam in families, (fam, sorted(families))

        hit = material_search.search("copper_pure", family="alloy")["results"]
        assert hit and hit[0]["tool"] == "blinder_alloy_material", hit
        hit_tile = material_search.search("zellige_handmade", family="tile")["results"]
        assert hit_tile and hit_tile[0]["tool"] == "blinder_tile_material", hit_tile

        copper_mat = material_search.resolve_preset("alloy:copper_pure", name="CopperMat")
        assert copper_mat.name == "CopperMat"
        assert "ShaderNodeBsdfMetallic" in {n.bl_idname for n in copper_mat.node_tree.nodes}

        spec = {
            "schema_version": "1.1",
            "materials": {
                "gold_ir": {"preset": "alloy:gold_24k", "params": {"seed": 1}},
                "denim_ir": {"preset": "textile:denim_twill_2x2", "params": {"seed": 2}},
            },
            "objects": [
                {"name": "GoldBox", "kind": "cube", "material": "gold_ir"},
                {"name": "DenimBox", "kind": "cube", "location": [2.5, 0.0, 0.0], "material": "denim_ir"},
            ],
        }
        blinder.ops.wm.read_factory_settings(use_empty=True)
        ir_result = scene_ir.compile_scene_ir(spec, clear=True)
        assert isinstance(ir_result, dict), ir_result
        gold_mat = blinder.data.objects["GoldBox"].data.materials[0]
        assert "ShaderNodeBsdfMetallic" in {n.bl_idname for n in gold_mat.node_tree.nodes}


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("material_new_generators_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_new_generators_test: all 5 new procedural generators passed")
        return 0
    test_new_generators()
    print("material_new_generators_test: all 5 new procedural generators passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_new_generators_test FAILED: {exc}", file=sys.stderr)
        raise
