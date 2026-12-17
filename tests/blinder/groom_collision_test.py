#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Surface collision on a mesh that has a face with no corners.

Hair Shape builds a triangle BVH only when Surface Collision is on. A face
with fewer than 3 corners used to make that tessellation write past the
triangle buffer and segfault. The same strand with collision off is the
control. A cube groom with fall > 0 is the product path that turns collision on.

Usage:
    python3 tests/blinder/groom_collision_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_GROOM_COLLISION_JSON:"

INNER = r"""
import json
import math

import blinder
from blinder.api import create_mesh
from blinder.groom import groom_on_surface

MARKER = "BLINDER_GROOM_COLLISION_JSON:"

VERTS = [
    (-1.0, -1.0, -1.0),
    (1.0, -1.0, -1.0),
    (1.0, 1.0, -1.0),
    (-1.0, 1.0, -1.0),
    (-1.0, -1.0, 1.0),
    (1.0, -1.0, 1.0),
    (1.0, 1.0, 1.0),
    (-1.0, 1.0, 1.0),
]
# Outward winding so an interior point is on the inside of the triangle normals.
FACES = [
    (0, 3, 2, 1),
    (4, 5, 6, 7),
    (0, 1, 5, 4),
    (3, 7, 6, 2),
    (0, 4, 7, 3),
    (1, 2, 6, 5),
]
# Root is off the axis through the cube center, so pushing the interior point
# out and restoring segment length cannot land back on that point.
STRAND = [(0.0, 0.25, 2.0), (0.0, 0.0, 0.0), (0.0, -0.25, -2.0)]


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def bad_cube():
    mesh = blinder.data.meshes.new("CollisionMesh")
    mesh.from_pydata(VERTS, [], FACES)
    # Do not validate: that deletes the empty face and hides the crash.
    mesh.polygons.add(1)
    obj = blinder.data.objects.new("CollisionMesh", mesh)
    link(obj)
    return obj


def strand_object():
    curves = blinder.data.hair_curves.new("CollisionStrand")
    curves.add_curves([len(STRAND)])
    curves.set_types(type="POLY")
    flat = []
    for point in STRAND:
        flat.extend(point)
    curves.points.foreach_set("position", flat)
    curves.points.foreach_set("radius", [0.001] * len(STRAND))
    obj = blinder.data.objects.new("CollisionStrand", curves)
    link(obj)
    return obj


def host():
    curves = blinder.data.hair_curves.new("CollisionHost")
    obj = blinder.data.objects.new("CollisionHost", curves)
    link(obj)
    return obj


def shape_spec(collide):
    return {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "mesh_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "CollisionMesh", "As Instance": False},
            },
            {
                "id": "curves_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "CollisionStrand", "As Instance": False},
            },
            {
                "id": "shape",
                "type": "GeometryNodeBlinderHairShape",
                "inputs": {
                    "Gravity": [0.0, 0.0, -1.0],
                    "Gravity Strength": 0.0,
                    "Surface Collision": collide,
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


def read_points(obj):
    obj.update_tag()
    blinder.context.view_layer.update()
    data = obj.evaluated_get(blinder.context.evaluated_depsgraph_get()).data
    curves = []
    for curve in data.curves:
        curves.append([
            [float(point.position.x), float(point.position.y), float(point.position.z)]
            for point in curve.points
        ])
    return curves


def finite_points(curves):
    return all(
        math.isfinite(component)
        for curve in curves
        for point in curve
        for component in point
    )


def main():
    surface = bad_cube()
    strand_object()
    target = host()
    empty_face = surface.data.polygons[-1].loop_total

    blinder.build_geometry_nodes(
        "CollisionOff",
        shape_spec(False),
        target=target,
        modifier_name="Collision",
        replace=True,
    )
    off = read_points(target)

    blinder.build_geometry_nodes(
        "CollisionOn",
        shape_spec(True),
        target=target,
        modifier_name="Collision",
        replace=True,
    )
    on = read_points(target)
    empty_face_after = surface.data.polygons[-1].loop_total

    moved = 0.0
    if len(off) == 1 and len(on) == 1 and len(off[0]) == 3 and len(on[0]) == 3:
        moved = math.dist(off[0][1], on[0][1])

    groom_cube = create_mesh("GroomCube", VERTS, FACES)
    groom = groom_on_surface(groom_cube.name, count=6, points=3, length=0.2, fall=1.0, seed=3)
    groom_obj = blinder.data.objects[groom["groom"]]
    modifier = groom_obj.modifiers["BlinderGroom"]
    shape = next(
        node for node in modifier.node_group.nodes if node.bl_idname == "GeometryNodeBlinderHairShape"
    )
    surface_linked = any(
        link.to_node == shape and link.to_socket.name == "Surface" for link in modifier.node_group.links
    )
    groom_curves = read_points(groom_obj)
    payload = {
        "empty_face": empty_face,
        "empty_face_after": empty_face_after,
        "off": off,
        "on": on,
        "moved": moved,
        "finite": finite_points(off) and finite_points(on),
        "collision_socket": bool(shape.inputs["Surface Collision"].default_value),
        "surface_linked": surface_linked,
        "groom_curves": len(groom_curves),
        "groom_finite": finite_points(groom_curves),
        "groom_points": sum(len(curve) for curve in groom_curves),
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
    tmp = tempfile.mkdtemp(prefix="blinder_groom_collision_")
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


def test_fur_collision(blinder_bin: str) -> None:
    result = launch_script(blinder_bin, INNER)
    assert result["empty_face"] == 0, result
    assert result["empty_face_after"] == 0, result
    assert result["finite"] is True, result
    off_mid = result["off"][0][1]
    assert all(abs(component) < 1.0e-6 for component in off_mid), result
    assert result["moved"] > 0.05, result
    assert result["collision_socket"] is True, result
    assert result["surface_linked"] is True, result
    assert result["groom_curves"] == 6, result
    assert result["groom_points"] == 18, result
    assert result["groom_finite"] is True, result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    started = time.monotonic()
    test_fur_collision(args.blinder)
    elapsed = time.monotonic() - started
    print(f"groom_collision_test: ok ({elapsed:.1f}s)")


if __name__ == "__main__":
    main()
