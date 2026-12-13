#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Surface lock rejects a hinge bend between protected frames and keeps a bend outside them."""

import json
import math
from pathlib import Path
import sys
import tempfile

from agent_e2e_test import McpClient


PROBE = {"targets": ["Shade"], "pixels": [[350.5, 142.5]],
         "projection": [[1000, 0, 0, 256], [0, 0, -1000, 512], [0, 0, 0, 1]], "direction": [0, 1, 0]}
PROTECTED = [1, 13, 25]


def hinge(*pairs):
    return {"keyframes": [{"frame": frame, "rotation_degrees": [0, angle, 0]} for frame, angle in pairs]}


def orbit(location, degrees):
    theta = math.radians(degrees)
    x, y, z = location
    return [x * math.cos(theta) + (z - .36) * math.sin(theta), y,
            .36 - x * math.sin(theta) + (z - .36) * math.cos(theta)]


def check(call, raw):
    spec = json.loads((Path(__file__).parent / "fixtures/task_lamp.blinder.json").read_text())
    call("blinder_compile_scene", spec=spec, clear=True)
    hit = call("blinder_probe_pixels", **PROBE)["hits"][0]
    assert hit["object"] == "Shade" and hit["id"] == "lamp.head" and hit["anchor"]
    anchor = hit["anchor"]
    # Endpoints 0° and 60°. Frame 13 is the linear middle, 30°. Frame 7 is outside the lock samples.
    samples = call("blinder_track_anchors", anchors=[anchor], frames=[1, 7, 13, 25])["samples"]
    original = {sample["frame"]: sample["points"][0]["location"] for sample in samples}
    for frame, angle in ((1, 0), (7, 15), (13, 30), (25, 60)):
        assert math.dist(original[frame], orbit(hit["location"], angle)) < 1e-6, (frame, original[frame])

    def state():
        probed = call("blinder_probe_pixels", **PROBE)
        tracked = call("blinder_track_anchors", anchors=[anchor], frames=[1, 7, 13, 25])
        return {"frame": probed["frame"], "revision": probed["revision"],
                "locations": {sample["frame"]: sample["points"][0]["location"] for sample in tracked["samples"]},
                "tracked_revision": tracked["revision"]}

    before = state()
    assert before["revision"] == before["tracked_revision"]
    bend = hinge((1, 0), (13, 0), (25, 60))  # same endpoints, shade parked at the middle
    limits = {"anchors": [anchor], "frames": PROTECTED, "max_distance": .001, "max_normal_degrees": 1}

    for missing in ("max_distance", "max_normal_degrees"):
        partial = {key: value for key, value in limits.items() if key != missing}
        rejected = raw("blinder_revise_motion", tracks={"Hinge": bend}, surface_lock=partial, preview=True)
        assert rejected["result"]["isError"], missing
        assert missing in rejected["result"]["content"][0]["text"]

    def preview(lock, **edits):
        report = call("blinder_revise_motion", tracks={"Hinge": bend}, surface_lock=lock, preview=True, **edits)
        assert report["before"] == before["revision"] and report["preview"] is True
        assert state() == before
        return report["surface_lock"]

    locked = preview(limits)
    assert locked["ok"] is False and locked["max_distance"] > .001 and locked["max_normal_degrees"] > 1
    violation = locked["first_violation"]
    assert set(violation) >= {"index", "object", "frame", "distance", "normal_degrees"}, violation
    assert violation["index"] == 0 and violation["object"] == "Shade" and violation["frame"] == 13
    assert violation["distance"] > .001 and violation["normal_degrees"] > 1
    print("Middle violation, distance (m), normal (degrees):", violation["distance"], violation["normal_degrees"])

    distance_only = preview({**limits, "max_normal_degrees": 180})
    assert distance_only["ok"] is False
    tripped = distance_only["first_violation"]
    assert tripped["distance"] > .001 >= 0 and tripped["normal_degrees"] <= 180
    assert tripped["distance"] > .001 and tripped["normal_degrees"] <= 180 and tripped["frame"] == 13

    normal_only = preview({**limits, "max_distance": 1})
    assert normal_only["ok"] is False
    tripped = normal_only["first_violation"]
    assert tripped["normal_degrees"] > 1 and tripped["distance"] <= 1 and tripped["frame"] == 13
    print("Distance-only and normal-only:", distance_only["first_violation"]["distance"],
          normal_only["first_violation"]["normal_degrees"])

    components = {"lamp": {"game:event": {"time_seconds": 2.5, "action": "switch"}}}
    failed = raw("blinder_revise_motion", tracks={"Hinge": bend}, components=components,
                 surface_lock=limits, expected_revision=before["revision"])
    assert failed["result"]["isError"]
    assert "Surface lock exceeded" in failed["result"]["content"][0]["text"]
    assert state() == before
    with tempfile.TemporaryDirectory() as directory:
        path = str(Path(directory) / "lamp.blinder.json")
        call("blinder_save_scene", filepath=path)
        saved = json.loads(Path(path).read_text())
    hinge_track = next(track for track in saved["animation"] if track.get("target") == "Hinge")
    assert [key["frame"] for key in hinge_track["keyframes"]] == [1, 25]
    assert saved["runtime"]["scene"]["components"]["game:event"]["time_seconds"] == .5

    # A key between the protected frames does not move frames 1, 13, or 25.
    safe = hinge((1, 0), (7, 80), (13, 30), (25, 60))
    looked = call("blinder_revise_motion", tracks={"Hinge": safe}, surface_lock=limits, preview=True)
    assert looked["surface_lock"]["ok"] is True
    assert looked["surface_lock"]["max_distance"] <= .001
    assert looked["surface_lock"]["max_normal_degrees"] <= 1
    assert "first_violation" not in looked["surface_lock"]
    assert state() == before
    applied = call("blinder_revise_motion", tracks={"Hinge": safe}, surface_lock=limits,
                   expected_revision=before["revision"])
    assert applied["surface_lock"]["ok"] is True and applied["revision"] != before["revision"]
    after = state()
    assert after["frame"] == before["frame"] and after["revision"] == applied["revision"]
    for frame in PROTECTED:
        assert math.dist(after["locations"][frame], original[frame]) < 1e-5, frame
    assert math.dist(after["locations"][7], original[7]) > .01
    print("Safe frame 7 moved (m):", math.dist(after["locations"][7], original[7]))


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--compact", "--no-python")

    def call(operation, **arguments):
        return client.tool("blinder_invoke", {"operation": operation, "arguments": arguments})[0]

    def raw(operation, **arguments):
        return client.call("tools/call", {"name": "blinder_invoke",
                           "arguments": {"operation": operation, "arguments": arguments}})

    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(call, raw)
    finally:
        client.close()
