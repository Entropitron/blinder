#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""PR 1 foundation checks: periodic signals, preset Cycles graphs, pack auto-bake, Scene IR presets.

    python3 tests/blinder/material_foundation_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _test_periodic_signals() -> None:
    import numpy as np
    from blinder.material_common import (
        height_ao,
        periodic_domain_warp,
        periodic_fbm,
        periodic_gabor,
        periodic_normal_from_height,
        periodic_ridged,
        periodic_voronoi,
        write_png_16,
    )

    fbm = periodic_fbm(64, cells=4, seed=7, octaves=4)
    assert fbm.shape == (64, 64) and 0.0 <= fbm.min() < fbm.max() <= 1.0
    # Toroidal wrap check: border jump is comparable to interior step.
    interior_step = float(np.mean(np.abs(np.diff(fbm, axis=1))))
    wrap_step = float(np.mean(np.abs(fbm[:, -1] - fbm[:, 0])))
    assert wrap_step <= interior_step * 2.5, (wrap_step, interior_step)

    ridged = periodic_ridged(64, cells=4, seed=11)
    assert ridged.shape == (64, 64) and ridged.max() - ridged.min() > 0.2

    warped = periodic_domain_warp(64, cells=4, seed=13)
    assert warped.shape == (64, 64) and warped.max() - warped.min() > 0.2

    f1, f2, edge, cid = periodic_voronoi(64, cells=6, seed=17)
    assert f1.shape == (64, 64) and np.all(f2 >= f1 - 1e-9) and np.all(edge >= 0.0)
    assert cid.max() > cid.min()

    gabor = periodic_gabor(64, freq_u=6, freq_v=20, seed=19)
    assert gabor.shape == (64, 64) and gabor.max() - gabor.min() > 0.5

    # Normalized periodic normal map & height AO.
    normal = periodic_normal_from_height(fbm, strength=3.0)
    assert normal.shape == (64, 64, 4)
    vec = normal[..., :3] * 2.0 - 1.0
    lengths = np.linalg.norm(vec, axis=-1)
    assert np.allclose(lengths, 1.0, atol=0.03), (lengths.min(), lengths.max())
    assert float(normal[..., 2].min()) < 0.99, "sloped height must tilt Z below 1.0"

    ao = height_ao(fbm, radius=3, strength=0.7)
    assert ao.shape == (64, 64) and 0.0 <= ao.min() < ao.max() <= 1.0

    with tempfile.TemporaryDirectory(prefix="blinder_png16_") as tmp:
        ramp = np.linspace(0.0, 1.0, 1024, dtype=np.float64).reshape(16, 64)
        p16 = Path(tmp) / "ramp16.png"
        write_png_16(p16, ramp)
        raw = p16.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        w, h, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
        assert (w, h, bit_depth, color_type) == (64, 16, 16, 0), (w, h, bit_depth, color_type)


def _test_archetypes_and_export() -> None:
    import blinder
    from blinder.ceramic_material import create as ceramic
    from blinder.fabric_material import create as fabric
    from blinder.material_graph import baked_material, select_archetype
    from blinder.material_pack import pack
    from blinder.thermal_material import create as thermal

    assert select_archetype("kintsugi", family="ceramic") == "cracks_veins"
    assert select_archetype("weathered_brick", family="library") == "masonry_tile"
    assert select_archetype("lathe_turned", family="machined") == "anisotropic_machined"
    assert select_archetype("denim_twill", family="fabric") == "woven_cloth"
    assert select_archetype("clear_glass", family="optical") == "smooth_optical"

    with tempfile.TemporaryDirectory(prefix="blinder_foundation_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        # 1. Kintsugi: Voronoi DISTANCE_TO_EDGE + procedural metallic crack mask.
        kin = ceramic(str(Path(tmp) / "kintsugi"), preset="kintsugi", resolution=32, seed=4, create_object=True)
        kin_mat = blinder.data.materials[kin["material"]]
        kin_shader = next(n for n in kin_mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        assert kin_shader.inputs["Metallic"].is_linked, "kintsugi must drive Metallic procedurally along cracks"
        assert any(
            n.bl_idname == "ShaderNodeTexVoronoi" and n.feature == "DISTANCE_TO_EDGE"
            for n in kin_mat.node_tree.nodes
        )

        # 2. Lava: procedural Blackbody emission in live Cycles graph + baked export carries Emission & AO.
        lava = thermal(str(Path(tmp) / "lava"), preset="lava", resolution=32, seed=5, bake=True, create_object=True)
        lava_mat = blinder.data.materials[lava["material"]]
        lava_nodes = {n.bl_idname for n in lava_mat.node_tree.nodes}
        assert "ShaderNodeBlackbody" in lava_nodes, sorted(lava_nodes)
        lava_shader = next(n for n in lava_mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        assert lava_shader.inputs["Emission Color"].is_linked

        baked = baked_material("Lava_Export_Check", lava["files"], lava_mat)
        baked_shader = next(n for n in baked.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        assert baked_shader.inputs["Emission Color"].is_linked, "baked_material must wire emission map"
        assert any(
            n.bl_idname == "ShaderNodeGroup" and n.name == "glTF Material Output"
            and n.inputs["Occlusion"].is_linked
            for n in baked.node_tree.nodes
        ), "baked_material must wire AO to glTF Material Output"

        # 3. Fabric denim_twill uses Wave + Gabor.
        den = fabric(str(Path(tmp) / "denim"), preset="denim_twill", resolution=32, seed=2)
        den_nodes = {n.bl_idname for n in blinder.data.materials[den["material"]].node_tree.nodes}
        assert "ShaderNodeTexWave" in den_nodes and "ShaderNodeTexGabor" in den_nodes, sorted(den_nodes)

        # 4. material_pack auto-bakes live procedural Cycles material cleanly.
        packed = pack(
            str(Path(tmp) / "pack_proc"),
            material=kin["material"],
            name=kin["object"],
            resolution=512,
            padding=4,
            export=False,
        )
        assert packed["ok"] is True and packed["baked_procedural"] is True, packed
        for key in ("base_color", "orm", "mtlx", "normal"):
            assert Path(packed["files"][key]).is_file(), (key, packed["files"])


def _test_scene_ir_specialized_presets() -> None:
    import blinder
    from blinder.scene_ir import compile_scene_ir

    spec = {
        "schema_version": "1.1",
        "materials": {
            "KintsugiBowl": {"preset": "ceramic:kintsugi", "params": {"seed": 7}},
            "BrickWall": {"preset": "weathered_brick", "params": {"seed": 3}},
            "AnisoFilm": {
                "pbr": {
                    "base_color": [0.75, 0.78, 0.82],
                    "metallic": 1.0,
                    "roughness": 0.25,
                    "anisotropic": 0.7,
                    "thin_film_thickness": 420.0,
                    "thin_film_ior": 1.45,
                }
            },
        },
        "objects": [
            {"name": "Bowl", "kind": "uv_sphere", "material": "KintsugiBowl"},
            {"name": "Wall", "kind": "cube", "location": [2.5, 0.0, 0.0], "material": "BrickWall"},
            {"name": "Plate", "kind": "plane", "location": [-2.5, 0.0, 0.0], "material": "AnisoFilm"},
        ],
    }
    blinder.ops.wm.read_factory_settings(use_empty=True)
    result = compile_scene_ir(spec, clear=True)
    assert isinstance(result, dict), result
    assert "KintsugiBowl" in blinder.data.materials
    assert "BrickWall" in blinder.data.materials
    assert "AnisoFilm" in blinder.data.materials

    brick_nodes = {n.bl_idname for n in blinder.data.materials["BrickWall"].node_tree.nodes}
    assert "ShaderNodeTexBrick" in brick_nodes, sorted(brick_nodes)
    aniso_shader = next(
        n for n in blinder.data.materials["AnisoFilm"].node_tree.nodes
        if n.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    assert abs(float(aniso_shader.inputs["Anisotropic"].default_value) - 0.7) < 1e-4
    assert abs(float(aniso_shader.inputs["Thin Film Thickness"].default_value) - 420.0) < 1e-2


def test_material_foundation() -> None:
    _test_periodic_signals()
    _test_archetypes_and_export()
    _test_scene_ir_specialized_presets()


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_foundation_host_")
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
        if proc.returncode != 0 or "material_foundation_test:" not in proc.stdout:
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
            print("material_foundation_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_foundation_test: periodic signals, Cycles archetypes, pack bake, and Scene IR passed")
        return 0
    test_material_foundation()
    print("material_foundation_test: periodic signals, Cycles archetypes, pack bake, and Scene IR passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_foundation_test FAILED: {exc}", file=sys.stderr)
        raise
