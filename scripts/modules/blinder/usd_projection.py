# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample composed polygonal USD deliveries directly in scene metres."""

import numpy as np

from . import stage_edits
from .worker import check_request_timeout


def _triangles(mesh, points, time, remaining):
    from mathutils import Vector, geometry

    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get(time))
    indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get(time))
    if (counts.ndim != 1 or np.any(counts < 3) or np.any(counts > 4096)
            or indices.shape != (counts.sum(),) or np.any(indices < 0) or np.any(indices >= len(points))):
        raise ValueError(f"Invalid polygon topology or face over 4096 corners: {mesh.GetPath()}")
    holes = np.asarray(mesh.GetHoleIndicesAttr().Get(time), dtype=int)
    if holes.ndim != 1 or np.any(holes < 0) or np.any(holes >= len(counts)):
        raise ValueError(f"Invalid hole indices: {mesh.GetPath()}")
    visible = np.ones(len(counts), dtype=bool)
    visible[holes] = False
    total = int(np.sum(counts[visible] - 2))
    if total > remaining:
        raise ValueError("USD silhouette exceeds four million triangles including instances")
    offsets = np.cumsum(counts) - counts
    starts = offsets[visible & (counts == 3)]
    triangles = np.empty((total, 3), dtype=np.int32)
    triangles[:len(starts)] = indices[starts[:, None] + np.arange(3)]
    cursor = len(starts)
    # Fan splits can fill in a concavity. Tessellate in object space before
    # perspective division, so edge-on faces keep their original topology.
    for i, face in enumerate(np.flatnonzero(visible & (counts > 3))):
        if i % 1024 == 0:
            check_request_timeout()
        start, size = offsets[face], counts[face]
        corners = indices[start:start + size]
        split = geometry.tessellate_polygon([[Vector(p) for p in points[corners]]])
        if len(split) != size - 2:
            raise ValueError(f"Cannot tessellate {mesh.GetPath()} face {face}")
        triangles[cursor:cursor + len(split)] = corners[split]
        cursor += len(split)
    return triangles


def _deform(prim, points, time, cache):
    """Evaluate a single pose on a private array, without authoring a bake."""
    from pxr import UsdSkel, Vt

    binding = UsdSkel.BindingAPI(prim)
    skeleton = binding.GetInheritedSkeleton()
    skin = cache.GetSkinningQuery(prim)
    if not skin:
        if (skeleton or binding.GetSkeletonRel().GetTargets() or binding.GetBlendShapesAttr().HasAuthoredValueOpinion()
                or binding.GetJointIndicesPrimvar() or binding.GetJointWeightsPrimvar()):
            raise ValueError(f"Expected a valid skin binding beneath a SkelRoot: {prim.GetPath()}")
        return points, prim
    query = cache.GetSkelQuery(skeleton) if skeleton else None
    if not query or not (skin.HasJointInfluences() or skin.HasBlendShapes()):
        raise ValueError(f"Missing skeleton or unusable deformation binding: {prim.GetPath()}")
    posed = Vt.Vec3fArray(points)
    if skin.HasBlendShapes():
        shapes = UsdSkel.BlendShapeQuery(binding)
        if not shapes or shapes.GetNumBlendShapes() != len(skin.GetBlendShapeOrder()):
            raise ValueError(f"Invalid blend shape targets: {prim.GetPath()}")
        anim = query.GetAnimQuery()
        if anim and anim.GetBlendShapeOrder():
            weights = anim.ComputeBlendShapeWeights(time)
            # Default time on a samples-only channel means no authored expression.
            if weights or not time.IsDefault():
                if len(weights) != len(anim.GetBlendShapeOrder()) or not np.isfinite(weights).all():
                    raise ValueError(f"Invalid blend weights: {prim.GetPath()}")
                # Animation channels need not be in mesh order. Resolve the
                # mapping before expanding any intermediate shape samples.
                mapped = skin.GetBlendShapeMapper().Remap(weights)
                if len(mapped) != shapes.GetNumBlendShapes() or not shapes.ComputeDeformedPoints(
                        *shapes.ComputeSubShapeWeights(mapped), shapes.ComputeBlendShapePointIndices(),
                        shapes.ComputeSubShapePointOffsets(), posed):
                    raise ValueError(f"Cannot evaluate blend shapes: {prim.GetPath()}")
    if skin.HasJointInfluences():
        transforms = query.ComputeSkinningTransforms(time)
        if not transforms or not skin.ComputeSkinnedPoints(transforms, posed, time):
            raise ValueError(f"Cannot evaluate joint influences: {prim.GetPath()}")
        # Skinning includes geomBindTransform and returns skeleton-local
        # positions. Applying the mesh transform again would double it.
        prim = skeleton.GetPrim()
    return np.asarray(posed), prim


def draws(filepath, time_code):
    """Yield point arrays, face indices and local-to-Z-up transforms."""
    from pxr import Usd, UsdGeom, UsdSkel

    stage = stage_edits._open_stage(stage_edits._existing_stage_path(filepath))
    if stage.GetCompositionErrors():
        raise ValueError("Cannot project an incompletely composed USD stage")
    units = UsdGeom.GetStageMetersPerUnit(stage)
    if not np.isfinite(units) or units <= 0:
        raise ValueError("Expected positive metersPerUnit")
    basis = np.diag([units, units, units, 1.])
    if UsdGeom.GetStageUpAxis(stage) == "Y":
        basis[[1, 2]] = basis[[2, 1]]
        basis[1] *= -1
    time = Usd.TimeCode.Default() if time_code is None else Usd.TimeCode(time_code)
    transforms = UsdGeom.XformCache(time)
    cache = UsdSkel.Cache()
    remaining = 4_000_000
    for prim in stage.Traverse(Usd.TraverseInstanceProxies()):
        if prim.IsA(UsdSkel.Root):
            if not cache.Populate(UsdSkel.Root(prim), Usd.TraverseInstanceProxies()):
                raise ValueError(f"Cannot resolve USD skeleton bindings: {prim.GetPath()}")
            continue
        if prim.IsA(UsdSkel.Skeleton):
            continue
        if not prim.IsA(UsdGeom.Boundable):
            continue
        check_request_timeout()
        imageable = UsdGeom.Imageable(prim)
        if (imageable.ComputeVisibility(time) == "invisible"
                or imageable.ComputePurpose() not in ("default", "render")):
            continue
        if not prim.IsA(UsdGeom.Mesh):
            raise ValueError(f"Expected polygonal USD meshes, got {prim.GetTypeName()} at {prim.GetPath()}")
        mesh = UsdGeom.Mesh(prim)
        if mesh.GetSubdivisionSchemeAttr().Get(time) != "none":
            raise ValueError(f"Tessellate USD subdivision surfaces before projection: {prim.GetPath()}")
        raw = mesh.GetPointsAttr().Get(time)
        if raw is None or len(raw) > 4_000_000 or not np.isfinite(raw).all():
            raise ValueError(f"Expected up to four million finite points at {prim.GetPath()}; check usd_time_code")
        points, space = _deform(prim, raw, time, cache)
        points = np.asarray(points)
        if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
            raise ValueError(f"Invalid posed positions at {prim.GetPath()}")
        faces = _triangles(mesh, points, time, remaining)
        remaining -= len(faces)
        matrix = np.asarray(transforms.GetLocalToWorldTransform(space)).T
        if not np.isfinite(matrix).all() or not np.array_equal(matrix[3], [0, 0, 0, 1]):
            raise ValueError(f"Expected finite affine transform: {prim.GetPath()}")
        yield points, faces, basis @ matrix
