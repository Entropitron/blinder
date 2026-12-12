#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Camera calibration without known poses, focal length or non-planar anchors."""

import math
import random
import sys

from agent_e2e_test import McpClient


def camera(name, tilt, yaw, *, focal=1437, noise=.2, units=1):
    rng = random.Random(name)
    s, c = math.sin(tilt), math.cos(tilt)
    u, v = math.sin(yaw), math.cos(yaw)

    def project(x, y, z=0):
        x, y = v*x-u*y, u*x+v*y
        scale = focal / (.86 + s*y + c*z)
        return [680 + scale*(x+.01), 460 + scale*(c*y-s*z-.02)]

    xy = [[.053*i, .072*j] for i in range(-4, 5) for j in range(-2, 3)]
    pixels = [[k+rng.gauss(0, noise) for k in project(*p)] for p in xy]
    for i in range(2, 12):
        pixels[i] = [rng.uniform(0, 1360), rng.uniform(0, 920)]
    return {"name": name, "board_xy": [[x*units, y*units] for x, y in xy], "pixels": pixels}, project


def check(client):
    def solve(views, **options):
        return client.tool("blinder_fit_board", {"views": views, "resolution": [1360, 920], **options})[0]

    for units in (1, 1000):
        views, projections = zip(*(camera(str(i), tilt, i*.9, units=units)
                                   for i, tilt in enumerate((.75, -.65, 1.08, 0))))
        result = solve(views, sigma_px=.2)
        assert abs(result["focal_px"] - 1437) < 2 and result["rms_px"] < .4, result
        assert 0 < result["sigma_focal_px"] < 2
        assert len(result["views"]) == 4 and not result["rejected_views"]
        for view, project in zip(result["views"], projections):
            assert view["rejected_indices"] == list(range(2, 12))
            # No points off the board were used at fit time.
            point = [.064, -.03, -.24]
            x, y, z = [sum(a*b for a, b in zip(row, [*(p*units for p in point), 1]))
                       for row in view["projection"]]
            assert math.dist(project(*point), [x/z, y/z]) < 1
        assert math.isclose(solve(views, sigma_px=.6)["sigma_focal_px"], 3*result["sigma_focal_px"])
        bad, _ = camera("zoom", .75, .5, focal=2050, units=units)
        mixed = solve([*views, bad])
        assert set(mixed["rejected_views"]) == {"zoom"}, mixed
        assert abs(mixed["focal_px"] - 1437) < 2

    flat = [camera(str(i), 0, i, noise=0)[0] for i in range(2)]
    for invalid in (flat, [views[0], views[0]], [views[0], bad],
                    [views[0], dict(bad, pixels=bad["pixels"][:9])]):
        reply = client.call("tools/call", {"name": "blinder_fit_board",
                            "arguments": {"views": invalid, "resolution": [1360, 920]}})
        assert reply["result"]["isError"], reply


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(client)
    finally:
        client.close()
