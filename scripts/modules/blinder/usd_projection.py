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
    remaining = 4_000_000
    for prim in stage.Traverse(Usd.TraverseInstanceProxies()):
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
        binding = UsdSkel.BindingAPI(prim)
        if binding.GetInheritedSkeleton() or binding.GetBlendShapesAttr().HasAuthoredValueOpinion():
            raise ValueError(f"Bake USD skeletons and blend shapes to points before projection: {prim.GetPath()}")
        points = np.asarray(mesh.GetPointsAttr().Get(time))
        if points.ndim != 2 or points.shape[1] != 3 or len(points) > 4_000_000 or not np.isfinite(points).all():
            raise ValueError(f"Expected up to four million finite points at {prim.GetPath()}; check usd_time_code")
        faces = _triangles(mesh, points, time, remaining)
        remaining -= len(faces)
        matrix = np.asarray(transforms.GetLocalToWorldTransform(prim)).T
        if not np.isfinite(matrix).all() or not np.array_equal(matrix[3], [0, 0, 0, 1]):
            raise ValueError(f"Expected finite affine transform: {prim.GetPath()}")
        yield points, faces, basis @ matrix
