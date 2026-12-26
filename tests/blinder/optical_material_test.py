#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optical materials and glTF extension export.

    python3 tests/blinder/optical_material_test.py /path/to/blinder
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

_EXPECTED = {
    "clear_glass": {"KHR_materials_transmission", "KHR_materials_volume", "KHR_materials_ior"},
    "frosted_glass": {"KHR_materials_transmission", "KHR_materials_volume", "KHR_materials_ior"},
    "stained_glass": {"KHR_materials_transmission", "KHR_materials_volume", "KHR_materials_ior"},
    "ice": {"KHR_materials_transmission", "KHR_materials_volume", "KHR_materials_ior"},
    "jade": {"KHR_materials_volume", "KHR_materials_ior"},
    "wax": {"KHR_materials_volume"},
    "marble_sss": {"KHR_materials_volume"},
    "diamond": {"KHR_materials_transmission", "KHR_materials_volume", "KHR_materials_ior", "KHR_materials_dispersion"},
    "gem_ruby": {"KHR_materials_transmission", "KHR_materials_volume", "KHR_materials_ior", "KHR_materials_dispersion"},
    "oil_slick": {"KHR_materials_iridescence"},
    "soap_film": {"KHR_materials_iridescence"},
}


def test_optical_material() -> None:
    import blinder
    from blinder.optical_material import create

    with tempfile.TemporaryDirectory(prefix="blinder_optical_material_") as tmp:
        for preset, needed in _EXPECTED.items():
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=16, seed=1, export=True, create_object=True)
            assert report["ok"] is True, report
            assert "ShaderNodeBsdfPrincipled" in report["nodes"], report
            material = blinder.data.materials[report["material"]]
            shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
            assert abs(shader.inputs["IOR"].default_value - report["ior"]) < 1e-4
            if report["subsurface"] > 0.0:
                assert shader.inputs["Subsurface Weight"].default_value > 0.1
            if report["film_nm"] > 0.0:
                assert shader.inputs["Thin Film Thickness"].default_value > 0.0
            doc = _glb_json(report["files"]["glb"])
            extensions = set()
            for item in doc.get("materials", []):
                extensions.update((item.get("extensions") or {}).keys())
            assert needed <= extensions, (preset, sorted(extensions))
            usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
            assert "UsdPreviewSurface" in usd, preset
            assert Path(report["files"]["albedo"]).stat().st_size > 32
        # Default map size matches the other material modules. Tests still pass
        # an explicit resolution when they need a smaller bake.
        defaulted = create(str(Path(tmp) / "default_res"), preset="clear_glass", seed=1, export=True, create_object=True)
        albedo = blinder.data.images.load(defaulted["files"]["albedo"])
        assert tuple(albedo.size) == (64, 64), tuple(albedo.size)


def _glb_json(path: str) -> dict:
    data = Path(path).read_bytes()
    assert data[:4] == b"glTF", path
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + length])


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_optical_material_host_")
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
        if proc.returncode != 0 or "optical_material_test:" not in proc.stdout:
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
            print("optical_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("optical_material_test: glass, gems, and thin film passed")
        return 0
    test_optical_material()
    print("optical_material_test: glass, gems, and thin film passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"optical_material_test FAILED: {exc}", file=sys.stderr)
        raise
