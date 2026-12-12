# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Visual hull reconstruction from calibrated silhouettes, in scene coordinates."""

import numpy as np

import blinder
from . import api, render


def _project(points, matrix):
    projected = points @ matrix[:, :3].T + matrix[:, 3]
    depth = projected[:, 2]
    return projected[:, :2] / np.where(depth > 0, depth, 1)[:, None], depth > 0


def _normalize(points):
    center = points.mean(axis=0)
    rms = np.sqrt(np.mean(np.sum((points - center) ** 2, axis=1)))
    if rms < 1e-12:
        raise ValueError("Landmarks must span a nonzero extent")
    scale = np.sqrt(points.shape[1]) / rms
    transform = np.eye(points.shape[1] + 1)
    transform[:-1, :-1] *= scale
    transform[:-1, -1] = -center * scale
    return (points - center) * scale, transform


def calibrate(world, pixels):
    """Normalized direct linear transform for a perspective camera, without lens distortion."""
    xyz = np.asarray(world, dtype=float)
    uv = np.asarray(pixels, dtype=float)
    if (xyz.shape != (len(world), 3) or uv.shape != (len(world), 2) or len(world) < 6
            or not np.isfinite(xyz).all() or not np.isfinite(uv).all()):
        raise ValueError("Expected six or more corresponding finite XYZ and pixel landmarks")
    points, transform = _normalize(xyz)
    image, screen = _normalize(uv)
    homogeneous = np.column_stack((points, np.ones(len(world))))
    zeros = np.zeros_like(homogeneous)
    system = np.vstack((np.hstack((homogeneous, zeros, -image[:, :1] * homogeneous)),
                        np.hstack((zeros, homogeneous, -image[:, 1:] * homogeneous))))
    _, singular, vectors = np.linalg.svd(system, full_matrices=False)
    if singular[-2] < singular[0] * 1e-10:
        raise ValueError("Degenerate camera fit; add non-coplanar landmarks")
    matrix = np.linalg.solve(screen, vectors[-1].reshape(3, 4)) @ transform
    if np.median(xyz @ matrix[2, :3] + matrix[2, 3]) < 0:
        matrix = -matrix
    predicted, front = _project(xyz, matrix)
    if not front.all():
        raise ValueError("Inconsistent correspondences: some landmarks are behind the camera")
    errors = np.linalg.norm(predicted - uv, axis=1)
    return {"projection": matrix.tolist(), "rms_px": float(np.sqrt(np.mean(errors ** 2))),
            "max_error_px": float(errors.max()), "errors_px": errors.tolist()}


def _surface(solid, low, step):
    # Outward-facing quads only, with shared grid corners. No interior cubes.
    sides = []
    count = 0
    for axis in range(3):
        u, v = np.roll(np.eye(3, dtype=int), -axis, axis=0)[1:]
        for sign in (-1, 1):
            neighbor = np.roll(solid, -sign, axis=axis)
            boundary = [slice(None)] * 3
            boundary[axis] = -1 if sign > 0 else 0
            neighbor[tuple(boundary)] = False
            base = np.argwhere(solid & ~neighbor)
            count += len(base)
            if count > 300_000:
                raise ValueError("Hull exceeds 300k faces; clean masks or reduce resolution")
            if sign > 0:
                base[:, axis] += 1
            corners = np.stack((base, base + u, base + u + v, base + v), axis=1)
            sides.append(corners if sign > 0 else corners[:, ::-1])
    corners = np.concatenate(sides).reshape(-1, 3)
    vertices, inverse = np.unique(corners, axis=0, return_inverse=True)
    return low + vertices * step, inverse.reshape(-1, 4)


def visual_hull(name, views, bounds, *, resolution=64):
    """Intersect foreground cones from top-left-origin masks. Bounds are in world space."""
    if not 8 <= resolution <= 160 or len(views) < 2:
        raise ValueError("Provide at least two views and a resolution from 8 to 160")
    if name in blinder.data.objects:
        raise ValueError(f"Object {name!r} already exists")
    box = np.asarray(bounds, dtype=float)
    if box.shape != (2, 3) or not np.isfinite(box).all() or np.any(box[1] <= box[0]):
        raise ValueError("Expected increasing [min_xyz, max_xyz] bounds")
    low, high = box
    size = high - low
    shape = np.maximum(1, np.rint(size * resolution / size.max()).astype(int))
    step = size / shape
    solid = np.ones(tuple(shape), dtype=bool)
    # Slice the grid to bound scratch memory even for large candidate volumes.
    xy = np.indices(tuple(shape[:2])).reshape(2, -1).T
    points = np.empty((len(xy), 3))
    points[:, :2] = low[:2] + (xy + .5) * step[:2]
    stats = []
    for view in views:
        image = render._load_rgba(view["mask"])[::-1]
        mask = image[..., 3] >= .5 if image[..., 3].min() < .99 else image[..., 0] >= .5
        if not mask.any():
            raise ValueError("An input silhouette is empty")
        height, width = mask.shape
        projection = np.asarray(view["projection"], dtype=float)
        if (projection.shape != (3, 4) or not np.isfinite(projection).all()
                or np.linalg.matrix_rank(projection) < 3):
            raise ValueError("Expected a full-rank 3x4 world-to-pixel projection")
        for z in range(shape[2]):
            points[:, 2] = low[2] + (z + .5) * step[2]
            uv, front = _project(points, projection)
            x, y = uv.T
            valid = front & (x >= 0) & (x < width) & (y >= 0) & (y < height)
            valid[valid] = mask[y[valid].astype(int), x[valid].astype(int)]
            solid[:, :, z] &= valid.reshape(tuple(shape[:2]))
        stats.append({"mask": view["mask"], "remaining_voxels": int(solid.sum())})
        if not solid.any():
            raise ValueError("Silhouettes do not intersect within the specified bounds")
    vertices, faces = _surface(solid, low, step)
    obj = api.create_mesh(name, vertices.tolist(), faces.tolist())
    return {
        "object": obj.name, "faces": len(faces), "vertices": len(vertices),
        "voxel_size": step.tolist(), "grid": shape.tolist(), "views": stats,
        "bounds": [vertices.min(axis=0).tolist(), vertices.max(axis=0).tolist()],
        "inferred_volume": float(solid.sum() * step.prod()),
        "limitations": "Blockout only: silhouettes do not resolve hidden concavities. Inspect topology before use.",
    }
