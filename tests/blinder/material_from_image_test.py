#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reference-image PBR extraction, de-lighting, tiling, and export.

    python3 tests/blinder/material_from_image_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_material_from_image() -> None:
    import blinder
    from blinder.material_from_image import create

    with tempfile.TemporaryDirectory(prefix="blinder_material_from_image_") as tmp:
        for preset in ("swatch", "brick", "fabric", "metal", "wood"):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(str(Path(tmp) / preset), preset=preset, resolution=32, seed=3, export=True, create_object=True)
            _assert_report(report, preset)
            assert report["delight_lighting_span"] < report["source_lighting_span"], report
        reference = Path(tmp) / "photo.png"
        _write_reference(reference)
        blinder.ops.wm.read_factory_settings(use_empty=True)
        photo = create(str(Path(tmp) / "photo"), image=str(reference), resolution=32, seed=1, export=True, create_object=True)
        _assert_report(photo, "photo")
        assert photo["image"] == str(reference), photo
        assert photo["delight_lighting_span"] < photo["source_lighting_span"], photo
        params = json.loads(Path(photo["files"]["gltf_params"]).read_text(encoding="utf-8"))
        assert "pbrMetallicRoughness" in params, params
        mtlx = Path(photo["files"]["mtlx"]).read_text(encoding="utf-8")
        assert "standard_surface" in mtlx and "photo_albedo.png" in mtlx
        try:
            create(str(Path(tmp) / "bad"), preset="chrome")
        except ValueError:
            pass
        else:
            raise AssertionError("unknown from-image preset must fail")
        try:
            create(str(Path(tmp) / "missing"), image=str(Path(tmp) / "nope.png"))
        except ValueError:
            pass
        else:
            raise AssertionError("a missing reference image must fail")


def _assert_report(report: dict, label: str) -> None:
    assert report["ok"] is True, report
    assert report["albedo_span"] > 0.04, report
    assert report["roughness_span"] > 0.01, report
    assert "ShaderNodeBsdfPrincipled" in report["nodes"]
    assert "ShaderNodeTexImage" in report["nodes"]
    assert "Metallic" in report["inputs"], report
    for key in (
        "albedo",
        "roughness",
        "metallic",
        "height",
        "ao",
        "normal",
        "mtlx",
        "gltf_params",
        "glb",
        "usd",
        "usdz",
    ):
        assert Path(report["files"][key]).is_file(), (label, key)
        assert Path(report["files"][key]).stat().st_size > 32, (label, key)
    usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
    assert "FromImage_" in usd or label in usd


def _write_reference(path: Path) -> None:
    import blinder
    import numpy as np

    resolution = 32
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    lighting = 0.30 + 0.70 * u
    rgba = np.zeros((resolution, resolution, 4), dtype=np.float64)
    rgba[..., 0] = np.clip((0.50 + 0.12 * np.sin(u * 12.0)) * lighting, 0.0, 1.0)
    rgba[..., 1] = np.clip((0.28 + 0.08 * np.sin(u * 12.0)) * lighting, 0.0, 1.0)
    rgba[..., 2] = np.clip(0.18 * lighting, 0.0, 1.0)
    rgba[..., 3] = 1.0
    image = blinder.data.images.new(path.stem, resolution, resolution, alpha=True)
    try:
        image.pixels.foreach_set(
            np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel()
        )
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_from_image_host_")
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
        if proc.returncode != 0 or "material_from_image_test:" not in proc.stdout:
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
            print("material_from_image_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_from_image_test: maps, node wiring, and export passed")
        return 0
    test_material_from_image()
    print("material_from_image_test: maps, node wiring, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_from_image_test FAILED: {exc}", file=sys.stderr)
        raise
