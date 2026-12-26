#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Melanin hair presets, dual-lobe coat, and glTF extension export.

    python3 tests/blinder/hair_shader_test.py /path/to/blinder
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


def test_hair_shader() -> None:
    import blinder
    from blinder.hair_shader import apply

    presets = (
        "jet_black",
        "chestnut",
        "auburn",
        "blonde",
        "platinum",
        "silver_gray",
        "dyed_ombre",
        "double_coat_animal",
    )
    melanin = {}
    with tempfile.TemporaryDirectory(prefix="blinder_hair_shader_") as tmp:
        for preset in presets:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = apply(str(Path(tmp) / preset), preset=preset, resolution=32, seed=2)
            assert report["ok"] is True, report
            assert report["lobes"] == (2 if preset == "double_coat_animal" else 1), report
            assert "ShaderNodeBsdfHairPrincipled" in report["hair_nodes"], report
            guides = blinder.data.objects[report["guides"]]
            hair = guides.data.materials[0]
            bsdfs = [node for node in hair.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfHairPrincipled"]
            assert bsdfs and all(node.parametrization == "MELANIN" for node in bsdfs), preset
            assert all(node.model == "CHIANG" for node in bsdfs)
            melanin[preset] = float(bsdfs[-1].inputs["Melanin"].default_value)
            if preset == "auburn":
                assert bsdfs[0].inputs["Melanin Redness"].default_value > 0.8
            if preset == "dyed_ombre":
                assert report["albedo_span"] > 0.2, report
                assert any(node.bl_idname == "ShaderNodeTexImage" for node in hair.node_tree.nodes)
            if preset == "double_coat_animal":
                assert len(bsdfs) == 2, bsdfs
                assert "ShaderNodeMixShader" in report["hair_nodes"]
                under = max(bsdfs, key=lambda node: node.inputs["Roughness"].default_value)
                guard = min(bsdfs, key=lambda node: node.inputs["Roughness"].default_value)
                assert under.inputs["Coat"].default_value < guard.inputs["Coat"].default_value
                melanin[preset] = float(guard.inputs["Melanin"].default_value)
            card = blinder.data.objects[report["card"]].data.materials[0]
            shader = next(node for node in card.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
            assert shader.inputs["Anisotropic"].default_value > 0.4
            assert shader.inputs["Sheen Weight"].default_value > 0.1
            assert shader.inputs["Specular IOR Level"].default_value != 0.5
            doc = _glb_json(report["files"]["glb"])
            extensions = set()
            for material in doc.get("materials", []):
                extensions.update((material.get("extensions") or {}).keys())
            for key in ("KHR_materials_anisotropy", "KHR_materials_sheen", "KHR_materials_specular"):
                assert key in extensions, (preset, extensions)
            usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
            assert "Hair_" in usd or "HairCard_" in usd
            for key in ("albedo", "roughness", "melanin", "glb", "usd"):
                assert Path(report["files"][key]).stat().st_size > 32, key
        assert melanin["jet_black"] > melanin["chestnut"] > melanin["blonde"] > melanin["platinum"]

        # Exotic / sci-fi fiber shader driven by ShaderNodeHairInfo.Intercept on a live groom.
        blinder.ops.wm.read_factory_settings(use_empty=True)
        from blinder.groom import groom_on_surface

        blinder.create_cube("FiberHead", size=0.6, calc_uvs=True)
        groom_res = groom_on_surface("FiberHead", count=16, length=0.15, points=4, seed=3)
        exotic = apply(
            str(Path(tmp) / "exotic"),
            preset="platinum",
            resolution=32,
            seed=5,
            name=groom_res["groom_name"],
            root_color=[0.05, 0.08, 0.22],
            tip_color=[0.1, 0.95, 0.85],
            emission_tip_strength=2.5,
            iridescence=0.6,
        )
        assert exotic["ok"] is True, exotic
        assert exotic["groom_name"] == groom_res["groom_name"]
        assert exotic["material_name"] == exotic["hair_material"]
        assert exotic["root_color"] == [0.05, 0.08, 0.22]
        assert exotic["tip_color"] == [0.1, 0.95, 0.85]
        assert exotic["emission_tip_strength"] == 2.5
        assert exotic["iridescence"] == 0.6
        for required_node in (
            "ShaderNodeHairInfo",
            "ShaderNodeValToRGB",
            "ShaderNodeBsdfHairPrincipled",
            "ShaderNodeEmission",
            "ShaderNodeAddShader",
            "ShaderNodeLayerWeight",
        ):
            assert required_node in exotic["hair_nodes"], (required_node, exotic["hair_nodes"])
        groom_obj = blinder.data.objects[groom_res["groom_name"]]
        assert groom_obj.data.materials[0].name == exotic["hair_material"]
        assert groom_obj.material_slots[0].material.name == exotic["hair_material"]
        hair_tree = groom_obj.data.materials[0].node_tree
        hair_bsdf = next(n for n in hair_tree.nodes if n.bl_idname == "ShaderNodeBsdfHairPrincipled")
        assert hair_bsdf.parametrization == "COLOR"
        assert hair_bsdf.inputs["Color"].is_linked


def _glb_json(path: str) -> dict:
    data = Path(path).read_bytes()
    assert data[:4] == b"glTF", path
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + length])


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_hair_shader_host_")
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
        if proc.returncode != 0 or "hair_shader_test:" not in proc.stdout:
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
            print("hair_shader_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("hair_shader_test: melanin presets, dual lobe, and export passed")
        return 0
    test_hair_shader()
    print("hair_shader_test: melanin presets, dual lobe, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"hair_shader_test FAILED: {exc}", file=sys.stderr)
        raise
