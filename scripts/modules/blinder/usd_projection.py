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
    # OpenUSD can still return a usable joint query when the blend targets
    # are missing (and vice versa). Do not give credit for a partial pose.
    if ((binding.GetBlendShapesAttr().HasAuthoredValueOpinion() or binding.GetBlendShapeTargetsRel().GetTargets())
            and not (skin and skin.HasBlendShapes())):
        raise ValueError(f"Incomplete blend shape binding: {prim.GetPath()}")
    if ((binding.GetJointIndicesPrimvar() or binding.GetJointWeightsPrimvar())
            and not (skin and skin.HasJointInfluences())):
        raise ValueError(f"Incomplete joint binding: {prim.GetPath()}")
    # Populate can cache a valid but empty query for an ordinary sibling
    # mesh. It must still contribute its own points and local transform.
    if not skin or not (skin.HasJointInfluences() or skin.HasBlendShapes()):
        if skeleton or binding.GetSkeletonRel().GetTargets():
            raise ValueError(f"Expected a valid skin binding beneath a SkelRoot: {prim.GetPath()}")
        return points, prim
    query = cache.GetSkelQuery(skeleton) if skeleton else None
    if not query:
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
                mapper = skin.GetBlendShapeMapper()
                mapped = mapper.Remap(weights) if mapper is not None else weights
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
    return posed, prim


def _open(filepath, up):
    from pxr import UsdGeom

    stage = stage_edits._open_stage(stage_edits._existing_stage_path(filepath))
    if stage.GetCompositionErrors():
        raise ValueError("Cannot evaluate an incompletely composed USD stage")
    units = UsdGeom.GetStageMetersPerUnit(stage)
    if not np.isfinite(units) or units <= 0:
        raise ValueError("Expected positive metersPerUnit")
    basis = np.diag([units, units, units, 1.])
    if UsdGeom.GetStageUpAxis(stage) != up:
        basis[[1, 2]] = basis[[2, 1]]
        basis[1 if up == "Z" else 2] *= -1
    return stage, basis


def _pose(mesh, time, cache, transforms, basis, limit=4_000_000, relative_to=None):
    raw = mesh.GetPointsAttr().Get(time)
    if raw is None or len(raw) > limit or not np.isfinite(raw).all():
        raise ValueError(f"Expected up to {limit} finite points at {mesh.GetPath()}; check usd_time_code")
    points, space = _deform(mesh.GetPrim(), raw, time, cache)
    points = np.asarray(points)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError(f"Invalid posed positions at {mesh.GetPath()}")
    if relative_to is None:
        transform = transforms.GetLocalToWorldTransform(space)
    else:
        transform, resets = transforms.ComputeRelativeTransform(space, relative_to)
        if resets or not space.GetPath().HasPrefix(relative_to.GetPath()):
            raise ValueError(f"Expected transforms local to prototype {relative_to.GetPath()}")
    matrix = np.asarray(transform).T
    if not np.isfinite(matrix).all() or not np.array_equal(matrix[3], [0, 0, 0, 1]):
        raise ValueError(f"Expected finite affine transform: {mesh.GetPath()}")
    return points, basis @ matrix


def _populate(cache, root):
    from pxr import Usd

    if not cache.Populate(root, Usd.TraverseInstanceProxies()):
        raise ValueError(f"Cannot resolve USD skeleton bindings: {root.GetPath()}")


def sample(filepath, prim_path, vertices, time_codes):
    """Return explicit mesh control points in the frame used for glTF probes."""
    from pxr import Sdf, Usd, UsdGeom, UsdSkel

    if not 1 <= len(time_codes) <= 256 or not np.isfinite(time_codes).all():
        raise ValueError("Expected 1 to 256 finite stage time codes")
    if not 1 <= len(vertices) <= 1024 or len(vertices) * len(time_codes) > 16384 or min(vertices) < 0:
        raise ValueError("Expected nonnegative point indices and at most 16384 vertex-time pairs")
    path = Sdf.Path(prim_path)
    if not path.IsAbsolutePath() or not path.IsPrimPath() or path.ContainsPrimVariantSelection():
        raise ValueError("Expected an absolute mesh prim path without variant selections")
    stage, basis = _open(filepath, "Y")
    mesh = UsdGeom.Mesh.Get(stage, path)
    if not mesh:
        raise ValueError(f"Expected a composed USD mesh at {path}")
    cache = UsdSkel.Cache()
    root = UsdSkel.Root.Find(mesh.GetPrim())
    if root:
        _populate(cache, root)
    positions = []
    # Joint and blend-shape indices refer to the full point array, so bound
    # the evaluated work separately from the much smaller returned probes.
    remaining = 4_000_000
    for t in time_codes:
        check_request_timeout()
        time = Usd.TimeCode(t)
        points, matrix = _pose(mesh, time, cache, UsdGeom.XformCache(time), basis, remaining)
        remaining -= len(points)
        if max(vertices) >= len(points):
            raise ValueError(f"Vertex outside mesh points at time code {t}")
        selected = points[vertices] @ matrix[:3, :3].T + matrix[:3, 3]
        if not np.isfinite(selected).all():
            raise ValueError(f"Invalid world positions at time code {t}")
        positions.append(selected.tolist())
    return {"prim_path": prim_path, "time_codes": time_codes, "time_codes_per_second": stage.GetTimeCodesPerSecond(),
            "vertices": vertices, "positions": positions, "space": "gltf_world", "up_axis": "Y", "unit": "m"}


def _visible(prim, time):
    from pxr import UsdGeom

    imageable = UsdGeom.Imageable(prim)
    return (imageable.ComputeVisibility(time) != "invisible"
            and imageable.ComputePurpose() in ("default", "render"))


def _placements(prim, time, transforms, basis):
    """Group visible copies by prototype. Native matrices include the target root exactly once."""
    from pxr import UsdGeom

    instancer = UsdGeom.PointInstancer(prim)
    targets = instancer.GetPrototypesRel().GetForwardedTargets()
    indices = np.asarray(instancer.GetProtoIndicesAttr().Get(time))
    if (indices.ndim != 1 or len(indices) > 1_000_000
            or np.any(indices < 0) or np.any(indices >= len(targets))):
        raise ValueError(f"Expected up to one million valid USD instance indices at {prim.GetPath()}")
    mask = np.asarray(instancer.ComputeMaskAtTime(time), dtype=bool)
    if mask.size:
        if mask.shape != indices.shape:
            raise ValueError(f"Invalid point instancer mask at {prim.GetPath()}")
        indices = indices[mask]
    if not len(indices):
        return
    matrices = np.asarray(instancer.ComputeInstanceTransformsAtTime(
        time, time, instancer.IncludeProtoXform, instancer.ApplyMask))
    if (matrices.shape != (len(indices), 4, 4) or not np.isfinite(matrices).all()
            or not np.all(matrices[:, :, 3] == [0, 0, 0, 1])):
        raise ValueError(f"Incomplete USD instance transforms at {prim.GetPath()}")
    world = basis @ np.asarray(transforms.GetLocalToWorldTransform(prim)).T
    if not np.isfinite(world).all() or not np.array_equal(world[3], [0, 0, 0, 1]):
        raise ValueError(f"Expected finite affine transform: {prim.GetPath()}")
    order = np.argsort(indices)
    ids, counts = np.unique(indices, return_counts=True)
    start = 0
    for idx, count in zip(ids, counts):
        check_request_timeout()
        path = targets[idx]
        target = prim.GetStage().GetPrimAtPath(path)
        if not target or path == prim.GetPath() or not path.HasPrefix(prim.GetPath()):
            raise ValueError(f"Expected prototype beneath {prim.GetPath()}: {path}")
        rows = order[start:start + count]
        yield target, world @ matrices[rows].transpose(0, 2, 1)
        start += count


def _geometry(stage, time, transforms, basis, cache):
    from pxr import Usd, UsdGeom, UsdSkel

    traversal = iter(stage.Traverse(Usd.TraverseInstanceProxies()))
    for prim in traversal:
        if prim.IsA(UsdSkel.Root):
            _populate(cache, UsdSkel.Root(prim))
        elif prim.IsA(UsdGeom.PointInstancer):
            # Prototype definitions are not extra visible copies at the origin.
            traversal.PruneChildren()
            if not _visible(prim, time):
                continue
            for target, matrices in _placements(prim, time, transforms, basis):
                for child in Usd.PrimRange(target, Usd.TraverseInstanceProxies()):
                    if child.IsA(UsdGeom.PointInstancer):
                        raise ValueError("Expand nested USD point instancers before projection")
                    if child.IsA(UsdSkel.Root):
                        _populate(cache, UsdSkel.Root(child))
                    elif child.IsA(UsdGeom.Boundable) and not child.IsA(UsdSkel.Skeleton):
                        yield child, target, matrices
        elif prim.IsA(UsdGeom.Boundable) and not prim.IsA(UsdSkel.Skeleton):
            yield prim, None, basis


def draws(filepath, time_code):
    """Yield point arrays, face indices and local-to-Z-up transforms."""
    from pxr import Usd, UsdGeom, UsdSkel

    stage, basis = _open(filepath, "Z")
    time = Usd.TimeCode.Default() if time_code is None else Usd.TimeCode(time_code)
    transforms = UsdGeom.XformCache(time)
    cache = UsdSkel.Cache()
    remaining = 4_000_000
    for prim, prototype, placements in _geometry(stage, time, transforms, basis, cache):
        check_request_timeout()
        if not _visible(prim, time):
            continue
        if not prim.IsA(UsdGeom.Mesh):
            raise ValueError(f"Expected polygonal USD meshes, got {prim.GetTypeName()} at {prim.GetPath()}")
        mesh = UsdGeom.Mesh(prim)
        if mesh.GetSubdivisionSchemeAttr().Get(time) != "none":
            raise ValueError(f"Tessellate USD subdivision surfaces before projection: {prim.GetPath()}")
        copies = 1 if prototype is None else len(placements)
        points, matrix = _pose(mesh, time, cache, transforms, placements, relative_to=prototype)
        faces = _triangles(mesh, points, time, remaining // copies)
        remaining -= len(faces) * copies
        if prototype is None:
            yield points, faces, matrix
        elif len(faces):
            # Sparse index buffers may reference only a few points of a
            # large prototype. Don't multiply unused data by the copy count.
            if len(points) > faces.size:
                used, inverse = np.unique(faces.ravel(), return_inverse=True)
                points = points[used]
                faces = inverse.reshape(faces.shape)
            # Batch small placements so the rasterizer runs per block, not per copy.
            block = max(1, min(65536 // len(points), 65536 // len(faces)))
            for start in range(0, copies, block):
                check_request_timeout()
                batch = matrix[start:start + block]
                vertices = points @ batch[:, :3, :3].transpose(0, 2, 1) + batch[:, None, :3, 3]
                indices = faces + np.arange(len(batch))[:, None, None] * len(points)
                yield vertices.reshape(-1, 3), indices.reshape(-1, 3), np.eye(4)
