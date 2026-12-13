# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Add a native UsdSkel rig to existing meshes in a stronger layer."""

import math

import numpy as np

from . import stage_edits, usd_motion
from .worker import check_request_timeout


def _skeleton(stage, path, joints):
    from pxr import UsdSkel, Vt

    order = {}
    translations, rotations, scales = [], [], []
    for joint in joints:
        name = joint["joint"]
        stage_edits._canonical_prim("/" + name, "joint")
        parent = name.rpartition("/")[0]
        if name in order or (parent and parent not in order):
            raise ValueError(f"Provide unique joint paths with parents first: {name}")
        order[name] = len(order)
        translations.append(usd_motion._value("translation", joint["translation"]))
        rotations.append(usd_motion._value("rotation_xyzw", joint.get("rotation_xyzw", [0, 0, 0, 1])))
        scale = usd_motion._value("scale", joint.get("scale", [1, 1, 1]))
        if min(scale) <= 0:
            raise ValueError(f"Expected positive rest scale for {name}")
        scales.append(scale)
    names = list(order)
    topology = UsdSkel.Topology(names)
    valid, reason = topology.Validate()
    if not valid:
        raise ValueError(reason)
    rest = UsdSkel.MakeTransforms(Vt.Vec3fArray(translations), Vt.QuatfArray(rotations), Vt.Vec3hArray(scales))
    # Rest poses are parent-relative; bind matrices are skeleton-relative.
    bind = UsdSkel.ConcatJointTransforms(topology, rest)
    if len(bind) != len(names) or not np.isfinite(bind).all() or any(
            abs(m.GetDeterminant()) <= 1e-12 for m in bind):
        raise ValueError("Unusable bind transforms")
    skeleton = UsdSkel.Skeleton.Define(stage, path)
    skeleton.CreateJointsAttr(names)
    skeleton.CreateRestTransformsAttr(rest)
    skeleton.CreateBindTransformsAttr(bind)
    return skeleton, order


def _fit(mesh, positions, transform, spec, order):
    from pxr import Vt
    from .rigging import _validate_locks
    from .skin_fields import harmonic

    limit = spec.get("max_influences", 4)
    locks = spec["weight_locks"]
    _validate_locks(locks, order, limit, len(positions))
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
    corners = np.asarray(mesh.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int32)
    if (not len(counts) or np.min(counts) < 3 or counts.sum() != len(corners)
            or np.min(corners) < 0 or np.max(corners) >= len(positions)
            or mesh.GetHoleIndicesAttr().Get() or mesh.GetHoleIndicesAttr().GetNumTimeSamples()):
        raise ValueError("Harmonic fitting needs valid polygon faces without subdivision holes")
    ends = np.cumsum(counts)
    following = np.roll(corners, -1)
    following[ends - 1] = corners[ends - counts]
    edges = np.unique(np.sort(np.column_stack((corners, following)), axis=1), axis=0)
    # Only lengths matter; ignore translation to retain precision on large stages.
    points = np.asarray(positions) @ np.asarray(transform)[:3, :3]
    indices, weights = harmonic(points, edges, order, locks, limit)
    return (False, indices.shape[1], Vt.IntArray.FromNumpy(indices.ravel()),
            Vt.FloatArray.FromNumpy(weights.ravel()))


def _influences(spec, count, order):
    rigid = "rigid_joint" in spec
    if rigid == ("weights" in spec):
        raise ValueError("Choose one rigid_joint or per-point weights")
    if rigid:
        name = spec["rigid_joint"]
        if name not in order:
            raise ValueError(f"Unknown rigid joint: {name}")
        return True, 1, [order[name]], [1.0]
    rows = spec["weights"]
    if len(rows) != count:
        raise ValueError(f"Expected one weight row per mesh point ({count})")
    width = max(map(len, rows))
    indices, weights = [], []
    for i, row in enumerate(rows):
        if not i % 1024:
            check_request_timeout()
        names = [item["joint"] for item in row]
        values = [item["weight"] for item in row]
        if (len(set(names)) != len(names) or not set(names) <= order.keys()
                or min(values) <= 0 or not math.isclose(math.fsum(values), 1, abs_tol=1e-6)):
            raise ValueError(f"Expected distinct known joints and positive weights summing to one at point {i}")
        indices.extend(order[name] for name in names)
        weights.extend(values)
        indices.extend([0] * (width - len(row)))
        weights.extend([0.] * (width - len(row)))
    return False, width, indices, weights


def _shapes(stage, binding, shapes, count):
    from pxr import Sdf, UsdSkel, Vt

    targets = {}
    for spec in shapes:
        check_request_timeout()
        name = spec["name"]
        if not Sdf.Path.IsValidIdentifier(name) or name in targets:
            raise ValueError(f"Expected a unique shape identifier: {name}")
        path = binding.GetPrim().GetPath().AppendChild(name)
        if stage.GetPrimAtPath(path):
            raise ValueError(f"Shape path already exists: {path}")
        indices = spec.get("point_indices")
        if indices and (indices[-1] >= count or any(a >= b for a, b in zip(indices, indices[1:]))):
            raise ValueError(f"Expected increasing mesh point indices for {name}")
        offsets = np.asarray(spec["offsets"], dtype=np.float32)
        if len(offsets) != (len(indices) if indices else count) or not np.isfinite(offsets).all():
            raise ValueError(f"Expected one finite local offset per selected point for {name}")
        shape = UsdSkel.BlendShape.Define(stage, path)
        shape.CreateOffsetsAttr(Vt.Vec3fArray.FromNumpy(offsets))
        if indices:
            shape.CreatePointIndicesAttr(indices)
        targets[name] = path
    if targets:
        binding.CreateBlendShapesAttr(list(targets))
        binding.CreateBlendShapeTargetsRel().SetTargets(list(targets.values()))
    return list(targets)


def _attach(stage, root, skeleton, spec, order):
    from pxr import UsdGeom, UsdSkel

    path = stage_edits._canonical_prim(spec["mesh_path"], "mesh_path")
    mesh = UsdGeom.Mesh.Get(stage, path)
    if not mesh or not mesh.GetPath().HasPrefix(root.GetPath()) or mesh.GetPrim().IsInstanceProxy():
        raise ValueError(f"Expected an editable mesh under {root.GetPath()}: {path}")
    points = mesh.GetPointsAttr()
    positions = points.Get()
    if not positions or not np.isfinite(positions).all() or any(a.GetNumTimeSamples() for a in (
            points, mesh.GetFaceVertexCountsAttr(), mesh.GetFaceVertexIndicesAttr())):
        raise ValueError(f"Expected a static mesh: {path}")
    count = len(positions)
    prim = mesh.GetPrim()
    ancestor = prim
    while ancestor != root.GetPrim():
        # Even a single time sample can differ from the default transform
        # used below, although TransformMightBeTimeVarying returns false.
        xform = UsdGeom.Xformable(ancestor)
        if xform and any(op.GetAttr().GetNumTimeSamples() for op in xform.GetOrderedXformOps()):
            raise ValueError(f"Animated transform between mesh and skeleton: {ancestor.GetPath()}")
        ancestor = ancestor.GetParent()
    transform, reset = UsdGeom.XformCache().ComputeRelativeTransform(prim, root.GetPrim())
    if reset or not np.isfinite(transform).all() or abs(transform.GetDeterminant()) <= 1e-12:
        raise ValueError(f"Expected an invertible transform relative to the rig root: {path}")
    if "weight_locks" in spec:
        if "weights" in spec or "rigid_joint" in spec:
            raise ValueError("Use weight_locks instead of explicit weights or rigid_joint")
        rigid, width, indices, weights = _fit(mesh, positions, transform, spec, order)
    else:
        if "max_influences" in spec:
            raise ValueError("Use max_influences only with weight_locks")
        rigid, width, indices, weights = _influences(spec, count, order)
    binding = UsdSkel.BindingAPI.Apply(prim)
    binding.CreateSkeletonRel().SetTargets([skeleton.GetPath()])
    binding.CreateGeomBindTransformAttr(transform)
    binding.CreateJointIndicesPrimvar(rigid, width).Set(indices)
    binding.CreateJointWeightsPrimvar(rigid, width).Set(weights)
    shapes = _shapes(stage, binding, spec.get("blend_shapes", []), count)
    return {"mesh_path": path, "points": count, "influences_per_point": width, "rigid": rigid,
            "blend_shapes": shapes}


def bind_skin(filepath, output_layer, skeleton_path, joints, bindings):
    from pxr import Usd, UsdGeom, UsdSkel

    def author(stage):
        path = stage_edits._canonical_prim(skeleton_path, "skeleton_path")
        parent = path.rpartition("/")[0]
        base = stage.GetPrimAtPath(parent) if parent else None
        if (not base or not base.IsA(UsdGeom.Xform) or base.IsInstance() or base.IsInstanceProxy()
                or stage.GetPrimAtPath(path) or UsdSkel.Root.Find(base)):
            raise ValueError("Choose a new skeleton under an unrigged, editable Xform")
        for i, prim in enumerate(Usd.PrimRange(base)):
            if i % 1024 == 0:
                check_request_timeout()
            if (prim.IsA(UsdSkel.Root) or prim.IsA(UsdSkel.Skeleton) or prim.HasAPI(UsdSkel.BindingAPI)
                    or prim.GetAuthoredPropertiesInNamespace("primvars:skel")
                    or prim.GetAuthoredPropertiesInNamespace("skel")):
                raise ValueError(f"Existing rig opinions at {prim.GetPath()}")
        if len({spec["mesh_path"] for spec in bindings}) != len(bindings):
            raise ValueError("Supply a single binding per mesh")
        root = UsdSkel.Root.Define(stage, parent)
        skeleton, order = _skeleton(stage, path, joints)
        meshes = [_attach(stage, root, skeleton, spec, order) for spec in bindings]
        cache = UsdSkel.Cache()
        if not cache.Populate(root, Usd.PrimDefaultPredicate):
            raise ValueError("Unable to populate the new rig")
        targets = cache.ComputeSkelBinding(root, skeleton, Usd.PrimDefaultPredicate).GetSkinningTargets()
        if {str(q.GetPrim().GetPath()) for q in targets if q.HasJointInfluences()} != {
                spec["mesh_path"] for spec in bindings}:
            raise ValueError("Composed binding does not match the requested meshes")
        return {"skeleton_path": path, "joints": list(order), "bindings": meshes}

    return usd_motion._revision(filepath, output_layer, author)
