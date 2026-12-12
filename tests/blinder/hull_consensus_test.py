#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Distinguish clipped silhouettes, conflicting evidence and unseen space over MCP."""

from itertools import product
from pathlib import Path
import sys
import tempfile

from agent_e2e_test import McpClient
from reference_project_test import png


def check_framed(client, root):
    # The first mask removes most cells. The next view should only need
    # those cells, but coverage of the last (cropped) view uses all of them.
    path = png(root / "patch.png", lambda x, y: (255 * (19 <= x < 43 and 20 <= y < 42),) * 3)
    cameras = [
        [[48, 0, 8, 8], [0, 48, 8, 8], [0, 0, .25, 1]],
        [[4, 0, 48, 8], [4, 48, 0, 8], [.125, 0, 0, 1]],
        [[88, 8, 0, -12], [0, 8, 48, 8], [0, .25, 0, 1]],
    ]
    n = 16
    views = [{"mask": path, "projection": p} for p in cameras]
    hull = client.tool("blinder_visual_hull", {
        "name": "Framed", "views": views, "resolution": n, "bounds": [[0]*3, [1]*3],
    })[0]
    grid = set(product(((i + .5) / n for i in range(n)), repeat=3))
    active = grid
    for p, report in zip(cameras, hull["views"]):
        visible, supported = set(), set()
        for cell in grid:
            x, y, z = (sum(a*b for a, b in zip(row, (*cell, 1))) for row in p)
            if 0 <= x/z < 64 and 0 <= y/z < 64:
                visible.add(cell)
                if 19 <= x/z < 43 and 20 <= y/z < 42:
                    supported.add(cell)
        assert report["frame_coverage"] == len(visible) / len(grid)
        assert report["unobserved_voxels"] == len(active - visible)
        active = active & supported
        assert report["remaining_voxels"] == len(active)
    assert hull["inferred_volume"] == len(active) / len(grid)


def check(client, root):
    check_framed(client, root)
    square = png(root / "square.png", lambda x, y: (255 * (16 <= x < 48 and 16 <= y < 48),) * 3)
    photo = png(root / "photo.png", lambda x, y: (80, 70, 65)
                if x >= 32 and 16 <= y < 48 and (x, y) != (46, 29) else (12, 8, 9))
    mask = client.tool("blinder_extract_mask", {
        "image": photo, "output": str(root / "crop.png"), "dilate_px": 1, "erode_px": 1,
    })[0]
    assert mask["touched_edges"] == ["right"] and mask["foreground_pixels"] == 32**2
    crop = mask["output"]
    error = png(root / "error.png", lambda x, y: (255 * (x < 8),) * 3)
    x, y, z = [64, 0, 0, 0], [0, 64, 0, 0], [0, 0, 64, 0]
    front = [0, 0, 0, 1]
    views = [{"mask": square, "projection": [a, b, front]} for a, b in ((x, z), (y, z), (x, y))]
    clipped = {"mask": crop, "projection": [[128, 0, 0, 0], z, front]}
    behind = {"mask": square, "projection": [x, z, [0, 0, 0, -1]]}
    conflict = {"mask": error, "projection": [y, x, front]}
    options = {"resolution": 16, "bounds": [[0, 0, 0], [1, 1, 1]]}

    def build(name, cameras, **kwargs):
        return client.tool("blinder_visual_hull", {**options, "name": name, "views": cameras, **kwargs})[0]

    strict = build("Strict", views + [clipped])
    assert strict["inferred_volume"] == .0625
    partial = build("Partial", views + [clipped, behind], consensus={"min_support": 3})
    assert partial["inferred_volume"] == .125
    assert partial["confidence"]["support_histogram"] == [0, 0, 0, 256, 256, 0]
    assert partial["views"][-1]["unobserved_voxels"] == 16**3
    assert partial["views"][-2]["unobserved_voxels"] == 16**3 // 2
    assert partial["confidence"]["retained_with_unseen_views"] == 512
    assert partial["confidence"]["retained_with_contradictions"] == 0
    assert partial["confidence"]["frame_coverage"] == 0

    noisy = views + [clipped, conflict]
    votes = {"min_support": 3, "max_background": 1}
    for extra in ({"consensus": {"min_support": 3}}, {"consensus": {"min_support": 6}},
                  {"consensus": {"min_support": 5, "max_background": 1}},
                  {"consensus": votes, "resolution": 161}, {"surface": "nets", "resolution": 161}):
        reply = client.call("tools/call", {"name": "blinder_visual_hull",
                            "arguments": {**options, "name": "Rounded", "views": noisy, **extra}})
        assert reply["result"]["isError"], reply
    # The bad view only sees a thin strip outside the box. A foreground
    # quorum alone would not reject contradictions on less constrained shapes.
    rounded = build("Rounded", noisy, consensus=votes, surface="nets")
    reverse = build("Reverse", noisy[::-1], consensus=votes, surface="nets")
    assert rounded["confidence"] == reverse["confidence"]
    assert rounded["views"] == reverse["views"][::-1]
    assert rounded["confidence"]["retained_with_contradictions"] == 512
    assert rounded["confidence"]["retained_with_unseen_views"] == 256
    assert rounded["inferred_volume"] == .125 and rounded["surface"] == "nets"
    assert rounded["faces"] == 6 * 8**2 and rounded["bounds"] == [[.25] * 3, [.75] * 3]
    mesh = client.tool("blinder_inspect_mesh", {"name": "Rounded"})[0]
    assert mesh["topology"]["is_watertight"]
    assert .11 < mesh["metrics"]["signed_volume"] < rounded["inferred_volume"]
    # No foreground evidence outside the sensor, even when the allowed
    # number of background votes would otherwise admit those cells.
    limited = build("Limited", noisy, consensus={"min_support": 4, "max_background": 1})
    assert limited["inferred_volume"] == .0625
    assert limited["confidence"]["retained_with_unseen_views"] == 0


if __name__ == "__main__":
    session = McpClient(sys.argv[1], "--no-python")
    try:
        session.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(session, Path(tmp))
    finally:
        session.close()
