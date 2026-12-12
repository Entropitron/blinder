# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Evaluate the exported USDZ's actual blend-shape bindings using standalone OpenUSD."""

import sys

from pxr import Gf, Usd, UsdGeom, UsdSkel


stage = Usd.Stage.Open(sys.argv[1])
assert (stage.GetStartTimeCode(), stage.GetEndTimeCode(), stage.GetTimeCodesPerSecond()) == (1, 13, 24)
stage.SetEditTarget(stage.GetSessionLayer())
mesh, = [p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and UsdSkel.Root.Find(p)]
assert list(UsdSkel.BindingAPI(mesh).GetBlendShapesAttr().Get()) == ["Blink", "Smile"]
assert UsdSkel.BakeSkinning(UsdSkel.Root.Find(mesh))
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
