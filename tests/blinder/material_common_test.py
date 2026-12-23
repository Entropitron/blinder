#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared material helpers and a spot-check of several material families.

    python3 tests/blinder/material_common_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _legacy_hash(x, y, seed: int):
    import numpy as np

    n = np.sin(x * 127.1 + y * 311.7 + seed * 74.7) * 43758.5453
    return n - np.floor(n)


def _legacy_voronoi(u, v, scale: float, seed: int):
    import numpy as np

    x = u * scale
    y = v * scale
    ix = np.floor(x).astype(np.int32)
    iy = np.floor(y).astype(np.int32)
    f1 = np.full(u.shape, 1.0e9, dtype=np.float64)
    f2 = np.full(u.shape, 1.0e9, dtype=np.float64)
    cid = np.zeros(u.shape, dtype=np.float64)
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            cx = ix + ox
            cy = iy + oy
            jitter_x = _legacy_hash(cx, cy, seed)
            jitter_y = _legacy_hash(cx, cy, seed + 19)
            dx = x - (cx + jitter_x)
            dy = y - (cy + jitter_y)
            dist = np.sqrt(dx * dx + dy * dy)
            closer = dist < f1
            f2 = np.where(closer, f1, np.minimum(f2, dist))
            cid = np.where(closer, jitter_x + 2.0 * jitter_y, cid)
            f1 = np.where(closer, dist, f1)
    return f1, f2, cid


def test_numeric_helpers() -> None:
    import numpy as np
    from blinder.material_common import gray_rgba, hash2d, normal_from_height, rgb_to_rgba, voronoi2d

    values = np.array([[0.0, 0.25], [0.5, 1.25]], dtype=np.float64)
    gray = gray_rgba(values)
    assert gray.shape == (2, 2, 4)
    assert gray.dtype == np.float64
    assert np.array_equal(gray[..., 0], values)
    assert np.array_equal(gray[..., 1], values)
    assert np.array_equal(gray[..., 2], values)
    assert np.all(gray[..., 3] == 1.0)

    rgb = np.array([[[1.2, -0.1, 0.4], [0.0, 0.5, 1.0]]], dtype=np.float64)
    rgba = rgb_to_rgba(rgb)
    assert rgba.shape == (1, 2, 4)
    assert np.allclose(rgba[0, 0, :3], (1.0, 0.0, 0.4))
    assert np.allclose(rgba[0, 1, :3], (0.0, 0.5, 1.0))
    assert np.all(rgba[..., 3] == 1.0)

    yy, xx = np.mgrid[0:8, 0:8]
    hashed = hash2d(xx, yy, 3)
    assert np.array_equal(hashed, _legacy_hash(xx, yy, 3))
    u = (xx + 0.5) / 8.0
    v = (yy + 0.5) / 8.0
    got = voronoi2d(u, v, 7.0, 3)
    expected = _legacy_voronoi(u, v, 7.0, 3)
    for left, right in zip(got, expected):
        assert np.array_equal(left, right)

    height = np.array(
        [
            [0.0, 0.2, 0.4, 0.1],
            [0.1, 0.5, 0.3, 0.2],
            [0.2, 0.4, 0.8, 0.0],
            [0.0, 0.1, 0.2, 0.3],
        ],
        dtype=np.float64,
    )
    normal = normal_from_height(height)
    assert normal.shape == (4, 4, 4)
    assert np.all(normal[..., 2] == 1.0)
    assert np.all(normal[..., 3] == 1.0)
    assert np.all((normal[..., 0] >= 0.0) & (normal[..., 0] <= 1.0))
    assert np.all((normal[..., 1] >= 0.0) & (normal[..., 1] <= 1.0))


def test_blinder_helpers() -> None:
    import numpy as np
    import blinder
    from blinder.material_common import data_image, make_swatch_target, set_shader_input, write_png

    blinder.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory(prefix="blinder_material_common_") as tmp:
        path = Path(tmp) / "swatch.png"
        image = np.zeros((4, 4, 4), dtype=np.float64)
        image[..., 0] = 0.25
        image[..., 1] = 0.5
        image[..., 2] = 0.75
        image[..., 3] = 1.0
        write_png(path, image)
        assert path.is_file() and path.stat().st_size > 32
        loaded = data_image(str(path))
        assert loaded.colorspace_settings.name == "Non-Color"
        blinder.data.images.remove(loaded)

        quad = make_swatch_target(None, "Ceramic", "cracked_porcelain")
        assert quad.type == "MESH"
        assert quad.name == "Ceramic_cracked_porcelain"
        assert len(quad.data.vertices) == 4
        xs = [vert.co.x for vert in quad.data.vertices]
        ys = [vert.co.y for vert in quad.data.vertices]
        assert abs(min(xs) + 0.5) < 1e-6 and abs(max(xs) - 0.5) < 1e-6
        assert abs(min(ys) + 0.5) < 1e-6 and abs(max(ys) - 0.5) < 1e-6
        assert quad.data.uv_layers.get("UVMap") is not None
        found = make_swatch_target(quad.name, "Ceramic", "ignored")
        assert found == quad
        optical = make_swatch_target(None, "Optical", "clear_glass", half_extent=0.4)
        optical_xs = [vert.co.x for vert in optical.data.vertices]
        assert abs(min(optical_xs) + 0.4) < 1e-6 and abs(max(optical_xs) - 0.4) < 1e-6
        try:
            make_swatch_target("missing_mesh", "Ceramic", "cracked_porcelain")
        except ValueError:
            pass
        else:
            raise AssertionError("missing mesh lookup must fail")

        material = blinder.data.materials.new("CommonHelper")
        material.use_nodes = True
        shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
        set_shader_input(shader, "Roughness", 0.37)
        assert abs(shader.inputs["Roughness"].default_value - 0.37) < 1e-6
        set_shader_input(shader, "NotASocket", 1.0)


def test_material_families() -> None:
    import blinder
    from blinder.bio_material import create as bio
    from blinder.ceramic_material import create as ceramic
    from blinder.fabric_material import create as fabric
    from blinder.mineral_material import create as mineral
    from blinder.optical_material import create as optical
    from blinder.paper_material import create as paper

    cases = (
        (ceramic, "cracked_porcelain", "Ceramic_"),
        (paper, "corrugated", "Paper_"),
        (fabric, "denim_twill", "Fabric_"),
        (bio, "skin", "Bio_"),
        (mineral, "agate", "Mineral_"),
        (optical, "clear_glass", "Optical_"),
    )
    with tempfile.TemporaryDirectory(prefix="blinder_material_common_families_") as tmp:
        for create, preset, prefix in cases:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(
                str(Path(tmp) / preset),
                preset=preset,
                resolution=16,
                seed=3,
                export=True,
                create_object=True,
            )
            assert report["ok"] is True, report
            assert report["object"].startswith(prefix), report
            assert Path(report["files"]["glb"]).is_file(), report
            albedo = report["files"].get("albedo")
            if albedo:
                assert Path(albedo).is_file(), report


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_common_host_")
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
        if proc.returncode != 0 or "material_common_test:" not in proc.stdout:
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
            print("material_common_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_common_test: helpers and family spot-checks passed")
        return 0
    test_numeric_helpers()
    test_blinder_helpers()
    test_material_families()
    print("material_common_test: helpers and family spot-checks passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_common_test FAILED: {exc}", file=sys.stderr)
        raise
