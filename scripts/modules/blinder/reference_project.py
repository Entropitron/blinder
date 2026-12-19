# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fuse calibrated, visible image samples on one evaluated UV atlas."""

from pathlib import Path
import tempfile

import numpy as np
from mathutils.bvhtree import BVHTree

import blinder
from . import api, pixel_probe, render, spatial, surfaces, textures


def _surface(target):
    api.sync()
    graph = blinder.context.evaluated_depsgraph_get()
    obj = api.get_object(target).evaluated_get(graph)
    if obj.type != "MESH" or not obj.data.uv_layers.active or not obj.data.loop_triangles:
        raise ValueError("Expected a triangle surface with active UVs")
    mesh = obj.data
    points, faces = pixel_probe._world_triangles(obj)
    loops = np.empty_like(faces)
    mesh.loop_triangles.foreach_get("loops", loops.ravel())
    uv = np.empty((len(mesh.loops), 2), dtype=np.float32)
    mesh.uv_layers.active.data.foreach_get("uv", uv.ravel())
    if not np.isfinite(uv).all() or uv.min() < -1e-6 or uv.max() > 1.000001:
        raise ValueError("Expected a single UV tile in 0..1")
    geometry = points[faces]
    normals = np.cross(geometry[:, 1] - geometry[:, 0], geometry[:, 2] - geometry[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    if not np.all(lengths > 0):
        raise ValueError("Degenerate world-space triangles")
    # A negative object scale reverses world winding but not the outward normals.
    if obj.matrix_world.to_3x3().determinant() < 0:
        normals *= -1
    normals /= lengths[:, None]
    vertices, indices = [points], [faces]
    offset = len(points)
    for other in spatial._resolve_mesh_targets(None):
        if other == obj.original or other.hide_render:
            continue
        p, f = pixel_probe._world_triangles(other.evaluated_get(graph))
        if len(f):
            vertices.append(p)
            indices.append(f + offset)
            offset += len(p)
    tree = BVHTree.FromPolygons(np.vstack(vertices), np.vstack(indices), all_triangles=True)
    # Cross-product magnitudes are twice the world-space triangle areas.
    return (uv[loops].astype(float), geometry, normals, tree), lengths


def _atlas(charts, resolution):
    """Use half-open edges so a shared diagonal owns each texel exactly once."""
    owner = np.full((resolution, resolution), -1, dtype=np.int32)
    weights = np.zeros((*owner.shape, 3), dtype=np.float32)
    for index, corners in enumerate(charts * resolution):
        a, b, c = corners
        area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        if abs(area) < 1e-12:
            raise ValueError(f"Degenerate UV triangle {index}")
        left, bottom = np.maximum(np.floor(corners.min(axis=0)).astype(int), 0)
        right, top = np.minimum(np.ceil(corners.max(axis=0)).astype(int), resolution)
        x = np.arange(left, right) + .5
        for start in range(bottom, top, 64):
            y = np.arange(start, min(top, start + 64))[:, None] + .5
            inside = np.ones((len(y), len(x)), dtype=bool)
            bary = []
            for p, q in ((b, c), (c, a), (a, b)):
                if area < 0:
                    p, q = q, p
                dx, dy = q - p
                edge = (y - p[1]) * dx - (x - p[0]) * dy
                inclusive = dy > 0 or (dy == 0 and dx < 0)
                inside &= (edge >= 0) if inclusive else (edge > 0)
                bary.append(edge / abs(area))
            rows, cols = np.nonzero(inside)
            rows += start
            cols += left
            if (owner[rows, cols] != -1).any():
                raise ValueError("Overlapping UVs at texel centers; unwrap before projecting")
            owner[rows, cols] = index
            weights[rows, cols] = np.stack([w[inside] for w in bary], axis=1)
    if not (owner >= 0).any():
        raise ValueError("No covered UV texels at this resolution")
    return owner, weights


def _read(view):
    # Image buffers have their first row at the bottom, camera pixels at the top.
    image = render._load_rgba(view["image"], linear=True)[::-1].astype(np.float32)
    if not np.isfinite(image).all():
        raise ValueError("Nonfinite reference pixels")
    valid = image[..., 3] >= .99
    if "mask" in view:
        mask = render._load_rgba(view["mask"])[::-1]
        if mask.shape != image.shape:
            raise ValueError("Mask and image dimensions must match")
        valid &= mask[..., 3] >= .5 if mask[..., 3].min() < .99 else mask[..., :3].mean(axis=2) >= .5
    if "white_reference" in view:
        white = render._load_rgba(view["white_reference"], linear=True)[::-1]
        if white.shape != image.shape or not np.isfinite(white).all():
            raise ValueError("Expected a matching finite diffuse white reference")
        # A registered white diffuse pass supplies irradiance under matched exposure.
        # Very dark pixels make division unstable; saturated pixels lose information.
        valid &= (white[..., 3] >= .99) & (white[..., :3].min(axis=2) > .02)
        valid &= (white[..., :3].max(axis=2) < .995) & (image[..., :3].max(axis=2) < .995)
        image[..., :3] /= np.maximum(white[..., :3], .02)
    return image[..., :3], valid


def _sample(image, valid, pixels):
    """Reject masked taps, including those on the far side of a silhouette."""
    x, y = (pixels - .5).T
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    x1, y1 = np.minimum(x0 + 1, image.shape[1] - 1), np.minimum(y0 + 1, image.shape[0] - 1)
    u, v = x - x0, y - y0
    color = np.zeros((len(x), 3))
    keep = np.ones(len(x), dtype=bool)
    for row, col, weight in ((y0, x0, (1-u)*(1-v)), (y0, x1, u*(1-v)),
                             (y1, x0, (1-u)*v), (y1, x1, u*v)):
        color += image[row, col] * weight[:, None]
        keep &= valid[row, col] | (weight < 1e-8)
    return color, keep


def _samples(projection, size, surface, atlas, *, missing=None):
    """Project covered texels and defer tracing until after image or mask rejection."""
    _, geometry, normals, _ = surface
    owner, bary = atlas
    p = np.asarray(projection, dtype=float)
    origin = pixel_probe._rays(p, [[0, 0]], None)[0][0]
    width, height = size
    for start in range(0, len(owner), 64):
        active = owner[start:start+64] >= 0 if missing is None else missing[start:start+64]
        rows, cols = np.nonzero(active)
        if not len(rows):
            continue
        rows += start
        ids = owner[rows, cols]
        xyz = np.einsum("ij,ijk->ik", bary[rows, cols], geometry[ids])
        projected = xyz @ p[:, :3].T + p[:, 3]
        rays = xyz - origin
        distance = np.linalg.norm(rays, axis=1)
        rays /= np.maximum(distance, 1e-15)[:, None]
        cosine = -np.einsum("ij,ij->i", rays, normals[ids])
        x, y, z = projected.T
        keep = np.flatnonzero((z > 0) & (cosine > .01) & (x >= .5*z) & (y >= .5*z)
                              & (x <= (width-.5)*z) & (y <= (height-.5)*z))
        pixels = projected[keep, :2] / z[keep, None]
        yield rows[keep], cols[keep], cosine[keep] ** 2, pixels, origin, rays[keep], distance[keep]


def _visible(tree, origin, rays, distances):
    # Adjacent faces can win an exact tie; compare depth rather than face IDs.
    def visible(ray, distance):
        depth = tree.ray_cast(origin, ray)[3]
        return depth is not None and abs(depth - distance) <= distance * 2e-6

    return np.fromiter((visible(ray, d) for ray, d in zip(rays, distances)), bool, count=len(rays))


def _accumulate(view, surface, atlas, rgb, total):
    image, valid = _read(view)
    counts = {"occluded": 0, "masked": 0, "used": 0}
    chunks = _samples(view["projection"], valid.shape[::-1], surface, atlas)
    for rows, cols, weight, pixels, origin, rays, distance in chunks:
        colors, allowed = _sample(image, valid, pixels)
        counts["masked"] += int((~allowed).sum())
        seen = _visible(surface[3], origin, rays[allowed], distance[allowed])
        counts["occluded"] += int((~seen).sum())
        keep = np.flatnonzero(allowed)[seen]
        counts["used"] += len(keep)
        pos = rows[keep], cols[keep]
        rgb[pos] += colors[keep] * weight[keep, None]
        total[pos] += weight[keep]
    return counts


def _rank(candidates, surface, atlas, missing):
    """Score sightlines to missing texels without using any candidate image data."""
    if len({v["name"] for v in candidates}) != len(candidates):
        raise ValueError("Candidate camera names must be unique")
    order = []
    for view in candidates:
        count, score = 0, 0.0
        chunks = _samples(view["projection"], view["resolution"], surface, atlas, missing=missing)
        for _, _, weight, _, origin, rays, distance in chunks:
            seen = _visible(surface[3], origin, rays, distance)
            count += int(seen.sum())
            score += float(weight[seen].sum())
        order.append({"name": view["name"], "potential_texels": count, "angle_weighted_texels": score})
    return sorted(order, key=lambda item: (-item["angle_weighted_texels"], item["name"]))


def project(target, views, output_dir, *, resolution=512, candidates=()):
    """Write projected sRGB and disjoint observed/unseen masks without changing materials."""
    dst = Path(output_dir).absolute()
    if dst.exists() or dst.is_symlink():
        raise FileExistsError("Choose a new output directory")
    if not 16 <= resolution <= 2048 or not 1 <= len(views) <= 16:
        raise ValueError("Use 1–16 views and resolution 16–2048")
    if len({"white_reference" in view for view in views}) > 1:
        raise ValueError("Supply a white reference for every view or none")
    surface, areas = _surface(target)
    atlas = _atlas(surface[0], resolution)
    mapped = atlas[0] >= 0
    # A chart smaller than a pixel can disappear from both observation masks.
    # Counting those triangles separately distinguishes a UV problem from a missing view.
    empty = np.bincount(atlas[0][mapped], minlength=len(areas)) == 0
    footprint = {
        "fill": float(mapped.mean()), "triangles": len(areas),
        "triangles_without_texels": int(empty.sum()),
        "area_fraction_without_texels": float(areas[empty].sum() / areas.sum()),
    }
    total = np.zeros(mapped.shape, dtype=np.float32)
    rgb = np.zeros((*mapped.shape, 3), dtype=np.float32)
    stats = [_accumulate(view, surface, atlas, rgb, total) for view in views]
    observed = total > 0
    rgb[observed] /= total[observed, None]
    maps = {"color": surfaces._linear_to_srgb(rgb), "mapped": mapped,
            "observed": observed, "unseen": mapped & ~observed}
    ranked = _rank(candidates, surface, atlas, maps["unseen"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        stage = Path(tmp) / "bake"
        stage.mkdir()
        for key, data in maps.items():
            textures._write_png(str(stage / f"{key}.png"), data[::-1], depth=8)
        stage.rename(dst)
    return {
        "paths": {key: str(dst / f"{key}.png") for key in maps},
        "atlas": footprint,
        "texels": int(mapped.sum()), "observed": int(observed.sum()), "coverage": float(observed.sum() / mapped.sum()),
        "views": stats, "frame": blinder.context.scene.frame_current,
        "candidates": ranked,
        "mode": "diffuse_ratio" if "white_reference" in views[0] else "appearance",
        "limitations": "Coverage measures mapped texels, not surface area. Opaque evaluated meshes only; "
                       "no instances. Black outside observations. Diffuse ratios require matched linear exposure "
                       "and do not remove reflections. Appearance includes lighting. Candidate gains are geometric "
                       "estimates before masking, exposure and capture error.",
    }


def gnm_projection(camera) -> list:
    """Build a top-left 3x4 projection from a camera written by GNM ingest.

    The camera stores OpenCV intrinsics and a world-to-camera pose in the GNM
    Y-up frame. The returned matrix maps Blender Z-up world points to pixels.
    """
    import json

    from .gnm import math_core

    obj = api.get_object(camera)
    raw = obj.get("blinder_gnm_camera")
    if not isinstance(raw, str) or not raw:
        raise ValueError(f"{obj.name!r} has no fitted GNM camera")
    payload = json.loads(raw)
    intrinsics = np.asarray(payload["intrinsics"], dtype=np.float64).reshape(3, 3)
    rotation = np.asarray(math_core.axis_angle_to_matrix(np.asarray(payload["rotation"], dtype=np.float64)), dtype=np.float64).reshape(3, 3)
    position = np.asarray(payload["position"], dtype=np.float64).reshape(3)
    translation = -rotation @ position
    # Row points: X_gnm = X_blender @ TO_BLENDER. Columns use the transpose.
    world_to_camera = rotation @ math_core.TO_BLENDER.T
    extrinsic = np.concatenate([world_to_camera, translation[:, None]], axis=1)
    return (intrinsics @ extrinsic).tolist()


def project_gnm_skin(target, image, output_dir, *, camera=None, resolution=512):
    """Project one portrait onto the skin faces of UDIM tile 1001.

    ``reference_project.project`` accepts UVs only in 0..1. Skin faces are
    copied to a temporary mesh with the tile offset removed. The source head
    is hidden for the bake so it does not occlude the copy.
    """
    obj = api.get_object(target)
    if camera is None:
        camera = _paired_camera(obj)
    camera_obj = api.get_object(camera)
    payload_size = _camera_image_size(camera_obj)
    width, height = _image_size(image)
    if payload_size is not None and (width, height) != payload_size:
        raise ValueError(
            f"Image size {(width, height)} does not match the fitted camera {payload_size}"
        )
    proxy = _skin_proxy(obj)
    hidden = obj.hide_render
    obj.hide_render = True
    try:
        report = project(
            proxy.name,
            [{"image": image, "projection": gnm_projection(camera_obj)}],
            output_dir,
            resolution=resolution,
        )
    finally:
        obj.hide_render = hidden
        mesh = proxy.data
        blinder.data.objects.remove(proxy, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            blinder.data.meshes.remove(mesh)
    report["tile"] = 1001
    report["camera"] = camera_obj.name
    report["target"] = obj.name
    return report


def _paired_camera(obj):
    prefix = obj.name + "Camera"
    matches = [
        item.name for item in blinder.data.objects
        if item.type == "CAMERA" and (item.name == prefix or item.name.startswith(prefix))
        and isinstance(item.get("blinder_gnm_camera"), str)
    ]
    if not matches:
        raise ValueError(f"No fitted GNM camera for {obj.name!r}")
    matches.sort()
    return matches[0]


def _camera_image_size(camera_obj):
    import json

    raw = camera_obj.get("blinder_gnm_camera")
    if not isinstance(raw, str):
        return None
    size = json.loads(raw).get("image_size")
    if not isinstance(size, list) or len(size) != 2:
        return None
    return int(round(float(size[0]))), int(round(float(size[1])))


def _image_size(path):
    image = render._load_rgba(path, linear=False)
    return int(image.shape[1]), int(image.shape[0])


def _skin_proxy(obj):
    """Copy evaluated faces whose UVs lie on tile 1001, shifted into 0..1."""
    api.sync()
    graph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.data
    if not mesh.uv_layers.active:
        raise ValueError("Expected a triangle surface with active UVs")
    uv = np.empty((len(mesh.loops), 2), dtype=np.float64)
    mesh.uv_layers.active.data.foreach_get("uv", uv.ravel())
    world = np.array([evaluated.matrix_world @ vertex.co for vertex in mesh.vertices], dtype=np.float64)
    faces = []
    face_uvs = []
    for polygon in mesh.polygons:
        loops = list(polygon.loop_indices)
        corners = uv[loops]
        # Tile 1001 owns the closed square 0..1. A corner at 1.0 is still that tile.
        if corners.min() < -1e-4 or corners.max() > 1.0001:
            continue
        shifted = np.clip(corners, 0.0, 1.0)
        faces.append([mesh.loops[index].vertex_index for index in loops])
        face_uvs.append(shifted)
    if not faces:
        raise ValueError("No skin faces on UDIM tile 1001")
    used = sorted({index for face in faces for index in face})
    remap = {old: new for new, old in enumerate(used)}
    proxy_mesh = blinder.data.meshes.new(f"{obj.name}_skin1001")
    proxy_mesh.from_pydata(world[used].tolist(), [], [[remap[index] for index in face] for face in faces])
    proxy_mesh.update()
    layer = proxy_mesh.uv_layers.new(name="UVMap")
    flat = np.concatenate(face_uvs, axis=0).astype(np.float32)
    layer.data.foreach_set("uv", flat.reshape(-1))
    proxy = blinder.data.objects.new(proxy_mesh.name, proxy_mesh)
    blinder.context.scene.collection.objects.link(proxy)
    return proxy
