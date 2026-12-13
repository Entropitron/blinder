# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compare actual UsdSkel deformation and bone attachments against Three.js playback."""

import json
import math
from pathlib import Path
import sys

from pxr import Gf, Usd, UsdGeom, UsdSkel, UsdValidation

stage = Usd.Stage.Open(sys.argv[1])
reference = json.loads(Path(sys.argv[2]).read_text())
assert not stage.GetCompositionErrors()
assert UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.y
assert UsdGeom.GetStageMetersPerUnit(stage) == 1
assert (stage.GetStartTimeCode(), stage.GetEndTimeCode(), stage.GetTimeCodesPerSecond()) == (1, 49, 24)
registry = UsdValidation.ValidationRegistry()
names = [m.name for m in registry.GetAllValidatorMetadata() if not m.isSuite]
validators = registry.GetOrLoadValidatorsByName(names)
assert validators and len(validators) == len(names)
issues = UsdValidation.ValidationContext(validators).Validate(stage)
assert not issues, [e.GetErrorAsString() for e in issues]

mesh, = [UsdGeom.Mesh(p) for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and p.GetName() == "Body_Mesh"]
binding = UsdSkel.BindingAPI(mesh)
assert 2 <= binding.GetJointWeightsPrimvar().GetElementSize() <= 4
skel, = [UsdSkel.Skeleton(p) for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton)]
assert len(skel.GetJointsAttr().Get()) == len(skel.GetBindTransformsAttr().Get()) == 25
assert len(reference["samples"]) == 49


def key(p):
    return tuple(round(x, 6) for x in p)


lookup = {key(p): i for i, p in enumerate(reference["bind"])}
to_world = mesh.ComputeLocalToWorldTransform(1)
indices = [lookup[key(to_world.Transform(Gf.Vec3d(p)))] for p in mesh.GetPointsAttr().Get()]
assert len(set(indices)) == len(reference["bind"]) == len(indices)
stage.SetEditTarget(stage.GetSessionLayer())
assert UsdSkel.BakeSkinning(UsdSkel.Root.Find(mesh.GetPrim()))
assert mesh.GetPointsAttr().GetTimeSamples() == list(range(1, 50))
error = contact = 0
for t in range(1, 50):
    sample = reference["samples"][str(t)]
    to_world = mesh.ComputeLocalToWorldTransform(t)
    for i, p in zip(indices, mesh.GetPointsAttr().Get(t), strict=True):
        error = max(error, math.dist(to_world.Transform(Gf.Vec3d(p)), sample["points"][i]))
    for paw, expected in sample["contacts"].items():
        socket = UsdGeom.Xform.Get(stage, "/root/Pebble/Contact_" + paw)
        contact = max(contact, math.dist(socket.ComputeLocalToWorldTransform(t).ExtractTranslation(), expected))
print("OpenUSD", Usd.GetVersion(), len(names), "validators;", len(indices) * 49,
      "skinned samples; max vertex/contact error (mm)", error * 1000, contact * 1000)
assert error < .0001 and contact < .0001
