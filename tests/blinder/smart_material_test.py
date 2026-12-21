#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Smart-material masks, triplanar seams, weathering, and export.

    python3 tests/blinder/smart_material_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_smart_material() -> None:
    import blinder
    from blinder.smart_material import apply, sample_triplanar

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    crate = blinder.data.objects["Crate"]
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(crate.data)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True)
    bm.to_mesh(crate.data)
    bm.free()
    crate.data.update()
    point = (0.1, -0.2, 0.4)
    normal = (0.0, 0.0, 1.0)
    assert abs(sample_triplanar(point, normal) - sample_triplanar(point, normal)) < 1e-12

    with tempfile.TemporaryDirectory(prefix="blinder_smart_material_") as tmp:
        layers = ("edge_wear", "chipped_paint", "cavity_grime", "rust_streaks", "moss_snow")
        spans = []
        for layer in layers:
            report = apply("Crate", str(Path(tmp) / layer), layer=layer, resolution=32, seed=4, export=True)
            assert report["ok"] is True, report
            assert report["seam_error"] < 1e-9, report
            assert report["albedo_span"] > 0.02, report
            for key in ("curvature", "cavity", "thickness", "up", "height"):
                assert key in report["masks"], report["masks"]
            assert report["masks"]["curvature"]["max"] > report["masks"]["curvature"]["min"]
            assert report["masks"]["up"]["max"] > 0.5
            for key in ("albedo", "roughness", "normal", "glb", "usd"):
                assert Path(report["files"][key]).is_file(), key
                assert Path(report["files"][key]).stat().st_size > 32
            spans.append(report["albedo_span"])
            material = blinder.data.materials[report["material"]]
            nodes = {node.bl_idname for node in material.node_tree.nodes}
            assert "ShaderNodeTexNoise" in nodes
            assert "ShaderNodeBsdfPrincipled" in nodes
        assert max(spans) > 0.02


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_smart_material_host_")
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
        if proc.returncode != 0 or "smart_material_test:" not in proc.stdout:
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
            print("smart_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("smart_material_test: masks, seams, layers, and export passed")
        return 0
    test_smart_material()
    print("smart_material_test: masks, seams, layers, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"smart_material_test FAILED: {exc}", file=sys.stderr)
        raise
