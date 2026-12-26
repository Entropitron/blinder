#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural Cycles graphs, high-res optional bake, and geometry-driven wear.

    python3 tests/blinder/material_procedural_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

_PROCEDURAL = (
    "ShaderNodeTexNoise",
    "ShaderNodeTexVoronoi",
    "ShaderNodeTexWave",
    "ShaderNodeTexBrick",
    "ShaderNodeAmbientOcclusion",
)


def test_material_procedural() -> None:
    import blinder
    from blinder.ceramic_material import create as ceramic
    from blinder.env_aging_material import create as env_aging
    from blinder.finish_material import create as finish
    from blinder.material_graph import PROCEDURAL_NODES, check_bake_resolution
    from blinder.material_mix import create as mix

    assert tuple(PROCEDURAL_NODES) == _PROCEDURAL
    check_bake_resolution(4096)
    try:
        check_bake_resolution(4097)
    except ValueError:
        pass
    else:
        raise AssertionError("resolution 4097 must fail")

    with tempfile.TemporaryDirectory(prefix="blinder_material_procedural_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        quiet = Path(tmp) / "quiet"
        live = ceramic(str(quiet), preset="terracotta", resolution=32, seed=2)
        assert live["ok"] is True, live
        assert "albedo" not in live["files"], live["files"]
        assert not list(quiet.glob("*.png"))
        material = blinder.data.materials[live["material"]]
        nodes = {node.bl_idname for node in material.node_tree.nodes}
        assert "ShaderNodeTexNoise" in nodes, sorted(nodes)
        assert "ShaderNodeTexVoronoi" in nodes, sorted(nodes)
        assert "ShaderNodeAmbientOcclusion" in nodes, sorted(nodes)
        assert "ShaderNodeTexBrick" not in nodes, f"terracotta should not inject brick nodes: {sorted(nodes)}"
        assert "ShaderNodeTexImage" not in nodes, sorted(nodes)

        from blinder.material_library import create as library
        from blinder.machined_material import create as machined
        brick_live = library(str(Path(tmp) / "brick"), preset="weathered_brick", resolution=32, seed=2)
        brick_nodes = {node.bl_idname for node in blinder.data.materials[brick_live["material"]].node_tree.nodes}
        assert "ShaderNodeTexBrick" in brick_nodes, sorted(brick_nodes)
        assert "ShaderNodeTexImage" not in brick_nodes, sorted(brick_nodes)

        lathe_live = machined(str(Path(tmp) / "lathe"), preset="lathe_turned", resolution=32, seed=2)
        lathe_nodes = {node.bl_idname for node in blinder.data.materials[lathe_live["material"]].node_tree.nodes}
        assert "ShaderNodeRadialTiling" in lathe_nodes, sorted(lathe_nodes)
        assert "ShaderNodeTexGabor" in lathe_nodes, sorted(lathe_nodes)
        assert "ShaderNodeTexImage" not in lathe_nodes, sorted(lathe_nodes)

        baked = ceramic(str(Path(tmp) / "baked"), preset="terracotta", resolution=512, seed=2, bake=True)
        assert baked["ok"] is True, baked
        albedo = Path(baked["files"]["albedo"])
        assert albedo.is_file() and albedo.stat().st_size > 32
        image = blinder.data.images.load(str(albedo))
        assert tuple(image.size) == (512, 512), tuple(image.size)
        live_baked = blinder.data.materials[baked["material"]]
        live_nodes = {node.bl_idname for node in live_baked.node_tree.nodes}
        assert "ShaderNodeTexNoise" in live_nodes
        assert "ShaderNodeTexImage" not in live_nodes

        try:
            ceramic(str(Path(tmp) / "too_big"), preset="terracotta", resolution=4097, seed=1)
        except ValueError:
            pass
        else:
            raise AssertionError("ceramic resolution 4097 must fail")

        wear_cases = (
            ("env", lambda path: env_aging(path, preset="tide_marks", resolution=16, seed=3)),
            ("rust", lambda path: mix(path, preset="rust_over_paint", resolution=16, seed=3)),
            ("dirt", lambda path: mix(path, preset="dirt_in_cavities", resolution=16, seed=3)),
            ("edges", lambda path: mix(path, preset="worn_edges", resolution=16, seed=3)),
            ("verdigris", lambda path: finish(path, preset="verdigris", resolution=16, seed=3)),
        )
        for label, factory in wear_cases:
            report = factory(str(Path(tmp) / label))
            assert report["ok"] is True, report
            wear_mat = blinder.data.materials[report["material"]]
            wear_nodes = {node.bl_idname for node in wear_mat.node_tree.nodes}
            assert "ShaderNodeAmbientOcclusion" in wear_nodes, (label, sorted(wear_nodes))
            assert "ShaderNodeNewGeometry" in wear_nodes, (label, sorted(wear_nodes))
            geometry = next(node for node in wear_mat.node_tree.nodes if node.bl_idname == "ShaderNodeNewGeometry")
            assert geometry.outputs["Pointiness"].is_linked, label
            separate = next(
                (node for node in wear_mat.node_tree.nodes if node.bl_idname == "ShaderNodeSeparateXYZ"),
                None,
            )
            assert separate is not None and separate.outputs["Z"].is_linked, label


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_procedural_host_")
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
        if proc.returncode != 0 or "material_procedural_test:" not in proc.stdout:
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
            print("material_procedural_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_procedural_test: procedural graphs, bake cap, and wear nodes passed")
        return 0
    test_material_procedural()
    print("material_procedural_test: procedural graphs, bake cap, and wear nodes passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_procedural_test FAILED: {exc}", file=sys.stderr)
        raise
