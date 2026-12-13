#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read harmonic skin weights on two coincident quad strips.

    python harmonic_skin.py strip.usdz
"""

import sys

from pxr import Usd, UsdGeom, UsdSkel

TOLERANCE = 1e-5
FIRST = (0.0, 0.1, 0.3, 0.6, 1.0)
SECOND = (1.0, 0.9, 0.7, 0.4, 0.0)
EXPECTED = FIRST + FIRST + SECOND + SECOND


def main(path):
    stage = Usd.Stage.Open(path)
    assert stage and not stage.GetCompositionErrors(), stage.GetCompositionErrors() if stage else path
    cache = UsdSkel.Cache()
    assert cache.Populate(UsdSkel.Root.Get(stage, "/Rig"), Usd.PrimDefaultPredicate)
    bones = UsdSkel.Skeleton.Get(stage, "/Rig/Bones")
    assert [str(joint) for joint in bones.GetJointsAttr().Get()] == ["Left", "Right"]
    mesh = UsdGeom.Mesh.Get(stage, "/Rig/Strip")
    assert len(mesh.GetPointsAttr().Get()) == 20
    skin = cache.GetSkinningQuery(mesh.GetPrim())
    count = skin.GetNumInfluencesPerComponent()
    indices, weights = skin.ComputeVaryingJointInfluences(20)
    assert count and len(indices) == len(weights) == 20 * count
    for point, expect in enumerate(EXPECTED):
        base = point * count
        infl = [(int(indices[base + slot]), float(weights[base + slot])) for slot in range(count)]
        total = sum(weight for _, weight in infl)
        tip = sum(weight for joint, weight in infl if joint == 1)
        assert all(weight >= -TOLERANCE for _, weight in infl), (point, infl)
        assert abs(total - 1.0) <= TOLERANCE and abs(tip - expect) <= TOLERANCE, (point, tip, expect, total)
    print("harmonic skin: 20 points, joint Right within 1e-5")


if __name__ == "__main__":
    main(sys.argv[1])
