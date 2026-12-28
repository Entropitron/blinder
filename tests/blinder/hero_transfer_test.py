#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hero transfer: normal repair, shrinkwrap, maps, and export.

    python3 tests/blinder/hero_transfer_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _sphere(name: str, radius: float, segments: int, rings: int):
    import blinder

    created = blinder.create_uv_sphere(
        name, radius=radius, segments=segments, rings=rings, location=(0.0, 0.0, 0.0), calc_uvs=False,
    )
    if isinstance(created, str):
        return blinder.data.objects[created]
    if hasattr(created, "name"):
        return created
    return blinder.data.objects[name]


def _signed_volume(obj) -> float:
    import bmesh

    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        return float(bm.calc_volume(signed=True))
    finally:
        bm.free()


def test_hero() -> None:
    import blinder
    from blinder.meshtools.hero_transfer import hero_transfer

    blinder.ops.wm.read_factory_settings(use_empty=True)
    source = _sphere("HeroSource", 1.0, 24, 12)
    cage = _sphere("HeroCage", 1.08, 12, 8)
    # Invert a few quads so the repair step has something to flip.
    cage.data.polygons[0].flip()
    cage.data.polygons[3].flip()
    cage.data.update()
    assert _signed_volume(cage) != 0.0
    faces_before = len(cage.data.polygons)
    quads_before = sum(1 for poly in cage.data.polygons if len(poly.vertices) == 4)

    with tempfile.TemporaryDirectory(prefix="blinder_hero_") as tmp:
        report = hero_transfer(
            cage=cage.name,
            source=source.name,
            output_dir=tmp,
            width=32,
            height=32,
            samples=2,
            contact_sheet=True,
        )
        assert report["ok"] is True, report
        assert report["normals_flipped"] >= 1
        assert len(cage.data.polygons) == faces_before
        assert sum(1 for poly in cage.data.polygons if len(poly.vertices) == 4) == quads_before
        assert _signed_volume(cage) > 0.0
        distance = report["distance"]
        assert distance["mean_m"] < 0.02, distance
        assert distance["p95_m"] < 0.04, distance
        assert distance["hausdorff_of_diagonal"] < 0.05, distance
        assert cage.data.uv_layers
        for name in ("normal", "displacement", "ao", "curvature"):
            info = report["maps"][name]
            path = info["filepath"] if isinstance(info, dict) else info
            assert os.path.isfile(path), name
            assert os.path.getsize(path) > 32, name
        assert report["material"]
        assert cage.data.materials
        glb = report["exports"]["glb"]
        usdz = report["exports"]["usdz"]
        assert os.path.isfile(glb) and os.path.getsize(glb) > 64
        assert os.path.isfile(usdz) and os.path.getsize(usdz) > 64
        sheet = report["contact_sheet"]["path"]
        assert os.path.isfile(sheet) and os.path.getsize(sheet) > 64

    test_hero_pbr()


def _write_solid_texture(path: str, color: tuple[float, float, float, float]) -> str:
    import blinder
    import numpy as np

    img = blinder.data.images.new("HeroSrcColor", width=16, height=16, alpha=True)
    img.colorspace_settings.name = "sRGB"
    pixels = np.tile(np.asarray(color, dtype=np.float32), 16 * 16)
    img.pixels.foreach_set(pixels)
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    blinder.data.images.remove(img)
    return path


def _mean_covered_rgb(path: str):
    import blinder
    import numpy as np

    img = blinder.data.images.load(path, check_existing=False)
    width, height = int(img.size[0]), int(img.size[1])
    buf = np.empty(width * height * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    blinder.data.images.remove(img)
    rgb = buf.reshape(height, width, 4)[:, :, :3].astype(np.float64)
    covered = np.max(rgb, axis=2) > 0.02
    assert int(covered.sum()) > 0, path
    return rgb[covered].mean(axis=0)


def test_hero_pbr() -> None:
    import blinder
    from blinder.meshtools.hero_transfer import hero_transfer

    source_color = (0.82, 0.18, 0.34, 1.0)
    blinder.ops.wm.read_factory_settings(use_empty=True)
    source = _sphere("HeroPBRSource", 1.0, 24, 12)
    cage = _sphere("HeroPBRCage", 1.08, 12, 8)
    with tempfile.TemporaryDirectory(prefix="blinder_hero_pbr_") as tmp:
        tex_path = _write_solid_texture(os.path.join(tmp, "source_color.png"), source_color)
        mat = blinder.create_pbr_material(
            "HeroPBRSrc",
            base_color=source_color,
            roughness=0.35,
            metallic=0.15,
            base_color_image=tex_path,
            replace=True,
        )
        blinder.assign_material(source, mat)
        report = hero_transfer(
            cage=cage.name,
            source=source.name,
            output_dir=tmp,
            maps=["base_color", "metallic", "roughness", "opacity", "ao"],
            pack="orm",
            width=32,
            height=32,
            samples=1,
            contact_sheet=False,
            export=False,
        )
        assert report["ok"] is True, report
        assert cage.data.uv_layers
        for name in ("base_color", "metallic", "roughness", "opacity", "ao"):
            info = report["maps"][name]
            path = info["filepath"] if isinstance(info, dict) else info
            assert os.path.isfile(path), name
            assert os.path.getsize(path) > 32, name
        baked_mean = _mean_covered_rgb(report["maps"]["base_color"]["filepath"])
        color_err = float(max(abs(float(baked_mean[i]) - source_color[i]) for i in range(3)))
        assert color_err < 0.12, (baked_mean.tolist(), source_color, color_err)
        packed = report.get("packed") or {}
        orm_path = packed.get("filepath") if isinstance(packed, dict) else ""
        if not orm_path:
            candidates = [
                os.path.join(tmp, name)
                for name in os.listdir(tmp)
                if name.endswith("_orm.png") or name.endswith("orm.png")
            ]
            orm_path = candidates[0] if candidates else ""
        assert orm_path and os.path.isfile(orm_path), (packed, os.listdir(tmp))
        assert os.path.getsize(orm_path) > 32, orm_path
        assert report["material"]
        assert cage.data.materials
        wired = False
        for mat in cage.data.materials:
            if mat is None or mat.node_tree is None:
                continue
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None:
                    baked_name = os.path.basename(report["maps"]["base_color"]["filepath"])
                    image_name = os.path.basename(node.image.filepath or node.image.name)
                    if baked_name and (baked_name == image_name or baked_name in (node.image.filepath or "")):
                        wired = True
        assert wired, "base_color was not wired into the Principled material"


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_hero_host_")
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
        if proc.returncode != 0 or "hero_transfer_test:" not in proc.stdout:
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
            print("hero_transfer_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("hero_transfer_test: normals, shrinkwrap, maps, and export passed")
        return 0
    test_hero()
    print("hero_transfer_test: normals, shrinkwrap, maps, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"hero_transfer_test FAILED: {exc}", file=sys.stderr)
        raise
