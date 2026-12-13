# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Visual hull reconstruction from calibrated silhouettes, in scene coordinates.

Each camera reports support separately from unobserved (out-of-frame or behind the
camera) and contradicted (in-frame background) samples. Absolute scale is the scale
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
            active = idx[crosses]
            # Evaluate shared edges in one direction. Opposite windings can
            # otherwise round a pixel-center hit to opposite sides of ceil().
            lo, hi = a[crosses], b[crosses]
            forward = lo < hi
            x0 = np.where(forward, x[active, edge - 1], x[active, edge])
            x1 = np.where(forward, x[active, edge], x[active, edge - 1])
            t = (scan[crosses] - np.minimum(lo, hi)) / np.abs(hi - lo)
            u = x0 + t * (x1 - x0)
            left[crosses] = np.minimum(left[crosses], u)
            right[crosses] = np.maximum(right[crosses], u)
        for end, delta in ((left, 1), (right, -1)):
            cols = np.ceil(end - .5).clip(0, width).astype(int)
            np.add.at(spans, (rows, cols), delta)


def _projection_draws(asset, animation, seconds):
    from . import gltf_instances, gltf_vertices, world

    doc = asset.doc
    reason = world._document_blocker(doc)
    if reason and not (animation is not None and reason in ("animation", "skin")):
        raise ValueError(f"Provide static geometry or a glTF animation and time: {reason}")
    if animation is None:
        return None, [(None, *draw) for draw in world._scene_draws(doc)]
    pose, = gltf_vertices.scene_poses(asset, world._scene_roots(doc), animation, [seconds])
    required = doc.get("extensionsRequired", [])
    draws = []
    for index, matrix in pose[1].items():
        node = doc["nodes"][index]
        if "mesh" not in node:
            continue
        copies = node.get("extensions", {}).get(gltf_instances.EXTENSION)
        instances = None
        if copies is not None:
            if gltf_instances.EXTENSION not in required or "skin" in node or not copies.get("attributes"):
                raise ValueError("Expected required GPU instances on a non-skinned node")
            instances = copies["attributes"]
        transform = np.eye(4) if "skin" in node else matrix[0]
        parts = world._mesh_draws(doc["meshes"], node["mesh"], transform, instances, required, posed=True)
        draws.extend((index, *part) for part in parts)
    return pose, draws


def _raster_gltf(spans, filepath, projection, animation, seconds):
    """Project shipped geometry without loading it into the working scene."""
    from . import gltf_instances, gltf_vertices, world
    from .gltf_data import open_asset, triangle_chunks

    # Blinder recipes and reference cameras are Z-up. Undo glTF's Y-up transform.
    camera = projection @ np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]])
    remaining = 4_000_000
    with open_asset(filepath) as asset:
        try:
            pose, draws = _projection_draws(asset, animation, seconds)
        except world._Unknown as exc:
            raise ValueError(f"Cannot project glTF geometry: {exc}") from exc
        for node, transform, primitive, instances in draws:
            if primitive.get("mode", 4) != 4:
                raise ValueError("Silhouette projection requires TRIANGLES")
            positions = asset.accessor(primitive["attributes"]["POSITION"], primitive)
            if positions.kind != "VEC3" or positions.count > 4_000_000:
                raise ValueError("Expected at most four million VEC3 positions per primitive")
            n = asset.accessor(primitive["indices"], primitive).count if "indices" in primitive else positions.count
            if n % 3:
                raise ValueError("Expected complete triangles for silhouette projection")
            channels, count = gltf_instances._channels(asset, instances) if instances else ({}, 1)
            remaining -= (n // 3) * count
            if remaining < 0:
                raise ValueError("Silhouette projection exceeds four million triangles including instances")
            chunks = triangle_chunks(asset, primitive, positions.count)
            if count > 1:
                chunks = list(chunks)
            points = (positions.read(0, positions.count) if pose is None else
                      gltf_vertices.posed_points(asset, pose, node, primitive, positions.count))
            for start in range(0, count, 256):
                batch = gltf_instances._matrices(channels, start, min(256, count - start)) if instances else [np.eye(4)]
                for instance in batch:
                    uv, front = _project(points, camera @ transform @ instance)
                    if not front.all() or not np.isfinite(uv).all():
                        raise ValueError("glTF vertices on or behind the camera plane")
                    for faces in chunks:
                        _rasterize(spans, uv[faces])


def project_silhouette(targets=None, projection=None, resolution=None, output=None, *,
                       reference_path=None, gltf_path=None, gltf_animation=None, gltf_seconds=None,
                       usd_path=None, usd_time_code=None):
    """Rasterize live meshes or a delivery under the same reference camera."""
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
    if sum(value is not None for value in (targets, gltf_path, usd_path)) != 1:
        raise ValueError("Supply exactly one of targets, gltf_path or usd_path")
    if usd_time_code is not None and (usd_path is None or not np.isfinite(usd_time_code)):
        raise ValueError("usd_time_code requires a USD file and a finite time code")
    if (gltf_animation is None) != (gltf_seconds is None) or (gltf_animation is not None and gltf_path is None):
        raise ValueError("Supply gltf_animation and gltf_seconds together with gltf_path")
    spans = np.zeros((height, width + 1), dtype=np.int32)
    if gltf_path is not None:
        _raster_gltf(spans, gltf_path, matrix, gltf_animation, gltf_seconds)
    elif usd_path is not None:
        from . import usd_projection
        for points, faces, transform in usd_projection.draws(usd_path, usd_time_code):
            uv, front = _project(points, matrix @ transform)
            if not front.all() or not np.isfinite(uv).all():
                raise ValueError("USD vertices on or behind the camera plane")
            for start in range(0, len(faces), 65536):
                _rasterize(spans, uv[faces[start:start + 65536]])
    else:
        _raster_live(spans, targets, matrix)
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


def _raster_live(spans, targets, matrix):
    api.sync()
    graph = blinder.context.evaluated_depsgraph_get()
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


def _surface_net(vertices, faces):
    """Move grid corners to the mean of incident foreground/background crossings.

    On the uncompressed grid, each boundary quad is dual to a single
    sign-changing edge between cell centers, crossing at the quad center.
    Reuse the existing shared indices; diagonal contacts can be non-manifold.
    """
    indices = faces.ravel()
    degree = np.bincount(indices)
    for axis in range(3):
        centers = vertices[faces, axis].mean(axis=1)
        vertices[:, axis] = np.bincount(indices, weights=centers.repeat(4)) / degree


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


def _framed_box(projection, mask, low, high):
    """A convex box is inside the frustum if all eight corners are inside."""
    corners = np.where(np.indices((2, 2, 2)).reshape(3, 8).T, high, low)
    projected = corners @ projection[:, :3].T + projection[:, 3]
    x, y, z = projected.T
    height, width = mask.shape
    # Keep a pixel of clearance. Fall back for poorly conditioned projections,
    # including a near-zero depth resulting from cancellation at a distant origin.
    scale = np.abs(corners) @ np.abs(projection[:, :3]).T + np.abs(projection[:, 3])
    return bool((z > 1e-10 * scale.max(axis=1) * max(width, height)).all()
                and ((x > z) & (x < (width-1)*z) & (y > z) & (y < (height-1)*z)).all())


def _carve_perspective(solid, points, projection, mask, low, step, *, remaining=None):
    """Carve a general projection. Full slices keep the original in-frame update."""
    height, width = mask.shape
    shape = solid.shape
    framed = _framed_box(projection, mask, low, low + step * shape)
    sparse = framed and remaining is not None and remaining * 2 < solid.size
    unobserved = 0
    seen = 0
    cells = 0
    inside = None
    for z in range(shape[2]):
        points[:, 2] = low[2] + (z + .5) * step[2]
        if sparse:
            # Only a fully framed volume can skip previously discarded cells:
            # even those cells count towards whole-grid coverage on a crop.
            layer = solid[:, :, z]
            active = np.flatnonzero(layer)
            if len(active):
                uv, _ = _project(points[active], projection)
                x, y = uv.T
                layer.flat[active] = mask[y.astype(int), x.astype(int)]
            continue
        uv, front = _project(points, projection)
        x, y = uv.T
        if framed:
            solid[:, :, z] &= mask[y.astype(int), x.astype(int)].reshape(shape[:2])
            continue
        valid = front & (x >= 0) & (x < width) & (y >= 0) & (y < height)
        cells += valid.size
        if valid.all():
            seen += valid.size
            solid[:, :, z] &= mask[y.astype(int), x.astype(int)].reshape(shape[:2])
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


def _vote(solid, points, projection, mask, low, step, support, background):
    # Carve a fresh grid with the same projection and pixel rules as strict
    # intersection. Only the two byte counters persist between views.
    solid.fill(True)
    unseen, coverage, _, inside = _carve_perspective(solid, points, projection, mask, low, step)
    support += solid
    background += ~solid if inside is None else inside & ~solid
    count = int(solid.sum())
    return {"supported_voxels": count, "unobserved_voxels": unseen,
            "contradicted_voxels": solid.size - count - unseen, "frame_coverage": coverage}


def _consensus_confidence(solid, support, background, count, minimum, maximum):
    unseen = count - support - background
    return {
        "mode": "consensus", "support_views": count,
        "min_support_votes": minimum, "max_background_votes": maximum,
        "frame_coverage": float((unseen == 0).mean()),
        "retained_voxels": int(solid.sum()),
        "retained_with_unseen_views": int(np.count_nonzero(solid & (unseen > 0))),
        "retained_with_contradictions": int(np.count_nonzero(solid & (background > 0))),
        "support_histogram": np.bincount(support[solid], minlength=count + 1).tolist(),
        "scale_source": "supplied_projections_and_bounds", "scale_uncertainty": None,
        "scale_estimated_from_silhouettes": False,
        "note": (
            "Each view reports the entire grid independently. Out-of-frame and behind-camera samples "
            "abstain. Histogram index is the number of foreground votes for a retained voxel. "
            "Votes are not independent confidence estimates; use distinct viewpoints."
        ),
    }


def visual_hull(name, views, bounds, *, resolution=64, surface="blocks", consensus=None):
    """Intersect foreground cones from top-left-origin masks. Bounds are in world space.

    Strict counts partition the running hull in view order. Consensus counts
    partition the full grid for each view. Inferred volume always measures
    occupied grid cells, not the rounded surface.
    """
    if not 8 <= resolution <= 640 or len(views) < 2:
        raise ValueError("Provide at least two views and a resolution from 8 to 640")
    if surface not in {"blocks", "nets"}:
        raise ValueError("Choose blocks or nets for surface")
    if resolution > 160 and (surface == "nets" or consensus is not None):
        raise ValueError("Surface nets and consensus require resolution <= 160")
    if consensus is not None:
        minimum = consensus["min_support"]
        maximum = consensus.get("max_background", 0)
        if not 2 <= minimum <= len(views) <= 128 or not 0 <= maximum <= len(views) - minimum:
            raise ValueError("Need 2..128 views and min_support + max_background <= view count")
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
    if consensus is not None:
        support = np.zeros_like(solid, dtype=np.uint8)
        background = np.zeros_like(solid, dtype=np.uint8)
    for view in views:
        image = render._load_rgba(view["mask"])[::-1]
        mask = image[..., 3] >= .5 if image[..., 3].min() < .99 else image[..., 0] >= .5
        if not mask.any():
            raise ValueError("An input silhouette is empty")
        projection = np.asarray(view["projection"], dtype=float)
        if (projection.shape != (3, 4) or not np.isfinite(projection).all()
                or np.linalg.matrix_rank(projection) < 3):
            raise ValueError("Expected a full-rank 3x4 world-to-pixel projection")
        if consensus is not None:
            counts = _vote(solid, points, projection, mask, low, step, support, background)
            stats.append({"mask": view["mask"], **counts})
            continue
        if (not projection[2, :3].any() and projection[2, 3] > 0 and projection[0, 2] == 0
                and not projection[1, :2].any()):
            unobserved, coverage, full, valid_x, valid_y = _carve_elevation(
                solid, points, projection, mask, low, step)
            _remember_frame(frame, shape, valid_x, valid_y, full, None)
        elif resolution > 160:
            raise ValueError("Resolution above 160 requires upright orthographic elevations")
        else:
            unobserved, coverage, full, inside = _carve_perspective(
                solid, points, projection, mask, low, step, remaining=previous)
            _remember_frame(frame, shape, None, None, full, inside)
        remaining = int(solid.sum())
        stats.append(_view_report(view["mask"], previous, remaining, unobserved, coverage))
        if not remaining:
            raise ValueError("Silhouettes do not intersect within the specified bounds")
        previous = remaining
    voxel_volume = float(step.prod())
    if consensus is None:
        confidence = _confidence(stats, _frame_coverage(frame), voxel_volume)
        visibility = "Crops truncate the hull even though out-of-frame samples are unobserved."
    else:
        solid = (support >= minimum) & (background <= maximum)
        previous = int(solid.sum())
        if not previous:
            raise ValueError("No voxels satisfy the requested silhouette consensus")
        confidence = _consensus_confidence(solid, support, background, len(views), minimum, maximum)
        visibility = "Partial coverage and tolerated background votes may leave excess geometry."
    volume = float(previous * voxel_volume)
    lines = None
    if resolution > 160:
        solid, lines = _compress_grid(solid)
    vertices, faces = _surface(solid, low, step, lines)
    if surface == "nets":
        _surface_net(vertices, faces)
    obj = api.create_mesh(name, vertices.tolist(), faces.tolist())
    if surface == "nets":
        obj.data.polygons.foreach_set("use_smooth", np.ones(len(obj.data.polygons), dtype=bool))
    return {
        "object": obj.name, "faces": len(faces), "vertices": len(vertices),
        "voxel_size": step.tolist(), "grid": shape.tolist(), "views": stats,
        "bounds": [vertices.min(axis=0).tolist(), vertices.max(axis=0).tolist()],
        "inferred_volume": volume, "surface": surface, "confidence": confidence,
        "limitations": (
            f"Blockout only: silhouettes do not resolve hidden concavities. {visibility} "
            "Scale comes from the supplied projections and bounds and is not estimated from the masks. "
            "Volume measures occupied voxels before surfacing. Inspect topology at diagonal contacts."
        ),
    }
