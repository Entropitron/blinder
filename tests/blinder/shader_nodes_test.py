#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shader nodes restored from the #52 cut: USD UV Map, Displacement, and glTF unlit.

Usage:
    python3 tests/blinder/shader_nodes_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import struct
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TEAPOT = ROOT / "tests/scenes/teapot/Teapot.usd"
VASE = ROOT / "tests/scenes/antique_ceramic_vase_01/antique_ceramic_vase_01_1k.usdc"

DISPLACEMENT_USD = """\
#usda 1.0
(
    defaultPrim = "World"
    metersPerUnit = 1
    upAxis = "Y"
)

def Xform "World"
{
    def Mesh "Plate"
    {
        int[] faceVertexCounts = [4]
        int[] faceVertexIndices = [0, 1, 2, 3]
        point3f[] points = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]
        rel material:binding = </World/Mat>
    }

    def Material "Mat"
    {
        token outputs:surface.connect = </World/Mat/Preview.outputs:surface>
        token outputs:displacement.connect = </World/Mat/Preview.outputs:displacement>

        def Shader "Preview"
        {
            uniform token info:id = "UsdPreviewSurface"
            color3f inputs:diffuseColor = (0.8, 0.2, 0.1)
            float inputs:displacement = 0.25
            token outputs:surface
            token outputs:displacement
        }
    }
}
"""


def _gltf_unlit_vertex_color() -> dict:
    """One triangle, COLOR_0, and a KHR_materials_unlit material."""
    positions = struct.pack(
        "<9f",
        0.0, 0.0, 0.0,
        1.0, 0.0, 0.0,
        0.0, 1.0, 0.0,
    )
    colors = struct.pack(
        "<12f",
        1.0, 0.0, 0.0, 1.0,
        0.0, 1.0, 0.0, 1.0,
        0.0, 0.0, 1.0, 1.0,
    )
    indices = struct.pack("<3H", 0, 1, 2)
    blob = positions + colors + indices
    return {
        "asset": {"version": "2.0"},
        "extensionsUsed": ["KHR_materials_unlit"],
        "extensionsRequired": ["KHR_materials_unlit"],
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "materials": [
            {
                "name": "UnlitVC",
                "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1]},
                "extensions": {"KHR_materials_unlit": {}},
            }
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "COLOR_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 0],
            },
            {
                "bufferView": 1,
                "componentType": 5126,
                "count": 3,
                "type": "VEC4",
            },
            {
                "bufferView": 2,
                "componentType": 5123,
                "count": 3,
                "type": "SCALAR",
            },
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(positions)},
            {"buffer": 0, "byteOffset": len(positions), "byteLength": len(colors)},
            {
                "buffer": 0,
                "byteOffset": len(positions) + len(colors),
                "byteLength": len(indices),
            },
        ],
        "buffers": [
            {
                "byteLength": len(blob),
                "uri": "data:application/octet-stream;base64," + base64.b64encode(blob).decode("ascii"),
            }
        ],
    }


PROBE = r"""
import json
import blinder

def describe(material_name):
    mat = blinder.data.materials[material_name]
    nodes = []
    for node in mat.node_tree.nodes:
        rec = {"type": node.bl_idname}
        if node.bl_idname == "ShaderNodeUVMap":
            rec["uv_map"] = node.uv_map
        if node.bl_idname == "ShaderNodeAttribute":
            rec["attribute_name"] = node.attribute_name
        nodes.append(rec)
    return nodes

report = {}

blinder.import_asset(__TEAPOT__)
report["teapot"] = describe("PorcelainFlowers")
blinder.clear_scene()

blinder.import_asset(__VASE__)
report["vase"] = describe("antique_ceramic_vase_01")
blinder.clear_scene()

blinder.import_asset(__DISP__)
disp_names = sorted(mat.name for mat in blinder.data.materials)
report["displacement_materials"] = disp_names
report["displacement"] = {name: describe(name) for name in disp_names}
blinder.clear_scene()

blinder.import_asset(__GLTF__)
gltf_names = sorted(mat.name for mat in blinder.data.materials)
report["gltf_materials"] = gltf_names
report["gltf"] = {name: describe(name) for name in gltf_names}

print("SHADER_NODES_JSON:" + json.dumps(report))
"""


def run_probe(blinder_bin: str, disp_path: str, gltf_path: str) -> dict:
    code = (
        PROBE.replace("__TEAPOT__", json.dumps(str(TEAPOT)))
        .replace("__VASE__", json.dumps(str(VASE)))
        .replace("__DISP__", json.dumps(disp_path))
        .replace("__GLTF__", json.dumps(gltf_path))
    )
    tmp = tempfile.mkdtemp(prefix="blinder_shader_nodes_")
    script = os.path.join(tmp, "probe.py")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(textwrap.dedent(code))
    proc = subprocess.run(
        [blinder_bin, "--python", script],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"probe failed rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    for line in proc.stdout.splitlines():
        if line.startswith("SHADER_NODES_JSON:"):
            return json.loads(line[len("SHADER_NODES_JSON:") :])
    raise AssertionError(f"missing probe marker\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


def _types(nodes: list[dict]) -> set[str]:
    return {node["type"] for node in nodes}


def test_restored_shader_import(blinder_bin: str) -> None:
    with tempfile.TemporaryDirectory(prefix="blinder_shader_fix_") as tmp:
        disp = os.path.join(tmp, "displacement.usda")
        gltf = os.path.join(tmp, "unlit_vcolor.gltf")
        with open(disp, "w", encoding="utf-8") as handle:
            handle.write(DISPLACEMENT_USD)
        with open(gltf, "w", encoding="utf-8") as handle:
            json.dump(_gltf_unlit_vertex_color(), handle)
        report = run_probe(blinder_bin, disp, gltf)

    teapot_uv = [node for node in report["teapot"] if node["type"] == "ShaderNodeUVMap"]
    assert teapot_uv, report["teapot"]
    assert teapot_uv[0]["uv_map"] == "st", teapot_uv

    vase_uv = [node for node in report["vase"] if node["type"] == "ShaderNodeUVMap"]
    assert vase_uv, report["vase"]
    assert vase_uv[0]["uv_map"] == "st", vase_uv

    disp_nodes = []
    for nodes in report["displacement"].values():
        disp_nodes.extend(nodes)
    assert "ShaderNodeDisplacement" in _types(disp_nodes), report["displacement"]

    gltf_nodes = []
    for nodes in report["gltf"].values():
        gltf_nodes.extend(nodes)
    gltf_types = _types(gltf_nodes)
    for required in (
        "ShaderNodeAttribute",
        "ShaderNodeLightPath",
        "ShaderNodeBsdfTransparent",
        "ShaderNodeMixShader",
    ):
        assert required in gltf_types, (required, report["gltf"])
    attributes = [node for node in gltf_nodes if node["type"] == "ShaderNodeAttribute"]
    assert attributes and attributes[0]["attribute_name"] == "Color", attributes

    print(
        "[PASS] restored shader import: UV Map st on teapot and vase, "
        "Displacement from UsdPreviewSurface, glTF COLOR_0 Attribute plus unlit Light Path"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Check restored shader nodes on USD and glTF import.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2
    test_restored_shader_import(args.blinder_bin)
    print("All restored shader node tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
