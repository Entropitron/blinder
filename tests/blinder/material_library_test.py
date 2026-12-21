#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Material library catalog, maps, and export.

    python3 tests/blinder/material_library_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

_REQUIRED = (
    "anodized_aluminum",
    "carbon_fiber",
    "tarnished_brass",
    "hammered_copper",
    "damascus_steel",
    "galvanized_steel",
    "poured_concrete",
    "veined_marble",
    "terrazzo",
    "travertine",
    "glazed_tile",
    "stucco",
    "asphalt",
    "weathered_brick",
    "granite",
    "slate",
    "bark",
    "leaf_translucency",
    "sand_ripples",
    "wet_mud",
)


def test_material_library() -> None:
    import blinder
    from blinder.material_library import catalog, create

    names = [item["name"] for item in catalog()]
    assert len(names) >= 30, len(names)
    assert len(names) == len(set(names))
    for name in _REQUIRED:
        assert name in names, name
    families = {item["family"] for item in catalog()}
    assert families == {"metal", "architectural", "natural"}, families
    with tempfile.TemporaryDirectory(prefix="blinder_material_library_") as tmp:
        for index, name in enumerate(names):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(
                str(Path(tmp) / name),
                preset=name,
                seed=index,
                scale=1.4,
                wear=0.35,
                color=[0.8, 0.7, 0.6] if name == "anodized_aluminum" else None,
                resolution=16,
                export=True,
                create_object=True,
            )
            assert report["ok"] is True, report
            assert report["catalog_size"] >= 30
            assert report["albedo_span"] > 0.01, report
            assert report["roughness_span"] > 0.01, report
            assert "ShaderNodeBsdfPrincipled" in report["nodes"]
            assert "ShaderNodeTexImage" in report["nodes"]
            material = blinder.data.materials[report["material"]]
            shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
            if report["metallic"] > 0.5:
                assert shader.inputs["Metallic"].default_value > 0.5, name
            if name == "leaf_translucency":
                assert shader.inputs["Subsurface Weight"].default_value > 0.2
            if name == "wet_mud":
                assert shader.inputs["Coat Weight"].default_value > 0.2
            for key in ("albedo", "roughness", "normal", "glb", "usd"):
                assert Path(report["files"][key]).stat().st_size > 32, (name, key)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_library_host_")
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
        if proc.returncode != 0 or "material_library_test:" not in proc.stdout:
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
            print("material_library_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_library_test: catalog, maps, and export passed")
        return 0
    test_material_library()
    print("material_library_test: catalog, maps, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_library_test FAILED: {exc}", file=sys.stderr)
        raise
