#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""PR 2 checks: BVH mesh masks, upgraded smart_material/material_mix, and multi-layer material_stack.

    python3 tests/blinder/material_stack_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _make_subdivided_box(name: str, scale: tuple[float, float, float]):
    import blinder
    import bmesh

    blinder.create_cube(name, size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    obj = blinder.data.objects[name]
    obj.scale = scale
    blinder.context.view_layer.update()
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return obj


def test_material_stack() -> None:
    import blinder
    import numpy as np
    from blinder.material_mix import create as mix_create
    from blinder.material_search import search
    from blinder.material_stack import catalog, create as stack_create
    from blinder.mesh_masks import bake_vertex_masks_to_uv, compute_vertex_masks

    # 1. BVH mesh masks distinguish thin vs thick geometry and produce valid UV bakes.
    blinder.ops.wm.read_factory_settings(use_empty=True)
    thick = _make_subdivided_box("ThickCube", (1.0, 1.0, 1.0))
    thin = _make_subdivided_box("ThinSlab", (1.0, 1.0, 0.08))
    thick_masks = compute_vertex_masks(thick, seed=1)
    thin_masks = compute_vertex_masks(thin, seed=1)

    for key in ("curvature", "convexity", "concavity", "cavity", "thickness", "up", "height", "flow"):
        assert key in thick_masks, key
        assert 0.0 <= float(thick_masks[key].min()) <= float(thick_masks[key].max()) <= 1.0
    assert float(thin_masks["thickness"].mean()) < float(thick_masks["thickness"].mean()), (
        float(thin_masks["thickness"].mean()),
        float(thick_masks["thickness"].mean()),
    )
    assert thick_masks["bent_normal"].shape == (len(thick.data.vertices), 3)

    uv_maps, coverage = bake_vertex_masks_to_uv(
        thick,
        {"curvature": thick_masks["curvature"], "thickness": thick_masks["thickness"]},
        resolution=64,
        padding=4,
    )
    assert bool(coverage.any())
    assert uv_maps["curvature"].shape == (64, 64)
    assert float(uv_maps["curvature"].max()) > 0.1

    with tempfile.TemporaryDirectory(prefix="blinder_material_stack_") as tmp:
        # 2. Upgraded material_mix supports 'family:preset' layers.
        mixed = mix_create(
            str(Path(tmp) / "mix_preset"),
            preset="rust_over_paint",
            layers=["ceramic:terracotta", "library:rusted_iron"],
            mask="cavities",
            finish="wet",
            resolution=32,
            seed=2,
            bake=True,
            create_object=True,
        )
        assert mixed["ok"] is True, mixed
        assert mixed["layers"] == ["ceramic:terracotta", "library:rusted_iron"]
        assert mixed["albedo_span"] > 0.02

        # 3. All built-in material_stack presets build live multi-layer Cycles graphs and export cleanly.
        presets = [item["name"] for item in catalog()]
        assert len(presets) == 6, presets
        for preset in presets:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = stack_create(
                str(Path(tmp) / preset),
                preset=preset,
                resolution=32,
                seed=3,
                export=(preset == "weathered_painted_metal"),
                create_object=True,
            )
            assert report["ok"] is True, report
            assert report["layer_count"] >= 3, report
            assert report["albedo_span"] > 0.04, report
            assert "ShaderNodeBsdfPrincipled" in report["nodes"]
            assert "ShaderNodeAmbientOcclusion" in report["nodes"]
            assert "ShaderNodeNewGeometry" in report["nodes"]
            assert "ShaderNodeDisplacement" in report["nodes"]
            assert "ShaderNodeTexImage" not in report["nodes"]
            if preset == "weathered_painted_metal":
                for key in ("albedo", "roughness", "metallic", "height", "ao", "normal", "glb", "usd", "usdz"):
                    assert Path(report["files"][key]).is_file(), (preset, key)

        # 4. Custom 4-layer stack on a real 3D mesh with wetness + dust + scratches overlays.
        blinder.ops.wm.read_factory_settings(use_empty=True)
        box = _make_subdivided_box("Chassis", (1.2, 0.8, 0.6))
        dry_report = stack_create(
            str(Path(tmp) / "custom_dry"),
            name=box.name,
            layers=[
                {"material": "steel", "mask": "full"},
                {"material": "ceramic:terracotta", "mask": "curvature", "invert": True, "height_blend": 0.4},
                {"material": {"name": "CustomGrime", "base_color": [0.15, 0.12, 0.09], "roughness": 0.9, "metallic": 0.0}, "mask": "cavity", "opacity": 0.8},
                {"material": "moss", "mask": "up", "opacity": 0.6},
            ],
            overlays={},
            resolution=32,
            seed=9,
            bake=True,
        )
        wet_report = stack_create(
            str(Path(tmp) / "custom_wet"),
            name=box.name,
            layers=[
                {"material": "steel", "mask": "full"},
                {"material": "ceramic:terracotta", "mask": "curvature", "invert": True, "height_blend": 0.4},
                {"material": {"name": "CustomGrime", "base_color": [0.15, 0.12, 0.09], "roughness": 0.9, "metallic": 0.0}, "mask": "cavity", "opacity": 0.8},
                {"material": "moss", "mask": "up", "opacity": 0.6},
            ],
            overlays={"wetness": 0.8, "scratches": 0.35},
            resolution=32,
            seed=9,
            bake=True,
        )
        assert dry_report["layer_count"] == 4 and wet_report["layer_count"] == 4
        assert wet_report["mesh_masks"] is not None
        wet_mat = blinder.data.materials[wet_report["material"]]
        wet_shader = next(n for n in wet_mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        assert float(wet_shader.inputs["Coat Weight"].default_value) > 0.5
        assert abs(float(wet_shader.inputs["Coat IOR"].default_value) - 1.333) < 1e-3

        # Wetness lowers baked roughness vs dry.
        dry_r = blinder.data.images.load(dry_report["files"]["roughness"])
        wet_r = blinder.data.images.load(wet_report["files"]["roughness"])
        dry_arr = np.array(dry_r.pixels[:], dtype=np.float64)[0::4]
        wet_arr = np.array(wet_r.pixels[:], dtype=np.float64)[0::4]
        assert float(wet_arr.mean()) < float(dry_arr.mean()), (float(wet_arr.mean()), float(dry_arr.mean()))

        # 5. Validation guards.
        for bad_kwargs in (
            {"layers": []},
            {"layers": [{"material": "steel"}] * 9},
            {"overlays": {"glitter": 0.5}},
            {"layers": [{"material": "steel", "opacity": 1.5}]},
        ):
            try:
                stack_create(str(Path(tmp) / "bad"), **bad_kwargs)
            except ValueError:
                pass
            else:
                raise AssertionError(f"Expected ValueError for {bad_kwargs}")

        # 6. material_search indexes the stack family.
        hits = search("weathered_painted_metal", limit=10)
        assert any(row["family"] == "stack" for row in hits["results"]), hits


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_stack_host_")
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
        if proc.returncode != 0 or "material_stack_test:" not in proc.stdout:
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
            print("material_stack_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_stack_test: BVH masks, multi-layer stack, overlays, and exports passed")
        return 0
    test_material_stack()
    print("material_stack_test: BVH masks, multi-layer stack, overlays, and exports passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_stack_test FAILED: {exc}", file=sys.stderr)
        raise
