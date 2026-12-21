#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural height fields and Cycles geometric displacement.

    python3 tests/blinder/material_displacement_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_material_displacement() -> None:
    import blinder
    from blinder.ceramic_material import create as ceramic
    from blinder.fabric_material import create as fabric
    from blinder.finish_material import create as finish
    from blinder.material_graph import DISPLACEMENT_SCALE
    from blinder.material_library import create as library
    from blinder.mineral_material import create as mineral
    from blinder.pattern_material import create as pattern

    cases = (
        ("ceramic_material", ceramic, {"preset": "cracked_porcelain"}),
        ("pattern_material", pattern, {"preset": "herringbone"}),
        ("fabric_material", fabric, {"preset": "denim_twill"}),
        ("mineral_material", mineral, {"preset": "agate"}),
        ("finish_material", finish, {"preset": "oiled_wood"}),
        ("material_library", library, {"preset": "poured_concrete"}),
    )
    with tempfile.TemporaryDirectory(prefix="blinder_material_displacement_") as tmp:
        for module, factory, kwargs in cases:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = factory(str(Path(tmp) / module), resolution=16, seed=2, bake=True, **kwargs)
            assert report["ok"] is True, report
            material = blinder.data.materials[report["material"]]
            assert material.displacement_method == "BOTH", (module, material.displacement_method)
            nodes = {node.bl_idname for node in material.node_tree.nodes}
            assert "ShaderNodeDisplacement" in nodes, (module, sorted(nodes))
            output = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
            assert output.inputs["Displacement"].is_linked, module
            displacement = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeDisplacement")
            assert displacement.inputs["Height"].is_linked, module
            assert abs(float(displacement.inputs["Scale"].default_value) - DISPLACEMENT_SCALE[module]) < 1e-6
            assert abs(float(displacement.inputs["Midlevel"].default_value) - 0.5) < 1e-6
            height = Path(report["files"]["height"])
            assert height.is_file() and height.stat().st_size > 32, (module, report["files"])

            disabled = factory(
                str(Path(tmp) / f"{module}_off"),
                resolution=16,
                seed=2,
                displacement_scale=0.0,
                **kwargs,
            )
            off = blinder.data.materials[disabled["material"]]
            assert off.displacement_method == "BUMP", module
            off_output = next(node for node in off.node_tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
            assert not off_output.inputs["Displacement"].is_linked, module

        try:
            ceramic(str(Path(tmp) / "bad"), displacement_scale=-0.1)
        except ValueError:
            pass
        else:
            raise AssertionError("negative displacement_scale must fail")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_displacement_host_")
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
        if proc.returncode != 0 or "material_displacement_test:" not in proc.stdout:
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
            print("material_displacement_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_displacement_test: height fields and Cycles displacement passed")
        return 0
    test_material_displacement()
    print("material_displacement_test: height fields and Cycles displacement passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_displacement_test FAILED: {exc}", file=sys.stderr)
        raise
