#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for PR 4: stochastic hex anti-tiling, photo-to-PBR quilting/FFT,
MaterialX 1.39 OpenPBR Surface serialization, and live-vs-baked parity QA.

    python3 tests/blinder/material_photo_mtlx_qa_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_mat_photo_mtlx_host_")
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
        if proc.returncode != 0 or "material_photo_mtlx_qa_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_photo_mtlx_and_parity() -> None:
    import blinder
    import numpy as np
    from blinder import (
        api,
        material_ball,
        material_from_image,
        material_pack,
        material_search,
        scene_ir,
    )

    with tempfile.TemporaryDirectory(prefix="blinder_mat_photo_mtlx_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)

        # 1. Photo-to-PBR: Retinex de-lighting + Efros-Freeman DP quilting + Frankot-Chellappa FFT
        #    + 3-tap stochastic hex anti-tiling + OpenPBR 1.39 MaterialX + export
        quilt = material_from_image.create(
            os.path.join(tmp, "quilt"),
            preset="brick",
            resolution=48,
            seed=3,
            seamless=True,
            tiling_method="quilt",
            stochastic_tiling=True,
            mtlx_schema="open_pbr_surface",
            export=True,
            create_object=True,
        )
        assert quilt["ok"] is True, quilt
        assert quilt["tiling_method"] == "quilt"
        assert quilt["stochastic_tiling"] is True
        assert quilt["stochastic_info"]["samplers_wrapped"] >= 4, quilt["stochastic_info"]
        assert quilt["delight_lighting_span"] < quilt["source_lighting_span"], quilt
        assert quilt["seam_error"] < 0.08, quilt["seam_error"]
        assert "ShaderNodeGroup" in quilt["nodes"], quilt["nodes"]
        mat = blinder.data.materials[quilt["material"]]
        assert any(
            n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name == "BlinderStochasticHexUV"
            for n in mat.node_tree.nodes
        )
        for key in ("glb", "usd", "usdz", "mtlx"):
            assert Path(quilt["files"][key]).is_file(), (key, quilt["files"])

        # Verify OpenPBR 1.39 XML structure
        mtlx_root = ET.parse(quilt["files"]["mtlx"]).getroot()
        assert mtlx_root.tag == "materialx"
        assert mtlx_root.attrib.get("version") == "1.39", mtlx_root.attrib
        open_pbr = mtlx_root.find("open_pbr_surface")
        assert open_pbr is not None
        op_inputs = {el.attrib["name"] for el in open_pbr.findall("input")}
        for expected in ("base_color", "base_metalness", "specular_roughness", "specular_ior", "geometry_normal"):
            assert expected in op_inputs, (expected, op_inputs)
        assert mtlx_root.find("displacement") is not None

        # 2. material_pack OpenPBR 1.39 with ORM splitting + Principled coat/sheen extraction
        blinder.ops.wm.read_factory_settings(use_empty=True)
        mesh = blinder.data.meshes.new("PackOpenPBR")
        mesh.from_pydata(
            [(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0)],
            [],
            [(0, 1, 2, 3)],
        )
        mesh.update()
        uv = mesh.uv_layers.new(name="UVMap")
        for loop, coord in zip(uv.data, ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))):
            loop.uv = coord
        obj = blinder.data.objects.new("PackOpenPBR", mesh)
        blinder.context.scene.collection.objects.link(obj)
        coat_mat = api.create_pbr_material(
            "CoatedStochastic",
            base_color_image=quilt["files"]["albedo"],
            roughness_image=quilt["files"]["roughness"],
            coat=0.65,
            coat_roughness=0.08,
            sheen=0.35,
            stochastic_tiling=True,
        )
        assert any(
            n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name == "BlinderStochasticHexUV"
            for n in coat_mat.node_tree.nodes
        )

        # Pack with OpenPBR 1.39 on a direct-image coated material
        coat_plain = api.create_pbr_material(
            "CoatedPlain",
            base_color=(0.35, 0.55, 0.72, 1.0),
            roughness=0.28,
            metallic=0.15,
            coat=0.75,
            coat_roughness=0.05,
            sheen=0.40,
        )
        packed = material_pack.pack(
            os.path.join(tmp, "pack_openpbr"),
            material=coat_plain.name,
            name=obj.name,
            resolution=512,
            padding=4,
            mtlx_schema="open_pbr_surface",
            export=False,
        )
        assert packed["ok"] is True and packed["mtlx_schema"] == "open_pbr_surface", packed
        proot = ET.parse(packed["files"]["mtlx"]).getroot()
        assert proot.attrib.get("version") == "1.39"
        psurf = proot.find("open_pbr_surface")
        assert psurf is not None
        p_inputs = {el.attrib["name"] for el in psurf.findall("input")}
        for expected in ("base_color", "base_metalness", "specular_roughness", "coat_weight", "fuzz_weight"):
            assert expected in p_inputs, (expected, p_inputs)
        assert proot.find("separate3") is not None

        # 3. material_search.bake_library with mtlx_schema="open_pbr_surface"
        baked_lib = material_search.bake_library(
            os.path.join(tmp, "lib_openpbr"),
            family="ceramic",
            resolution=16,
            seed=1,
            limit=1,
            mtlx_schema="open_pbr_surface",
        )
        assert baked_lib["count"] == 1 and baked_lib["mtlx_schema"] == "open_pbr_surface"
        lroot = ET.parse(baked_lib["baked"][0]["mtlx"]).getroot()
        assert lroot.attrib.get("version") == "1.39" and lroot.find("open_pbr_surface") is not None

        # 4. Scene IR stochastic_tiling flag on PBR image material
        spec = {
            "schema_version": "1.1",
            "materials": {
                "TiledIR": {
                    "pbr": {
                        "base_color_image": quilt["files"]["albedo"],
                        "roughness": 0.4,
                        "stochastic_tiling": True,
                    }
                }
            },
            "objects": [{"name": "Floor", "kind": "plane", "material": "TiledIR"}],
        }
        blinder.ops.wm.read_factory_settings(use_empty=True)
        scene_ir.compile_scene_ir(spec, clear=True)
        ir_mat = blinder.data.materials["TiledIR"]
        assert any(
            n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name == "BlinderStochasticHexUV"
            for n in ir_mat.node_tree.nodes
        )

        # 5. material_ball live-vs-baked visual parity QA
        blinder.ops.wm.read_factory_settings(use_empty=True)
        qa = material_ball.create(
            os.path.join(tmp, "ball_parity"),
            module="ceramic_material",
            preset="terracotta",
            resolution=32,
            samples=4,
            size=64,
            seed=2,
            mesh="shader_ball",
            parity_qa=True,
        )
        assert qa["ok"] is True, qa
        assert "parity" in qa, qa
        p = qa["parity"]
        assert 0.0 <= p["l1"] < 0.5, p
        assert 0.0 <= p["rmse"] < 0.5, p
        assert -1.0 <= p["ssim"] <= 1.0001 and p["ssim"] > 0.5, p
        assert Path(p["live_still"]).is_file()
        assert Path(p["baked_still"]).is_file()
        assert Path(p["comparison"]).is_file()
        assert Path(qa["files"]["parity_comparison"]).stat().st_size > 100


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("material_photo_mtlx_qa_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_photo_mtlx_qa_test: stochastic tiling, quilting/FFT, OpenPBR 1.39, and parity QA passed")
        return 0
    test_photo_mtlx_and_parity()
    print("material_photo_mtlx_qa_test: stochastic tiling, quilting/FFT, OpenPBR 1.39, and parity QA passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_photo_mtlx_qa_test FAILED: {exc}", file=sys.stderr)
        raise
