#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample skinned glTF vertices in world metres and compare them to the skinning equation.

Carrier moves in LINEAR from the origin to (2, 0, 0). Hip and Tip hang under it.
Skin is a sibling with its own translation and scale, which the equation ignores.
Node morph weight 0.5 overrides the mesh default of 0, and morphs run before skin.
Vertex 0 mixes both joints with normalized unsigned-byte weights 170 and 85.

Khronos warnings, both expected:
NODE_SKINNED_MESH_NON_ROOT — Skin is not a root, so Carrier is not applied again
as a mesh parent. The same motion arrives once, through the joint globals.
NODE_SKINNED_MESH_LOCAL_TRANSFORMS — Skin's translation and scale do not move vertices.

    python3 tests/blinder/gltf_vertex_skin_test.py /path/to/blinder --consumers
"""

import argparse
import json
import struct
import subprocess
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient
from gltf_core_test import glb, reject
from leather_test import decode_png

ORDER = (2, 0, 2, 1)
SECONDS = (0.0, 0.5, 1.0)
BASE = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
DELTA = ((0.0, 0.0, 0.4), (0.2, 0.0, 0.0), (0.0, 0.2, 0.0))
# The two byte weights (170, 85) sum to 255.
INFLUENCE = ((2 / 3, 1 / 3), (0.0, 1.0), (1.0, 0.0))
WARNINGS = ("NODE_SKINNED_MESH_NON_ROOT", "NODE_SKINNED_MESH_LOCAL_TRANSFORMS")


def vertex(index, t):
    x, y, z = (p + 0.5*d for p, d in zip(BASE[index], DELTA[index]))
    hip = (2*t + z, 1 + y, -x)  # Rotate the morphed point 90° around Y.
    tip = (2*t + x, y, z)  # The tip inverse bind cancels the 1.5 m offset.
    wh, wt = INFLUENCE[index]
    return [wh * a + wt * b for a, b in zip(hip, tip)]


def track(times, animated):
    return [[vertex(index, t if animated else 0.0) for index in ORDER] for t in times]


def fixture():
    data, views, accessors = bytearray(), [], []

    def add(payload, kind, count, code, lo=None, hi=None, target=None, **extra):
        data.extend(bytes(-len(data) % 4))
        view = {"buffer": 0, "byteOffset": len(data), "byteLength": len(payload)}
        if target:
            view["target"] = target
        views.append(view)
        data.extend(payload)
        accessor = {"bufferView": len(views) - 1, "componentType": code, "count": count, "type": kind, **extra}
        if lo is not None:
            accessor["min"], accessor["max"] = lo, hi
        accessors.append(accessor)
        return len(accessors) - 1

    positions = add(struct.pack("<9f", *[v for p in BASE for v in p]), "VEC3", 3, 5126, [0, 0, 0], [1, 1, 1], 34962)
    morph = add(struct.pack("<9f", *[v for p in DELTA for v in p]), "VEC3", 3, 5126, [0, 0, 0], [0.2, 0.2, 0.4], 34962)
    indices = add(struct.pack("<3H", 0, 1, 2), "SCALAR", 3, 5123, [0], [2], 34963)
    joints = add(bytes([0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0]), "VEC4", 3, 5121, [0, 0, 0, 0], [1, 1, 0, 0], 34962)
    weights = add(bytes([170, 85, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0]), "VEC4", 3, 5121,
                  target=34962, normalized=True)
    inverse = add(struct.pack("<32f", 0, 0, -1, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1,
                              1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, -1.5, 0, 1), "MAT4", 2, 5126)
    times = add(struct.pack("<2f", 0, 1), "SCALAR", 2, 5126, [0], [1])
    translation = add(struct.pack("<6f", 0, 0, 0, 2, 0, 0), "VEC3", 2, 5126, [0, 0, 0], [2, 0, 0])
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [
            {"name": "Carrier", "children": [1, 3]},
            {"name": "Hip", "translation": [0, 1, 0], "children": [2]},
            {"name": "Tip", "translation": [0, 0.5, 0]},
            {"name": "Skin", "mesh": 0, "skin": 0, "weights": [0.5],
             "translation": [8, 3, 1], "scale": [4, 2, 2]},
        ],
        "skins": [{"skeleton": 0, "joints": [1, 2], "inverseBindMatrices": inverse}],
        "meshes": [{"name": "Skin", "weights": [0], "extras": {"targetNames": ["Bulge"]}, "primitives": [{
            "attributes": {"POSITION": positions, "JOINTS_0": joints, "WEIGHTS_0": weights},
            "targets": [{"POSITION": morph}], "indices": indices,
        }]}],
        "animations": [{"name": "Lift", "channels": [
            {"sampler": 0, "target": {"node": 0, "path": "translation"}}],
            "samplers": [{"input": times, "output": translation, "interpolation": "LINEAR"}]}],
        "buffers": [{"byteLength": len(data)}], "bufferViews": views, "accessors": accessors,
    }
    return glb(doc, bytes(data))


def close(found, expected):
    for row, want in zip(found, expected, strict=True):
        for got, point in zip(row, want, strict=True):
            assert all(abs(a - b) < 1e-5 for a, b in zip(got, point, strict=True)), (got, point)


def check(client, path):
    args = {"filepath": str(path), "node": 3, "vertices": list(ORDER), "seconds": list(SECONDS)}
    tool = "blinder_sample_gltf_vertices"
    animated = client.tool(tool, dict(args, animation=0, primitive=0))[0]
    implied = client.tool(tool, dict(args, animation=0))[0]
    static = client.tool(tool, args)[0]
    assert animated["positions"] == implied["positions"]
    assert animated["space"] == "gltf_world" and animated["up_axis"] == "Y" and animated["unit"] == "m"
    close(animated["positions"], track(SECONDS, True))
    close(static["positions"], track(SECONDS, False))
    # Project X and glTF Z after undoing the file's Y-up convention. Use
    # direct half-plane tests at pixel centers, independent of scanline spans.
    projection = {"gltf_path": str(path), "resolution": [104, 36],
                  "projection": [[32, 0, 0, 2.13], [0, -32, 0, 30.17], [0, 0, 0, 1]],
                  "output": str(path.parent / "rejected.png")}
    for incomplete in ({}, {"gltf_seconds": .25}, {"gltf_animation": 0},
                       {"gltf_animation": 1, "gltf_seconds": .25}):
        reject(client, "project_silhouette", **projection, **incomplete)
    for t in (0, .275, .5, 1, 1.5):
        output = path.parent / f"pose-{t}.png"
        client.tool("blinder_project_silhouette", dict(projection, gltf_animation=0, gltf_seconds=t,
                                                       output=str(output)))
        corners = [(32*x + 2.13, 32*z + 30.17) for x, _, z in (vertex(i, min(1, t)) for i in range(3))]
        rows = decode_png(output)[-1]
        for y, row in enumerate(rows):
            for x, pixel in enumerate(row):
                side = [(u - a)*(y + .5 - b) - (v - b)*(x + .5 - a)
                        for (a, b), (u, v) in zip(corners, corners[1:] + corners[:1])]
                assert bool(pixel) == (min(side) > 0 or max(side) < 0), (t, x, y, side)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "skin.glb"
        path.write_bytes(fixture())
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            check(client, path)
        finally:
            client.close()
        if args.consumers:
            expected = root / "expected.json"
            expected.write_text(json.dumps({
                "order": ORDER, "seconds": SECONDS, "warnings": WARNINGS,
                "animated": track(SECONDS, True), "rest": track(SECONDS, False),
            }))
            subprocess.run(["node", Path(__file__).parent / "consumers/gltf_vertex_skin.mjs", path, expected],
                           check=True, timeout=60)
            print("Expected Khronos warnings: " + "; ".join(WARNINGS))
    print("glTF vertex skin ok")


if __name__ == "__main__":
    main()
