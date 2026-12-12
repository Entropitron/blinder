#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native clips: reference math plus independent animated material and morph playback."""

import argparse
import math
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb, reject


def fixture():
    data = struct.pack("<27f", 0, 0, 0, 1, 0, 0, 0, 1, 0, *([0, 0, .5] * 3), *([.25, 0, 0] * 3))
    return glb({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "Flag", "mesh": 0}],
        "meshes": [{"weights": [0, 0], "primitives": [{"attributes": {"POSITION": 0}, "material": 0,
                                                          "targets": [{"POSITION": 1}, {"POSITION": 2}]}]}],
        "materials": [{"name": "Silk", "pbrMetallicRoughness": {"roughnessFactor": .25}}],
        "accessors": [{"bufferView": i, "componentType": 5126, "type": "VEC3", "count": 3,
                       "min": lo, "max": hi} for i, (lo, hi) in enumerate([
                           ([0, 0, 0], [1, 1, 0]), ([0, 0, .5], [0, 0, .5]), ([.25, 0, 0], [.25, 0, 0])])],
        "bufferViews": [{"buffer": 0, "byteOffset": 36*i, "byteLength": 36, "target": 34962} for i in range(3)],
        "buffers": [{"byteLength": len(data)}],
    }, data)


def test(client, root):
    src, dst = root / "flag.glb", root / "change.glb"
    src.write_bytes(fixture())
    revision = client.tool("blinder_inspect_gltf", {"filepath": str(src)})[0]["sha256"]
    args = {"filepath": str(src), "output": str(dst), "expected_sha256": revision, "strict": True}
    material = "/materials/0/pbrMetallicRoughness/roughnessFactor"
    turn, shift, shape, size = ["/nodes/0/" + kind for kind in ("rotation", "translation", "weights", "scale")]
    zero = [0, 0, 0]
    channels = [
        {"path": turn, "times": [0, 2], "values": [[0, 0, 0, 1], [0, 0, -math.sqrt(.75), -.5]]},
        {"path": shape, "times": [0, 2], "values": [[0, 1], [1, 0]]},
        {"path": shift, "times": [0, 2], "interpolation": "CUBICSPLINE",
         "values": [zero, zero, [1, 0, 0], zero, [2, 0, 0], zero]},
        {"path": size, "times": [0, 1, 2], "interpolation": "STEP", "values": [[1]*3, [2]*3, [1]*3]},
        {"path": material, "times": [0, 2], "values": [[.25], [.75]]},
    ]
    for bad in ([channels[0]] * 2, [{**channels[1], "times": [1, 1+1e-10]}],
                [{**channels[2], "values": [zero, zero]}], [{**channels[0], "values": [[0]*4, [0]*4]}],
                [{**channels[4], "path": "/materials/0/emissiveFactor"}]):
        reject(client, "derive_gltf", **args, add_animation={"name": "Bad", "channels": bad})
        assert not dst.exists()
    result = client.tool("blinder_derive_gltf", {
        **args, "add_animation": {"name": "Change", "channels": channels},
    })[0]
    assert result["added_animation"] == 0 and src.read_bytes() == fixture()
    seconds = [-1] + [i / 8 for i in range(17)] + [3]
    request = {"filepath": str(dst), "animation": 0, "seconds": seconds}
    samples = client.tool("blinder_sample_gltf", request)[0]["channels"]
    for i, t in enumerate(seconds):
        u = max(0, min(1, t / 2))
        assert abs(samples[turn][i][2] - (math.sin(u * math.pi / 3) if u < 1 else -math.sqrt(.75))) < 1e-6
        assert samples[shape][i] == [u, 1-u]
        assert samples[size][i] == ([2]*3 if .5 <= u < 1 else [1]*3)
        assert samples[shift][i] == [2*u*(1 + u - u*u), 0, 0]
        assert samples[material][i] == [.25 + .5*u]
    assert client.tool("blinder_sample_gltf", {**request, "paths": [shape]})[0]["channels"] == {shape: samples[shape]}
    reject(client, "sample_gltf", **request, paths=["/nodes/5/scale"])
    reject(client, "derive_gltf", filepath=str(dst), expected_sha256=result["sha256"], output=str(root / "bad.glb"),
           materials=[{"index": 0, "roughnessFactor": .6}])
    return dst


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            path = test(client, Path(tmp))
        finally:
            client.close()
        if args.consumers:
            subprocess.run(["node", Path(__file__).parent / "consumers/gltf_animation.mjs", path], check=True)
    print("glTF clip ok")
