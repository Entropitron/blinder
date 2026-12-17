#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Coat length 0.016 must not crash when 0.014 works.

Hair Shape queries the surface BVH at every control point once collision is
on. With 8 points, a 0.014 m strand's segments equal the 0.002 m collision
offset, and a 0.016 m strand's tip is the first point whose nearest face is
the collinear triangle placed just beyond it. That triangle used to produce a
non-finite closest point. The empty face is the short-face case on the same
mesh. Both lengths must evaluate, stay finite, and keep the longer tip longer.

Usage:
    python3 tests/blinder/groom_coat_length_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_GROOM_COAT_LENGTH_JSON:"

INNER = r"""
import json
import math

import blinder
from blinder.groom import groom_on_surface

MARKER = "BLINDER_GROOM_COAT_LENGTH_JSON:"

# Quad on z=0, normal +Z. Collinear triangle just past a 0.016 tip, so the
# 0.014 tip is still closer to the quad.
VERTS = [
    (-1.0, -1.0, 0.0),
    (1.0, -1.0, 0.0),
    (1.0, 1.0, 0.0),
    (-1.0, 1.0, 0.0),
    (0.0, 0.0, 0.0315),
    (0.01, 0.0, 0.0315),
    (0.02, 0.0, 0.0315),
]
FACES = [
    (0, 1, 2, 3),
    (4, 5, 6),
]
SHORT = 0.014
LONG = 0.016
POINTS = 8


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def coat_mesh():
    mesh = blinder.data.meshes.new("CoatMesh")
    mesh.from_pydata(VERTS, [], FACES)
    # Do not validate: that deletes the empty face.
    mesh.polygons.add(1)
    obj = blinder.data.objects.new("CoatMesh", mesh)
    link(obj)
    return obj


def strand(name, length, curve_type):
    curves = blinder.data.hair_curves.new(name)
    curves.add_curves([POINTS])
    curves.set_types(type=curve_type)
    flat = []
    for step in range(POINTS):
        z = length * step / (POINTS - 1)
        flat.extend((0.0, 0.0, z))
    curves.points.foreach_set("position", flat)
    curves.points.foreach_set("radius", [0.001] * POINTS)
    obj = blinder.data.objects.new(name, curves)
    link(obj)
    return obj


def host(name):
    curves = blinder.data.hair_curves.new(name)
    obj = blinder.data.objects.new(name, curves)
    link(obj)
    return obj


def shape_spec(curves_name):
    return {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "mesh_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "CoatMesh", "As Instance": False},
            },
            {
                "id": "curves_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": curves_name, "As Instance": False},
            },
            {
                "id": "shape",
                "type": "GeometryNodeBlinderHairShape",
                "inputs": {
                    "Gravity": [0.0, 0.0, -1.0],
                    "Gravity Strength": 0.0,
                    "Surface Collision": True,
                    "Collision Offset": 0.002,
                },
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["curves_info.Geometry", "shape.Curves"],
            ["mesh_info.Geometry", "shape.Surface"],
            ["shape.Curves", "out.Geometry"],
        ],
    }


def finite_components(values):
    return all(math.isfinite(component) for component in values)


def read_eval(obj):
    obj.update_tag()
    blinder.context.view_layer.update()
    evaluated = obj.evaluated_get(blinder.context.evaluated_depsgraph_get())
    box = []
    for corner in evaluated.bound_box:
        box.append([float(corner[0]), float(corner[1]), float(corner[2])])
    data = evaluated.data
    curves = []
    for curve in data.curves:
        curves.append([
            [float(point.position.x), float(point.position.y), float(point.position.z)]
            for point in curve.points
        ])
    return curves, box


def tip_z(curves):
    if not curves or not curves[0]:
        return None
    return curves[0][-1][2]


def main():
    surface = coat_mesh()
    empty_face = surface.data.polygons[-1].loop_total
    strand("CoatShortStrand", SHORT, "POLY")
    strand("CoatLongStrand", LONG, "CATMULL_ROM")
    short_host = host("CoatShortHost")
    long_host = host("CoatLongHost")

    blinder.build_geometry_nodes(
        "CoatShortShape",
        shape_spec("CoatShortStrand"),
        target=short_host,
        modifier_name="Coat",
        replace=True,
    )
    short_curves, short_box = read_eval(short_host)

    blinder.build_geometry_nodes(
        "CoatLongShape",
        shape_spec("CoatLongStrand"),
        target=long_host,
        modifier_name="Coat",
        replace=True,
    )
    long_curves, long_box = read_eval(long_host)
    empty_face_after = surface.data.polygons[-1].loop_total

    short_groom = groom_on_surface(
        surface.name,
        count=4,
        points=POINTS,
        length=SHORT,
        fall=1.0,
        seed=1,
        groom_name="CoatShort",
    )
    long_groom = groom_on_surface(
        surface.name,
        count=4,
        points=POINTS,
        length=LONG,
        fall=1.0,
        seed=1,
        groom_name="CoatLong",
    )
    short_groom_curves, _box = read_eval(blinder.data.objects[short_groom["groom"]])
    long_groom_curves, _box = read_eval(blinder.data.objects[long_groom["groom"]])

    payload = {
        "empty_face": empty_face,
        "empty_face_after": empty_face_after,
        "short_tip_z": tip_z(short_curves),
        "long_tip_z": tip_z(long_curves),
        "short_points": sum(len(curve) for curve in short_curves),
        "long_points": sum(len(curve) for curve in long_curves),
        "short_finite": finite_components(
            component for curve in short_curves for point in curve for component in point
        ),
        "long_finite": finite_components(
            component for curve in long_curves for point in curve for component in point
        ),
        "short_box_finite": finite_components(component for corner in short_box for component in corner),
        "long_box_finite": finite_components(component for corner in long_box for component in corner),
        "short_groom_curves": len(short_groom_curves),
        "long_groom_curves": len(long_groom_curves),
        "short_groom_points": sum(len(curve) for curve in short_groom_curves),
        "long_groom_points": sum(len(curve) for curve in long_groom_curves),
        "short_groom_finite": finite_components(
            component for curve in short_groom_curves for point in curve for component in point
        ),
        "long_groom_finite": finite_components(
            component for curve in long_groom_curves for point in curve for component in point
        ),
        "short_length": short_groom["length"],
        "long_length": long_groom["length"],
    }
    print(MARKER + json.dumps(payload))


main()
"""


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_coat_length_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_coat_length(blinder_bin: str) -> None:
    result = launch_script(blinder_bin, INNER)
    assert result["empty_face"] == 0, result
    assert result["empty_face_after"] == 0, result
    assert result["short_points"] == 8, result
    assert result["long_points"] == 8, result
    assert result["short_finite"] is True, result
    assert result["long_finite"] is True, result
    assert result["short_box_finite"] is True, result
    assert result["long_box_finite"] is True, result
    short_z = result["short_tip_z"]
    long_z = result["long_tip_z"]
    assert 0.010 < short_z < 0.020, result
    assert long_z > short_z + 0.001, result
    assert 0.012 < long_z < 0.040, result
    assert result["short_groom_curves"] == 4, result
    assert result["long_groom_curves"] == 4, result
    assert result["short_groom_points"] == 32, result
    assert result["long_groom_points"] == 32, result
    assert result["short_groom_finite"] is True, result
    assert result["long_groom_finite"] is True, result
    assert math.isclose(result["short_length"], 0.014, abs_tol=1e-6), result
    assert math.isclose(result["long_length"], 0.016, abs_tol=1e-6), result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    started = time.monotonic()
    test_coat_length(args.blinder)
    elapsed = time.monotonic() - started
    print(f"groom_coat_length_test: ok ({elapsed:.1f}s)")


if __name__ == "__main__":
    main()
