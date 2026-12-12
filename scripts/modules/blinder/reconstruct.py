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


def _rasterize(spans, triangles):
    """Accumulate half-open horizontal spans at pixel centers, independent of winding."""
    height, stride = spans.shape
    width = stride - 1
    for start in range(0, len(triangles), 256):
        tri = triangles[start:start + 256]
        x, y = tri[..., 0], tri[..., 1]
        y0 = np.ceil(y.min(axis=1) - .5).clip(0, height).astype(int)
        y1 = np.ceil(y.max(axis=1) - .5).clip(0, height).astype(int)
        count = y1 - y0
        total = count.sum()
        if not total:
            continue
        idx = np.repeat(np.arange(len(tri)), count)
        rows = np.arange(total) + (y0 + count - np.cumsum(count))[idx]
        scan = rows + .5
        left = np.full(total, np.inf)
        right = -left
        for edge in range(3):
            a, b = y[idx, edge - 1], y[idx, edge]
            crosses = (a > scan) != (b > scan)
            t = (scan[crosses] - a[crosses]) / (b[crosses] - a[crosses])
            active = idx[crosses]
            u = (1 - t) * x[active, edge - 1] + t * x[active, edge]
            left[crosses] = np.minimum(left[crosses], u)
            right[crosses] = np.maximum(right[crosses], u)
        for end, delta in ((left, 1), (right, -1)):
            cols = np.ceil(end - .5).clip(0, width).astype(int)
            np.add.at(spans, (rows, cols), delta)


def project_silhouette(targets, projection, resolution, output, *, reference_path=None):
    """Rasterize evaluated meshes under a supplied orthographic or perspective camera."""
    from pathlib import Path
    from .textures import _write_png

    width, height = resolution
    if not (1 <= width <= 4096 and 1 <= height <= 4096):
        raise ValueError("Resolution must be [width,height] in the range 1..4096")
    path = Path(output).absolute()
    if path.suffix.lower() != ".png" or path.exists():
        raise ValueError("Choose a new .png output file")
    matrix = np.asarray(projection, dtype=float)
    if matrix.shape != (3, 4) or not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix) != 3:
        raise ValueError("Expected a full-rank 3x4 projection")
    api.sync()
    graph = blinder.context.evaluated_depsgraph_get()
    spans = np.zeros((height, width + 1), dtype=np.int32)
    for obj in api._resolve_objects(targets):
        if obj.type != "MESH":
            raise ValueError(f"Expected mesh, got {obj.name} ({obj.type})")
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.data
        points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        mesh.vertices.foreach_get("co", points.ravel())
        uv, front = _project(points, matrix @ np.asarray(evaluated.matrix_world))
        if not front.all() or not np.isfinite(uv).all():
            raise ValueError(f"{obj.name} has vertices on or behind the camera plane")
        indices = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", indices.ravel())
        _rasterize(spans, uv[indices])
    mask = np.cumsum(spans[:, :-1], axis=1, dtype=np.int32) > 0
    if not mask.any():
        raise ValueError("No visible triangles in the projection")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_png(str(path), mask, depth=8)
    result = {"output": str(path), "foreground_pixels": int(mask.sum())}
    if reference_path:
        from .reference_fit import compare_images
        result["metrics"] = compare_images(reference_path, str(path), fit=False)["metrics"]
    return result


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


def _surface(solid, low, step, grid_lines=None):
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
    if grid_lines is not None:
        vertices = np.column_stack([lines[vertices[:, axis]] for axis, lines in enumerate(grid_lines)])
    return low + vertices * step, inverse.reshape(-1, 4)


def _compress_grid(solid):
    """Merge identical consecutive slabs, sharing the same cuts across every face."""
    lines = []
    for axis in (2, 0, 1):
        slabs = np.moveaxis(solid, axis, 0)
        changes = np.any(slabs[1:] != slabs[:-1], axis=(1, 2))
        indices = np.r_[0, np.flatnonzero(changes) + 1, len(slabs)]
        lines.append(indices)
        solid = np.moveaxis(slabs[indices[:-1]], 0, axis)
    return solid, (lines[1], lines[2], lines[0])


def _carve_elevation(solid, points, matrix, mask, low, step):
    """For upright orthographic cameras the same column lookup applies at every height."""
    height, width = mask.shape
    x = (points[:, :2] @ matrix[0, :2] + matrix[0, 3]) / matrix[2, 3]
    valid_x = (x >= 0) & (x < width)
    columns = x.clip(0, width - 1).astype(int)
    z = low[2] + (np.arange(solid.shape[2]) + .5) * step[2]
    rows = (z * matrix[1, 2] + matrix[1, 3]) / matrix[2, 3]
    valid_y = (rows >= 0) & (rows < height)
    grid = solid.reshape(len(columns), -1)
    grid[:, ~valid_y] = False
    grid[~valid_x] = False
    # Avoid a full duplicate grid. Identical reference rows often span
    # hundreds of slices on manufactured parts.
    samples = mask[rows.clip(0, height - 1).astype(int)]
    changes = np.flatnonzero(np.any(samples[1:] != samples[:-1], axis=1)) + 1
    for start, end in zip(np.r_[0, changes], np.r_[changes, len(rows)]):
        grid[:, start:end] &= samples[start, columns, None]


def visual_hull(name, views, bounds, *, resolution=64):
    """Intersect foreground cones from top-left-origin masks. Bounds are in world space."""
    if not 8 <= resolution <= 640 or len(views) < 2:
        raise ValueError("Provide at least two views and a resolution from 8 to 640")
    if name in blinder.data.objects:
        raise ValueError(f"Object {name!r} already exists")
    box = np.asarray(bounds, dtype=float)
    if box.shape != (2, 3) or not np.isfinite(box).all() or np.any(box[1] <= box[0]):
        raise ValueError("Expected increasing [min_xyz, max_xyz] bounds")
    low, high = box
    size = high - low
    shape = np.maximum(1, np.rint(size * resolution / size.max()).astype(int))
    if shape.prod() > 128_000_000:
        raise ValueError("Hull exceeds 128M voxels; tighten bounds or lower resolution")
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
        if (not projection[2, :3].any() and projection[2, 3] > 0 and projection[0, 2] == 0
                and not projection[1, :2].any()):
            _carve_elevation(solid, points, projection, mask, low, step)
        elif resolution > 160:
            raise ValueError("Resolution above 160 requires upright orthographic elevations")
        else:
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
    volume = float(solid.sum() * step.prod())
    lines = None
    if resolution > 160:
        solid, lines = _compress_grid(solid)
    vertices, faces = _surface(solid, low, step, lines)
    obj = api.create_mesh(name, vertices.tolist(), faces.tolist())
    return {
        "object": obj.name, "faces": len(faces), "vertices": len(vertices),
        "voxel_size": step.tolist(), "grid": shape.tolist(), "views": stats,
        "bounds": [vertices.min(axis=0).tolist(), vertices.max(axis=0).tolist()],
        "inferred_volume": volume,
        "limitations": "Blockout only: silhouettes do not resolve hidden concavities. Inspect topology before use.",
    }
