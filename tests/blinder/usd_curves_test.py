#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP --no-python checks for cubic BasisCurves written by blinder_create_stage.

Omitted widths_interpolation is inferred as constant (one value), uniform (one
per strand), or vertex (one per control). varying is explicit: one open cubic
segment takes two widths. An extent must contain a dense sampling of the spline
expanded by the interpolated radius. Catmull-Rom positions and vertex diameters
can leave the control-point bounds.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

# One nonperiodic cubic segment. t=0.5 is (1.5, -0.0625, 0), below every control.
OVERSHOOT = [[0, 0, 0], [1, 0, 0], [2, 0, 0], [3, 1, 0]]
BEZIER_OPEN = [[0, 0, 0], [1, 0.25, 0], [1, 1, 0], [2, 1, 0]]
BEZIER_LONG = BEZIER_OPEN + [[3, 1, 0], [3, 0.25, 0], [4, 0, 0]]
BEZIER_LOOP = [
    [1, 0, 0], [0.5, 0.866, 0], [-0.5, 0.866, 0],
    [-1, 0, 0], [-0.5, -0.866, 0], [0.5, -0.866, 0],
]
BSPLINE_OPEN = [[0, 0, 0], [1, 0.2, 0], [2, -0.1, 0], [3, 0.2, 0], [4, 0, 0]]
BSPLINE_LOOP = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
CATMULL_LOOP = [[0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]
# Vertex diameters. t=0.5 evaluates to 1.125, above every control width.
WIDTH_BULGE = [0.0, 1.0, 1.0, 0.0]
PADDED = [[-2, -2, -2], [4, 3, 2]]
WORLD = {"path": "/World", "type": "Xform"}

# name, points, counts, basis, wrap, widths, explicit interpolation or None, extent or None
CURVES = (
    ("BezierOpen", BEZIER_OPEN, [4], "bezier", "nonperiodic", [0.2, 0.4, 0.6, 0.8], None, None),
    ("BezierLoop", BEZIER_LOOP, [6], "bezier", "periodic", [0.2, 0.3, 0.4, 0.5, 0.4, 0.3], None, None),
    ("BsplineOpen", BSPLINE_OPEN, [5], "bspline", "nonperiodic", [0.1, 0.2, 0.3, 0.4, 0.5], None, None),
    ("BsplineLoop", BSPLINE_LOOP, [4], "bspline", "periodic", [0.2, 0.3, 0.4, 0.5], None, None),
    ("CatmullOpen", OVERSHOOT, [4], "catmullRom", "nonperiodic", [0.02], None, None),
    ("CatmullWidths", OVERSHOOT, [4], "catmullRom", "nonperiodic", WIDTH_BULGE, None, None),
    # Negative inner Bezier controls are fine when the strand stays positive.
    ("Pinch", OVERSHOOT, [4], "catmullRom", "nonperiodic", [8, 1, 1, 8], None, None),
    ("CatmullLoop", CATMULL_LOOP, [4], "catmullRom", "periodic", [0.2, 0.4, 0.6, 0.8], None, None),
    ("Strands", BEZIER_OPEN + BEZIER_LONG, [4, 7], "bezier", "nonperiodic", [0.25, 0.5], None, None),
    ("Varying", BEZIER_OPEN, [4], "bezier", "nonperiodic", [0.2, 0.8], "varying", None),
    ("Padded", BEZIER_OPEN, [4], "bezier", "nonperiodic", [0.2], None, PADDED),
)


def exercise(binary: str, usd_pythons: list[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        from agent_e2e_test import McpClient

        client = McpClient(binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            _reject(client, root)
            _layered_widths(client, root)
            _author(client, root)
            for name in ("curves.usda", "curves.usdc"):
                _sample(client, root / name)
        finally:
            client.close()
        code = f"import runpy; runpy.run_path({str(Path(__file__).resolve())!r})['read_back']({str(root)!r})"
        for usd_python in usd_pythons:
            subprocess.run([usd_python, "-c", code], check=True, timeout=180)
    print("usd_curves ok")


def _layered_widths(client, root):
    # A stronger layer changes just the indices, not the authored widths.
    base, override = root / "wire.usda", root / "override.usda"
    base.write_text("""#usda 1.0
(
    upAxis = "Z"
    metersPerUnit = 0.01
)
def Xform "Root" {
    double3 xformOp:translate.timeSamples = {0: (4,0,-1), 4: (8,0,3)}
    float3 xformOp:scale = (3, 1, 5)
    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    def BasisCurves "Path" {
        uniform token type = "linear"
        uniform token wrap = "periodic"
        int[] curveVertexCounts = [3, 3]
        point3f[] points.timeSamples = {
          0: [(0,0,0),(1,0,0),(2,2,0), (0,0,0),(1,4,0),(2,2,0)],
          4: [(0,0,0),(1,0,0),(2,2,0), (0,0,2),(1,4,2),(2,2,2)]
        }
        float[] widths = [100] (interpolation="constant")
        float[] primvars:widths = [1,2,3,4,5,6] (interpolation="varying")
        int[] primvars:widths:indices = [0,1,2,5,4,3]
    }
}
def BasisCurves "Far" {
    int[] curveVertexCounts = [4]
    point3f[] points = [(8000000,9000000,-7000000), (8000000,9000000,-7000000),
                        (8000000,9000000,-7000000), (8000000,9000000,-7000000)]
}
""")
    override.write_text("""#usda 1.0
(
    subLayers = [@wire.usda@]
)
over "Root" {
    over "Path" {
        int[] primvars:widths:indices = [0,1,2,0,1,2]
    }
}
""")
    for path, widths in ((base, [6, 5, 4, 5, 6]), (override, [1, 2, 3, 2, 1])):
        result, _ = client.tool("blinder_sample_usd_curve", {
            "filepath": str(path), "prim_path": "/Root/Path", "time_code": 2, "curve_index": 1,
            "parameters": [0, 1/3, 2/3, 5/6, 1],
        })
        assert result["points"] == [[6, 0, 6], [9, 4, 6], [12, 2, 6], [9, 1, 6], [6, 0, 6]]
        assert result["widths"] == widths
        _near(result["tangents"][0], [.6, .8, 0])
    # Exercise USD schema fallbacks and cancellation at repeated controls.
    stationary, _ = client.tool("blinder_sample_usd_curve", {
        "filepath": str(override), "prim_path": "/Far", "parameters": [.23, 1, .23, 0],
    })
    assert stationary["basis"] == "bezier" and stationary["widths"] is None
    assert stationary["tangents"] == [[0, 0, 0]] * 4
    for point in stationary["points"]:
        _near(point, [8000000, 9000000, -7000000])


def _author(client, root: Path) -> None:
    prims = [WORLD] + [_curve(*spec) for spec in CURVES]
    for label, widths in (("Shared", [1, 2, 3, 4, 5, 6]), ("Separate", [1, 2, 3, 1, 4, 5, 6, 8])):
        prims.append(_curve(label, BEZIER_LOOP, [3, 3], None, "periodic", widths, "varying", None, "linear"))
    for path in (root / "curves.usda", root / "curves.usdc"):
        report, _ = client.tool("blinder_create_stage", {
            "output_path": str(path),
            "prims": prims,
            "default_prim": "/World",
        })
        assert report["flattened"] is False
        assert report["format"] == path.suffix[1:]
        assert report["prims"] == [prim["path"] for prim in prims]
        assert path.is_file() and path.stat().st_size > 0
    text = (root / "curves.usda").read_text(encoding="utf-8")
    assert text.startswith("#usda")
    for token in ("cubic", "bezier", "bspline", "catmullRom", "varying"):
        assert token in text, token
    assert not (root / "curves.usdc").read_bytes().startswith(b"#usda")


def _sample(client, path: Path) -> None:
    """blinder_sample_usd_curve on the authored stage, checked against the basis matrix."""
    thin = _one(client, path, "/World/CatmullOpen", [0.5])
    _near(thin["points"][0], _blend(0.5, "catmullRom", OVERSHOOT))
    assert thin["points"][0][1] < 0, thin["points"][0]
    _near(thin["widths"], [0.02])

    bulge = _one(client, path, "/World/CatmullWidths", [0.5])
    _near(bulge["points"][0], _blend(0.5, "catmullRom", OVERSHOOT))
    _near(bulge["widths"], [1.125])
    assert bulge["widths"][0] > max(WIDTH_BULGE)
    _near(_one(client, path, "/World/Pinch", [.5])["widths"], [.125])

    varying = _one(client, path, "/World/Varying", [0.0, 0.5, 1.0])
    _near(varying["widths"], [0.2, 0.5, 0.8])
    short = _one(client, path, "/World/Strands", [0.25], curve_index=0)
    long = _one(client, path, "/World/Strands", [0.25], curve_index=1)
    _near(short["widths"], [0.25])
    _near(long["widths"], [0.5])
    assert short["segment_count"] == 1 and long["segment_count"] == 2
    for label, last in (("Shared", 4), ("Separate", 8)):
        loop, _ = client.tool("blinder_sample_usd_curve", {
            "filepath": str(path), "prim_path": f"/World/{label}", "curve_index": 1,
            "parameters": [0, 2/3, 5/6, 1],
        })
        assert loop["points"][0] == loop["points"][-1]
        _near(loop["widths"], [4, 6, (6 + last) / 2, last])


def _one(client, path: Path, prim_path: str, parameters: list[float], curve_index: int = 0) -> dict:
    report, _ = client.tool("blinder_sample_usd_curve", {
        "filepath": str(path),
        "prim_path": prim_path,
        "curve_index": curve_index,
        "parameters": parameters,
    })
    assert report["curve_type"] == "cubic", report
    assert len(report["points"]) == len(parameters)
    assert len(report["widths"]) == len(parameters)
    return report


def _reject(client, root: Path) -> None:
    base = _curve(*CURVES[0])
    cases = (
        ({"points": BEZIER_OPEN[:3], "curve_vertex_counts": [3]}, "curve vertex count"),
        ({"points": BEZIER_LONG[:5], "curve_vertex_counts": [5]}, "curve vertex count"),
        ({"wrap": "periodic"}, "curve vertex count"),
        ({"basis": "bspline", "curve_vertex_counts": [3], "points": BSPLINE_OPEN[:3]}, "curve vertex count"),
        ({"basis": "catmullRom", "curve_vertex_counts": [2], "points": OVERSHOOT[:2]}, "curve vertex count"),
        ({"curve_vertex_counts": [4, 3], "points": BEZIER_LONG}, "curve vertex count"),
        ({"curve_type": "linear"}, "basis"),
        ({"basis": None}, "basis"),
        ({"basis": "cardinal"}, "basis"),
        ({"widths": [.2, .8]}, "widths"),
        ({"widths": [.2, .5, .8], "widths_interpolation": "varying"}, "varying"),
        ({"curve_type": "linear", "basis": None, "wrap": "periodic", "points": BEZIER_LOOP,
          "curve_vertex_counts": [3, 3], "widths": [1] * 7, "widths_interpolation": "varying"}, "varying"),
        ({"widths": None, "widths_interpolation": "varying"}, "widths"),
        ({"widths": [-.1]}, "widths"),
        ({"basis": "catmullRom", "widths": [10, 1, 1, 10]}, "negative diameter"),
        ({"basis": "catmullRom", "widths": [0, 0, 0, 1]}, "negative diameter"),
        ({"basis": "catmullRom", "points": OVERSHOOT, "widths": [.02],
          "extent": [[-.02, -.02, -.02], [3.02, 1.02, .02]]}, "extent"),
    )
    for changes, text in cases:
        prim = {k: v for k, v in {**base, **changes}.items() if v is not None}
        path = root / "refused.usda"
        response = client.call("tools/call", {
            "name": "blinder_create_stage",
            "arguments": {"output_path": str(path), "prims": [WORLD, prim], "default_prim": "/World"},
        })
        result = response["result"]
        assert result["isError"] is True, changes
        message = result["content"][0]["text"]
        assert text in message, (changes, message)
        assert not path.exists(), changes


def _curve(name, points, counts, basis, wrap, widths, interpolation, extent, curve_type="cubic"):
    prim = {
        "path": f"/World/{name}",
        "type": "BasisCurves",
        "points": points,
        "curve_vertex_counts": counts,
        "curve_type": curve_type,
        "wrap": wrap,
    }
    if basis is not None:
        prim["basis"] = basis
    if widths is not None:
        prim["widths"] = widths
    if interpolation is not None:
        prim["widths_interpolation"] = interpolation
    if extent is not None:
        prim["extent"] = extent
    return prim


def _blend(t: float, basis: str, controls):
    # Direct Bernstein, uniform spline and Hermite polynomials, independent
    # of the matrix implementation used by the sampler.
    u = 1 - t
    if basis == "bezier":
        coeff = [u**3, 3*t*u*u, 3*t*t*u, t**3]
    elif basis == "bspline":
        coeff = [u**3/6, (4 - 6*t*t + 3*t**3)/6, (4 - 6*u*u + 3*u**3)/6, t**3/6]
    else:
        coeff = [-t*u*u/2, (1 + 2*t)*u*u + t*t*u/2, (1 + 2*u)*t*t + t*u*u/2, -t*t*u/2]
    if isinstance(controls[0], (int, float)):
        return sum(coeff[col] * controls[col] for col in range(4))
    return [sum(coeff[col] * controls[col][axis] for col in range(4)) for axis in range(3)]


def _segment_counts(counts, basis: str, wrap: str) -> list[int]:
    if basis == "bezier" and wrap == "periodic":
        return [count // 3 for count in counts]
    if basis == "bezier":
        return [(count - 4) // 3 + 1 for count in counts]
    if wrap == "periodic":
        return list(counts)
    return [count - 3 for count in counts]


def _mode(widths, counts, interpolation) -> str:
    if interpolation:
        return interpolation
    if len(widths) == sum(counts):
        return "vertex"
    if len(widths) == 1:
        return "constant"
    if len(widths) == len(counts):
        return "uniform"
    raise AssertionError((len(widths), counts, interpolation))


def _dense(points, counts, basis, wrap, widths, mode):
    """33 samples per strand. Radius is half the interpolated diameter."""
    offset = 0
    varying_at = 0
    samples = []
    for strand, (count, nseg) in enumerate(zip(counts, _segment_counts(counts, basis, wrap))):
        stride = 3 if basis == "bezier" else 1
        extra = 0 if wrap == "periodic" else 1
        for step in range(33):
            u = step / 32
            segment = min(int(u * nseg), nseg - 1)
            t = u * nseg - segment
            local = [(stride * segment + index) % count for index in range(4)]
            point = _blend(t, basis, [points[offset + index] for index in local])
            if mode == "constant":
                width = widths[0]
            elif mode == "uniform":
                width = widths[strand]
            elif mode == "vertex":
                width = _blend(t, basis, [widths[offset + index] for index in local])
            else:
                following = (segment + 1) % (nseg + extra)
                width = (1 - t) * widths[varying_at + segment] + t * widths[varying_at + following]
            samples.append((u, point, width / 2))
        offset += count
        if mode == "varying":
            varying_at += nseg + extra
    return samples


def read_back(directory: str) -> None:
    from pxr import Usd, UsdGeom

    root = Path(directory)
    for name in ("curves.usda", "curves.usdc"):
        stage = Usd.Stage.Open(str(root / name))
        assert stage, name
        for spec in CURVES:
            _read_curve(UsdGeom, stage, *spec)
        for label, expected in (("Shared", [1, 2, 3, 4, 5, 6]), ("Separate", [1, 2, 3, 1, 4, 5, 6, 8])):
            loop = UsdGeom.BasisCurves.Get(stage, f"/World/{label}")
            assert loop.GetWidthsInterpolation() == "varying" and list(loop.GetWidthsAttr().Get()) == expected
            assert loop.ComputeVaryingDataSize(Usd.TimeCode.Default()) == 8
        count = _validate(stage)
        print("OpenUSD", Usd.GetVersion(), name, "validators", count, "issues 0")


def _read_curve(UsdGeom, stage, name, points, counts, basis, wrap, widths, interpolation, extent) -> None:
    from pxr import Usd

    path = f"/World/{name}"
    curves = UsdGeom.BasisCurves(stage.GetPrimAtPath(path))
    assert str(curves.GetTypeAttr().Get()) == "cubic", path
    assert str(curves.GetBasisAttr().Get()) == basis, path
    assert curves.GetBasisAttr().HasAuthoredValueOpinion(), path
    assert str(curves.GetWrapAttr().Get()) == wrap, path
    authored_counts = [int(value) for value in curves.GetCurveVertexCountsAttr().Get()]
    assert authored_counts == counts, path
    segments = _segment_counts(counts, basis, wrap)
    assert list(curves.ComputeSegmentCounts(Usd.TimeCode.Default())) == segments, path
    mode = _mode(widths, counts, interpolation)
    assert str(curves.GetWidthsInterpolation()) == mode, path
    authored_widths = [float(value) for value in curves.GetWidthsAttr().Get()]
    assert len(authored_widths) == len(widths), path
    for got, want in zip(authored_widths, widths):
        assert abs(got - want) < 1e-5, (path, got, want)
    authored_points = [[float(coord) for coord in point] for point in curves.GetPointsAttr().Get()]
    for got, want in zip(authored_points, points, strict=True):
        _near(got, want)
    authored_extent = [[float(coord) for coord in corner] for corner in curves.GetExtentAttr().Get()]
    if extent is not None:
        for got, want in zip(authored_extent, extent):
            for coord, expected in zip(got, want):
                assert abs(coord - expected) < 1e-5, (path, got, want)
    for u, point, radius in _dense(authored_points, counts, basis, wrap, authored_widths, mode):
        assert radius >= -1e-6, (path, u, radius)
        _inside(authored_extent, point, max(radius, 0.0), path, u)


def _inside(extent, point, radius: float, path: str, u: float) -> None:
    low, high = extent
    for axis in range(3):
        assert low[axis] <= point[axis] - radius + 1e-4, (path, u, axis, point, radius, extent)
        assert high[axis] >= point[axis] + radius - 1e-4, (path, u, axis, point, radius, extent)


def _validate(stage) -> int:
    from pxr import UsdValidation

    registry = UsdValidation.ValidationRegistry()
    names = [item.name for item in registry.GetAllValidatorMetadata() if not item.isSuite]
    validators = registry.GetOrLoadValidatorsByName(names)
    assert validators and len(validators) == len(names)
    issues = UsdValidation.ValidationContext(validators).Validate(stage)
    assert not issues, [error.GetErrorAsString() for error in issues]
    return len(names)


def _near(got, want, tol: float = 1e-4) -> None:
    assert len(got) == len(want), (got, want)
    for coord, expected in zip(got, want):
        assert abs(float(coord) - expected) < tol, (got, want)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--usd-python", action="append", default=[])
    args = parser.parse_args()
    exercise(args.binary, args.usd_python)
