#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""World-space metric UV density and dense-mesh unwrap runtime.

Usage:
    python3 tests/blinder/uv_metric_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap


SCRIPT = textwrap.dedent(
    """
    import time

    import bmesh
    import blinder
    from blinder.api import uv_metric_unwrap, uv_normalize_metric_density
    from blinder.uv_metric import measure_metric_density, uv_metric

    blinder.ops.wm.read_factory_settings(use_empty=True)

    def add_cube(name, scale):
        mesh = blinder.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bm.to_mesh(mesh)
        bm.free()
        obj = blinder.data.objects.new(name, mesh)
        obj.scale = scale
        blinder.context.scene.collection.objects.link(obj)
        blinder.context.view_layer.update()
        return obj

    small = add_cube("Small", (1.0, 1.0, 1.0))
    large = add_cube("Large", (2.0, 2.0, 2.0))
    uv_metric_unwrap(small, 512.0, texture_size=1024.0)
    uv_metric_unwrap(large, 512.0, texture_size=1024.0)
    small_d = measure_metric_density(small, texture_size=1024.0)
    large_d = measure_metric_density(large, texture_size=1024.0)
    assert abs(small_d["median"] - 512.0) < 1.0, small_d
    assert abs(large_d["median"] - 512.0) < 1.0, large_d
    assert abs(small_d["median"] - large_d["median"]) < 1.0, (small_d, large_d)
    assert small_d["max"] - small_d["min"] < 1.0, small_d

    # Existing islands at the wrong density are scaled together.
    uv_layer = small.data.uv_layers.active
    for loop in uv_layer.uv:
        loop.vector *= 0.25
    uv_layer = large.data.uv_layers.active
    for loop in uv_layer.uv:
        loop.vector *= 2.0
    report = uv_normalize_metric_density([small, large], 512.0, texture_size=1024.0)
    assert report["median_spread"] < 1.0, report
    for item in report["objects"]:
        assert abs(item["density"]["median"] - 512.0) < 1.0, item

    tool = uv_metric(["Small", "Large"], action="normalize", density=256.0, texture_size=1024.0)
    assert tool["ok"] is True
    assert tool["median_spread"] < 1.0, tool

    # Dense grid: a few hundred thousand quads.
    side = 548
    mesh = blinder.data.meshes.new("Dense")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=side, y_segments=side, size=1.0)
    bm.to_mesh(mesh)
    bm.free()
    dense = blinder.data.objects.new("Dense", mesh)
    blinder.context.scene.collection.objects.link(dense)
    faces = len(mesh.polygons)
    assert faces >= 300000, faces
    started = time.perf_counter()
    uv_metric_unwrap(dense, 512.0, texture_size=1024.0)
    elapsed = time.perf_counter() - started
    dense_d = measure_metric_density(dense, texture_size=1024.0)
    assert abs(dense_d["median"] - 512.0) < 2.0, dense_d
    assert elapsed < 20.0, elapsed
    print(
        "uv_metric_test: density spread ok, "
        f"faces={faces} unwrap_s={elapsed:.3f} median={dense_d['median']:.3f}"
    )
    """
)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("uv_metric_test needs a Blinder binary", file=sys.stderr)
        return 2
    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", SCRIPT],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "uv_metric_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
