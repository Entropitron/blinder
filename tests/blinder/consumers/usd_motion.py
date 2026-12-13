# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Verify Sable's revised animation arrays and deformations after USDZ relocation."""

import sys

from pxr import Gf, Usd, UsdGeom, UsdSkel
from usd_clip_skin import View, animations, authored, gap, open_stage


source, revision = map(open_stage, sys.argv[1:])
before, after = View(source), View(revision)
times = authored(source)
assert times == authored(revision) == [1 + i / 2 for i in range(97)]
coat, = [p for p in before.meshes if p.name == "CoatTail_Mesh"]
eyes, = [p for p in before.meshes if p.name == "Eyes_Mesh"]
assert set(before.meshes) == set(after.meshes) == {coat, eyes}
blink = UsdSkel.BlendShape.Get(source, eyes.AppendChild("Blink"))
indices, offsets = blink.GetPointIndicesAttr().Get(), blink.GetOffsetsAttr().Get()
assert len(indices) == len(offsets) == 100
changed = set()
for prim in animations(source):
    for attr in prim.GetAttributes():
        other = revision.GetAttributeAtPath(attr.GetPath())
        assert other and attr.Get() == other.Get(), attr.GetPath()
        assert attr.GetTimeSamples() == other.GetTimeSamples(), attr.GetPath()
        for time in attr.GetTimeSamples():
            expected = attr.Get(time)
            if time == 7 and attr.GetName() == "translations":
                assert prim.GetAttribute("joints").Get()[0] == "Waist"
                assert expected[0] == Gf.Vec3f(0, 0, .774)
                expected[0] = Gf.Vec3f(0, 0, .794)
                changed.add("Waist")
            if time == 7 and attr.GetName() == "blendShapeWeights":
                assert prim.GetAttribute("blendShapes").Get()[0] == "Blink" and expected[0] == 0
                expected[0] = 1
                changed.add("Blink")
            assert expected == other.Get(time), (attr.GetPath(), time)
assert changed == {"Waist", "Blink"}

roots = {path: UsdSkel.Root.Find(revision.GetPrimAtPath(path)) for path in (coat, eyes)}
for root in roots.values():
    attr = root.GetExtentAttr()
    assert attr.Get() and not attr.GetTimeSamples(), attr.GetPath()
    assert not source.GetAttributeAtPath(attr.GetPath()).HasAuthoredValueOpinion()

for time in times:
    influence = max(0, 1 - abs(time - 7))
    raised = [p + Gf.Vec3d(0, .02 * influence, 0) for p in before.points(coat, time)]
    assert gap(raised, after.points(coat, time)) < 1e-6, time
    expected = before.points(eyes, time)
    world = UsdGeom.Xformable(source.GetPrimAtPath(eyes)).ComputeLocalToWorldTransform(time)
    for index, offset in zip(indices, offsets, strict=True):
        expected[index] += world.TransformDir(Gf.Vec3d(offset)) * influence
    assert gap(expected, after.points(eyes, time)) < 1e-6, time
    boxes = UsdGeom.BBoxCache(Usd.TimeCode(time), ["default", "render"])
    for path, root in roots.items():
        world = boxes.ComputeWorldBound(root.GetPrim()).ComputeAlignedRange()
        bounds = Gf.Range3d(world.GetMin() - Gf.Vec3d(1e-6), world.GetMax() + Gf.Vec3d(1e-6))
        assert all(bounds.Contains(point) for point in after.points(path, time)), (path, time, bounds)
print(f"usd motion: matched all animation keys, coat and eyes at {len(times)} poses")
