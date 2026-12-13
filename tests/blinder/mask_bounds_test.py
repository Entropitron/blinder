#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Enumerate all ambiguous reference labels and check sharp bounds via MCP."""

from itertools import combinations
from pathlib import Path
import sys
import tempfile

from agent_e2e_test import McpClient
from reference_project_test import png


def check(client, root):
    def write(name, pixels):
        return png(root / name, lambda x, y: (255 * ((x, y) in pixels),) * 3)

    inner = set((x, y) for x in range(9, 22) for y in range(8, 20))
    unknown = [(9, 20), (10, 20), (11, 20), (12, 20)]
    candidate = (inner - {(9, 9)}) | {unknown[0], unknown[2], (42, 37)}
    nominal = inner.union(unknown[:2])
    envelope = {"inner": write("in.png", inner), "outer": write("out.png", inner.union(unknown))}
    params = {"reference_path": write("nominal.png", nominal), "candidate_path": write("mesh.png", candidate),
              "fit": False, "reference_envelope": envelope}
    metrics = client.tool("blinder_compare_images", params)[0]["metrics"]
    bounds = metrics.pop("silhouette_iou_bounds")
    assert metrics == client.tool("blinder_compare_images", {
        key: value for key, value in params.items() if key != "reference_envelope"
    })[0]["metrics"]
    scores = []
    for n in range(len(unknown) + 1):
        for labels in combinations(unknown, n):
            truth = inner.union(labels)
            scores.append(len(candidate & truth) / len(candidate | truth))
    assert bounds == {"minimum": min(scores), "maximum": max(scores), "uncertain_pixels": 4,
                      "definite_false_positive_pixels": 1, "definite_false_negative_pixels": 1}, bounds
    for change in ({"fit": True}, {"reference_envelope": {**envelope, "inner": envelope["outer"]}},
                   {"reference_envelope": {**envelope, "outer": envelope["inner"]}}):
        result = client.call("tools/call", {"name": "blinder_compare_images", "arguments": {**params, **change}})
        assert result["result"]["isError"], result


if __name__ == "__main__":
    session = McpClient(sys.argv[1], "--no-python")
    try:
        session.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(session, Path(tmp))
    finally:
        session.close()
