#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Track probed triangle anchors through occlusion, identity, and fractional frames."""

import math
import sys

from agent_e2e_test import McpClient

PANEL = {
    "kind": "mesh", "verts": [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]],
    "faces": [[0, 1, 2, 3]], "uvs": [[0, 0], [1, 0], [1, 1], [0, 1]],
}
FLIPPED = dict(PANEL, faces=[[0, 3, 2, 1]])
PERSPECTIVE = [[200, 0, -100, 300], [0, -200, -100, 300], [0, 0, -1, 3]]
ORTHO = [[100, 0, 0, 100], [0, -100, 0, 100], [0, 0, 0, 1]]
PIXEL = [150, 75]
ANCHOR_FIELDS = ("vertices", "barycentric", "id", "object", "face", "topology", "loops", "version")


def scene(name, mesh, *, scene_id="case", node_id="case.front", back=True, animate=False):
    front = dict(mesh, name=name, material="Red/Blue~", location=[0, 0, 1])
    objects = [dict(PANEL, name="Back", location=[0, 0, -2])] if back else []
    objects.append(front)
    spec = {
        "schema_version": "1.0", "name": "Panels", "auto_uv": False,
        "objects": objects,
        "materials": {"Red/Blue~": {"pbr": {"roughness": .4}}},
        "runtime": {"scene": {"id": scene_id, "components": {}},
                    "nodes": [{"name": name, "id": node_id, "components": {}}]},
    }
    if animate:
        spec["animation"] = [{
            "type": "keyframes", "target": name, "interpolation": "LINEAR",
            "keyframes": [
                {"frame": 1, "location": [0, 0, 1]},
                {"frame": 2, "location": [4, 0, 1]},
                {"frame": 3, "location": [0, 0, 5]},
            ],
        }]
    return spec


def compile_scene(client, spec, clear=True):
    client.tool("blinder_compile_scene", {"spec": spec, "clear": clear})


def probe(client, projection, **options):
    result = client.tool("blinder_probe_pixels", {
        "projection": projection, "pixels": [PIXEL], **options,
    })[0]
    return result, result["hits"][0]


def track(client, anchors, **options):
    return client.tool("blinder_track_anchors", {"anchors": anchors, **options})[0]


def near(found, expected, tol=1e-4):
    assert math.dist(found, expected) < tol, (found, expected)


def shifted(origin, dx=0, dz=0):
    return [origin[0] + dx, origin[1], origin[2] + dz]


def check(client):
    compile_scene(client, scene("Front", PANEL, animate=True))
    client.tool("blinder_animate", {"action": "set_frame", "frame": 1})
    front_view, front = probe(client, PERSPECTIVE)
    _, back = probe(client, ORTHO, direction=[0, 0, 1])
    assert front_view["frame"] == 1
    for hit, name, ident, scope in (
            (front, "Front", "case.front", "scene:case"),
            (back, "Back", None, "session:")):
        anchor = hit["anchor"]
        assert [anchor[key] for key in ("object", "id", "face", "version")] == [name, ident, 0, 1]
        assert anchor["scope"].startswith(scope) and set(ANCHOR_FIELDS) <= set(anchor)
        assert len(anchor["vertices"]) == len(anchor["loops"]) == 3
        assert abs(sum(anchor["barycentric"]) - 1) < 1e-6
    assert back["id"] is None

    held = track(client, [front["anchor"], back["anchor"]])["samples"][0]
    assert held["frame"] == 1
    front_now, back_now = held["points"]
    assert front_now["status"] == "ok" and front_now["object"] == "Front" and front_now["id"] == "case.front"
    near(front_now["location"], front["location"])
    near(front_now["uv"], front["uv"])
    assert front_now["material"] == front["material"]
    assert "pixel" not in front_now and "visibility" not in front_now
    assert back_now["status"] == "ok" and back_now["id"] is None and back_now["material"] is None
    assert "pixel" not in back_now and "visibility" not in back_now

    origin = front["location"]
    moved = track(client, [front["anchor"]], frames=[1, 1.5, 2])["samples"]
    assert [sample["frame"] for sample in moved] == [1, 1.5, 2]
    near(moved[0]["points"][0]["location"], origin)
    near(moved[1]["points"][0]["location"], shifted(origin, dx=2))
    near(moved[2]["points"][0]["location"], shifted(origin, dx=4))
    assert probe(client, PERSPECTIVE)[0]["frame"] == 1

    shadow = track(client, [back["anchor"]], frames=[1, 2], projection=ORTHO, direction=[0, 0, -1])["samples"]
    covered, clear = (sample["points"][0] for sample in shadow)
    assert covered["visibility"] == "occluded" and covered["occluder"] == "Front"
    assert clear["visibility"] == "visible" and "occluder" not in clear
    assert all(len(point["pixel"]) == 2 for point in (covered, clear))
    hidden = track(client, [front["anchor"]], frames=[3], projection=PERSPECTIVE)["samples"][0]["points"][0]
    assert hidden["visibility"] == "behind_camera" and hidden["pixel"] is None
    near(hidden["location"], shifted(origin, dz=4))
    assert probe(client, PERSPECTIVE)[0]["frame"] == 1

    # Scene and node IDs survive a renamed recompile. A session-only anchor does not.
    compile_scene(client, scene("Facade", PANEL))
    client.tool("blinder_animate", {"action": "set_frame", "frame": 1})
    renamed, recreated = track(client, [front["anchor"], back["anchor"]])["samples"][0]["points"]
    assert renamed["status"] == "ok" and renamed["object"] == "Facade" and renamed["id"] == "case.front"
    near(renamed["location"], origin)
    assert recreated == {"status": "lost", "reason": "mesh identity not found"}

    compile_scene(client, scene("Facade", FLIPPED))
    changed = track(client, [front["anchor"]])["samples"][0]["points"][0]
    assert changed == {"status": "lost", "reason": "evaluated topology changed"}

    compile_scene(client, scene("Facade", PANEL, scene_id="other"))
    missing = track(client, [front["anchor"]])["samples"][0]["points"][0]
    assert missing["status"] == "lost" and missing["reason"] == "mesh identity not found"

    compile_scene(client, scene("Facade", PANEL))
    twin = scene("Twin", PANEL, back=False)
    twin["objects"][0].pop("material")
    twin["materials"] = {}
    compile_scene(client, twin, clear=False)
    ambiguous = track(client, [front["anchor"]])["samples"][0]["points"][0]
    assert ambiguous["status"] == "ambiguous" and ambiguous["reason"] == "duplicate runtime ID"

    bad = dict(front["anchor"], barycentric=[.2, .2, .2])
    for arguments in ({"anchors": [bad]}, {"anchors": [front["anchor"]], "direction": [0, 0, -1]},
                      {"anchors": [front["anchor"]] * 9, "frames": list(range(512))}):
        reply = client.call("tools/call", {"name": "blinder_track_anchors", "arguments": arguments})
        assert reply["result"]["isError"], reply


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(client)
    finally:
        client.close()
    print("surface anchors ok")
