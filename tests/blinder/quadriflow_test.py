#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""QuadriFlow remesh of a built cube, the teapot, and the vase, then GLB and USDZ reimport.

Usage:
    python3 tests/blinder/quadriflow_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MARKER = "BLINDER_QUADRIFLOW_JSON:"
TEAPOT = os.path.join(REPO_ROOT, "tests", "scenes", "teapot", "Teapot.usd")
VASE = os.path.join(
    REPO_ROOT,
    "tests",
    "scenes",
    "antique_ceramic_vase_01",
    "antique_ceramic_vase_01_1k.usdc",
)


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 900) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_quadriflow_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_quadriflow(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_quadriflow_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import blinder
            from blinder.export import export_asset
            from blinder.remesh import remesh_quadriflow
            from blinder.scene_ir import compile_scene_ir

            OUT = {out!r}
            TEAPOT = {TEAPOT!r}
            VASE = {VASE!r}

            def quad_ok(stats, target):
                assert stats["quads"] == stats["faces"], stats
                assert stats["faces"] > 0, stats
                assert stats["faces"] != stats["faces_before"], stats
                assert target * 0.2 <= stats["faces"] <= target * 4, stats

            def reimport(path):
                blinder.ops.wm.read_factory_settings(use_empty=True)
                imported = blinder.import_asset(path)
                meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons) > 0]
                assert meshes, [obj.name for obj in imported]
                return meshes[0].name, len(meshes[0].data.polygons)

            scene = {{
                "schema_version": "1.0",
                "auto_uv": False,
                "objects": [
                    {{
                        "name": "Box",
                        "kind": "cube",
                        "params": {{"size": 1.0}},
                        "auto_uv": False,
                        "remesh": {{"target_faces": 80, "preserve_sharp": True, "seed": 2}},
                    }}
                ],
            }}
            blinder.ops.wm.read_factory_settings(use_empty=True)
            compile_scene_ir(scene)
            box = blinder.data.objects["Box"]
            box_faces = len(box.data.polygons)
            box_quads = sum(1 for poly in box.data.polygons if len(poly.vertices) == 4)
            assert box_quads == box_faces and box_faces > 6, (box_faces, box_quads)
            cube_glb = os.path.join(OUT, "cube.glb")
            cube_usdz = os.path.join(OUT, "cube.usdz")
            export_asset(cube_glb, targets=["Box"], qa_enabled=False, auto_uv=False)
            export_asset(cube_usdz, targets=["Box"], qa_enabled=False, auto_uv=False)
            cube_glb_back = reimport(cube_glb)
            cube_usdz_back = reimport(cube_usdz)

            def remesh_file(path, label, target):
                blinder.ops.wm.read_factory_settings(use_empty=True)
                imported = blinder.import_asset(path)
                meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons) > 0]
                assert meshes, label
                source = max(meshes, key=lambda obj: len(obj.data.polygons))
                stats = remesh_quadriflow(source, target_faces=target, preserve_sharp=False, seed=1)
                quad_ok(stats, target)
                glb = os.path.join(OUT, label + ".glb")
                usdz = os.path.join(OUT, label + ".usdz")
                export_asset(glb, targets=[source.name], qa_enabled=False, auto_uv=False)
                export_asset(usdz, targets=[source.name], qa_enabled=False, auto_uv=False)
                return {{
                    "stats": stats,
                    "glb": reimport(glb),
                    "usdz": reimport(usdz),
                }}

            teapot = remesh_file(TEAPOT, "teapot", 200)
            vase = remesh_file(VASE, "vase", 200)
            print({MARKER!r} + json.dumps({{
                "box_faces": box_faces,
                "box_quads": box_quads,
                "cube_glb": cube_glb_back,
                "cube_usdz": cube_usdz_back,
                "teapot_faces": teapot["stats"]["faces"],
                "teapot_quads": teapot["stats"]["quads"],
                "vase_faces": vase["stats"]["faces"],
                "vase_quads": vase["stats"]["quads"],
            }}))
            """,
        )
    finally:
        shutil.rmtree(out, ignore_errors=True)
    assert result["box_quads"] == result["box_faces"] and result["box_faces"] > 6, result
    assert result["teapot_quads"] == result["teapot_faces"] and result["teapot_faces"] > 0, result
    assert result["vase_quads"] == result["vase_faces"] and result["vase_faces"] > 0, result
    assert result["cube_glb"][1] > 0 and result["cube_usdz"][1] > 0, result
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_quadriflow ({elapsed:.3f}s): "
        f"cube {result['box_faces']} quads, teapot {result['teapot_faces']} quads, "
        f"vase {result['vase_faces']} quads, GLB and USDZ reimported"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_quadriflow(args.blinder)


if __name__ == "__main__":
    main()
