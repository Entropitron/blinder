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
    return uv[loops].astype(float), geometry, normals, tree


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


def _accumulate(view, surface, atlas, rgb, total):
    _, geometry, normals, tree = surface
    owner, bary = atlas
    p = np.asarray(view["projection"], dtype=float)
    origin = pixel_probe._rays(p, [[0, 0]], None)[0][0]
    image, valid = _read(view)
    height, width = valid.shape
    counts = {"occluded": 0, "masked": 0, "used": 0}
    for start in range(0, len(owner), 64):
        rows, cols = np.nonzero(owner[start:start+64] >= 0)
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
        colors, allowed = _sample(image, valid, pixels)
        counts["masked"] += int((~allowed).sum())
        keep = keep[allowed]
        # Test both self-occlusion and other scene meshes. An adjacent face can
        # win an exact tie at a shared edge, so compare distance, not face ID.
        def visible(i):
            depth = tree.ray_cast(origin, rays[i])[3]
            return depth is not None and abs(depth - distance[i]) <= distance[i] * 2e-6

        seen = np.fromiter((visible(i) for i in keep), bool, count=len(keep))
        counts["occluded"] += int((~seen).sum())
        keep = keep[seen]
        counts["used"] += len(keep)
        weight = cosine[keep] ** 2
        pos = rows[keep], cols[keep]
        rgb[pos] += colors[allowed][seen] * weight[:, None]
        total[pos] += weight
    return counts


def project(target, views, output_dir, *, resolution=512):
    """Write projected sRGB and disjoint observed/unseen masks without changing materials."""
    dst = Path(output_dir).absolute()
    if dst.exists() or dst.is_symlink():
        raise FileExistsError("Choose a new output directory")
    if not 16 <= resolution <= 2048 or not 1 <= len(views) <= 16:
        raise ValueError("Use 1–16 views and resolution 16–2048")
    if len({"white_reference" in view for view in views}) > 1:
        raise ValueError("Supply a white reference for every view or none")
    surface = _surface(target)
    atlas = _atlas(surface[0], resolution)
    mapped = atlas[0] >= 0
    total = np.zeros(mapped.shape, dtype=np.float32)
    rgb = np.zeros((*mapped.shape, 3), dtype=np.float32)
    stats = [_accumulate(view, surface, atlas, rgb, total) for view in views]
    observed = total > 0
    rgb[observed] /= total[observed, None]
    maps = {"color": surfaces._linear_to_srgb(rgb), "observed": observed, "unseen": mapped & ~observed}
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        stage = Path(tmp) / "bake"
        stage.mkdir()
        for key, data in maps.items():
            textures._write_png(str(stage / f"{key}.png"), data[::-1], depth=8)
        stage.rename(dst)
    return {
        "paths": {key: str(dst / f"{key}.png") for key in maps},
        "texels": int(mapped.sum()), "observed": int(observed.sum()), "coverage": float(observed.sum() / mapped.sum()),
        "views": stats, "frame": blinder.context.scene.frame_current,
        "mode": "diffuse_ratio" if "white_reference" in views[0] else "appearance",
        "limitations": "Coverage measures mapped texels, not surface area. Opaque evaluated meshes only; "
                       "no instances. Black outside observations. Diffuse ratios require matched linear exposure "
                       "and do not remove reflections. Appearance includes lighting.",
    }
