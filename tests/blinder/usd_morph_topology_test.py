#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise reflected transforms, indexed UV seams and invalid cache controls."""

import sys
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient
from quadruped_test import accessor_values, read_glb


SOURCE = """#usda 1.0
(
    metersPerUnit = 1
    upAxis = "Y"
    timeCodesPerSecond = 30
)
def Xform "Root" {
    double3 xformOp:scale = (-2, 1, 1)
    uniform token[] xformOpOrder = ["xformOp:scale"]
    def Mesh "Sheet" {
        uniform token subdivisionScheme = "none"
        int[] faceVertexCounts = [3,3]
        int[] faceVertexIndices = [0,1,2, 0,2,3]
        texCoord2f[] primvars:st = [(0,0),(1,0),(1,1),(0,1),(0.25,0)] (
            interpolation = "faceVarying"
        )
        int[] primvars:st:indices = [0,1,2, 4,2,3]
        point3f[] points.timeSamples = {
            0: [(0,0,0),(1,0,0),(1,1,0),(0,1,0)],
            3: [(0,0,0),(1,0,0),(1,1,0.1),(0,1,0)]
        }
    }
}
"""


def exercise(client, root):
    path = root / "reflected.usda"
    path.write_text(SOURCE)
    output = root / "seam.glb"
    args = {"filepath": str(path), "prim_path": "/Root/Sheet", "output_path": str(output)}
    name = "blinder_compile_usd_morph"
    over = {**args, "budgets": {"max_triangles": 1}}
    failure = client.call("tools/call", {"name": name, "arguments": over})["result"]
    assert failure["isError"] and "max_triangles" in failure["content"][0]["text"] and not output.exists()
    args["budgets"] = {"max_triangles": 2, "max_draws": 1}
    report, _ = client.tool(name, args)
    assert report["vertices"] == 5 and report["triangles"] == 2
    doc, blob = read_glb(output)
    prim = doc["meshes"][0]["primitives"][0]

    def values(index):
        return accessor_values(doc, blob, index)[0]

    assert values(prim["indices"]) == (0, 3, 2, 1, 4, 3)
    assert values(prim["attributes"]["POSITION"])[6:9] == (-2, 0, 0)
    assert values(prim["attributes"]["NORMAL"]) == (0, 0, 1) * 5
    assert values(prim["attributes"]["TEXCOORD_0"])[:4] == (0, 1, .25, 1)
    for target in prim["targets"]:
        normals = values(target["NORMAL"])
        assert normals[:3] == normals[3:6] and any(normals[:3])

    # Raising the far edge through 0, 0.8 and 1 m fits the three keys
    # with one target, but its first midpoint misses the 3 degree limit.
    turns = root / "turns.usda"
    turns.write_text(SOURCE.replace("3: [(0,0,0),(1,0,0),(1,1,0.1),(0,1,0)]",
                                    "1: [(0,0,0),(1,0,0),(1,1,0.8),(0,1,0.8)],\n"
                                    "            2: [(0,0,0),(1,0,0),(1,1,1),(0,1,1)]"))
    result_path = root / "turns.glb"
    turn_args = {**args, "filepath": str(turns), "output_path": str(result_path)}
    failure = client.call("tools/call", {"name": name, "arguments": {**turn_args, "max_targets": 1}})["result"]
    assert failure["isError"] and "midpoint" in failure["content"][0]["text"] and not result_path.exists()
    report, _ = client.tool(name, turn_args)
    assert 2.46 < report["max_normal_degrees"] < 2.49
    assert report["normal_fit"] == "source" and report["weight_range"] == [0, 1]
    # Each key uses at most one target, but LINEAR interpolation needs two.
    assert report["max_active_targets"] == report["targets"] == 2
    animation, data = read_glb(result_path)
    weights = accessor_values(animation, data, animation["animations"][0]["samplers"][0]["output"])[0]
    assert weights[:2] == (0, 0) and {weights[2:4], weights[4:]} == {(1, 0), (0, 1)}

    # Each invalid source uses a different identifier, independent of the layer registry.
    for number, (old, new, reason) in enumerate((
        ("3: [(0,0,0)", "3: [(0,0,0),(0,0,1)", "point count"),
        ("[0,1,2, 0,2,3]", "[0,1,9, 0,2,3]", "indices"),
        ("= (-2, 1, 1)", ".timeSamples = {0: (1,1,1), 3: (2,1,1)}", "animated transforms"),
        ("= [3,3]", ".timeSamples = {0: [3,3], 3: [3,3]}", "static topology"),
        ("(1,1,0.1)", "(1,1,5)", "midpoint"),
        ("(1,1,0.1),(0,1,0)", "(1,-1,0),(0,-1,0)", "Degenerate"),
    )):
        source = root / f"bad{number}.usda"
        source.write_text(SOURCE.replace(old, new).replace(" .timeSamples", ".timeSamples"))
        dest = root / "absent.glb"
        request = {**args, "filepath": str(source), "output_path": str(dest)}
        result = client.call("tools/call", {"name": name, "arguments": request})["result"]
        assert result["isError"] and reason in result["content"][0]["text"], result
        assert not dest.exists()


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            exercise(client, Path(tmp))
    finally:
        client.close()
