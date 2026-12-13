#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check fixed attachments on a moving lamp LOD and deliberately ambiguous sheets."""

import json
import math
from pathlib import Path
import sys

from agent_e2e_test import McpClient


def lamp(call):
    spec = json.loads((Path(__file__).parent / "fixtures/task_lamp.blinder.json").read_text())
    shade = next(obj for obj in spec["objects"] if obj["name"] == "Shade")
    low = dict(shade, name="Low", params=dict(shade["params"], segments=12))
    spec["objects"].append(low)
    spec["runtime"]["nodes"].append({"name": "Low", "id": "lamp.low", "components": {}})
    call("blinder_compile_scene", spec=spec, clear=True)
    hit = call("blinder_probe_pixels", targets=["Shade"], pixels=[[350.5, 142.5]],
               projection=[[1000, 0, 0, 256], [0, 0, -1000, 512], [0, 0, 0, 1]], direction=[0, 1, 0])["hits"][0]
    assert hit["id"] == "lamp.head" and hit["material"] == "Enamel"
    frames = [1 + i * .5 for i in range(49)]
    request = dict(anchors=[hit["anchor"]], target="Low", bind_frame=1, frames=frames,
                   max_distance=.003, max_normal_degrees=15)
    result = call("blinder_transfer_anchors", **request)["results"][0]
    assert result["status"] == "ok" and result["anchor"]["id"] == "lamp.low", result
    assert result["anchor"]["topology"] != hit["anchor"]["topology"]
    samples = call("blinder_track_anchors", anchors=[hit["anchor"], result["anchor"]], frames=frames)["samples"]
    gaps, tilts = [], []
    for sample in samples:
        a, b = sample["points"]
        theta = math.radians(60 * (sample["frame"] - 1) / 24)
        x, y, z = hit["location"]
        expected = [x * math.cos(theta) + (z - .36) * math.sin(theta), y,
                    .36 - x * math.sin(theta) + (z - .36) * math.cos(theta)]
        assert math.dist(a["location"], expected) < 1e-6
        gaps.append(math.dist(a["location"], b["location"]))
        tilts.append(math.degrees(math.acos(sum(x * y for x, y in zip(a["normal"], b["normal"])))))
    assert 0 < max(gaps) <= .003 and abs(result["max_distance"] - max(gaps)) < 1e-8
    assert 0 < max(tilts) <= 15 and abs(result["max_normal_degrees"] - max(tilts)) < 1e-5
    print("Lamp frames, peak gap (m), peak tilt (degrees):", len(samples), max(gaps), max(tilts))
    for limit in ({"max_distance": 1e-6}, {"max_normal_degrees": .01}):
        failed = call("blinder_transfer_anchors", **{**request, **limit})["results"][0]
        assert failed["status"] == "lost" and "anchor" not in failed, failed

    # Both endpoints match. A slipping joint halfway through must still invalidate the transfer.
    spec["animation"].append({
        "type": "keyframes", "target": "Low",
        "keyframes": [{"frame": frame, "location": [.075, offset, .36]}
                      for frame, offset in ((1, 0), (13, .02), (25, 0))],
    })
    call("blinder_compile_scene", spec=spec, clear=True)
    for frames, expected in (([1, 25], "ok"), ([1, 13, 25], "lost")):
        result = call("blinder_transfer_anchors", **dict(request, frames=frames))["results"][0]
        assert result["status"] == expected, result
        if expected == "lost":
            assert result["failed_frame"] == 13 and "anchor" not in result


def sheets(call):
    vertices = [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]]
    faces = [[0, 1, 2], [0, 2, 3]]
    uvs = [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]]
    sheet = {"kind": "mesh", "verts": vertices, "faces": faces, "uvs": uvs}
    stacked = {"kind": "mesh", "verts": vertices + [[x, y, .0001] for x, y, _ in vertices],
               "faces": faces + [[4, 5, 6], [4, 6, 7]]}
    spec = {"name": "Sheets", "schema_version": "1.0", "objects": [
        dict(sheet, name="Source"), dict(sheet, name="Flat"),
        dict(sheet, name="Seam", uvs=uvs[:3] + [[.5, 0], [1, .5], [0, 1]]),
        dict(stacked, name="Double"),
        dict(sheet, name="Flipped", faces=[f[::-1] for f in faces], uvs=uvs[:3][::-1] + uvs[3:][::-1]),
        dict(sheet, name="Split", material_slots=["Red", "Blue"], face_materials=[0, 1]),
    ]}
    spec["materials"] = {name: {"pbr": {"roughness": v}} for name, v in (("Red", .3), ("Blue", .8))}
    call("blinder_compile_scene", spec=spec, clear=True)
    hits = call("blinder_probe_pixels", pixels=[[100, 100], [151, 100]], targets=["Source"],
                projection=[[100, 0, 0, 100], [0, 100, 0, 100], [0, 0, 0, 1]], direction=[0, 0, -1])["hits"]
    for target, wanted in (("Flat", ["ok", "ok"]), ("Seam", ["ambiguous", "ok"]), ("Split", ["ambiguous", "ok"]),
                           ("Double", ["ambiguous", "ambiguous"]), ("Flipped", ["lost", "lost"])):
        results = call("blinder_transfer_anchors", target=target, anchors=[h["anchor"] for h in hits],
                       max_distance=.001, ambiguity_distance=.0002)["results"]
        assert [r["status"] for r in results] == wanted, (target, results)
        assert all(("anchor" in r) == (r["status"] == "ok") for r in results)
    for target, status in (("Flat", "ok"), ("Double", "ok"), ("Seam", "ambiguous"), ("Split", "ambiguous")):
        row, = call("blinder_transfer_anchors", target=target, anchors=[hits[0]["anchor"]],
                    max_distance=.001, ambiguity_distance=0)["results"]
        assert row["status"] == status, (target, row)


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--compact", "--no-python")

    def invoke(operation, **arguments):
        return client.tool("blinder_invoke", {"operation": operation, "arguments": arguments})[0]

    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        lamp(invoke)
        sheets(invoke)
    finally:
        client.close()
