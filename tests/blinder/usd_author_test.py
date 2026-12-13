#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Author via Python-disabled MCP; read the exact files with a separate OpenUSD process."""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

POINTS = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [2, 0, 0], [2, 1, 1]]
COUNTS = [4, 3]
INDICES = [0, 1, 2, 3, 2, 4, 5]
UVS = [[0, 0], [1, 0], [1, 1], [0, 1]]
UV_INDEX = [0, 1, 2, 3, 1, 2, 3]
COLORS = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [0, 1, 1], [1, 0, 1]]
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def exercise() -> None:
    from blinder.usd_author import create_stage

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _failures(create_stage, root)
        _fallback(create_stage, root)
    print("usd_author ok")


def _failures(create, root: Path) -> None:
    world = {"path": "/World", "type": "Xform"}
    target = root / "bad.usda"

    def call(prims, message, **kwargs):
        _expect(lambda: create(str(target), prims, default_prim="/World", **kwargs), message)
        assert not target.exists()

    kept = root / "keep.usda"
    kept.write_text("KEEP", encoding="utf-8")
    _expect(lambda: create(str(kept), [world], default_prim="/World"), "already exists")
    assert kept.read_text(encoding="utf-8") == "KEEP"
    absent = root / "no.usdz"
    _expect(lambda: create(str(absent), [world], default_prim="/World"), "must end with .usda or .usdc")
    assert not absent.exists()
    _expect(lambda: create(str(root / "no.usd"), [world], default_prim="/World"), "must end with .usda or .usdc")
    _expect(lambda: create(str(root / "missing" / "a.usda"), [world], default_prim="/World"), "parent directory")
    call([], "non-empty list")
    call([{"path": "/World/Mesh", "type": "Mesh", "points": POINTS, "face_vertex_counts": COUNTS, "face_vertex_indices": INDICES}], "is missing")
    call([world, world], "duplicate prim")
    _expect(lambda: create(str(target), [world], default_prim="/Missing"), "is not defined")
    assert not target.exists()
    call([world], "up_axis", up_axis="X")
    call([world], "meters_per_unit", meters_per_unit=0)
    call([world], "fps", fps=-1)
    call(
        [world, {"path": "/World/Cam", "type": "Camera", "points": POINTS}],
        "unexpected properties",
    )
    call(_mesh(face_vertex_counts=[2], face_vertex_indices=[0, 1]), "fewer than 3")
    call(_mesh(face_vertex_indices=[0, 1]), "do not match faceVertexCounts")
    call(_mesh(face_vertex_counts=[3], face_vertex_indices=[0, 1, 9]), "face vertex index out of range")
    call(_mesh(face_vertex_counts=[3], face_vertex_indices=[0, 0, 1]), "degenerate face")
    call(_mesh(extent=[[0, 0, 0], [1, 1, 1]]), "enclose")
    call(_mesh(attributes=[{"name": "faceVertexIndices", "type": "int[]", "value": [32]}]), "conflicts")
    _expect(lambda: create(str(target), _mesh(), default_prim="/World/M"), "root prim")
    assert not target.exists()
    call(
        _mesh(
            face_vertex_counts=[3],
            face_vertex_indices=[0, 1, 2],
            points=POINTS[:3],
            primvars=[{"name": "st", "type": "texCoord2f", "interpolation": "faceVarying", "values": [[0, 0], [1, 0]]}],
        ),
        "expected",
    )
    call(
        _mesh(
            face_vertex_counts=[3],
            face_vertex_indices=[0, 1, 2],
            points=POINTS[:3],
            primvars=[{
                "name": "st",
                "type": "texCoord2f",
                "interpolation": "faceVarying",
                "values": [[0, 0], [1, 0]],
                "indices": [0, 1, 4],
            }],
        ),
        "primvar index out of range",
    )
    call(_curve(points=[[0, 0, 0]], curve_vertex_counts=[1]), "curve vertex count")
    call(_curve(points=[[0, 0, 0], [1, 0, 0], [2, 0, 0]], curve_vertex_counts=[2, 2]), "do not match points")
    call(_curve(wrap="periodic"), ">= 3")
    call(_curve(curve_type="cubic"), "require a basis")
    call(_curve(basis="bezier"), "only valid for cubic")
    call(_curve(curve_type="cubic", basis="bspline", wrap="periodic"), "curve vertex count")
    call(_curve(curve_type="cubic", basis="bezier", wrap="pinned"), "pinned")
    call(_curve(wrap="pinned"), "pinned")
    call([world, {"path": "/World/Cam", "type": "Camera", "clipping_range": [10, 1]}], "clipping_range")
    call([{
        "path": "/World",
        "type": "Xform",
        "attributes": [{
            "name": "studio:id",
            "type": "int",
            "variability": "uniform",
            "value": 1,
            "time_samples": [{"time": 1, "value": 2}],
        }],
    }], "uniform")
    call(_curve(widths=[-1, 0.2]), "widths")
    call([world, {"path": "/World/Rect", "type": "RectLight"}], "missing ['width', 'height']")
    call([world, {"path": "/World/Rect", "type": "RectLight", "width": 1}], "missing ['height']")
    call([world, {"path": "/World/Disk", "type": "DiskLight"}], "missing ['radius']")
    call([world, {"path": "/World/Rect", "type": "RectLight", "width": 0, "height": 1}], "width must be > 0")
    call([world, {"path": "/World/Rect", "type": "RectLight", "width": 1, "height": -0.2}], "height must be > 0")
    call([world, {"path": "/World/Disk", "type": "DiskLight", "radius": 0}], "radius must be > 0")
    call([world, {"path": "/World/Disk", "type": "DiskLight", "radius": 1, "width": 2}], "unexpected properties")
    call(
        [world, {"path": "/World/Rect", "type": "RectLight", "width": 2, "height": 1, "extent": [[0, 0, 0], [0.1, 0.1, 0.1]]}],
        "enclose the light",
    )
    call([world, {"path": "/World/Rect", "type": "RectLight", "width": 1, "height": 1, "color_temperature": 999}], "1000 to 10000")
    call([world, {"path": "/World/Disk", "type": "DiskLight", "radius": 1, "color_temperature": 10001}], "1000 to 10000")
    call([world, {"path": "/World/Rect", "type": "RectLight", "width": 1, "height": 1, "normalize": "yes"}], "boolean")
    call([world, {"path": "/World/Rect", "type": "RectLight", "width": 1, "height": 1, "intensity": float("inf")}], "finite")
    call(
        [world, {
            "path": "/World/Rect",
            "type": "RectLight",
            "width": 1,
            "height": 1,
            "attributes": [{"name": "inputs:width", "type": "float", "value": 4}],
        }],
        "conflicts",
    )
    call([world, {"path": "/World/Box", "type": "Cube"}], "missing ['size']")
    call([world, {"path": "/World/Box", "type": "Cube", "size": 0}], "size must be > 0")
    call([world, {"path": "/World/Box", "type": "Cube", "size": 2, "axis": "X"}], "unexpected properties")
    call([world, {"path": "/World/Ball", "type": "Sphere", "radius": -1}], "radius must be > 0")
    call([world, {"path": "/World/Plate", "type": "Plane", "width": 2, "length": 1, "axis": "W"}], "axis")
    call([world, {"path": "/World/Taper", "type": "Cylinder_1", "height": 2, "radius_bottom": 1}], "missing ['radius_top']")
    call([world, {"path": "/World/Cap", "type": "Capsule_1", "height": 2, "radius_bottom": 0, "radius_top": 1}], "radius_bottom must be > 0")
    call(
        [world, {
            "path": "/World/Box",
            "type": "Cube",
            "size": 2,
            "dimension_samples": [{"time": 5, "size": 4}, {"time": 5, "size": 6}],
        }],
        "unique and increasing",
    )
    call(
        [world, {"path": "/World/Box", "type": "Cube", "size": 4, "extent": [[-1, -1, -1], [1, 1, 1]]}],
        "enclose the shape",
    )
    call([world, {"path": "/World/Tube", "type": "CylinderLight", "length": 2}], "missing ['radius']")
    call([world, {"path": "/World/Tube", "type": "CylinderLight", "length": 2, "radius": 0}], "radius must be > 0")
    call(
        [world, {"path": "/World/Tube", "type": "CylinderLight", "length": 2, "radius": 0.5, "extent": [[0, 0, 0], [0.1, 0.1, 0.1]]}],
        "enclose the light",
    )
    call([world, {"path": "/World/Dome", "type": "DomeLight", "texture_format": "cube"}], "texture_format")
    call([world, {"path": "/World/Dome1", "type": "DomeLight_1", "pole_axis": "X"}], "pole_axis")
    _expect(
        lambda: create(str(target), [{"path": "/_Base", "type": "Class"}], default_prim="/_Base"),
        "Class prim",
    )
    assert not target.exists()
    call([world, {"path": "/World/Box", "type": "Cube", "size": 2, "inherits": ["/_Missing"]}], "is not defined")
    call([world, {"path": "/World/Box", "type": "Cube", "size": 2, "specializes": ["/World/Box"]}], "cannot target itself")
    call(
        [world, {"path": "/_Base", "type": "Class"}, {"path": "/World/Box", "type": "Cube", "size": 2, "inherits": ["/_Base", "/_Base"]}],
        "duplicate inherits",
    )
    atomic = root / "atomic.usda"
    _expect(
        lambda: create(str(atomic), [
            world,
            {"path": "/World/Rect", "type": "RectLight", "width": 2, "height": 1, "intensity": 5},
            {"path": "/World/Disk", "type": "DiskLight", "radius": -1},
        ], default_prim="/World"),
        "radius must be > 0",
    )
    assert not atomic.exists()
    report = create(str(atomic), [
        world,
        {
            "path": "/World/Rect",
            "type": "RectLight",
            "width": 2,
            "height": 1,
            "color_temperature": 1000,
            "enable_color_temperature": True,
        },
        {"path": "/World/Disk", "type": "DiskLight", "radius": 0.25, "color_temperature": 10000},
    ], default_prim="/World")
    assert atomic.exists() and report["prims"] == ["/World", "/World/Rect", "/World/Disk"]
    assert atomic.stat().st_size > 0


def _mesh(**overrides):
    prim = {
        "path": "/World/M",
        "type": "Mesh",
        "points": POINTS,
        "face_vertex_counts": COUNTS,
        "face_vertex_indices": INDICES,
    }
    prim.update(overrides)
    return [{"path": "/World", "type": "Xform"}, prim]


def _curve(**overrides):
    prim = {
        "path": "/World/C",
        "type": "BasisCurves",
        "points": [[0, 0, 0], [1, 0, 0]],
        "curve_vertex_counts": [2],
    }
    prim.update(overrides)
    return [{"path": "/World", "type": "Xform"}, prim]


def _compose_clocks(client, root):
    layers = {
        "static": 'def Xform "World" {}',
        "strong": """(
    startTimeCode = 1
    endTimeCode = 24
    framesPerSecond = 30
    timeCodesPerSecond = 24
)
over "World" {
    double strong.timeSamples = {1: 0, 24: 1}
}""",
        "weak": """(
    startTimeCode = -48
    endTimeCode = 96
    framesPerSecond = 48
)
over "World" {
    double weak.timeSamples = {-48: 10, 48: 20, 96: 30}
}""",
    }
    for name, body in layers.items():
        (root / f"{name}.usda").write_text("#usda 1.0\n" + body + "\n")
    for name, order, expected in (
        ("mixed", ["static", "strong", "weak"], (24, 30, -24, 48)),
        ("reversed", ["static", "weak", "strong"], (48, 48, -48, 96)),
        ("still", ["static"], (24, 24, 0, 0)),
    ):
        path = root / f"{name}.usda"
        client.tool("blinder_usd_stage", {"action": "compose", "output_usda": str(path),
                                          "sublayers": [f"{n}.usda" for n in order]})
        result, _ = client.tool("blinder_usd_stage", {"action": "inspect", "filepath": str(path)})
        assert tuple(result[k] for k in ("time_codes_per_second", "frames_per_second",
                                         "start_time_code", "end_time_code")) == expected
    assert "timeCodesPerSecond" not in (root / "reversed.usda").read_text()
    assert "framesPerSecond" not in (root / "still.usda").read_text()
    overwritten = client.call("tools/call", {"name": "blinder_usd_stage", "arguments": {
        "action": "compose", "output_usda": str(root / "weak.usda"), "sublayers": ["./weak.usda"],
    }})["result"]
    assert overwritten["isError"] and "source sublayer" in overwritten["content"][0]["text"]
    for name, body in layers.items():
        assert (root / f"{name}.usda").read_text() == "#usda 1.0\n" + body + "\n"


def _scene(client, root: Path) -> None:
    _compose_clocks(client, root)
    prims = [
        {
            "path": "/World",
            "type": "Xform",
            "kind": "component",
            "documentation": "stage",
            "relationships": [{"name": "studio:hero", "targets": ["/World/Mesh"]}],
            "attributes": [
                {"name": "studio:weight", "type": "float", "time_samples": [{"time": 1, "value": 0}, {"time": 24, "value": 1}]},
                {"name": "studio:id", "type": "int", "variability": "uniform", "value": 7},
                {"name": "studio:tint", "type": "color3f", "value": [0.2, 0.4, 0.6]},
                {"name": "studio:ids", "type": "int[]", "value": [4, 5, 6]},
            ],
        },
        {
            "path": "/World/Mesh",
            "type": "Mesh",
            "points": POINTS,
            "face_vertex_counts": COUNTS,
            "face_vertex_indices": INDICES,
            "subdivision_scheme": "none",
            "orientation": "rightHanded",
            "double_sided": True,
            "normals": [[0, 0, 1]] * 6,
            "normals_interpolation": "vertex",
            "primvars": [
                {"name": "st", "type": "texCoord2f", "interpolation": "faceVarying", "values": UVS, "indices": UV_INDEX},
                {"name": "displayColor", "type": "color3f", "interpolation": "vertex", "values": COLORS},
            ],
            "xform_ops": [
                {"op": "translate", "value": [1, 2, 3]},
                {"op": "rotateY", "time_samples": [{"time": 1, "value": 0}, {"time": 24, "value": 90}]},
                {"op": "scale", "suffix": "fit", "value": [2, 2, 2]},
            ],
        },
        {
            "path": "/World/Pts",
            "type": "Points",
            "points": [[0, 1, 0], [1, 1, 0], [2, 1, 2]],
            "widths": [0.1, 0.2, 0.3],
            "ids": [7, 8, 9],
            "xform_ops": [{"op": "transform", "value": IDENTITY}],
        },
        {
            "path": "/World/Curves",
            "type": "BasisCurves",
            "points": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [2, 1, 0], [2, 2, 0]],
            "curve_vertex_counts": [2, 3],
            "wrap": "nonperiodic",
            "widths": [0.1, 0.2],
            "purpose": "guide",
        },
        {
            "path": "/World/Loop",
            "type": "BasisCurves",
            "points": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
            "curve_vertex_counts": [4],
            "wrap": "periodic",
            "widths": [0.05],
        },
        {
            "path": "/World/Cam",
            "type": "Camera",
            "focal_length": 35,
            "horizontal_aperture": 36,
            "vertical_aperture": 24,
            "clipping_range": [0.1, 1000],
            "projection": "perspective",
            "xform_ops": [{"op": "orient", "value": [1, 0, 0, 0]}],
        },
        {
            "path": "/World/Key",
            "type": "SphereLight",
            "color": [1, 0.8, 0.6],
            "intensity": 10,
            "radius": 0.25,
            "exposure": -1,
            "xform_ops": [{"op": "translate", "value": [0, 3, 0]}],
        },
        {"path": "/World/Sun", "type": "DistantLight", "color": [0.9, 0.9, 1], "intensity": 3, "angle": 1.5},
        {
            "path": "/World/Rect",
            "type": "RectLight",
            "width": 2,
            "height": 0.5,
            "color": [1, 0.9, 0.8],
            "intensity": 8,
            "exposure": 1,
            "normalize": True,
            "enable_color_temperature": True,
            "color_temperature": 3200,
            "extent": [[-2, -1, -1], [2, 1, 1]],
            "xform_ops": [
                {"op": "translate", "value": [1, 2, 3]},
                {"op": "rotateX", "value": -90},
            ],
        },
        {
            "path": "/World/Disk",
            "type": "DiskLight",
            "radius": 0.4,
            "color": [2.5, 0.2, 0],
            "intensity": 2,
            "exposure": -2,
            "normalize": False,
            "color_temperature": 10000,
            "xform_ops": [
                {"op": "scale", "value": [2, 2, 2]},
                {"op": "rotateY", "time_samples": [{"time": 1, "value": 0}, {"time": 24, "value": 180}]},
            ],
        },
        {
            "path": "/World/Off",
            "type": "Xform",
            "active": False,
            "xform_ops": [
                {"op": "translate", "precision": "float", "value": [1, 0, 0]},
                {"op": "rotateX", "value": 0},
                {"op": "rotateZ", "value": 5},
                {"op": "rotateXYZ", "value": [0, 10, 0]},
            ],
        },
        {
            "path": "/_Base",
            "type": "Class",
            "attributes": [
                {"name": "studio:tag", "type": "string", "value": "from_inherit"},
                {"name": "studio:tier", "type": "string", "value": "class_tier"},
            ],
        },
        {
            "path": "/_Spec",
            "type": "Class",
            "attributes": [
                {"name": "studio:tag", "type": "string", "value": "from_specialize"},
                {"name": "studio:tier", "type": "string", "value": "spec_tier"},
                {"name": "studio:fallback", "type": "int", "value": 42},
            ],
        },
        {
            "path": "/World/Cube",
            "type": "Cube",
            "size": 2,
            "inherits": ["/_Base"],
            "specializes": ["/_Spec"],
            "attributes": [{"name": "studio:tier", "type": "string", "value": "local_tier"}],
            "dimension_samples": [{"time": 1, "size": 2}, {"time": 24, "size": 4}],
        },
        {"path": "/World/Sphere", "type": "Sphere", "radius": 1.5, "extent": [[-2, -2, -2], [2, 2, 2]]},
        {"path": "/World/Plane", "type": "Plane", "width": 4, "length": 2, "axis": "Y"},
        {"path": "/World/Cone", "type": "Cone", "height": 3, "radius": 1, "axis": "X"},
        {"path": "/World/Cylinder", "type": "Cylinder", "height": 4, "radius": 0.5, "axis": "Y"},
        {"path": "/World/Capsule", "type": "Capsule", "height": 2, "radius": 0.5, "axis": "Z"},
        {
            "path": "/World/Cylinder1",
            "type": "Cylinder_1",
            "height": 4,
            "radius_bottom": 1.0,
            "radius_top": 0.5,
            "axis": "Y",
            "dimension_samples": [
                {"time": 1, "height": 4, "radius_bottom": 1.0, "radius_top": 0.5},
                {"time": 24, "height": 6, "radius_bottom": 1.5, "radius_top": 0.75},
            ],
        },
        {
            "path": "/World/Capsule1",
            "type": "Capsule_1",
            "height": 2,
            "radius_bottom": 0.6,
            "radius_top": 0.3,
            "axis": "X",
        },
        {
            "path": "/World/Tube",
            "type": "CylinderLight",
            "length": 2.4,
            "radius": 0.25,
            "treat_as_line": True,
            "intensity": 5,
            "color": [0.8, 0.9, 1.0],
        },
        {
            "path": "/World/Dome",
            "type": "DomeLight",
            "texture_file": "./sky.hdr",
            "texture_format": "latlong",
            "guide_radius": 500,
            "intensity": 1.5,
        },
        {
            "path": "/World/Dome1",
            "type": "DomeLight_1",
            "texture_file": "./sky.hdr",
            "texture_format": "mirroredBall",
            "guide_radius": 1000,
            "pole_axis": "Y",
            "intensity": 2.0,
        },
    ]
    (root / "sky.hdr").write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 1 +X 1\n\x80\x80\x80\x80")
    for basis in ("bspline", "catmullRom"):
        prims.append({
            "path": f"/World/{basis}", "type": "BasisCurves", "curve_type": "cubic",
            "basis": basis, "wrap": "pinned", "curve_vertex_counts": [2, 3],
            "points": [[1, 1, 1], [1, 4, 5], [0, 0, 0], [1, 2, 0], [2, 0, 0]],
            "widths": [.2, .4, .1, .3, .1],
        })
    usda = root / "scene.usda"
    request = {"output_path": str(usda), "prims": prims, "default_prim": "/World", "fps": 24}
    report, _ = client.tool("blinder_create_stage", request)
    assert report["flattened"] is False
    assert report["format"] == "usda"
    assert report["prims"] == [prim["path"] for prim in prims]
    assert report["start_time_code"] == 1 and report["end_time_code"] == 24
    for basis in ("bspline", "catmullRom"):
        query = {"filepath": str(usda), "prim_path": f"/World/{basis}", "parameters": [0, .5, 1]}
        line, _ = client.tool("blinder_sample_usd_curve", query)
        assert line["segment_count"] == 1
        _close(line["points"], [[1, 1, 1], [1, 2.5, 3], [1, 4, 5]])
        _close(line["tangents"], [[0, .6, .8]] * 3)
        _close(line["widths"], [.2, .3, .4])
        arc, _ = client.tool("blinder_sample_usd_curve", {**query, "curve_index": 1})
        assert arc["segment_count"] == 2
        peak = 2 if basis == "catmullRom" else 4 / 3
        _close(arc["points"], [[0, 0, 0], [1, peak, 0], [2, 0, 0]])
        _close(arc["widths"], [.1, .1 + .1 * peak, .1])
    original = usda.read_bytes()
    assert original.startswith(b"#usda")
    repeat = client.call("tools/call", {"name": "blinder_create_stage", "arguments": request})
    assert repeat["result"]["isError"] and usda.read_bytes() == original
    inspected, _ = client.tool("blinder_inspect_stage", {"filepath": str(usda), "prim_path": "/World/Mesh"})
    assert not inspected["flattened"] and inspected["prim_count"] >= 1
    crate, _ = client.tool("blinder_create_stage", {
        **request, "output_path": str(root / "scene.usdc"), "up_axis": "Z", "meters_per_unit": .01, "fps": 30,
        "prims": [
            *_mesh(points=POINTS[:3], face_vertex_counts=[3], face_vertex_indices=[0, 1, 2]),
            {"path": "/World/Softbox", "type": "RectLight", "width": 120, "height": 80, "normalize": True},
            {"path": "/World/Fill", "type": "DiskLight", "radius": 30, "exposure": -1},
        ],
    })
    assert crate["format"] == "usdc" and crate["start_time_code"] is None
    override = root / "shape_override.usda"
    patched, _ = client.tool("blinder_override_stage", {
        "filepath": str(usda),
        "output_layer": str(override),
        "edits": [{
            "prim_path": "/World/Cube",
            "refresh_shape_extent": True,
            "attributes": [{"name": "size", "type": "double", "value": 6.0}],
        }],
    })
    assert patched["authored_prims"] == ["/World/Cube"] and "/World/Cube" in patched["changed_prims"]


def read_back(directory, validate):
    from pxr import Gf, Sdf, Usd, UsdGeom

    root = Path(directory)
    for name, rate in (("mixed", 24), ("reversed", 48)):
        composed = Usd.Stage.Open(str(root / f"{name}.usda"))
        assert not composed.GetCompositionErrors()
        world = composed.GetPrimAtPath("/World")
        assert world.GetAttribute("strong").GetTimeSamples() == [rate / 24, rate]
        weak = world.GetAttribute("weak")
        assert weak.GetTimeSamples() == [-rate, rate, 2 * rate] and weak.Get(rate) == 20
    usda = root / "scene.usda"
    stage = Usd.Stage.Open(str(usda))
    assert list(stage.GetRootLayer().subLayerPaths) == []
    assert stage.GetRootLayer().GetPrimAtPath("/World/Mesh")
    assert str(UsdGeom.GetStageUpAxis(stage)) == "Y"
    assert abs(float(UsdGeom.GetStageMetersPerUnit(stage)) - 1) < 1e-8
    assert stage.GetTimeCodesPerSecond() == 24
    assert str(stage.GetDefaultPrim().GetPath()) == "/World"
    assert stage.GetStartTimeCode() == 1 and stage.GetEndTimeCode() == 24
    for basis in ("bspline", "catmullRom"):
        curve = UsdGeom.BasisCurves.Get(stage, f"/World/{basis}")
        assert curve.GetBasisAttr().Get() == basis and curve.GetWrapAttr().Get() == "pinned"
        assert list(curve.ComputeSegmentCounts(Usd.TimeCode.Default())) == [1, 2]
        assert len(curve.GetPointsAttr().Get()) == 5  # Phantom points are implicit.
    world = stage.GetPrimAtPath("/World")
    assert world.GetDocumentation() == "stage"
    assert world.GetMetadata("kind") == "component"
    assert [str(target) for target in world.GetRelationship("studio:hero").GetTargets()] == ["/World/Mesh"]
    weight = world.GetAttribute("studio:weight")
    _close(weight.Get(Usd.TimeCode(1)), 0)
    _close(weight.Get(Usd.TimeCode(24)), 1)
    assert world.GetAttribute("studio:id").GetVariability() == Sdf.VariabilityUniform
    assert world.GetAttribute("studio:id").Get() == 7
    _close(world.GetAttribute("studio:tint").Get(), [0.2, 0.4, 0.6])
    assert [int(value) for value in world.GetAttribute("studio:ids").Get()] == [4, 5, 6]
    mesh = stage.GetPrimAtPath("/World/Mesh")
    assert [int(value) for value in mesh.GetAttribute("faceVertexCounts").Get()] == COUNTS
    assert [int(value) for value in mesh.GetAttribute("faceVertexIndices").Get()] == INDICES
    assert str(mesh.GetAttribute("subdivisionScheme").Get()) == "none"
    assert str(mesh.GetAttribute("orientation").Get()) == "rightHanded"
    assert mesh.GetAttribute("doubleSided").Get() is True
    assert str(mesh.GetAttribute("normals").GetMetadata("interpolation")) == "vertex"
    _close(mesh.GetAttribute("normals").Get(), [[0, 0, 1]] * 6)
    _close(mesh.GetAttribute("extent").Get(), [[0, 0, 0], [2, 1, 1]])
    st = UsdGeom.Primvar(mesh.GetAttribute("primvars:st"))
    color = UsdGeom.Primvar(mesh.GetAttribute("primvars:displayColor"))
    assert str(st.GetInterpolation()) == "faceVarying" and st.IsIndexed()
    assert [int(value) for value in st.GetIndices()] == UV_INDEX
    _close(st.Get(), UVS)
    assert str(color.GetInterpolation()) == "vertex" and not color.IsIndexed()
    _close(color.Get(), COLORS)
    assert [str(token) for token in mesh.GetAttribute("xformOpOrder").Get()] == [
        "xformOp:translate",
        "xformOp:rotateY",
        "xformOp:scale:fit",
    ]
    assert str(mesh.GetAttribute("xformOp:translate").GetTypeName()) == "double3"
    _close(mesh.GetAttribute("xformOp:translate").Get(), [1, 2, 3])
    rotate = mesh.GetAttribute("xformOp:rotateY")
    assert [float(time) for time in rotate.GetTimeSamples()] == [1.0, 24.0]
    _close(rotate.Get(Usd.TimeCode(1)), 0)
    _close(rotate.Get(Usd.TimeCode(24)), 90)
    _close(mesh.GetAttribute("xformOp:scale:fit").Get(), [2, 2, 2])
    xformable = UsdGeom.Xformable(mesh)
    first = xformable.GetLocalTransformation(Usd.TimeCode(1))
    second = xformable.GetLocalTransformation(Usd.TimeCode(24))
    if isinstance(first, tuple):
        first, second = first[0], second[0]
    assert first != second
    mid = xformable.ComputeLocalToWorldTransform(12.5)
    _close(mid.Transform(Gf.Vec3d(1, 0, 0)), [1 + 2**.5, 2, 3 - 2**.5])
    _close(weight.Get(12.5), .5)
    _close(st.ComputeFlattened(), [UVS[i] for i in UV_INDEX])
    pts = stage.GetPrimAtPath("/World/Pts")
    assert [int(value) for value in pts.GetAttribute("ids").Get()] == [7, 8, 9]
    assert str(pts.GetAttribute("widths").GetMetadata("interpolation")) == "vertex"
    _close(pts.GetAttribute("widths").Get(), [0.1, 0.2, 0.3])
    _close(pts.GetAttribute("extent").Get(), [[-.15, .85, -.15], [2.15, 1.15, 2.15]])
    matrix = pts.GetAttribute("xformOp:transform").Get()
    _close([[matrix[row][col] for col in range(4)] for row in range(4)], [
        [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1],
    ])
    curves = stage.GetPrimAtPath("/World/Curves")
    assert str(curves.GetAttribute("type").Get()) == "linear"
    assert str(curves.GetAttribute("wrap").Get()) == "nonperiodic"
    assert str(curves.GetAttribute("purpose").Get()) == "guide"
    basis = curves.GetAttribute("basis")
    assert not basis.HasAuthoredValueOpinion()
    assert str(curves.GetAttribute("widths").GetMetadata("interpolation")) == "uniform"
    _close(curves.GetAttribute("extent").Get(), [[-.1, -.1, -.1], [2.1, 2.1, .1]])
    loop = stage.GetPrimAtPath("/World/Loop")
    assert str(loop.GetAttribute("wrap").Get()) == "periodic"
    assert str(loop.GetAttribute("widths").GetMetadata("interpolation")) == "constant"
    cam = stage.GetPrimAtPath("/World/Cam")
    _close(cam.GetAttribute("focalLength").Get(), 35)
    _close(cam.GetAttribute("clippingRange").Get(), [0.1, 1000])
    assert str(cam.GetAttribute("projection").Get()) == "perspective"
    quat = cam.GetAttribute("xformOp:orient").Get()
    _close(quat.GetReal(), 1)
    _close(quat.GetImaginary(), [0, 0, 0])
    key = stage.GetPrimAtPath("/World/Key")
    sun = stage.GetPrimAtPath("/World/Sun")
    assert key.GetTypeName() == "SphereLight" and sun.GetTypeName() == "DistantLight"
    _close(key.GetAttribute("inputs:radius").Get(), 0.25)
    _close(key.GetAttribute("inputs:intensity").Get(), 10)
    _close(key.GetAttribute("inputs:exposure").Get(), -1)
    _close(key.GetAttribute("inputs:color").Get(), [1, 0.8, 0.6])
    _close(key.GetAttribute("xformOp:translate").Get(), [0, 3, 0])
    _close(sun.GetAttribute("inputs:angle").Get(), 1.5)
    _close(sun.GetAttribute("inputs:color").Get(), [0.9, 0.9, 1])
    rect = stage.GetPrimAtPath("/World/Rect")
    disk = stage.GetPrimAtPath("/World/Disk")
    assert rect.GetTypeName() == "RectLight" and disk.GetTypeName() == "DiskLight"
    assert str(rect.GetAttribute("light:shaderId").Get()) == "RectLight"
    assert str(disk.GetAttribute("light:shaderId").Get()) == "DiskLight"
    _close(rect.GetAttribute("inputs:width").Get(), 2)
    _close(rect.GetAttribute("inputs:height").Get(), 0.5)
    _close(rect.GetAttribute("inputs:intensity").Get(), 8)
    _close(rect.GetAttribute("inputs:exposure").Get(), 1)
    assert rect.GetAttribute("inputs:normalize").Get() is True
    assert rect.GetAttribute("inputs:enableColorTemperature").Get() is True
    _close(rect.GetAttribute("inputs:colorTemperature").Get(), 3200)
    _close(rect.GetAttribute("inputs:color").Get(), [1, 0.9, 0.8])
    _close(rect.GetAttribute("extent").Get(), [[-2, -1, -1], [2, 1, 1]])
    assert str(rect.GetAttribute("extent").GetTypeName()) == "float3[]"
    assert str(rect.GetAttribute("inputs:width").GetTypeName()) == "float"
    _close(rect.GetAttribute("xformOp:translate").Get(), [1, 2, 3])
    _close(rect.GetAttribute("xformOp:rotateX").Get(), -90)
    placed = UsdGeom.Xformable(rect).ComputeLocalToWorldTransform(1)
    _close(placed.Transform(Gf.Vec3d(0, 0, 0)), [1, 2, 3])
    _close(placed.Transform(Gf.Vec3d(0, 1, 0)), [1, 2, 2])
    _close(disk.GetAttribute("inputs:radius").Get(), 0.4)
    _close(disk.GetAttribute("inputs:intensity").Get(), 2)
    _close(disk.GetAttribute("inputs:exposure").Get(), -2)
    assert disk.GetAttribute("inputs:normalize").HasAuthoredValueOpinion() is True
    assert disk.GetAttribute("inputs:normalize").Get() is False
    assert disk.GetAttribute("inputs:enableColorTemperature").HasAuthoredValueOpinion() is False
    _close(disk.GetAttribute("inputs:color").Get(), [2.5, 0.2, 0])
    _close(disk.GetAttribute("inputs:colorTemperature").Get(), 10000)
    assert disk.GetAttribute("inputs:enableColorTemperature").Get() is False
    _close(disk.GetAttribute("extent").Get(), [[-0.4, -0.4, 0], [0.4, 0.4, 0]])
    _close(disk.GetAttribute("xformOp:scale").Get(), [2, 2, 2])
    spin = disk.GetAttribute("xformOp:rotateY")
    _close(spin.Get(Usd.TimeCode(1)), 0)
    _close(spin.Get(Usd.TimeCode(24)), 180)
    scaled = UsdGeom.Xformable(disk).ComputeLocalToWorldTransform(1)
    _close(scaled.Transform(Gf.Vec3d(0.4, 0, 0)), [0.8, 0, 0])
    off = stage.GetPrimAtPath("/World/Off")
    assert not off.IsActive()
    assert str(off.GetAttribute("xformOp:translate").GetTypeName()) == "float3"
    _close(off.GetAttribute("xformOp:rotateZ").Get(), 5)
    _close(off.GetAttribute("xformOp:rotateXYZ").Get(), [0, 10, 0])
    base = stage.GetPrimAtPath("/_Base")
    spec = stage.GetPrimAtPath("/_Spec")
    assert base.GetSpecifier() == Sdf.SpecifierClass and spec.GetSpecifier() == Sdf.SpecifierClass
    cube = stage.GetPrimAtPath("/World/Cube")
    assert cube.GetTypeName() == "Cube"
    assert cube.GetAttribute("studio:tier").Get() == "local_tier"
    assert cube.GetAttribute("studio:tag").Get() == "from_inherit"
    assert cube.GetAttribute("studio:fallback").Get() == 42
    _close(cube.GetAttribute("size").Get(), 2)
    _close(cube.GetAttribute("size").Get(Usd.TimeCode(24)), 4)
    _close(cube.GetAttribute("extent").Get(), [[-1, -1, -1], [1, 1, 1]])
    _close(cube.GetAttribute("extent").Get(Usd.TimeCode(24)), [[-2, -2, -2], [2, 2, 2]])
    sphere = stage.GetPrimAtPath("/World/Sphere")
    assert sphere.GetTypeName() == "Sphere"
    _close(sphere.GetAttribute("radius").Get(), 1.5)
    _close(sphere.GetAttribute("extent").Get(), [[-2, -2, -2], [2, 2, 2]])
    plane = stage.GetPrimAtPath("/World/Plane")
    assert plane.GetTypeName() == "Plane" and str(plane.GetAttribute("axis").Get()) == "Y"
    _close(plane.GetAttribute("extent").Get(), [[-2, 0, -1], [2, 0, 1]])
    cone = stage.GetPrimAtPath("/World/Cone")
    assert cone.GetTypeName() == "Cone" and str(cone.GetAttribute("axis").Get()) == "X"
    _close(cone.GetAttribute("extent").Get(), [[-1.5, -1, -1], [1.5, 1, 1]])
    cyl = stage.GetPrimAtPath("/World/Cylinder")
    assert cyl.GetTypeName() == "Cylinder" and str(cyl.GetAttribute("axis").Get()) == "Y"
    _close(cyl.GetAttribute("extent").Get(), [[-0.5, -2, -0.5], [0.5, 2, 0.5]])
    cap = stage.GetPrimAtPath("/World/Capsule")
    assert cap.GetTypeName() == "Capsule" and str(cap.GetAttribute("axis").Get()) == "Z"
    _close(cap.GetAttribute("extent").Get(), [[-0.5, -0.5, -1.5], [0.5, 0.5, 1.5]])
    cyl1 = stage.GetPrimAtPath("/World/Cylinder1")
    assert cyl1.GetTypeName() == "Cylinder_1" and str(cyl1.GetAttribute("axis").Get()) == "Y"
    _close(cyl1.GetAttribute("extent").Get(Usd.TimeCode(1)), [[-1, -2, -1], [1, 2, 1]])
    _close(cyl1.GetAttribute("extent").Get(Usd.TimeCode(24)), [[-1.5, -3, -1.5], [1.5, 3, 1.5]])
    cap1 = stage.GetPrimAtPath("/World/Capsule1")
    assert cap1.GetTypeName() == "Capsule_1" and str(cap1.GetAttribute("axis").Get()) == "X"
    _close(cap1.GetAttribute("extent").Get(), [[-1.6, -0.6, -0.6], [1.6, 0.6, 0.6]])
    tube = stage.GetPrimAtPath("/World/Tube")
    assert tube.GetTypeName() == "CylinderLight"
    _close(tube.GetAttribute("inputs:length").Get(), 2.4)
    _close(tube.GetAttribute("inputs:radius").Get(), 0.25)
    assert tube.GetAttribute("treatAsLine").Get() is True
    _close(tube.GetAttribute("extent").Get(), [[-1.2, -0.25, -0.25], [1.2, 0.25, 0.25]])
    dome = stage.GetPrimAtPath("/World/Dome")
    dome1 = stage.GetPrimAtPath("/World/Dome1")
    assert dome.GetTypeName() == "DomeLight" and dome1.GetTypeName() == "DomeLight_1"
    assert dome.GetAttribute("inputs:texture:file").Get().path == "./sky.hdr"
    assert str(dome.GetAttribute("inputs:texture:format").Get()) == "latlong"
    _close(dome.GetAttribute("guideRadius").Get(), 500)
    assert dome1.GetAttribute("inputs:texture:file").Get().path == "./sky.hdr"
    assert str(dome1.GetAttribute("inputs:texture:format").Get()) == "mirroredBall"
    assert str(dome1.GetAttribute("poleAxis").Get()) == "Y"
    _close(dome1.GetAttribute("guideRadius").Get(), 1000)
    override = root / "shape_override.usda"
    patched = Usd.Stage.Open(str(override))
    assert not patched.GetCompositionErrors()
    over_cube = patched.GetPrimAtPath("/World/Cube")
    _close(over_cube.GetAttribute("size").Get(), 6.0)
    _close(over_cube.GetAttribute("extent").Get(), [[-3, -3, -3], [3, 3, 3]])
    usdc = root / "scene.usdc"
    assert not usdc.read_bytes().startswith(b"#usda")
    binary = Usd.Stage.Open(str(usdc))
    assert str(UsdGeom.GetStageUpAxis(binary)) == "Z"
    assert abs(float(UsdGeom.GetStageMetersPerUnit(binary)) - 0.01) < 1e-8
    assert binary.GetTimeCodesPerSecond() == 30
    assert list(binary.GetPrimAtPath("/World/M").GetAttribute("faceVertexIndices").Get()) == [0, 1, 2]
    softbox = binary.GetPrimAtPath("/World/Softbox")
    fill = binary.GetPrimAtPath("/World/Fill")
    assert softbox.GetTypeName() == "RectLight" and fill.GetTypeName() == "DiskLight"
    assert softbox.GetAttribute("inputs:normalize").Get() is True
    _close(softbox.GetAttribute("extent").Get(), [[-60, -40, 0], [60, 40, 0]])
    _close(fill.GetAttribute("inputs:radius").Get(), 30)
    _close(fill.GetAttribute("inputs:exposure").Get(), -1)
    if hasattr(binary, "HasAuthoredTimeCodeRange"):
        assert binary.HasAuthoredTimeCodeRange() is False
    if validate:
        counts = (_validate_file(usda), _validate_file(usdc), _validate_file(override))
        print("OpenUSD", Usd.GetVersion(), "validators", counts, "issues 0", "native stage playback ok")
    else:
        print("OpenUSD", Usd.GetVersion(), "native stage playback ok")


def _fallback(create, root: Path) -> None:
    from pxr import Usd

    original = create.__globals__["_load_usd_lux"]
    create.__globals__["_load_usd_lux"] = lambda: None
    try:
        path = root / "fallback.usda"
        report = create(str(path), [
            {"path": "/World", "type": "Xform"},
            {
                "path": "/World/Key",
                "type": "SphereLight",
                "intensity": 4,
                "radius": 0.5,
                "color": [1, 1, 1],
                "xform_ops": [
                    {"op": "translate", "value": [0, 5, 0]},
                    {"op": "rotateY", "time_samples": [{"time": 0, "value": 0}, {"time": 10, "value": 45}]},
                ],
            },
            {"path": "/World/Sun", "type": "DistantLight", "angle": 2, "intensity": 1},
            {
                "path": "/World/Rect",
                "type": "RectLight",
                "width": 1.5,
                "height": 0.5,
                "normalize": True,
                "exposure": 2,
                "color_temperature": 1000,
                "enable_color_temperature": True,
                "xform_ops": [{"op": "translate", "value": [0, 1, 0]}],
            },
            {"path": "/World/Disk", "type": "DiskLight", "radius": 0.3, "intensity": 6},
            {"path": "/World/Tube", "type": "CylinderLight", "length": 1.6, "radius": 0.2, "treat_as_line": False},
            {"path": "/World/Dome", "type": "DomeLight", "texture_file": "./sky.hdr", "texture_format": "latlong", "guide_radius": 200},
            {"path": "/World/Dome1", "type": "DomeLight_1", "texture_format": "angular", "pole_axis": "scene"},
        ], default_prim="/World")
        assert report["usd_lux"] is False
        stage = Usd.Stage.Open(str(path))
        key = stage.GetPrimAtPath("/World/Key")
        assert key.GetTypeName() == "SphereLight"
        assert stage.GetPrimAtPath("/World/Sun").GetTypeName() == "DistantLight"
        _close(key.GetAttribute("inputs:radius").Get(), 0.5)
        _close(key.GetAttribute("inputs:intensity").Get(), 4)
        _close(stage.GetPrimAtPath("/World/Sun").GetAttribute("inputs:angle").Get(), 2)
        assert [str(token) for token in key.GetAttribute("xformOpOrder").Get()] == ["xformOp:translate", "xformOp:rotateY"]
        _close(key.GetAttribute("xformOp:rotateY").Get(Usd.TimeCode(10)), 45)
        rect = stage.GetPrimAtPath("/World/Rect")
        disk = stage.GetPrimAtPath("/World/Disk")
        tube = stage.GetPrimAtPath("/World/Tube")
        dome = stage.GetPrimAtPath("/World/Dome")
        dome1 = stage.GetPrimAtPath("/World/Dome1")
        assert rect.GetTypeName() == "RectLight" and disk.GetTypeName() == "DiskLight"
        assert tube.GetTypeName() == "CylinderLight" and dome.GetTypeName() == "DomeLight" and dome1.GetTypeName() == "DomeLight_1"
        _close(rect.GetAttribute("inputs:width").Get(), 1.5)
        _close(rect.GetAttribute("inputs:height").Get(), 0.5)
        _close(rect.GetAttribute("extent").Get(), [[-0.75, -0.25, 0], [0.75, 0.25, 0]])
        assert rect.GetAttribute("inputs:normalize").Get() is True
        _close(rect.GetAttribute("inputs:exposure").Get(), 2)
        _close(rect.GetAttribute("inputs:colorTemperature").Get(), 1000)
        assert rect.GetAttribute("inputs:enableColorTemperature").Get() is True
        _close(rect.GetAttribute("xformOp:translate").Get(), [0, 1, 0])
        _close(disk.GetAttribute("inputs:radius").Get(), 0.3)
        _close(disk.GetAttribute("extent").Get(), [[-0.3, -0.3, 0], [0.3, 0.3, 0]])
        _close(disk.GetAttribute("inputs:intensity").Get(), 6)
        _close(tube.GetAttribute("inputs:length").Get(), 1.6)
        _close(tube.GetAttribute("inputs:radius").Get(), 0.2)
        assert tube.GetAttribute("treatAsLine").Get() is False
        _close(tube.GetAttribute("extent").Get(), [[-0.8, -0.2, -0.2], [0.8, 0.2, 0.2]])
        assert dome.GetAttribute("inputs:texture:file").Get().path == "./sky.hdr"
        assert str(dome.GetAttribute("inputs:texture:format").Get()) == "latlong"
        _close(dome.GetAttribute("guideRadius").Get(), 200)
        assert str(dome1.GetAttribute("inputs:texture:format").Get()) == "angular"
        assert str(dome1.GetAttribute("poleAxis").Get()) == "scene"
        assert stage.GetStartTimeCode() == 0 and stage.GetEndTimeCode() == 10
    finally:
        create.__globals__["_load_usd_lux"] = original


def _validate_file(path: Path) -> int:
    from pxr import Usd, UsdValidation
    stage = Usd.Stage.Open(str(path))
    registry = UsdValidation.ValidationRegistry()
    names = [item.name for item in registry.GetAllValidatorMetadata() if not item.isSuite]
    validators = registry.GetOrLoadValidatorsByName(names)
    assert validators and len(validators) == len(names)
    issues = UsdValidation.ValidationContext(validators).Validate(stage)
    assert not issues, [e.GetErrorAsString() for e in issues]
    return len(names)


def _expect(fn, text: str) -> None:
    try:
        fn()
    except ValueError as exc:
        if text not in str(exc):
            raise AssertionError(f"{exc} does not contain {text!r}") from exc
        return
    raise AssertionError(f"expected ValueError containing {text!r}")


def _close(got, want, tol: float = 1e-5) -> None:
    if isinstance(want, (list, tuple)):
        got_items = list(got)
        assert len(got_items) == len(want), (got_items, want)
        for item, expected in zip(got_items, want):
            _close(item, expected, tol)
        return
    assert abs(float(got) - float(want)) < tol, (got, want)


if __name__ == "__main__":
    from agent_e2e_test import McpClient

    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--usd-python")
    args = parser.parse_args()
    code = f"import runpy; tests = runpy.run_path({str(Path(__file__).resolve())!r});"
    runtime = [args.binary, "--python-exit-code", "1", "--python-expr"]
    subprocess.run([*runtime, code + "tests['exercise']()"], check=True, timeout=60)
    with tempfile.TemporaryDirectory() as tmp:
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            _scene(client, Path(tmp))
        finally:
            client.close()
        reader = [args.usd_python, "-c"] if args.usd_python else runtime
        subprocess.run([*reader, code + f"tests['read_back']({tmp!r}, {bool(args.usd_python)})"],
                       check=True, timeout=60)
