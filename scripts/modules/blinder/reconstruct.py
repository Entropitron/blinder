# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Visual hull reconstruction from calibrated silhouettes, in scene coordinates.

Each camera reports support separately from unobserved (out-of-frame or behind the
camera) and contradicted (in-frame background) removals. Absolute scale is the scale
of the supplied projections and bounds; the masks do not estimate a scale uncertainty.
"""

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


def _view_report(path, previous, remaining, unobserved, frame_coverage):
    """Partition one carve of the running hull. Counts are Python ints."""
    observed = previous - unobserved
    return {
        "mask": path,
        "remaining_voxels": remaining,
        "supported_voxels": remaining,
        "contradicted_voxels": previous - remaining - unobserved,
        "unobserved_voxels": unobserved,
        "frame_coverage": frame_coverage,
        "support": float(remaining / observed) if observed else 0.0,
    }


def _remember_frame(frame, shape, valid_x, valid_y, full, inside):
    """Intersect per-view in-frame masks. Full views add no work and no arrays."""
    if full and inside is None:
        return
    volume = frame["volume"]
    if not full and inside is None:
        if volume is not None:
            volume &= valid_x.reshape(shape[0], shape[1], 1)
            volume &= valid_y.reshape(1, 1, shape[2])
            return
        if frame["xy"] is None:
            frame["xy"] = valid_x.copy()
            frame["z"] = valid_y.copy()
        else:
            frame["xy"] &= valid_x
            frame["z"] &= valid_y
        return
    if volume is None:
        volume = inside
        if frame["xy"] is not None:
            volume &= frame["xy"].reshape(shape[0], shape[1], 1)
            volume &= frame["z"].reshape(1, 1, shape[2])
            frame["xy"] = frame["z"] = None
        frame["volume"] = volume
    else:
        volume &= inside


def _frame_coverage(frame):
    if frame["volume"] is not None:
        return float(frame["volume"].mean())
    if frame["xy"] is not None:
        return float(frame["xy"].mean() * frame["z"].mean())
    return 1.0


def _confidence(stats, frame_coverage, voxel_volume):
    supports = [view["support"] for view in stats]
    unobserved = sum(view["unobserved_voxels"] for view in stats)
    contradicted = sum(view["contradicted_voxels"] for view in stats)
    return {
        "support_views": len(stats),
        "min_support": float(min(supports)),
        "mean_support": float(sum(supports) / len(supports)),
        "frame_coverage": frame_coverage,
        "mean_frame_coverage": float(sum(view["frame_coverage"] for view in stats) / len(stats)),
        "unobserved_voxels": unobserved,
        "unobserved_volume": float(unobserved * voxel_volume),
        "contradicted_voxels": contradicted,
        "contradicted_volume": float(contradicted * voxel_volume),
        "scale_dependency": "known_scale",
        "scale_source": "supplied_projections_and_bounds",
        "scale_uncertainty": None,
        "scale_estimated_from_silhouettes": False,
        "note": (
            "Output voxels fall inside every silhouette. Unobserved voxels left the running hull "
            "because they were out of frame or behind the camera; contradicted voxels projected to "
            "background. Those counts follow view order. Frame coverage is the share of voxel centers "
            "inside the images. Scale is taken from the supplied projections and bounds; silhouettes "
            "do not estimate a scale uncertainty."
        ),
    }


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
    # Covered elevations skip the out-of-frame read. The column carve is unchanged.
    full = bool(valid_x.all() and valid_y.all())
    unobserved = 0
    if not full:
        # Clear each axis before counting the next so corners count once.
        # Broadcast masks instead of gathering a second near-full voxel grid.
        for outside in (~valid_x[:, None], ~valid_y[None, :]):
            if outside.any():
                unobserved += int(grid.sum(where=outside))
                np.copyto(grid, False, where=outside)
    # Avoid a full duplicate grid. Identical reference rows often span
    # hundreds of slices on manufactured parts.
    samples = mask[rows.clip(0, height - 1).astype(int)]
    changes = np.flatnonzero(np.any(samples[1:] != samples[:-1], axis=1)) + 1
    for start, end in zip(np.r_[0, changes], np.r_[changes, len(rows)]):
        grid[:, start:end] &= samples[start, columns, None]
    coverage = 1.0 if full else float(valid_x.mean() * valid_y.mean())
    return unobserved, coverage, full, valid_x, valid_y


def _carve_perspective(solid, points, projection, mask, low, step):
    """Carve a general projection. Full slices keep the original in-frame update."""
    height, width = mask.shape
    shape = solid.shape
    unobserved = 0
    seen = 0
    cells = 0
    inside = None
    for z in range(shape[2]):
        points[:, 2] = low[2] + (z + .5) * step[2]
        uv, front = _project(points, projection)
        x, y = uv.T
        valid = front & (x >= 0) & (x < width) & (y >= 0) & (y < height)
        cells += valid.size
        if valid.all():
            seen += valid.size
            valid[valid] = mask[y[valid].astype(int), x[valid].astype(int)]
            solid[:, :, z] &= valid.reshape(shape[:2])
            continue
        unobserved += int((solid[:, :, z].reshape(-1) & ~valid).sum())
        seen += int(valid.sum())
        if inside is None:
            inside = np.ones(shape, dtype=bool)
        inside[:, :, z] = valid.reshape(shape[:2])
        carved = valid.copy()
        carved[valid] = mask[y[valid].astype(int), x[valid].astype(int)]
        solid[:, :, z] &= carved.reshape(shape[:2])
    coverage = 1.0 if inside is None else float(seen / cells)
    return unobserved, coverage, inside is None, inside


def visual_hull(name, views, bounds, *, resolution=64):
    """Intersect foreground cones from top-left-origin masks. Bounds are in world space.

    Surviving voxels were inside every silhouette. Voxels removed because they missed
    an image, or sat behind the camera, are unobserved; voxels that projected to
    background are contradicted. Per-view counts partition the running hull and follow
    view order. Frame coverage counts voxel centers and does not. Absolute scale is
    inherited from the projections and bounds.
    """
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
    frame = {"xy": None, "z": None, "volume": None}
    previous = int(shape.prod())
    for view in views:
        image = render._load_rgba(view["mask"])[::-1]
        mask = image[..., 3] >= .5 if image[..., 3].min() < .99 else image[..., 0] >= .5
        if not mask.any():
            raise ValueError("An input silhouette is empty")
        projection = np.asarray(view["projection"], dtype=float)
        if (projection.shape != (3, 4) or not np.isfinite(projection).all()
                or np.linalg.matrix_rank(projection) < 3):
            raise ValueError("Expected a full-rank 3x4 world-to-pixel projection")
        if (not projection[2, :3].any() and projection[2, 3] > 0 and projection[0, 2] == 0
                and not projection[1, :2].any()):
            unobserved, coverage, full, valid_x, valid_y = _carve_elevation(
                solid, points, projection, mask, low, step)
            _remember_frame(frame, shape, valid_x, valid_y, full, None)
        elif resolution > 160:
            raise ValueError("Resolution above 160 requires upright orthographic elevations")
        else:
            unobserved, coverage, full, inside = _carve_perspective(
                solid, points, projection, mask, low, step)
            _remember_frame(frame, shape, None, None, full, inside)
        remaining = int(solid.sum())
        stats.append(_view_report(view["mask"], previous, remaining, unobserved, coverage))
        if not remaining:
            raise ValueError("Silhouettes do not intersect within the specified bounds")
        previous = remaining
    voxel_volume = float(step.prod())
    volume = float(previous * voxel_volume)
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
        "confidence": _confidence(stats, _frame_coverage(frame), voxel_volume),
        "limitations": (
            "Blockout only: silhouettes do not resolve hidden concavities. "
            "Out-of-frame and behind-camera samples are unobserved, not measured empty space, "
            "and still truncate the hull. Scale comes from the supplied projections and bounds "
            "and is not estimated from the masks. Inspect topology before use."
        ),
    }
