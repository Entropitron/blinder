#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compare deformed UsdSkel points and joints with a relocated value-clip stage.

    python usd_clip_skin.py source.usdc output/stage.usda

The source is the single-layer courier with a coat (.usdc or .usdz).
The output keeps the same prim paths and supplies multi-sample SkelAnimation
channels from value clips. Every authored sample is checked, plus the halfway
time between neighbors, so a non-zero start or end is just another sample.
"""

import sys

from pxr import Gf, Usd, UsdGeom, UsdSkel, Vt

TOLERANCE = 1e-5
AXES = (Gf.Vec3d(1, 0, 0), Gf.Vec3d(0, 1, 0), Gf.Vec3d(0, 0, 1))


def open_stage(path):
    stage = Usd.Stage.Open(path)
    assert stage and not stage.GetCompositionErrors(), stage.GetCompositionErrors() if stage else path
    return stage


def animations(stage):
    return [prim for prim in stage.Traverse() if prim.IsA(UsdSkel.Animation)]


def varying(stage):
    paths = []
    for prim in animations(stage):
        for attr in prim.GetAttributes():
            if len(attr.GetTimeSamples()) >= 2:
                paths.append(attr.GetPath())
    return paths


def authored(stage):
    times = {float(stage.GetStartTimeCode()), float(stage.GetEndTimeCode())}
    for prim in animations(stage):
        for attr in prim.GetAttributes():
            times.update(float(time) for time in attr.GetTimeSamples())
    ordered = sorted(times)
    assert ordered[-1] > ordered[0], ordered
    return sorted(set(ordered).union((a + b) * .5 for a, b in zip(ordered, ordered[1:])))


def assert_source(stage, paths):
    for path in paths:
        attr = stage.GetAttributeAtPath(path)
        times = attr.GetTimeSamples()
        for time in (times[0], times[len(times) // 2], times[-1]):
            found = attr.GetResolveInfo(time).GetSource()
            assert found == Usd.ResolveInfoSourceTimeSamples, (path, time, found)


def assert_clips(stage, paths):
    for path in paths:
        attr = stage.GetAttributeAtPath(path)
        times = attr.GetTimeSamples()
        assert len(times) >= 2, path
        for time in (times[0], times[len(times) // 2], times[-1]):
            found = attr.GetResolveInfo(time).GetSource()
            assert found == Usd.ResolveInfoSourceValueClips, (path, time, found)


class View:
    def __init__(self, stage):
        self.stage = stage
        self.caches = {}
        self.meshes = {}
        self.skels = {}
        for prim in stage.Traverse():
            if prim.IsA(UsdSkel.Skeleton):
                self.skels[prim.GetPath()] = self.query(prim)
            elif prim.IsA(UsdGeom.Mesh) and prim.HasAPI(UsdSkel.BindingAPI):
                targets = UsdSkel.BindingAPI(prim).GetSkeletonRel().GetTargets()
                if targets:
                    self.meshes[prim.GetPath()] = self.bind(prim)
        assert self.meshes and self.skels

    def cache(self, prim):
        root = UsdSkel.Root.Find(prim)
        assert root, prim.GetPath()
        key = root.GetPath()
        if key not in self.caches:
            cache = UsdSkel.Cache()
            assert cache.Populate(root, Usd.PrimDefaultPredicate)
            self.caches[key] = cache
        return self.caches[key]

    def query(self, prim):
        return self.cache(prim).GetSkelQuery(UsdSkel.Skeleton(prim))

    def bind(self, prim):
        binding = UsdSkel.BindingAPI(prim)
        skin = self.cache(prim).GetSkinningQuery(prim)
        target = binding.GetSkeletonRel().GetTargets()[0]
        query = self.cache(prim).GetSkelQuery(UsdSkel.Skeleton(self.stage.GetPrimAtPath(target)))
        points = UsdGeom.Mesh(prim).GetPointsAttr()
        assert not points.GetTimeSamples(), prim.GetPath()
        shapes = UsdSkel.BlendShapeQuery(binding) if skin.HasBlendShapes() else None
        return {
            "prim": prim, "skin": skin, "query": query, "rest": points.Get(), "shapes": shapes,
            "indices": shapes.ComputeBlendShapePointIndices() if shapes else None,
            "offsets": shapes.ComputeSubShapePointOffsets() if shapes else None,
        }

    def points(self, path, time):
        rec = self.meshes[path]
        posed = Vt.Vec3fArray(rec["rest"])
        if rec["shapes"] is not None:
            weights = rec["query"].GetAnimQuery().ComputeBlendShapeWeights(Usd.TimeCode(time))
            subweights, blend, sub = rec["shapes"].ComputeSubShapeWeights(weights)
            assert rec["shapes"].ComputeDeformedPoints(
                subweights, blend, sub, rec["indices"], rec["offsets"], posed)
        space = rec["prim"]
        if rec["skin"].HasJointInfluences():
            xforms = rec["query"].ComputeSkinningTransforms(time)
            assert rec["skin"].ComputeSkinnedPoints(xforms, posed, Usd.TimeCode(time))
            space = rec["query"].GetSkeleton().GetPrim()
        world = UsdGeom.Xformable(space).ComputeLocalToWorldTransform(time)
        return [world.Transform(Gf.Vec3d(point)) for point in posed]

    def joints(self, path, time):
        return self.skels[path].ComputeJointWorldTransforms(UsdGeom.XformCache(time))


def gap(left, right):
    assert len(left) == len(right) and left
    return max((left[i] - right[i]).GetLength() for i in range(len(left)))


def joint_gap(left, right):
    assert len(left) == len(right) and left
    worst = 0
    for a, b in zip(left, right):
        worst = max(worst, (a.ExtractTranslation() - b.ExtractTranslation()).GetLength())
        for axis in AXES:
            worst = max(worst, (a.TransformDir(axis) - b.TransformDir(axis)).GetLength())
    return worst


def compare(source, output):
    channels = varying(source)
    assert {p.name for p in channels} == {"rotations", "translations", "blendShapeWeights"}
    assert channels == varying(output)
    assert_source(source, channels)
    assert_clips(output, channels)
    before, after = View(source), View(output)
    assert len(before.meshes) == 2 and len(before.skels) == 2
    assert sorted(before.meshes) == sorted(after.meshes)
    assert sorted(before.skels) == sorted(after.skels)
    for path in before.skels:
        order = [str(joint) for joint in before.skels[path].GetJointOrder()]
        assert order == [str(joint) for joint in after.skels[path].GetJointOrder()] and order
    times = sorted(set(authored(source)).union(authored(output)))
    assert times == [1 + i / 2 for i in range(97)]
    point_error = joint_error = travel = 0
    rest = {path: before.points(path, times[0]) for path in before.meshes}
    for time in times:
        for path in before.meshes:
            posed = before.points(path, time)
            point_error = max(point_error, gap(posed, after.points(path, time)))
            travel = max(travel, gap(rest[path], posed))
        for path in before.skels:
            joint_error = max(joint_error, joint_gap(before.joints(path, time), after.joints(path, time)))
    assert point_error < TOLERANCE and joint_error < TOLERANCE, (point_error, joint_error)
    assert travel > 1e-3, travel
    joints = sum(len(query.GetJointOrder()) for query in before.skels.values())
    print(
        f"usd clip skin: {len(before.meshes)} meshes, {joints} joints, {len(times)} times, "
        f"{len(channels)} clip channels; max point error (mm) {point_error * 1000:.6f}; "
        f"max joint translation (m) or basis error {joint_error:.3g}; travel (mm) {travel * 1000:.2f}"
    )


if __name__ == "__main__":
    compare(*map(open_stage, sys.argv[1:3]))
