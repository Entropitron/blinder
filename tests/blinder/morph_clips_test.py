#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check named GLB takes with simultaneous translation and two keyed expressions."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient


def check(binary, root, consumers):
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_run_python", {"code": """
scene = blinder.context.scene
scene.frame_start, scene.frame_end = 1, 13
scene.render.fps = 24
blinder.ops.mesh.primitive_cube_add()
obj = blinder.context.object
obj.name = "Mask"
obj.data.materials.append(blinder.data.materials.new("Porcelain"))
obj.shape_key_add(name="Basis")
for i, name in enumerate(("Blink", "Smile")):
    key = obj.shape_key_add(name=name, from_mix=False)
    key.data[i].co.z += .5
    for t in range(13):
        key.value = t / 12 if i == 0 else abs(t-6) / 6
        key.keyframe_insert("value", frame=t+1)
for t in range(13):
    obj.location.x = t * .01
    obj.keyframe_insert("location", frame=t+1)
scene.frame_set(1)
"""})
        clips = [{"name": "First", "frame_start": 1, "frame_end": 5},
                 {"name": "Second", "frame_start": 5, "frame_end": 13}]
        request = {"profile": "gltf_game", "clips": clips, "required": ["morphs"]}
        for options in ({"options": {"export_morph": False}}, {"batch_rigid": True}):
            plan, _ = client.tool("blinder_plan_delivery", {**request, **options})
            assert plan["blocked"]
        result, _ = client.tool("blinder_publish_asset", {**request, "output_dir": str(root / "takes")})
        assert result["features_written"]["morphs"] == 1
    finally:
        client.close()

    path = root / "takes/asset.glb"
    raw = path.read_bytes()
    size, = struct.unpack_from("<I", raw, 12)
    doc = json.loads(raw[20:20+size])

    def read(index):
        acc = doc["accessors"][index]
        assert acc["type"] == "SCALAR"
        view = doc["bufferViews"][acc["bufferView"]]
        offset = 28 + size + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return struct.unpack_from(f"<{acc['count']}f", raw, offset)

    for clip, animation in zip(clips, doc["animations"], strict=True):
        assert clip["name"] == animation["name"]
        channel, = [c for c in animation["channels"] if c["target"]["path"] == "weights"]
        sampler = animation["samplers"][channel["sampler"]]
        times, weights = read(sampler["input"]), read(sampler["output"])
        count = clip["frame_end"] - clip["frame_start"] + 1
        assert len(times) == count and len(weights) == 2 * count
        for i, time in enumerate(times):
            t = clip["frame_start"] - 1 + i
            assert abs(time - i / 24) < 1e-6
            assert abs(weights[2*i] - t / 12) < 1e-6 and abs(weights[2*i+1] - abs(t-6) / 6) < 1e-6
    if consumers:
        subprocess.run(["node", Path(__file__).parent / "consumers/morph_clips.mjs", path],
                       check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(args.binary, Path(tmp), args.consumers)
