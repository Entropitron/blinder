#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Region unwrap UVs and metrics stay the same after the speed change.

    python3 tests/blinder/uv_region_speed_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path


SCRIPT = textwrap.dedent(
    """
    import json
    import math
    from pathlib import Path

    import bmesh
    import blinder
    import numpy as np
    from blinder.uv_metric import _uv_array
    from blinder.uv_region import unwrap_region_object

    blinder.ops.wm.read_factory_settings(use_empty=True)
    ref = json.loads(Path(REF_PATH).read_text(encoding="utf-8"))

    bm = bmesh.new()
    sides = 16
    rings = 9
    grid = []
    for ring in range(rings):
        t = ring / (rings - 1)
        z = t * 0.8
        radius = 0.22 + 0.06 * math.sin(t * math.pi)
        row = []
        for k in range(sides):
            angle = 2.0 * math.pi * k / sides
            row.append(bm.verts.new((radius * math.cos(angle), radius * math.sin(angle), z)))
        grid.append(row)
    for ring in range(rings - 1):
        for k in range(sides):
            k2 = (k + 1) % sides
            bm.faces.new((grid[ring][k], grid[ring][k2], grid[ring + 1][k2], grid[ring + 1][k]))
    mesh = blinder.data.meshes.new("SmallBody")
    bm.to_mesh(mesh)
    bm.free()
    obj = blinder.data.objects.new("SmallBody", mesh)
    blinder.context.scene.collection.objects.link(obj)

    report = unwrap_region_object(obj, density=512.0, texture_size=1024.0)
    uv = _uv_array(obj.data.uv_layers.active, len(obj.data.loops)).reshape(-1)
    expected = np.asarray(ref["uv"], dtype=np.float64)
    assert uv.shape == expected.shape, (uv.shape, expected.shape)
    delta = float(np.max(np.abs(uv - expected)))
    assert delta <= 1e-6, delta
    for key in ("min", "median", "max", "faces"):
        assert abs(float(report["density"][key]) - float(ref["density"][key])) <= 1e-6, (key, report["density"], ref["density"])
    assert report["labels"] == ref["labels"], report["labels"]
    assert report["junction_seams"] == ref["junction_seams"], report["junction_seams"]
    assert report["normalize"]["islands_scaled"] == ref["normalize"]["islands_scaled"]
    print("uv_region_speed_test: small mesh UVs and metrics match the previous result")
    """
)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("uv_region_speed_test needs a Blinder binary", file=sys.stderr)
        return 2
    ref = Path(__file__).with_name("uv_region_small_ref.json")
    script = "REF_PATH = " + repr(str(ref)) + "\n" + SCRIPT
    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", script],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "uv_region_speed_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
