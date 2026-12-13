# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build sampled mesh envelopes in SkelRoot space, after motion edits compose."""

import math

import numpy as np

from . import stage_edits, usd_projection
from .worker import check_request_timeout


def _geometry(root, cache, knots):
    from pxr import Usd, UsdGeom, UsdSkel

    meshes = []
    for prim in Usd.PrimRange(root.GetPrim(), Usd.TraverseInstanceProxies()):
        check_request_timeout()
        if prim == root.GetPrim():
            continue
        xform = UsdGeom.Xformable(prim)
        if xform:
            if xform.GetResetXformStack():
                raise ValueError(f"Transform resets outside rig space: {prim.GetPath()}")
            knots.update(xform.GetTimeSamples())
        if prim.IsA(UsdSkel.Skeleton):
            query = cache.GetSkelQuery(UsdSkel.Skeleton(prim))
            if not query:
                raise ValueError(f"Invalid skeleton: {prim.GetPath()}")
            anim = query.GetAnimQuery()
            if anim:
                knots.update(anim.GetJointTransformTimeSamples())
                knots.update(anim.GetBlendShapeWeightTimeSamples())
        elif prim.IsA(UsdGeom.Mesh):
            mesh = UsdGeom.Mesh(prim)
            if mesh.GetSubdivisionSchemeAttr().Get() != "none":
                raise ValueError(f"Tessellate subdivision surfaces before bounding: {prim.GetPath()}")
            knots.update(mesh.GetPointsAttr().GetTimeSamples())
            meshes.append(mesh)
        elif prim.IsA(UsdGeom.Boundable):
            raise ValueError(f"Unsupported {prim.GetTypeName()} in rig bounds: {prim.GetPath()}")
    if not meshes:
        raise ValueError(f"No meshes beneath {root.GetPath()}")
    return meshes


def _times(knots, start, end, step):
    # Include actual knots: a uniform playback grid can miss an entire short
    # expression between two frames. Split long intervals even with sparse keys.
    ordered = sorted(t for t in knots if start <= t <= end)
    times = [start]
    for a, b in zip(ordered, ordered[1:]):
        ratio = (b - a) / step
        if not math.isfinite(ratio) or ratio > 4096 - len(times):
            raise ValueError("Rig bounds exceed 4096 poses per root; increase max_step or shorten the take")
        count = max(1, math.ceil(ratio))
        times.extend(a + (b - a) * (i / count) for i in range(1, count))
        times.append(b)
    return times


def _extent(low, high, padding):
    # A nearest float32 cast can shrink a double-precision transformed box.
    box = np.array([low - padding, high + padding])
    if not np.isfinite(box).all() or np.max(np.abs(box)) > np.finfo(np.float32).max:
        raise ValueError("Rig bounds exceed USD float precision")
    rounded = box.astype(np.float32)
    for row, sign in enumerate((-1, 1)):
        inward = sign * (rounded[row] - box[row]) < 0
        rounded[row, inward] = np.nextafter(rounded[row, inward], np.float32(sign * np.inf))
    return rounded


def bake(stage, root_paths, max_step=.5, padding=0):
    from pxr import Usd, UsdGeom, UsdSkel, Vt

    start, end = stage.GetStartTimeCode(), stage.GetEndTimeCode()
    if (not stage.HasAuthoredTimeCodeRange() or not np.isfinite([start, end, max_step, padding]).all()
            or start > end or max_step <= 0 or padding < 0):
        raise ValueError("Rig bounds require a playback range, positive max_step and nonnegative padding")
    if len(root_paths) != len(set(root_paths)):
        raise ValueError("Duplicate SkelRoot for bounds")
    remaining = 16_000_000
    results = []
    for path in root_paths:
        root = UsdSkel.Root.Get(stage, stage_edits._canonical_prim(path, "root_path"))
        if not root or root.GetPrim().IsInstanceProxy():
            raise ValueError(f"Expected an editable SkelRoot: {path}")
        ancestor = root.GetPrim()
        while not ancestor.IsPseudoRoot():
            hint = ancestor.GetAttribute("extentsHint")
            if hint and hint.HasAuthoredValueOpinion():
                raise ValueError(f"Resolve cached model extentsHint before changing bounds: {ancestor.GetPath()}")
            ancestor = ancestor.GetParent()
        cache = UsdSkel.Cache()
        usd_projection._populate(cache, root)
        knots = {start, end}
        meshes = _geometry(root, cache, knots)
        times = _times(knots, start, end, max_step)
        low, high = np.full(3, np.inf), np.full(3, -np.inf)
        # Use one static union. Interpolating endpoint boxes cuts across the
        # arc of a rotating attachment. Include the default pose separately.
        for time in [Usd.TimeCode.Default(), *map(Usd.TimeCode, times)]:
            transforms = UsdGeom.XformCache(time)
            for mesh in meshes:
                check_request_timeout()
                points, matrix = usd_projection._pose(
                    mesh, time, cache, transforms, np.eye(4), min(remaining, 4_000_000), root.GetPrim())
                remaining -= len(points)
                local = points @ matrix[:3, :3].T + matrix[:3, 3]
                low = np.minimum(low, local.min(axis=0))
                high = np.maximum(high, local.max(axis=0))
        box = _extent(low, high, padding)
        attr = root.GetExtentAttr()
        if not attr.Set(Vt.Vec3fArray.FromNumpy(box)) or attr.GetNumTimeSamples():
            raise ValueError(f"Cannot replace composed rig extent: {path}")
        results.append({"root_path": path, "extent": box.tolist(), "meshes": len(meshes),
                        "time_samples": len(times), "padding": padding})
    return results
