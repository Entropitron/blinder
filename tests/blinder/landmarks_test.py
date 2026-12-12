#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure calibrated multiview reconstruction through MCP, with no arbitrary Python."""

import math
import sys

from agent_e2e_test import McpClient


def check(client):
    def solve(views, **options):
        return client.tool("blinder_triangulate_landmarks", {"views": views, **options})[0]

    # Orthographic measurements in centimetres; camera scales differ.
    front = {"name": "front", "projection": [[4, 0, 0, 0], [0, 0, -4, 200], [0, 0, 0, 1]],
             "pixels": {"base": [40, 200], "top": [40, 32], "hidden": [12, 34]}}
    side = {"name": "side", "projection": [[0, 8, 0, 0], [0, 0, -8, 400], [0, 0, 0, 2]],
            "pixels": {"base": [16, 200], "top": [16, 32]}}
    baseline = [front, side]
    unknown = solve(baseline)
    assert unknown["scale"] is None and unknown["unresolved"] == {"hidden": "need_two_views"}
    calibrated = solve(baseline, measurement={"between": ["base", "top"], "meters": .42, "sigma_meters": .001})
    assert math.dist(calibrated["points"]["top"]["xyz"], [10, 4, 42]) < 1e-9
    assert math.dist(calibrated["points"]["top"]["sigma_xyz"], [.25, .25, .25/math.sqrt(2)]) < 1e-9
    assert math.isclose(calibrated["scale"]["meters_per_unit"], .01)
    expected = math.hypot(.0025, .001) / 42
    assert math.isclose(calibrated["scale"]["sigma_meters_per_unit"], expected)
    flat = solve([front, dict(front, name="duplicate")])
    assert not flat["points"] and "degenerate" in flat["unresolved"]["base"]
    conflict = solve([front, dict(side, pixels={"top": [16, 180]})])
    assert not conflict["points"]

    def camera(offset):
        return {"name": str(offset), "projection": [[500, 0, 320, -500*offset], [0, -500, 240, 0], [0, 0, 1, 0]],
                "pixels": {"tip": [320 + 500*(.2-offset)/4, 240 - 500*.1/4]}}

    normal = solve([camera(0), camera(1)])
    narrow = solve([camera(0), camera(.01)])
    assert narrow["points"]["tip"]["sigma_xyz"][2] > 99 * normal["points"]["tip"]["sigma_xyz"][2]
    # Two mutually incompatible depth estimates with the same vote count.
    ambiguous = solve([camera(0), camera(1), dict(camera(2), pixels={"tip": [100, 227.5]})],
                      threshold_px=.1)
    assert ambiguous["unresolved"]["tip"] == "ambiguous_consensus", ambiguous
    views = [camera(i) for i in range(4)]
    views[2]["pixels"]["tip"][1] += 70
    point = solve(views)["points"]["tip"]
    assert math.dist(point["xyz"], [.2, .1, 4]) < 1e-10
    assert not point["observations"]["2"]["inlier"]
    assert math.isclose(point["observations"]["2"]["error_px"], 70)
    assert solve(views[::-1])["points"]["tip"]["rms_px"] < 1e-9
    for arguments in ({"views": [front, front]}, {"views": baseline, "sigma_px": -1},
                      {"views": baseline, "measurement": {"between": ["base", "hidden"], "meters": 1}}):
        result = client.call("tools/call", {"name": "blinder_triangulate_landmarks", "arguments": arguments})
        assert result["result"]["isError"], result


if __name__ == "__main__":
    session = McpClient(sys.argv[1], "--no-python")
    try:
        session.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(session)
    finally:
        session.close()
