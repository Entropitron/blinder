#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""ORM packing, MaterialX colorspaces, UV bleed, and glTF/USDZ export.

    python3 tests/blinder/material_pack_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path


def test_material_pack() -> None:
    report = _pack("Pack", "PackMesh", roughness_space="Non-Color")
    assert report["ok"] is True, report
    assert report["orm_channels"] == ["occlusion", "roughness", "metallic"]
    assert report["colorspace"]["base_color"] == "sRGB", report
    assert report["colorspace"]["orm"] == "Non-Color", report
    assert report["colorspace"]["valid"] is True, report
    _assert_maps(report)
    _assert_mtlx(Path(report["files"]["mtlx"]))
    for key in ("base_color", "orm", "mtlx", "glb", "usd", "usdz"):
        assert Path(report["files"][key]).stat().st_size > 32, key

    invalid = _pack("PackBad", "PackMesh", roughness_space="sRGB")
    assert invalid["colorspace"]["valid"] is False, invalid
    assert any(item["map"] == "roughness" for item in invalid["colorspace"]["errors"]), invalid


def _pack(material_name, mesh_name, roughness_space):
    import blinder
    from blinder.material_pack import pack

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _mesh(mesh_name)
    _material(material_name, roughness_space)
    return pack(
        str(Path(tempfile.mkdtemp(prefix="blinder_material_pack_")) / material_name),
        material=material_name,
        name=mesh_name,
        resolution=512,
        padding=4,
        export=True,
    )


def _assert_maps(report) -> None:
    import numpy as np

    base = _read_png(report["files"]["base_color"])
    orm = _read_png(report["files"]["orm"])
    ix, iy = report["pixels"]["inside"]
    ex, ey = report["pixels"]["edge"]
    nx, ny = report["pixels"]["near"]
    fx, fy = report["pixels"]["far"]
    assert abs(float(base[iy, ix, 0]) - 0.2) < 0.03
    assert abs(float(base[iy, ix, 1]) - 0.4) < 0.03
    assert abs(float(base[iy, ix, 2]) - 0.8) < 0.03
    assert abs(float(orm[iy, ix, 0]) - 1.0) < 0.03
    assert 0.4 < float(orm[iy, ix, 1]) < 0.6, float(orm[iy, ix, 1])
    assert abs(float(orm[iy, ix, 2]) - 0.0) < 0.03
    assert float(base[ny, nx, 3]) > 0.5
    assert np.allclose(base[ny, nx, :3], base[ey, ex, :3], atol=0.03)
    assert float(base[fy, fx, 3]) < 0.1


def _assert_mtlx(path: Path) -> None:
    root = ET.parse(path).getroot()
    assert root.tag == "materialx", root.tag
    assert root.attrib.get("version") == "1.38"
    assert root.find("standard_surface") is not None
    assert root.find("surfacematerial") is not None
    spaces = {node.attrib.get("colorspace") for node in root.iter("input")}
    assert "srgb_texture" in spaces, spaces
    assert "lin_rec709" in spaces, spaces


def _mesh(name):
    import blinder

    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(
        [(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, coord in zip(uv.data, ((0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75))):
        loop.uv = coord
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _material(name, roughness_space):
    import blinder

    material = blinder.data.materials.new(name)
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    base = tree.nodes.new("ShaderNodeTexImage")
    base.image = _solid("base_src", (0.2, 0.4, 0.8, 1.0), "sRGB")
    rough = tree.nodes.new("ShaderNodeTexImage")
    rough.image = _gradient("rough_src", roughness_space)
    metal = tree.nodes.new("ShaderNodeValue")
    metal.outputs[0].default_value = 0.0
    occlusion = tree.nodes.new("ShaderNodeTexImage")
    occlusion.name = "Occlusion"
    occlusion.image = _solid("ao_src", (1.0, 1.0, 1.0, 1.0), "Non-Color")
    tree.links.new(base.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    tree.links.new(metal.outputs["Value"], shader.inputs["Metallic"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return material


def _solid(name, color, colorspace):
    import numpy as np
    import blinder

    image = blinder.data.images.new(name, 32, 32, alpha=True)
    image.colorspace_settings.name = colorspace
    pixels = np.zeros((32, 32, 4), dtype=np.float32)
    pixels[..., :] = np.asarray(color, dtype=np.float32)
    image.pixels.foreach_set(np.ascontiguousarray(pixels).ravel())
    return image


def _gradient(name, colorspace):
    import numpy as np
    import blinder

    width = 32
    image = blinder.data.images.new(name, width, width, alpha=True)
    image.colorspace_settings.name = colorspace
    pixels = np.zeros((width, width, 4), dtype=np.float32)
    pixels[..., 0] = (np.arange(width) + 0.5) / width
    pixels[..., 3] = 1.0
    image.pixels.foreach_set(np.ascontiguousarray(pixels).ravel())
    return image


def _read_png(path):
    import numpy as np
    import blinder

    image = blinder.data.images.load(path)
    try:
        width, height = map(int, image.size)
        buffer = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buffer)
        return buffer.reshape(height, width, 4)
    finally:
        blinder.data.images.remove(image)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_pack_host_")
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
        if proc.returncode != 0 or "material_pack_test:" not in proc.stdout:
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
            print("material_pack_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_pack_test: ORM, MaterialX, bleed, and export passed")
        return 0
    test_material_pack()
    print("material_pack_test: ORM, MaterialX, bleed, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_pack_test FAILED: {exc}", file=sys.stderr)
        raise
