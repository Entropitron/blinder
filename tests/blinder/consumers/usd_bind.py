# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check weighted and rigid UsdSkel world positions on a relocated bind package.

Skinning is evaluated with UsdSkel queries at each time code. That keeps
subframes on the joint rotation instead of a chord between baked points.

    python usd_bind.py relocated/asset.usdz relocated/flex.usdz
"""

import math
import sys

from pxr import Gf, Usd, UsdGeom, UsdSkel, Vt


TOLERANCE = 1e-5
TIMES = (0, .5, 1, 1.5, 2)
PIVOT = Gf.Vec3d(3, 0, 0)
ROOT = Gf.Vec3d(10, 20, 0)
# Mesh-local points, the mesh translation, and the Tip weight of each point.
# Base holds the remaining weight. Badge is rigid on Tip.
MESHES = (
    ("/Asset/Strip", ((0, 0, 0), (1, 0, 0), (2, 0, 0), (2, 1, 0)), (2, 0, 0), (0, .25, 1, .75)),
    ("/Asset/Badge", ((0, 0, 0), (1, 0, 0), (0, 1, 0)), (4, 0, 0), (1, 1, 1)),
)


def rotate_z(point, angle):
    cosine, sine = math.cos(angle), math.sin(angle)
    offset = point - PIVOT
    return PIVOT + Gf.Vec3d(
        offset[0] * cosine - offset[1] * sine,
        offset[0] * sine + offset[1] * cosine,
        offset[2],
    )


def expected(point, translation, tip_weight, time):
    """Bind position, Tip spin about its rest origin, then the shared root lift."""
    bind = Gf.Vec3d(point) + Gf.Vec3d(translation)
    turned = rotate_z(bind, time * math.pi / 4)
    return bind * (1 - tip_weight) + turned * tip_weight + ROOT + Gf.Vec3d(0, time, 0)


assert len(sys.argv) == 3, "usage: usd_bind.py relocated/asset.usdz relocated/flex.usdz"
stage = Usd.Stage.Open(sys.argv[1])
assert stage and not stage.GetCompositionErrors(), stage.GetCompositionErrors() if stage else sys.argv[1]
root = UsdSkel.Root.Get(stage, "/Asset")
assert root.GetPrim().IsValid()
cache = UsdSkel.Cache()
assert cache.Populate(root, Usd.PrimDefaultPredicate)
skeleton = UsdSkel.Skeleton.Get(stage, "/Asset/Rig")
query = cache.GetSkelQuery(skeleton)
assert [str(joint) for joint in query.GetJointOrder()] == ["Base", "Base/Tip"]

worst = 0
for time in TIMES:
    code = Usd.TimeCode(time)
    transforms = query.ComputeSkinningTransforms(code)
    world = UsdGeom.Xformable(skeleton.GetPrim()).ComputeLocalToWorldTransform(code)
    for path, points, translation, weights in MESHES:
        prim = stage.GetPrimAtPath(path)
        skin = cache.GetSkinningQuery(prim)
        posed = Vt.Vec3fArray(UsdGeom.Mesh(prim).GetPointsAttr().Get())
        assert len(posed) >= len(points) == len(weights), path
        assert skin.HasJointInfluences() and skin.ComputeSkinnedPoints(transforms, posed, code), (path, time)
        for point, weight, actual in zip(points, weights, posed):
            goal = expected(point, translation, weight, time)
            delta = (world.Transform(Gf.Vec3d(actual)) - goal).GetLength()
            assert delta < TOLERANCE, (path, time, delta)
            worst = max(worst, delta)
assert worst < TOLERANCE, worst
print(f"usd bind: {len(TIMES)} times, max error {worst:.3g}")

flex = Usd.Stage.Open(sys.argv[2])
assert flex and not flex.GetCompositionErrors()
updated = UsdSkel.Root.Get(flex, "/Asset")
assert root.GetExtentAttr().GetTimeSamples() == [0, 2]
assert not updated.GetExtentAttr().GetTimeSamples()
# The expression shifts each affected point by 2 * time/4 before
# skinning. The default pose is identical to the opening pose.
envelope = Gf.Range3d()
for time in TIMES:
    for path, points, translation, weights in MESHES:
        for i, (point, weight) in enumerate(zip(points, weights, strict=True)):
            offset = time / 2 if path == "/Asset/Badge" or i == 2 else 0
            shaped = Gf.Vec3d(point) + Gf.Vec3d(offset, 0, 0)
            envelope.UnionWith(expected(shaped, translation, weight, time))
padding = Gf.Vec3d(.125)
low, high = envelope.GetMin() - padding, envelope.GetMax() + padding
assert high[0] > ROOT[0] + 5.2  # Endpoint boxes alone miss the swinging badge.
for time in (Usd.TimeCode.Default(), *map(Usd.TimeCode, TIMES)):
    a, b = updated.GetExtentAttr().Get(time)
    assert Gf.IsClose(Gf.Vec3d(a), low - ROOT, TOLERANCE) and Gf.IsClose(Gf.Vec3d(b), high - ROOT, TOLERANCE)
    cache = UsdGeom.BBoxCache(time, ["default", "render"])
    box = cache.ComputeWorldBound(updated.GetPrim()).ComputeAlignedRange()
    assert Gf.IsClose(box.GetMin(), low, TOLERANCE) and Gf.IsClose(box.GetMax(), high, TOLERANCE), box

# Use OpenUSD's baker for the expression pose. Rigid attachments may
# animate the transform instead of baking the rotation into the points.
flex.SetEditTarget(flex.GetSessionLayer())
assert UsdSkel.BakeSkinning(UsdSkel.Root.Get(flex, "/Asset"))
for name, goals in (
        ("Strip", [(12, 22, 0), (13, 22, 0), (13, 24, 0), (12.5, 23, 0)]),
        ("Badge", [(13, 24, 0), (13, 25, 0), (12, 24, 0)])):
    mesh = UsdGeom.Mesh.Get(flex, "/Asset/" + name)
    world = mesh.ComputeLocalToWorldTransform(2)
    for point, goal in zip(mesh.GetPointsAttr().Get(2), goals, strict=True):
        actual = world.Transform(Gf.Vec3d(point))
        assert (actual - Gf.Vec3d(goal)).GetLength() < TOLERANCE, (name, actual, goal)
