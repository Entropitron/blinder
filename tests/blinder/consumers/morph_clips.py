# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Evaluate the exported USDZ's actual blend-shape bindings using standalone OpenUSD."""

import sys

from pxr import Gf, Usd, UsdGeom, UsdSkel


stage = Usd.Stage.Open(sys.argv[1])
assert (stage.GetStartTimeCode(), stage.GetEndTimeCode()) == (1, 13)
rate = float(sys.argv[2]) if len(sys.argv) > 2 else 24
for value in (stage.GetTimeCodesPerSecond(), stage.GetFramesPerSecond()):
    assert abs(value - rate) < 1e-5, (value, rate)
# BakeSkinning writes raw layer samples. A fresh 24 fps session layer
# would rescale them when composed over a fractional-rate package.
session = stage.GetSessionLayer()
session.timeCodesPerSecond = stage.GetTimeCodesPerSecond()
stage.SetEditTarget(session)
mesh, = [p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and UsdSkel.Root.Find(p)]
assert list(UsdSkel.BindingAPI(mesh).GetBlendShapesAttr().Get()) == ["Blink", "Smile"]
assert UsdSkel.BakeSkinning(UsdSkel.Root.Find(mesh))
assert UsdGeom.Mesh(mesh).GetPointsAttr().GetTimeSamples() == list(range(1, 14))
for sample in range(25):
    t = sample / 2
    transform = UsdGeom.Xformable(mesh).ComputeLocalToWorldTransform(1 + t)
    points = UsdGeom.Mesh(mesh).GetPointsAttr().Get(1 + t)
    assert len(points) == 4
    for point, (x, z, weight) in zip(points, (
        (-1, 1, t / 12), (1, 1, abs(t - 6) / 6), (1, -1, 0), (-1, -1, 0),
    )):
        expected = Gf.Vec3d(x + .01 * t, 2 + .02 * t + .5 * weight, z)
        actual = transform.Transform(Gf.Vec3d(point))
        assert (actual - expected).GetLength() < 1e-6, (t, actual, expected)
