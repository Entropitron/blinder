#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compare a point cache with a relocated value-clip stage.

    python usd_clip_geometry.py source.usda|usdc relocated/stage.usda

Samples may differ. Resolved values must match at default, at each source key,
at the quarters between those keys, and at a negative preroll. Only channels
with more than one source key must resolve from value clips.
"""

from pathlib import Path
import sys

from pxr import Sdf, Usd, UsdGeom, UsdValidation


def fail(message):
    raise SystemExit(message)


def close(a, b, tol=1e-5):
    if a == b:
        return True
    if isinstance(a, (str, bytes)) or isinstance(b, (str, bytes)) or isinstance(a, bool) or isinstance(b, bool):
        return False
    try:
        if len(a) != len(b):
            return False
    except TypeError:
        try:
            return abs(float(a) - float(b)) <= tol
        except (TypeError, ValueError):
            return False
    return all(close(x, y, tol) for x, y in zip(a, b))


def stamp(time):
    return "default" if time.IsDefault() else time.GetValue()


def relative_file(asset, label):
    authored = asset if isinstance(asset, str) else asset.authoredPath
    resolved = "" if isinstance(asset, str) else asset.resolvedPath
    if not authored or Path(authored).is_absolute():
        fail(f"{label} is not relative: {authored!r}")
    path = Path(resolved) if resolved else None
    if path is None or not path.is_file():
        fail(f"{label} is missing: {authored}")


def query_times(source):
    keys = sorted({
        sample
        for prim in source.Traverse()
        for attr in prim.GetAuthoredAttributes()
        for sample in attr.GetTimeSamples()
    })
    assert len(keys) > 1
    times = [Usd.TimeCode.Default(), Usd.TimeCode(keys[0] - 1), Usd.TimeCode(keys[-1] + 1)]
    times.extend(Usd.TimeCode(sample) for sample in keys)
    for start, end in zip(keys, keys[1:]):
        span = end - start
        times.extend(Usd.TimeCode(start + span * fraction) for fraction in (0.25, 0.5, 0.75))
    return times


def clip_table(stage):
    host = stage.GetDefaultPrim()
    if not host:
        fail("relocated stage has no default prim")
    for prim in stage.Traverse():
        table = Usd.ClipsAPI(prim).GetClips()
        if prim == host:
            if list(table) != ["default"]:
                fail(f"expected one default clip set, found {list(table)}")
        elif table:
            fail(f"unexpected clip set on {prim.GetPath()}")
    info = Usd.ClipsAPI(host).GetClips()["default"]
    relative_file(info["manifestAssetPath"], "manifest")
    assets = info["assetPaths"]
    if not assets:
        fail("default clip set has no asset files")
    for asset in assets:
        relative_file(asset, "clip file")
    assert Sdf.Path(info["primPath"]) == host.GetPath()
    assert [(t, i) for t, i in info["active"]] == [(-2, 0), (0, 1), (6, 2), (9, 3)]


def validate(stage):
    if stage.GetCompositionErrors():
        fail(str(stage.GetCompositionErrors()[0]))
    registry = UsdValidation.ValidationRegistry()
    names = [item.name for item in registry.GetAllValidatorMetadata() if not item.isSuite]
    validators = registry.GetOrLoadValidatorsByName(names)
    if not validators or len(validators) != len(names):
        fail("could not load every OpenUSD validator")
    errors = [
        issue.GetErrorAsString()
        for issue in UsdValidation.ValidationContext(validators).Validate(stage)
        if issue.GetType() == UsdValidation.ValidationErrorType.Error
    ]
    if errors:
        fail(errors[0])
    return len(names)


def compare(source, stage, times):
    count = 0
    for prim in source.Traverse():
        other = stage.GetPrimAtPath(prim.GetPath())
        if not other or other.GetTypeName() != prim.GetTypeName():
            fail(f"missing or mistyped clipped prim {prim.GetPath()}")
        for attr in prim.GetAuthoredAttributes():
            count += 1
            got = other.GetAttribute(attr.GetName())
            if not got or got.GetTypeName() != attr.GetTypeName():
                fail(f"{attr.GetPath()} type mismatch")
            clipped = len(attr.GetTimeSamples()) > 1
            for time in times:
                if not close(attr.Get(time), got.Get(time)):
                    fail(f"{attr.GetPath()} at {stamp(time)}")
                if clipped and not time.IsDefault():
                    source_kind = got.GetResolveInfo(time).GetSource()
                    if source_kind != Usd.ResolveInfoSourceValueClips:
                        fail(f"{attr.GetPath()} at {stamp(time)} resolved from {source_kind}")
        for rel in prim.GetAuthoredRelationships():
            got = other.GetRelationship(rel.GetName())
            if not got or list(got.GetTargets()) != list(rel.GetTargets()):
                fail(f"{rel.GetPath()} targets differ")
        left, right = UsdGeom.Xformable(prim), UsdGeom.Xformable(other)
        if left and right:
            for time in times:
                if not close(left.ComputeLocalToWorldTransform(time), right.ComputeLocalToWorldTransform(time)):
                    fail(f"{prim.GetPath()} world transform at {stamp(time)}")
    return count


def main():
    if len(sys.argv) != 3:
        fail("usage: usd_clip_geometry.py source.usd relocated/stage.usda")
    source, stage = Usd.Stage.Open(sys.argv[1]), Usd.Stage.Open(sys.argv[2])
    if not source or not stage:
        fail("could not open both stages")
    if source.GetCompositionErrors():
        fail(str(source.GetCompositionErrors()[0]))
    clip_table(stage)
    for key in ("defaultPrim", "startTimeCode", "endTimeCode", "timeCodesPerSecond", "framesPerSecond",
                "upAxis", "metersPerUnit"):
        assert stage.GetMetadata(key) == source.GetMetadata(key), key
    times = query_times(source)
    for interpolation in (Usd.InterpolationTypeLinear, Usd.InterpolationTypeHeld):
        source.SetInterpolationType(interpolation)
        stage.SetInterpolationType(interpolation)
        count = compare(source, stage, times)
    print("OpenUSD", Usd.GetVersion(), count, "attributes;", validate(stage), "validators")


if __name__ == "__main__":
    main()
