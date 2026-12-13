# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake the coat in memory and write its skinned Y-up world points."""

import hashlib
import json
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdSkel

package, output = map(Path, sys.argv[1:3])
before = hashlib.sha256(package.read_bytes()).digest()
source = Usd.Stage.Open(str(package))
assert not source.GetCompositionErrors()
layer = Sdf.Layer.CreateAnonymous(".usda")
layer.TransferContent(source.GetRootLayer())
stage = Usd.Stage.Open(layer)
stage.SetEditTarget(stage.GetRootLayer())
assert stage.GetRootLayer().identifier != source.GetRootLayer().identifier
assert UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.y
assert UsdGeom.GetStageMetersPerUnit(stage) == 1
assert (stage.GetStartTimeCode(), stage.GetEndTimeCode(), stage.GetTimeCodesPerSecond()) == (1, 49, 24)

root = UsdSkel.Root.Get(stage, "/root/SableCoat")
skel = UsdSkel.Skeleton.Get(stage, "/root/SableCoat/SableCoat")
assert root.GetPrim().IsValid() and skel.GetPrim().IsValid(), "missing skeleton"
joints = [str(joint) for joint in skel.GetJointsAttr().Get()]
assert joints == ["Waist", "Waist/Hem", "Waist/Hem/Tail", "Waist/Hem/Tail/Tip"]
assert len(skel.GetBindTransformsAttr().Get()) == len(skel.GetRestTransformsAttr().Get()) == len(joints)
anim, = [UsdSkel.Animation(prim) for prim in skel.GetPrim().GetChildren() if prim.IsA(UsdSkel.Animation)]
assert [str(joint) for joint in anim.GetJointsAttr().Get()] == joints
cache = UsdSkel.Cache()
cache.Populate(root, Usd.PrimDefaultPredicate)
query = cache.GetSkelQuery(skel)
assert [str(joint) for joint in query.GetJointOrder()] == joints
assert [str(joint) for joint in query.GetAnimQuery().GetJointOrder()] == joints

mesh = UsdGeom.Mesh.Get(stage, "/root/SableCoat/CoatTail/CoatTail_Mesh")
binding = UsdSkel.BindingAPI(mesh)
assert binding.GetSkeleton().GetPath() == skel.GetPath()
assert UsdSkel.Root.Find(mesh.GetPrim()).GetPath() == root.GetPath()
element = binding.GetJointWeightsPrimvar().GetElementSize()
assert element == binding.GetJointIndicesPrimvar().GetElementSize() and 2 <= element <= 4
indices = list(binding.GetJointIndicesPrimvar().Get())
weights = list(binding.GetJointWeightsPrimvar().Get())
count = len(mesh.GetPointsAttr().Get())
assert len(indices) == len(weights) == count * element
yoke, tip = [], []
for vertex in range(count):
    span = slice(vertex * element, (vertex + 1) * element)
    pairs = [(int(index), float(weight)) for index, weight in zip(indices[span], weights[span])]
    assert all(0 <= index < len(joints) for index, _ in pairs)
    assert abs(sum(weight for _, weight in pairs) - 1) < 1e-4
    live = [(index, weight) for index, weight in pairs if weight > 1e-5]
    joint, weight = max(pairs, key=lambda pair: pair[1])
    if joints[joint].endswith("Tip") and weight >= .5:
        tip.append(vertex)
    if len(live) == 1 and joints[live[0][0]] == "Waist" and abs(live[0][1] - 1) < 1e-5:
        yoke.append(vertex)
assert len(yoke) == 7 and tip and set(yoke).isdisjoint(tip)
bind = mesh.GetPointsAttr().Get()
offsets = {i: Gf.Vec3d(bind[i]) - Gf.Vec3d(0, 0, .8) for i in yoke}
assert sorted(round(p[0], 4) for p in offsets.values() if abs(p[1] + .0975) < 1e-6) == [-.068, 0, .068]

assert UsdSkel.BakeSkinning(root)
assert skel.GetPrim().IsA(UsdSkel.Skeleton) and [str(joint) for joint in skel.GetJointsAttr().Get()] == joints
points = mesh.GetPointsAttr()
assert points.GetTimeSamples() == list(range(1, 50))


def world(time):
    transform = mesh.ComputeLocalToWorldTransform(time)
    return [transform.Transform(Gf.Vec3d(point)) for point in points.Get(time)]


def centroid(samples, ids):
    return sum((samples[index] for index in ids), Gf.Vec3d(0, 0, 0)) / len(ids)


samples = {time: world(time) for time in range(1, 50)}
rest = samples[1]
travel = [max((samples[time][vertex] - rest[vertex]).GetLength() for time in samples) for vertex in range(count)]
pelvis = UsdGeom.Xformable(stage.GetPrimAtPath("/root/Pelvis"))
gap = bend = 0
rest_span = (centroid(rest, tip) - centroid(rest, yoke)).GetLength()
for time, posed in samples.items():
    bend = max(bend, abs((centroid(posed, tip) - centroid(posed, yoke)).GetLength() - rest_span))
    anchor = pelvis.ComputeLocalToWorldTransform(time)
    for i, offset in offsets.items():
        gap = max(gap, (posed[i] - anchor.Transform(offset)).GetLength())
assert max(travel) > .05 and max(travel[vertex] for vertex in yoke) > .01
assert max(travel) > max(travel[vertex] for vertex in yoke) + .03
assert bend > .001 and gap < 1e-5

payload = {
    "space": "gltf", "up": "Y", "mesh": "CoatTail", "skeleton": joints, "yoke": yoke,
    "frames": {time: [list(point) for point in posed] for time, posed in samples.items()},
}
output.write_text(json.dumps(payload, separators=(",", ":")) + "\n")
assert hashlib.sha256(package.read_bytes()).digest() == before and not source.GetRootLayer().dirty
print("OpenUSD", ".".join(map(str, Usd.GetVersion())), f"{count} coat points;", len(yoke),
      "yoke verts pinned;", len(samples), "poses; travel/bend/attachment (mm)",
      f"{max(travel) * 1000:.2f}", f"{bend * 1000:.2f}", f"{gap * 1000:.4f}")
