#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Author a native USD stage from the worktree module and read it back with pxr.

The installed Blinder package does not contain this module yet. Both runtimes
load the worktree file with runpy:

    python3 tests/blinder/usd_author_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

MODULE = Path(__file__).resolve().parents[2] / "scripts/modules/blinder/usd_author.py"
SONDE = "/tmp/sonde-usd-venv/bin/python"

POINTS = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [2, 0, 0], [2, 1, 1]]
COUNTS = [4, 3]
INDICES = [0, 1, 2, 3, 2, 4, 5]
UVS = [[0, 0], [1, 0], [1, 1], [0, 1]]
UV_INDEX = [0, 1, 2, 3, 1, 2, 3]
COLORS = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [0, 1, 1], [1, 0, 1]]
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def exercise() -> None:
    import runpy

    ns = runpy.run_path(str(MODULE))
    types = [item["properties"]["type"]["const"] for item in ns["PROPERTIES"]["prims"]["items"]["oneOf"]]
    assert types == list(ns["PRIM_TYPES"])
    assert ns["REQUIRED"] == ("output_path", "prims", "default_prim")
    assert set(ns["PROPERTIES"]) == {"output_path", "prims", "default_prim", "up_axis", "meters_per_unit", "fps"}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _failures(ns["create_stage"], root)
        _scene(ns["create_stage"], ns, root)
        _fallback(ns["create_stage"], root)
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
    call(_curve(curve_type="cubic"), "only linear")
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


def _scene(create, ns, root: Path) -> None:
    from pxr import Sdf, Usd, UsdGeom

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
    ]
    usda = root / "scene.usda"
    report = create(str(usda), prims, default_prim="/World", up_axis="Y", meters_per_unit=1, fps=24)
    json.dumps(report)
    assert report["flattened"] is False
    assert report["format"] == "usda"
    assert report["prims"] == [prim["path"] for prim in prims]
    assert report["start_time_code"] == 1 and report["end_time_code"] == 24
    assert report["usd_lux"] is bool(ns["_load_usd_lux"]())
    assert usda.read_bytes().startswith(b"#usda")
    stage = Usd.Stage.Open(str(usda))
    assert list(stage.GetRootLayer().subLayerPaths) == []
    assert stage.GetRootLayer().GetPrimAtPath("/World/Mesh")
    assert str(UsdGeom.GetStageUpAxis(stage)) == "Y"
    assert abs(float(UsdGeom.GetStageMetersPerUnit(stage)) - 1) < 1e-8
    assert stage.GetTimeCodesPerSecond() == 24
    assert str(stage.GetDefaultPrim().GetPath()) == "/World"
    assert stage.GetStartTimeCode() == 1 and stage.GetEndTimeCode() == 24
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
    pts = stage.GetPrimAtPath("/World/Pts")
    assert [int(value) for value in pts.GetAttribute("ids").Get()] == [7, 8, 9]
    assert str(pts.GetAttribute("widths").GetMetadata("interpolation")) == "vertex"
    _close(pts.GetAttribute("widths").Get(), [0.1, 0.2, 0.3])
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
    off = stage.GetPrimAtPath("/World/Off")
    assert not off.IsActive()
    assert str(off.GetAttribute("xformOp:translate").GetTypeName()) == "float3"
    _close(off.GetAttribute("xformOp:rotateZ").Get(), 5)
    _close(off.GetAttribute("xformOp:rotateXYZ").Get(), [0, 10, 0])
    _validate_file(usda)
    usdc = root / "scene.usdc"
    crate = create(
        str(usdc),
        [{"path": "/World", "type": "Xform"}, {
            "path": "/World/Tri",
            "type": "Mesh",
            "points": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
            "face_vertex_counts": [3],
            "face_vertex_indices": [0, 1, 2],
            "subdivision_scheme": "none",
        }],
        default_prim="/World",
        up_axis="Z",
        meters_per_unit=0.01,
        fps=30,
    )
    assert crate["format"] == "usdc" and crate["start_time_code"] is None
    assert not usdc.read_bytes().startswith(b"#usda")
    binary = Usd.Stage.Open(str(usdc))
    assert str(UsdGeom.GetStageUpAxis(binary)) == "Z"
    assert abs(float(UsdGeom.GetStageMetersPerUnit(binary)) - 0.01) < 1e-8
    assert binary.GetTimeCodesPerSecond() == 30
    assert [int(value) for value in binary.GetPrimAtPath("/World/Tri").GetAttribute("faceVertexIndices").Get()] == [0, 1, 2]
    if hasattr(binary, "HasAuthoredTimeCodeRange"):
        assert binary.HasAuthoredTimeCodeRange() is False


def _fallback(create, root: Path) -> None:
    from pxr import Usd

    # runpy returns a copy of the module dict, so patch the function globals.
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
        assert stage.GetStartTimeCode() == 0 and stage.GetEndTimeCode() == 10
    finally:
        create.__globals__["_load_usd_lux"] = original


def _validate_file(path: Path) -> None:
    try:
        from pxr import Usd, UsdValidation
    except Exception:
        return
    stage = Usd.Stage.Open(str(path))
    registry = UsdValidation.ValidationRegistry()
    names = [item.name for item in registry.GetAllValidatorMetadata() if not item.isSuite]
    if not names:
        return
    context = UsdValidation.ValidationContext(registry.GetOrLoadValidatorsByName(names))
    errors = [
        f"{error.GetIdentifier()}: {error.GetMessage()}"
        for error in context.Validate(stage)
        if error.GetType().name.lower() == "error"
    ]
    if errors:
        raise AssertionError("USD validation errors:\n" + "\n".join(errors))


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


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise AssertionError(f"{cmd[0]} exited {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    if "usd_author ok" not in proc.stdout:
        raise AssertionError(f"missing success marker\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--usd-python", default=SONDE)
    args = parser.parse_args()
    for line in MODULE.read_text(encoding="utf-8").splitlines():
        if line.startswith(("import pxr", "from pxr", "import blinder", "from blinder")):
            raise SystemExit(f"module imports a dependency at top level: {line}")
    loaded: set[str] = set()
    previous = {name for name in sys.modules if name == "pxr" or name.startswith("pxr.") or name == "blinder" or name.startswith("blinder.")}
    runpy.run_path(str(MODULE))
    loaded = {name for name in sys.modules if name == "pxr" or name.startswith("pxr.") or name == "blinder" or name.startswith("blinder.")}
    if loaded - previous:
        raise SystemExit(f"importing usd_author loaded {sorted(loaded - previous)}")
    code = f"import runpy; runpy.run_path({str(Path(__file__).resolve())!r})['exercise']()"
    _run([args.binary, "--python-expr", code])
    _run([args.usd_python, "-c", code])
