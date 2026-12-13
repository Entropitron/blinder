#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Inspect occlusion, interpolated UVs and a revision-guarded finish repair."""

import math
import sys

from agent_e2e_test import McpClient


def check(client):
    panel = {
        "kind": "mesh", "verts": [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]],
        "faces": [[0, 1, 2, 3]], "uvs": [[0, 0], [1, 0], [1, 1], [0, 1]],
    }
    spec = {
        "schema_version": "1.0", "name": "Panels",
        "objects": [dict(panel, name="Back", location=[0, 0, -2]),
                    dict(panel, name="Front", material="Red/Blue~", location=[0, 0, 1])],
        "materials": {"Red/Blue~": {"pbr": {"roughness": .4}}},
        "runtime": {"scene": {"id": "case", "components": {}},
                    "nodes": [{"name": "Front", "id": "case.front", "components": {}}]},
    }
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    perspective = [[200, 0, -100, 300], [0, -200, -100, 300], [0, 0, -1, 3]]
    ortho = [[100, 0, 0, 100], [0, -100, 0, 100], [0, 0, 0, 1]]

    def probe(projection, **options):
        return client.tool("blinder_probe_pixels", {
            "projection": projection, "pixels": [[150, 75], [500, 500]], **options,
        })[0]

    result = probe(perspective)
    for record in (result, probe(ortho, direction=[0, 0, -1])):
        hit, miss = record["hits"]
        assert miss is None
        assert hit["object"] == "Front" and hit["id"] == "case.front" and hit["face"] == 0, hit
        assert hit["recipe"] == {"pointer": "/objects/1", "kind": "mesh", "match": "runtime_id"}
        assert hit["finish"]["pointer"] == "/materials/Red~1Blue~0"
        assert hit["finish"]["pbr_channels"] == ["roughness"]
        assert math.dist(hit["location"], [.5, .25, 1]) < 1e-6
        assert math.dist(hit["uv"], [.75, .625]) < 1e-6
        assert abs(sum(hit["barycentric"]) - 1) < 1e-6
    for options in ({"direction": [0, 0, 1]}, {"direction": [0, 0, -1], "targets": ["Back"]}):
        hit = probe(ortho, **options)["hits"][0]
        assert hit["object"] == "Back" and hit["id"] is None and hit["material"] is None
    change = {"materials": {result["hits"][0]["material"]: {"pbr": {"roughness": .8}}},
              "expected_revision": result["revision"]}
    repair, _ = client.tool("blinder_revise_materials", change)
    assert repair["objects"] == ["Front"] and repair["revision"] != result["revision"]
    assert probe(perspective)["revision"] == repair["revision"]
    back = probe(ortho, direction=[0, 0, -1], targets=["Back"])["hits"][0]
    anchors = [result["hits"][0]["anchor"], back["anchor"]]
    live, _ = client.tool("blinder_track_anchors", {"anchors": anchors})
    assert live["revision"] == repair["revision"]
    assert [p["status"] for p in live["samples"][0]["points"]] == ["ok", "ok"]
    stale = client.call("tools/call", {"name": "blinder_revise_materials", "arguments": change})
    assert stale["result"]["isError"]
    for options in ({}, {"direction": [1, 0, 0]}):
        bad = client.call("tools/call", {"name": "blinder_probe_pixels",
                          "arguments": {"projection": ortho, "pixels": [[100, 100]], **options}})
        assert bad["result"]["isError"]
    return spec, anchors


def restart(client, spec, anchors):
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    points = client.tool("blinder_track_anchors", {"anchors": anchors})[0]["samples"][0]["points"]
    assert points[0]["status"] == "ok" and math.dist(points[0]["normal"], [0, 0, 1]) < 1e-6
    assert points[1]["status"] == "lost"  # Same name and connectivity, no runtime ID.
    # Arbitrary edits can bypass the recipe's uniqueness constraints.
    assert client.tool("blinder_run_python", {"code": (
        "copy = blinder.data.objects['Front'].copy()\n"
        "blinder.context.collection.objects.link(copy)"
    )})[0]["ok"]
    points = client.tool("blinder_track_anchors", {"anchors": anchors})[0]["samples"][0]["points"]
    assert points[0]["status"] == "ambiguous"


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        spec, anchors = check(client)
    finally:
        client.close()
    client = McpClient(sys.argv[1])
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        restart(client, spec, anchors)
    finally:
        client.close()
