#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fabric weaves, sheen, and lace cutout.

    python3 tests/blinder/fabric_material_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

_PRESETS = (
    "denim_twill",
    "velvet",
    "suede",
    "herringbone_wool",
    "silk_satin",
    "knit_sweater",
    "ripstop_nylon",
    "canvas",
    "lace_cutout",
)


def test_fabric_material() -> None:
    import blinder
    from blinder.fabric_material import create

    with tempfile.TemporaryDirectory(prefix="blinder_fabric_material_") as tmp:
        for preset in _PRESETS:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=32, seed=2, export=True, create_object=True)
            assert report["ok"] is True, report
            assert report["albedo_span"] > 0.01, report
            assert report["roughness_span"] > 0.01, report
            assert report["normal_span"] > 0.01, report
            material = blinder.data.materials[report["material"]]
            shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
            assert shader.inputs["Sheen Weight"].default_value > 0.1, preset
            doc = _glb_json(report["files"]["glb"])
            extensions = set()
            alpha_mode = None
            for item in doc.get("materials", []):
                extensions.update((item.get("extensions") or {}).keys())
                alpha_mode = item.get("alphaMode", alpha_mode)
            assert "KHR_materials_sheen" in extensions, (preset, extensions)
            if preset == "lace_cutout":
                assert report["alpha_holes"] is True
                assert alpha_mode == "MASK", alpha_mode
            else:
                assert report["cutout"] is False
            usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
            assert "Fabric_" in usd or preset in usd
            for key in ("albedo", "roughness", "normal", "glb", "usd"):
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)


def _glb_json(path: str) -> dict:
    data = Path(path).read_bytes()
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + length])


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_fabric_material_host_")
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
        if proc.returncode != 0 or "fabric_material_test:" not in proc.stdout:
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
            print("fabric_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fabric_material_test: weaves, sheen, and lace passed")
        return 0
    test_fabric_material()
    print("fabric_material_test: weaves, sheen, and lace passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fabric_material_test FAILED: {exc}", file=sys.stderr)
        raise
