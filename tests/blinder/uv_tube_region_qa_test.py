#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tube unwrap, region unwrap, and UV QA on a procedural teapot.

Usage:
    python3 tests/blinder/uv_tube_region_qa_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap


SCRIPT = textwrap.dedent(
    """
    import math
    import os
    import time

    import bmesh
    import blinder
    import numpy as np
    from blinder.uv_qa import uv_qa_object
    from blinder.uv_region import detect_regions, unwrap_region_object
    from blinder.uv_tube import unwrap_tube_object

    blinder.ops.wm.read_factory_settings(use_empty=True)

    TARGET = 512.0
    TEXTURE = 1024.0
    # Off-origin revolution axis. Detection must recover this center.
    AXIS = np.array((0.00006, -0.01661, 0.0))

    def add_mesh(name, bm):
        mesh = blinder.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        obj = blinder.data.objects.new(name, mesh)
        blinder.context.scene.collection.objects.link(obj)
        return obj

    def lathe(bm, profile, sides, origin):
        rings = []
        for radius, z in profile:
            ring = []
            if radius <= 1e-8:
                ring.append(bm.verts.new((origin[0], origin[1], z)))
            else:
                for k in range(sides):
                    angle = 2.0 * math.pi * k / sides
                    ring.append(bm.verts.new((
                        origin[0] + radius * math.cos(angle),
                        origin[1] + radius * math.sin(angle),
                        z,
                    )))
            rings.append(ring)
        bm.verts.ensure_lookup_table()
        for index in range(len(rings) - 1):
            lower = rings[index]
            upper = rings[index + 1]
            if len(lower) == 1 and len(upper) > 1:
                for k in range(sides):
                    bm.faces.new((lower[0], upper[k], upper[(k + 1) % sides]))
            elif len(upper) == 1 and len(lower) > 1:
                for k in range(sides):
                    bm.faces.new((upper[0], lower[(k + 1) % sides], lower[k]))
            else:
                for k in range(sides):
                    k2 = (k + 1) % sides
                    bm.faces.new((lower[k], lower[k2], upper[k2], upper[k]))
        if len(rings[0]) > 1:
            bm.faces.new(list(reversed(rings[0])))

    def rmf_tube(bm, centers, radii, sides):
        tangents = []
        for index in range(len(centers)):
            if index == 0:
                tangent = centers[1] - centers[0]
            elif index == len(centers) - 1:
                tangent = centers[-1] - centers[-2]
            else:
                tangent = centers[index + 1] - centers[index - 1]
            tangents.append(tangent / np.linalg.norm(tangent))
        normal = np.array((1.0, 0.0, 0.0))
        normal = normal - tangents[0] * np.dot(normal, tangents[0])
        if np.linalg.norm(normal) < 1e-6:
            normal = np.array((0.0, 1.0, 0.0))
            normal = normal - tangents[0] * np.dot(normal, tangents[0])
        normal = normal / np.linalg.norm(normal)
        normals = [normal]
        for index in range(len(centers) - 1):
            cross = np.cross(tangents[index], tangents[index + 1])
            sine = np.linalg.norm(cross)
            cosine = float(np.clip(np.dot(tangents[index], tangents[index + 1]), -1.0, 1.0))
            if sine < 1e-10:
                nxt = normals[-1].copy()
            else:
                axis = cross / sine
                angle = math.atan2(sine, cosine)
                nxt = (
                    normals[-1] * math.cos(angle)
                    + np.cross(axis, normals[-1]) * math.sin(angle)
                    + axis * np.dot(axis, normals[-1]) * (1.0 - math.cos(angle))
                )
            nxt = nxt - np.dot(nxt, tangents[index + 1]) * tangents[index + 1]
            normals.append(nxt / np.linalg.norm(nxt))
        rings = []
        for index, (center, radius) in enumerate(zip(centers, radii)):
            tangent = tangents[index]
            normal = normals[index]
            binormal = np.cross(tangent, normal)
            ring = []
            for k in range(sides):
                angle = 2.0 * math.pi * k / sides
                point = center + radius * (math.cos(angle) * normal + math.sin(angle) * binormal)
                ring.append(bm.verts.new(point.tolist()))
            rings.append(ring)
        bm.verts.ensure_lookup_table()
        for index in range(len(rings) - 1):
            for k in range(sides):
                k2 = (k + 1) % sides
                bm.faces.new((rings[index][k], rings[index][k2], rings[index + 1][k2], rings[index + 1][k]))

    def tapered_tube(name, radius_a, radius_b, bend):
        centers = []
        radii = []
        count = 14
        for index in range(count):
            t = index / (count - 1)
            angle = t * bend
            centers.append(np.array((
                0.08 * math.sin(angle),
                0.08 * (1.0 - math.cos(angle)),
                0.12 * t,
            )))
            radii.append(radius_a * (1.0 - t) + radius_b * t)
        bm = bmesh.new()
        rmf_tube(bm, centers, radii, 12)
        return add_mesh(name, bm)

    def scalar_closest(point, line):
        best_d = 1e300
        best_s = 0.0
        best_p = line[0]
        best_t = np.array((0.0, 0.0, 1.0))
        traveled = 0.0
        for index in range(len(line) - 1):
            a = line[index]
            b = line[index + 1]
            seg = b - a
            seg_len = float(np.linalg.norm(seg))
            if seg_len <= 1e-12:
                continue
            tangent = seg / seg_len
            t = float(np.clip(np.dot(point - a, tangent), 0.0, seg_len))
            closest = a + tangent * t
            dist = float(np.linalg.norm(point - closest))
            if dist < best_d:
                best_d = dist
                best_s = traveled + t
                best_p = closest
                best_t = tangent
            traveled += seg_len
        return best_s, best_p, best_t, best_d

    def scalar_frame(line, normals, binormals, tangents, arc):
        traveled = 0.0
        for index in range(len(line) - 1):
            seg = line[index + 1] - line[index]
            seg_len = float(np.linalg.norm(seg))
            if seg_len <= 1e-12:
                continue
            if arc <= traveled + seg_len or index == len(line) - 2:
                t = float(np.clip((arc - traveled) / seg_len, 0.0, 1.0))
                normal = normals[index] * (1.0 - t) + normals[index + 1] * t
                tangent = tangents[index]
                normal = normal - tangent * float(np.dot(normal, tangent))
                if float(np.linalg.norm(normal)) <= 1e-12:
                    normal = normals[index]
                normal = normal / np.linalg.norm(normal)
                binormal = np.cross(tangent, normal)
                binormal = binormal / np.linalg.norm(binormal)
                return normal, binormal
            traveled += seg_len
        return normals[-1], binormals[-1]

    def station_radii(arcs, radius, line):
        # One median radius per centerline station, smoothed, then interpolated.
        arcs = np.asarray(arcs, dtype=np.float64)
        radius = np.asarray(radius, dtype=np.float64)
        seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
        arc_end = np.concatenate(([0.0], np.cumsum(seg)))
        station_count = len(line) - 1
        bins = np.clip(np.searchsorted(arc_end, arcs, side="right") - 1, 0, station_count - 1)
        rad_bin = np.full(station_count, np.nan, dtype=np.float64)
        for station in range(station_count):
            mask = bins == station
            if int(np.count_nonzero(mask)) >= 3:
                rad_bin[station] = float(np.median(radius[mask]))
        good = np.flatnonzero(np.isfinite(rad_bin))
        if good.size == 0:
            return radius
        rad_bin = np.interp(np.arange(station_count), good, rad_bin[good])
        for _pass in range(3):
            if station_count < 3:
                break
            smoothed = rad_bin.copy()
            smoothed[1:-1] = 0.25 * rad_bin[:-2] + 0.5 * rad_bin[1:-1] + 0.25 * rad_bin[2:]
            rad_bin = smoothed
        mid = 0.5 * (arc_end[:-1] + arc_end[1:])
        return np.interp(arcs, mid, rad_bin)

    def reference_tube_uv(obj, seam, density, texture_size):
        from blinder.uv_tube import extract_centerline, mesh_world, rotation_minimizing_frames
        world, loop_verts, loop_start, loop_total = mesh_world(obj)
        faces = np.arange(len(loop_start), dtype=np.int32)
        line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, faces)
        tangents, normals, binormals = rotation_minimizing_frames(line, np.asarray(seam, dtype=np.float64) / np.linalg.norm(seam))
        scale = density / texture_size
        uv = np.zeros((len(loop_verts), 2), dtype=np.float64)
        vert_arc = np.zeros(len(world), dtype=np.float64)
        vert_radius = np.zeros(len(world), dtype=np.float64)
        seen = np.zeros(len(world), dtype=bool)
        for vert_index in range(len(world)):
            arc, _closest, _tangent, radius = scalar_closest(world[vert_index], line)
            vert_arc[vert_index] = arc
            vert_radius[vert_index] = radius
            seen[vert_index] = True
        station = station_radii(vert_arc, vert_radius, line)
        for face_index in faces:
            start = int(loop_start[int(face_index)])
            count = int(loop_total[int(face_index)])
            angles = []
            arcs = []
            radii = []
            for offset in range(count):
                vert_index = int(loop_verts[start + offset])
                point = world[vert_index]
                arc = float(vert_arc[vert_index])
                normal, binormal = scalar_frame(line, normals, binormals, tangents, arc)
                _arc, closest, _tangent, _radius = scalar_closest(point, line)
                radial = point - closest
                angles.append(math.atan2(float(np.dot(radial, binormal)), float(np.dot(radial, normal))))
                arcs.append(arc)
                radii.append(float(station[vert_index]))
            ordered = sorted(angles)
            mid = ordered[len(ordered) // 2]
            fixed = []
            for angle in angles:
                while angle - mid > math.pi:
                    angle -= 2.0 * math.pi
                while mid - angle > math.pi:
                    angle += 2.0 * math.pi
                fixed.append(angle)
            for offset, angle, arc, radius in zip(range(count), fixed, arcs, radii):
                uv[start + offset, 0] = angle * radius * scale
                uv[start + offset, 1] = arc * scale
        return uv

    # Local radius keeps a strong taper near the density target.
    taper = tapered_tube("Taper", 0.030, 0.009, math.pi * 0.75)
    unwrap_tube_object(taper, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    from blinder.uv_metric import _uv_array
    written = _uv_array(taper.data.uv_layers.active, len(taper.data.loops))
    reference = reference_tube_uv(taper, [0.0, 1.0, 0.0], TARGET, TEXTURE)
    uv_delta = float(np.max(np.abs(written - reference)))
    assert uv_delta < 1e-6, uv_delta
    taper_qa = uv_qa_object(
        taper,
        output_path="/tmp/uv_taper_qa.png",
        cell_px=32,
        samples=1,
        texture_size=TEXTURE,
    )
    taper_density = taper_qa["regions"][0]["density"]
    assert taper_density["p15"] > TARGET * 0.88, taper_density
    assert taper_density["p85"] < TARGET * 1.15, taper_density

    cube_mesh = blinder.data.meshes.new("Cube")
    cube_bm = bmesh.new()
    bmesh.ops.create_cube(cube_bm, size=1.0)
    cube_bm.to_mesh(cube_mesh)
    cube_bm.free()
    cube = blinder.data.objects.new("Cube", cube_mesh)
    blinder.context.scene.collection.objects.link(cube)
    try:
        unwrap_tube_object(cube)
    except ValueError as exc:
        assert "not tube-like" in str(exc), exc
    else:
        raise AssertionError("cube unwrap should fail")

    bm = bmesh.new()
    lathe(bm, [
        (0.055, 0.00),
        (0.078, 0.02),
        (0.090, 0.05),
        (0.086, 0.09),
        (0.070, 0.12),
        (0.048, 0.145),
        (0.040, 0.155),
    ], 16, AXIS)

    # Spout: strong bend and strong taper.
    centers = []
    radii = []
    for index in range(14):
        t = index / 13.0
        angle = t * math.pi * 0.72
        centers.append(AXIS + np.array((
            0.0,
            0.055 + 0.085 * math.sin(angle),
            0.07 + 0.10 * t + 0.02 * (1.0 - math.cos(angle)),
        )))
        radii.append(0.026 * (1.0 - t) + 0.008 * t)
    rmf_tube(bm, centers, radii, 10)

    # Handle: strong bend, nearly constant radius, so it is not the spout.
    centers = []
    radii = []
    for index in range(16):
        t = index / 15.0
        angle = -0.35 + t * math.pi * 1.2
        centers.append(AXIS + np.array((
            0.0,
            -0.055 - 0.062 * math.cos(angle),
            0.075 + 0.062 * math.sin(angle),
        )))
        radii.append(0.014)
    rmf_tube(bm, centers, radii, 10)

    lathe(bm, [
        (0.042, 0.168),
        (0.046, 0.176),
        (0.030, 0.188),
        (0.012, 0.196),
        (0.010, 0.210),
        (0.016, 0.218),
        (0.000, 0.226),
    ], 16, AXIS)
    teapot = add_mesh("Teapot", bm)

    started = time.perf_counter()
    axis, regions = detect_regions(teapot)
    assert abs(float(axis["origin"][0]) - AXIS[0]) < 1e-4, axis
    assert abs(float(axis["origin"][1]) - AXIS[1]) < 1e-4, axis
    assert abs(float(axis["direction"][2])) > 0.99, axis
    labels = [region["label"] for region in regions]
    assert labels.count("body") == 1, labels
    assert labels.count("lid") == 1, labels
    assert labels.count("spout") == 1, labels
    assert labels.count("handle") == 1, labels

    report = unwrap_region_object(teapot, density=TARGET, texture_size=TEXTURE)
    assert report["labels"] == labels or set(report["labels"]) == set(labels), report["labels"]
    override = unwrap_region_object(
        teapot,
        regions=[{"name": region["label"], "label": region["label"], "faces": region["faces"], "projection": region["projection"]} for region in regions],
        density=TARGET,
        texture_size=TEXTURE,
    )
    assert override["region_source"] == "caller", override["region_source"]

    sheet = "/tmp/uv_teapot_region_qa.png"
    qa = uv_qa_object(
        teapot,
        regions=[{"name": region["label"], "label": region["label"], "faces": region["faces"]} for region in regions],
        output_path=sheet,
        cell_px=48,
        samples=1,
        texture_size=TEXTURE,
    )
    elapsed = time.perf_counter() - started
    assert qa["sheet_ok"] is True, qa
    assert os.path.isfile(qa["sheet"]) and os.path.getsize(qa["sheet"]) > 0, qa["sheet"]
    assert qa["views"] == ["hero", "front", "back", "top", "low_three_quarter", "side"], qa["views"]
    assert qa["materials_unchanged"] is True
    assert qa["render_settings_unchanged"] is True
    assert elapsed < 20.0, elapsed

    by_label = {item["label"]: item for item in qa["regions"]}
    # Constant-radius tube unwrap spreads density on a taper. These bounds are
    # tighter than a constant-radius spout of about 0.71 to 1.21 of target and
    # a handle of about 1.03 to 1.42 of target.
    for label in ("spout", "handle"):
        density = by_label[label]["density"]
        assert density["p15"] > TARGET * 0.88, (label, density)
        assert density["p85"] < TARGET * 1.15, (label, density)
        assert density["p85"] / density["p15"] < 1.28, (label, density)
        assert by_label[label]["pinched_faces"] == 0, by_label[label]
        assert by_label[label]["stretch"]["max_over_median"] < 1.8, by_label[label]["stretch"]
        assert by_label[label]["angle_distortion_deg"]["p95"] < 30.0, by_label[label]["angle_distortion_deg"]

    for label in ("body", "lid"):
        item = by_label[label]
        assert item["pinched_faces"] == 0, item
        assert item["density"]["p15"] > TARGET * 0.90, item["density"]
        assert item["density"]["p85"] < TARGET * 1.12, item["density"]
        assert item["angle_distortion_deg"]["p95"] < 15.0, item["angle_distortion_deg"]
        assert item["stretch"]["max_over_median"] < 1.25, item["stretch"]

    # Dense tube: the previous per-corner Python walk took about 35 minutes
    # on 100000 faces. The vectorized unwrap has to finish well under this limit.
    dense_bm = bmesh.new()
    dense_centers = []
    dense_radii = []
    for index in range(401):
        t = index / 400.0
        angle = t * 0.6
        dense_centers.append(np.array((
            0.08 * math.sin(angle),
            0.08 * (1.0 - math.cos(angle)),
            0.40 * t,
        )))
        dense_radii.append(0.02)
    rmf_tube(dense_bm, dense_centers, dense_radii, 250)
    dense = add_mesh("DenseTube", dense_bm)
    dense_faces = len(dense.data.polygons)
    assert dense_faces >= 100000, dense_faces
    dense_started = time.perf_counter()
    dense_report = unwrap_tube_object(dense, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    dense_elapsed = time.perf_counter() - dense_started
    assert dense_report["faces_unwrapped"] == dense_faces, dense_report["faces_unwrapped"]
    assert dense_elapsed < 90.0, dense_elapsed
    dense_uv = _uv_array(dense.data.uv_layers.active, len(dense.data.loops))
    assert np.all(np.isfinite(dense_uv)), "dense tube UVs must be finite"

    def tube_centers(count, bend, length):
        centers = []
        for index in range(count):
            t = index / (count - 1)
            angle = t * bend
            centers.append(np.array((
                0.07 * math.sin(angle),
                0.07 * (1.0 - math.cos(angle)),
                length * t,
            )))
        return centers

    def add_shell(bm, centers, radius, sides, flip=False):
        rings_local = []
        # Reuse the tube builder's frames by calling rmf_tube on a scratch mesh is heavier.
        # Build rings with the same rotation-minimizing frames as rmf_tube.
        tangents = []
        for index in range(len(centers)):
            if index == 0:
                tangent = centers[1] - centers[0]
            elif index == len(centers) - 1:
                tangent = centers[-1] - centers[-2]
            else:
                tangent = centers[index + 1] - centers[index - 1]
            tangents.append(tangent / np.linalg.norm(tangent))
        normal = np.array((1.0, 0.0, 0.0))
        normal = normal - tangents[0] * np.dot(normal, tangents[0])
        normal = normal / np.linalg.norm(normal)
        normals = [normal]
        for index in range(len(centers) - 1):
            cross = np.cross(tangents[index], tangents[index + 1])
            sine = np.linalg.norm(cross)
            cosine = float(np.clip(np.dot(tangents[index], tangents[index + 1]), -1.0, 1.0))
            if sine < 1e-10:
                nxt = normals[-1].copy()
            else:
                axis_v = cross / sine
                ang = math.atan2(sine, cosine)
                nxt = (
                    normals[-1] * math.cos(ang)
                    + np.cross(axis_v, normals[-1]) * math.sin(ang)
                    + axis_v * np.dot(axis_v, normals[-1]) * (1.0 - math.cos(ang))
                )
            nxt = nxt - np.dot(nxt, tangents[index + 1]) * tangents[index + 1]
            normals.append(nxt / np.linalg.norm(nxt))
        for index, center in enumerate(centers):
            tangent = tangents[index]
            normal = normals[index]
            binormal = np.cross(tangent, normal)
            ring = []
            for k in range(sides):
                angle = 2.0 * math.pi * k / sides
                point = center + radius * (math.cos(angle) * normal + math.sin(angle) * binormal)
                ring.append(bm.verts.new(point.tolist()))
            rings_local.append(ring)
        bm.verts.ensure_lookup_table()
        for index in range(len(rings_local) - 1):
            for k in range(sides):
                k2 = (k + 1) % sides
                if flip:
                    bm.faces.new((rings_local[index][k], rings_local[index + 1][k], rings_local[index + 1][k2], rings_local[index][k2]))
                else:
                    bm.faces.new((rings_local[index][k], rings_local[index][k2], rings_local[index + 1][k2], rings_local[index + 1][k]))
        return rings_local

    from blinder.uv_tube import extract_centerline, mesh_world

    # Disconnected nested shells: outer and inner each have two boundary loops.
    centers = tube_centers(14, 1.05, 0.20)
    bm = bmesh.new()
    add_shell(bm, centers, 0.020, 12)
    add_shell(bm, centers, 0.012, 12, flip=True)
    nested = add_mesh("NestedLoose", bm)
    world, loop_verts, loop_start, loop_total = mesh_world(nested)
    line, info = extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start)))
    assert info["shells"] == 2, info
    assert info["turnaround_cut"] is False, info
    nested_report = unwrap_tube_object(nested, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    nested_uv = _uv_array(nested.data.uv_layers.active, len(nested.data.loops))
    assert np.all(np.isfinite(nested_uv)), "inner shell UVs must be finite"
    assert nested_report["faces_unwrapped"] == len(nested.data.polygons)
    # Inner faces are the second half. Their V span should follow the outer centerline.
    half = len(nested.data.polygons) // 2
    outer_loops = nested.data.polygons[0].loop_start
    # Compare V span of the first shell and the second shell.
    spans = []
    for start_face, end_face in ((0, half), (half, len(nested.data.polygons))):
        loops = []
        for face_index in range(start_face, end_face):
            poly = nested.data.polygons[face_index]
            loops.extend(range(poly.loop_start, poly.loop_start + poly.loop_total))
        spans.append(float(nested_uv[loops, 1].max() - nested_uv[loops, 1].min()))
    assert spans[1] > spans[0] * 0.85, spans

    # Joined hollow tube: inner and outer walls share end faces, so the boundary is closed.
    bm = bmesh.new()
    outer_rings = add_shell(bm, centers, 0.020, 12)
    inner_rings = add_shell(bm, centers, 0.012, 12, flip=True)
    for end in (0, -1):
        for k in range(12):
            k2 = (k + 1) % 12
            bm.faces.new((outer_rings[end][k], outer_rings[end][k2], inner_rings[end][k2], inner_rings[end][k]))
    joined = add_mesh("NestedJoined", bm)
    world, loop_verts, loop_start, loop_total = mesh_world(joined)
    line, info = extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start)))
    assert info["shells"] == 2, info
    # The extracted line should stay near the shared tube centers, not drift onto a wall.
    center_arr = np.asarray(centers)
    drift = []
    for sample in line:
        drift.append(float(np.min(np.linalg.norm(center_arr - sample, axis=1))))
    assert max(drift) < 0.006, max(drift)
    joined_uv_report = unwrap_tube_object(joined, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    joined_uv = _uv_array(joined.data.uv_layers.active, len(joined.data.loops))
    assert np.all(np.isfinite(joined_uv)), "joined inner shell UVs must be finite"
    assert joined_uv_report["centerline_info"]["shells"] == 2

    # Folded lip: rings run past the tip and back down the inside.
    bm = bmesh.new()
    lip_centers = tube_centers(12, 0.7, 0.18)
    lip_rings = add_shell(bm, lip_centers, 0.018, 10)
    prev = lip_rings[-1]
    for step in range(1, 6):
        center = lip_centers[-1 - step]
        ring = []
        for k in range(10):
            angle = 2.0 * math.pi * k / 10
            # Same frame family as the outer tip, smaller radius, walking back.
            radial = lip_rings[-1 - step][k].co
            direction = np.array(radial) - lip_centers[-1 - step]
            direction = direction / np.linalg.norm(direction)
            ring.append(bm.verts.new((center + 0.011 * direction).tolist()))
        bm.verts.ensure_lookup_table()
        for k in range(10):
            k2 = (k + 1) % 10
            bm.faces.new((prev[k], prev[k2], ring[k2], ring[k]))
        prev = ring
    folded = add_mesh("FoldedLip", bm)
    world, loop_verts, loop_start, loop_total = mesh_world(folded)
    line, info = extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start)))
    assert info["turnaround_cut"] is True, info
    assert len(line) <= 13, len(line)
    folded_report = unwrap_tube_object(folded, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    folded_uv = _uv_array(folded.data.uv_layers.active, len(folded.data.loops))
    assert np.all(np.isfinite(folded_uv)), "folded lip UVs must be finite"
    assert folded_report["centerline_info"]["turnaround_cut"] is True

    # A connected T junction has three open ends and must be rejected.
    bm = bmesh.new()
    sides = 8
    def ring_at(center, tangent, radius):
        tangent = np.asarray(tangent, dtype=np.float64)
        tangent = tangent / np.linalg.norm(tangent)
        helper = np.array((1.0, 0.0, 0.0)) if abs(tangent[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
        normal = np.cross(tangent, helper)
        normal = normal / np.linalg.norm(normal)
        binormal = np.cross(tangent, normal)
        ring = []
        for k in range(sides):
            angle = 2.0 * math.pi * k / sides
            point = np.asarray(center, dtype=np.float64) + radius * (math.cos(angle) * normal + math.sin(angle) * binormal)
            ring.append(bm.verts.new(point.tolist()))
        return ring
    trunk = [ring_at((0.0, 0.0, 0.02 * index), (0.0, 0.0, 1.0), 0.015) for index in range(8)]
    branch = [ring_at((0.02 + 0.02 * index, 0.0, 0.08), (1.0, 0.0, 0.0), 0.010) for index in range(6)]
    bm.verts.ensure_lookup_table()
    for rings in (trunk, branch):
        for index in range(len(rings) - 1):
            for k in range(sides):
                k2 = (k + 1) % sides
                bm.faces.new((rings[index][k], rings[index][k2], rings[index + 1][k2], rings[index + 1][k]))
    for k in range(sides):
        k2 = (k + 1) % sides
        bm.faces.new((trunk[4][k], trunk[4][k2], branch[0][k2], branch[0][k]))
    junction = add_mesh("Junction", bm)
    try:
        unwrap_tube_object(junction, seam=[0.0, 1.0, 0.0])
    except ValueError as exc:
        assert "branch or junction" in str(exc), exc
    else:
        raise AssertionError("T junction should be rejected")

    # Double-walled bent handle with a body patch at each join, plus a separate lid.
    # A straight PCA taper check calls this constant-radius handle a spout.
    bm = bmesh.new()
    lathe(bm, [
        (0.055, 0.00),
        (0.078, 0.02),
        (0.090, 0.05),
        (0.086, 0.09),
        (0.070, 0.12),
        (0.048, 0.145),
        (0.040, 0.155),
    ], 16, AXIS)
    centers = []
    radii = []
    for index in range(14):
        t = index / 13.0
        angle = t * math.pi * 0.72
        centers.append(AXIS + np.array((
            0.0,
            0.055 + 0.085 * math.sin(angle),
            0.07 + 0.10 * t + 0.02 * (1.0 - math.cos(angle)),
        )))
        radii.append(0.026 * (1.0 - t) + 0.008 * t)
    rmf_tube(bm, centers, radii, 10)
    handle_centers = []
    for index in range(20):
        t = index / 19.0
        z = 0.045 + 0.070 * t
        # Both ends sit on the body. The outward bulge keeps the PCA chord check wrong.
        body_r = 0.086 + 0.012 * math.sin(math.pi * min(z / 0.09, 1.0))
        radial = body_r + 0.004 + 0.12 * math.sin(math.pi * t)
        handle_centers.append(AXIS + np.array((0.0, -radial, z)))
    outer_rings = add_shell(bm, handle_centers, 0.016, 12)
    inner_rings = add_shell(bm, handle_centers, 0.010, 12, flip=True)
    for end in (0, -1):
        for k in range(12):
            k2 = (k + 1) % 12
            bm.faces.new((outer_rings[end][k], outer_rings[end][k2], inner_rings[end][k2], inner_rings[end][k]))
    for ring in (outer_rings[0], outer_rings[-1]):
        a, b = ring[0], ring[1]
        mid = 0.5 * (np.array(a.co) + np.array(b.co))
        inward = AXIS - mid
        inward[2] = 0.0
        inward = inward / max(float(np.linalg.norm(inward)), 1e-8) * 0.012
        c = bm.verts.new((np.array(b.co) + inward).tolist())
        d = bm.verts.new((np.array(a.co) + inward).tolist())
        bm.faces.new((a, b, c, d))
    lathe(bm, [
        (0.042, 0.168),
        (0.046, 0.176),
        (0.030, 0.188),
        (0.012, 0.196),
        (0.000, 0.210),
    ], 16, AXIS)
    nested_pot = add_mesh("NestedHandlePot", bm)
    from blinder.uv_region import _looks_tapered, _face_centroids, _components
    world, loop_verts, loop_start, loop_total = mesh_world(nested_pot)
    handle_component = max(_components(loop_verts, loop_start, loop_total, len(loop_start)), key=len)
    handle_cents = _face_centroids(world, loop_verts, loop_start, loop_total, handle_component)
    assert _looks_tapered(handle_cents), "the bent double wall must still fool the straight PCA taper check"
    _axis, nested_regions = detect_regions(nested_pot)
    nested_labels = [region["label"] for region in nested_regions]
    assert nested_labels.count("handle") == 1, nested_labels
    assert nested_labels.count("spout") == 1, nested_labels
    assert nested_labels.count("lid") == 1, nested_labels
    assert nested_labels.count("body") == 1, nested_labels
    handle_faces = next(region["faces"] for region in nested_regions if region["label"] == "handle")
    assert len(handle_faces) > 400, len(handle_faces)

    # Connected belly: body faces wider than 1.12 times the median radius stay body.
    bm = bmesh.new()
    sides = 28
    body_rings = []
    body_profile = []
    for index in range(14):
        z = 0.14 * index / 13.0
        radius = 0.05 + 0.045 * math.sin(math.pi * index / 13.0)
        body_profile.append((radius, z))
        ring = []
        for k in range(sides):
            angle = 2.0 * math.pi * k / sides
            ring.append(bm.verts.new((
                AXIS[0] + radius * math.cos(angle),
                AXIS[1] + radius * math.sin(angle),
                z,
            )))
        body_rings.append(ring)
    bm.verts.ensure_lookup_table()
    body_face_count = 0
    for index in range(len(body_rings) - 1):
        for k in range(sides):
            k2 = (k + 1) % sides
            bm.faces.new((body_rings[index][k], body_rings[index][k2], body_rings[index + 1][k2], body_rings[index + 1][k]))
            body_face_count += 1
    spout_centers = []
    spout_radii = []
    for index in range(10):
        t = index / 9.0
        spout_centers.append(AXIS + np.array((0.0, 0.07 + 0.07 * t, 0.08 + 0.05 * t)))
        spout_radii.append(0.018 * (1.0 - t) + 0.007 * t)
    rmf_tube(bm, spout_centers, spout_radii, 8)
    handle_line = []
    for index in range(12):
        t = index / 11.0
        angle = -0.3 + t * math.pi * 1.2
        handle_line.append(AXIS + np.array((
            0.0,
            -0.055 - 0.07 * math.cos(angle),
            0.07 + 0.055 * math.sin(angle),
        )))
    rmf_tube(bm, handle_line, [0.012] * len(handle_line), 8)
    body_verts = [vert for ring in body_rings for vert in ring]
    bm.verts.ensure_lookup_table()
    body_set = set(body_verts)
    # Weld tube vertices that already sit on the body so the belly and the tubes share edges.
    for vert in list(bm.verts):
        if vert in body_set:
            continue
        nearest = min(body_verts, key=lambda body: (body.co - vert.co).length)
        if (nearest.co - vert.co).length < 0.02:
            bmesh.ops.weld_verts(bm, targetmap={vert: nearest})
    connected = add_mesh("ConnectedBelly", bm)
    world, loop_verts, loop_start, loop_total = mesh_world(connected)
    from blinder.uv_region import _components
    assert len(_components(loop_verts, loop_start, loop_total, len(loop_start))) == 1
    _axis, connected_regions = detect_regions(connected)
    connected_labels = [region["label"] for region in connected_regions]
    assert "handle" in connected_labels and "spout" in connected_labels, connected_labels
    body_region = next(region["faces"] for region in connected_regions if region["label"] == "body")
    # Most of the original belly faces must stay in the body, not ride along with a tube.
    cents = []
    for face_index in body_region:
        poly = connected.data.polygons[face_index]
        pts = [connected.data.vertices[connected.data.loops[loop].vertex_index].co for loop in range(poly.loop_start, poly.loop_start + poly.loop_total)]
        center = np.mean(np.asarray(pts), axis=0)
        cents.append(center)
    body_like = 0
    for center in cents:
        radial = math.hypot(center[0] - AXIS[0], center[1] - AXIS[1])
        if radial < 0.11 and 0.0 <= center[2] <= 0.14:
            body_like += 1
    assert body_like > body_face_count * 0.75, (body_like, body_face_count, connected_labels)

    # Pattern repeat is off by default. When set, U spans one whole repeat count
    # at every ring, including on a taper, and a non-positive size is rejected.
    plain = tapered_tube("PlainRepeat", 0.030, 0.012, 0.4)
    plain_report = unwrap_tube_object(plain, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    plain_uv = _uv_array(plain.data.uv_layers.active, len(plain.data.loops)).copy()
    assert "pattern_repeats" not in plain_report
    again = tapered_tube("PlainRepeatAgain", 0.030, 0.012, 0.4)
    unwrap_tube_object(again, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    again_uv = _uv_array(again.data.uv_layers.active, len(again.data.loops))
    assert np.max(np.abs(plain_uv - again_uv)) < 1e-6
    repeat = 0.02
    patterned = tapered_tube("PatternRepeat", 0.030, 0.012, 0.4)
    pattern_report = unwrap_tube_object(
        patterned, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0], pattern_repeat=repeat
    )
    expected = max(1, int(round(2.0 * math.pi * pattern_report["radius_median"] / repeat)))
    assert pattern_report["pattern_repeats"] == expected, pattern_report
    assert pattern_report["density_spread"]["max_over_min"] > 1.2, pattern_report["density_spread"]
    pattern_uv = _uv_array(patterned.data.uv_layers.active, len(patterned.data.loops))
    from blinder.uv_tube import extract_centerline, mesh_world, rotation_minimizing_frames, _closest_on_polyline_many, _frames_at_many
    world, loop_verts, loop_start, loop_total = mesh_world(patterned)
    line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start)))
    tangents, normals, binormals = rotation_minimizing_frames(line, np.array((0.0, 1.0, 0.0)))
    # Group corners by arc station. Each ring's unwrapped U must span the repeat count.
    arcs, closest, _tangent, _radius = _closest_on_polyline_many(world[loop_verts], line)
    _t, normal, binormal = _frames_at_many(line, normals, binormals, tangents, arcs)
    radial = world[loop_verts] - closest
    angles = np.arctan2(np.sum(radial * binormal, axis=1), np.sum(radial * normal, axis=1))
    # Each face advances U by the repeat count times the angle step.
    for face_index in range(len(loop_start)):
        start = int(loop_start[face_index])
        count = int(loop_total[face_index])
        face_angles = [float(angles[start + offset]) for offset in range(count)]
        mid = sorted(face_angles)[len(face_angles) // 2]
        fixed = []
        for angle in face_angles:
            while angle - mid > math.pi:
                angle -= 2.0 * math.pi
            while mid - angle > math.pi:
                angle += 2.0 * math.pi
            fixed.append(angle)
        for offset in range(count):
            nxt = (offset + 1) % count
            delta_u = float(pattern_uv[start + nxt, 0] - pattern_uv[start + offset, 0])
            delta_a = fixed[nxt] - fixed[offset]
            assert abs(delta_u - expected * delta_a / (2.0 * math.pi)) < 1e-4, (face_index, delta_u, delta_a)
    # Walking once around each ring covers exactly the repeat count.
    stations = np.round(arcs, 5)
    checked = 0
    for station in np.unique(stations):
        pick = np.flatnonzero(stations == station)
        by_vert = {}
        for loop_index in pick:
            by_vert.setdefault(int(loop_verts[loop_index]), int(loop_index))
        if len(by_vert) < 6:
            continue
        ring_loops = list(by_vert.values())
        order = np.argsort(angles[ring_loops])
        ring_loops = [ring_loops[index] for index in order]
        span = 0.0
        for index in range(len(ring_loops)):
            current = ring_loops[index]
            nxt = ring_loops[(index + 1) % len(ring_loops)]
            step_u = float(pattern_uv[nxt, 0] - pattern_uv[current, 0])
            while step_u <= 1e-8:
                step_u += expected
            while step_u > expected + 1e-8:
                step_u -= expected
            span += step_u
        assert abs(span - expected) < 1e-3, (station, span, expected)
        checked += 1
    assert checked >= 8, checked
    for bad in (0.0, -0.02):
        try:
            unwrap_tube_object(patterned, pattern_repeat=bad)
        except ValueError as exc:
            assert "pattern_repeat" in str(exc), exc
        else:
            raise AssertionError("non-positive pattern_repeat should be rejected")

    def reverse_mesh(name, source):
        coords = [tuple(vert.co) for vert in source.data.vertices]
        faces = [tuple(poly.vertices) for poly in source.data.polygons]
        count = len(coords)
        mesh = blinder.data.meshes.new(name)
        mesh.from_pydata(
            list(reversed(coords)),
            [],
            [tuple(count - 1 - index for index in reversed(face)) for face in faces],
        )
        mesh.update()
        obj = blinder.data.objects.new(name, mesh)
        blinder.context.scene.collection.objects.link(obj)
        return obj

    def collapsed_count(obj, faces):
        uv = _uv_array(obj.data.uv_layers.active, len(obj.data.loops))
        collapsed = 0
        for face_index in faces:
            poly = obj.data.polygons[int(face_index)]
            pts = uv[poly.loop_start:poly.loop_start + poly.loop_total]
            area = 0.5 * abs(float(np.dot(pts[:, 0], np.roll(pts[:, 1], -1)) - np.dot(pts[:, 1], np.roll(pts[:, 0], -1))))
            if area < 1e-12:
                collapsed += 1
        return collapsed

    def qa_region(obj, label):
        faces = list(range(len(obj.data.polygons)))
        qa = uv_qa_object(
            obj,
            regions=[{"name": label, "label": label, "faces": faces}],
            output_path=f"/tmp/{label}_qa.png",
            cell_px=24,
            samples=1,
            texture_size=TEXTURE,
        )
        item = qa["regions"][0]
        return item["pinched_faces"], collapsed_count(obj, faces), item

    # Folded lip, both walk starts. Reversing vertex order makes the walk start
    # at the inner lip. The kept line is the long outer run in both orders.
    folded_rev = reverse_mesh("FoldedLipRev", folded)
    for fold_obj in (folded, folded_rev):
        world, loop_verts, loop_start, loop_total = mesh_world(fold_obj)
        line, info = extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start)))
        span = float(np.sum(np.linalg.norm(np.diff(line, axis=0), axis=1)))
        assert info["turnaround_cut"] is True, (fold_obj.name, info)
        assert len(line) <= 13, (fold_obj.name, len(line))
        assert span < 0.22, (fold_obj.name, span)

    # Uneven double-shell bent handle, and the folded spout after the cut.
    # Pinched and collapsed counts come from blinder_uv_qa, not density alone.
    bm = bmesh.new()
    uneven_centers = []
    for index in range(22):
        t = index / 21.0
        angle = -0.25 + t * math.pi * 1.15
        uneven_centers.append(np.array((
            0.0,
            -0.06 - 0.075 * math.cos(angle),
            0.05 + 0.065 * math.sin(angle),
        )))
    def uneven_shell(bm, centers, radius, sides, flip=False):
        rings = []
        for index, center in enumerate(centers):
            if index == 0:
                tangent = centers[1] - centers[0]
            elif index == len(centers) - 1:
                tangent = centers[-1] - centers[-2]
            else:
                tangent = centers[index + 1] - centers[index - 1]
            tangent = tangent / np.linalg.norm(tangent)
            helper = np.array((1.0, 0.0, 0.0)) if abs(tangent[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
            normal = np.cross(tangent, helper)
            normal = normal / np.linalg.norm(normal)
            binormal = np.cross(tangent, normal)
            ring = []
            for k in range(sides):
                angle = 2.0 * math.pi * k / sides
                wobble = 1.0 + 0.16 * math.sin(3.0 * angle + 0.35 * index)
                point = center + radius * wobble * (math.cos(angle) * normal + 0.55 * math.sin(angle) * binormal)
                ring.append(bm.verts.new(point.tolist()))
            rings.append(ring)
        bm.verts.ensure_lookup_table()
        for index in range(len(rings) - 1):
            for k in range(sides):
                k2 = (k + 1) % sides
                if flip:
                    bm.faces.new((rings[index][k], rings[index + 1][k], rings[index + 1][k2], rings[index][k2]))
                else:
                    bm.faces.new((rings[index][k], rings[index][k2], rings[index + 1][k2], rings[index + 1][k]))
        return rings
    outer_rings = uneven_shell(bm, uneven_centers, 0.016, 16)
    inner_rings = uneven_shell(bm, uneven_centers, 0.009, 16, flip=True)
    for end in (0, -1):
        for k in range(16):
            k2 = (k + 1) % 16
            bm.faces.new((outer_rings[end][k], outer_rings[end][k2], inner_rings[end][k2], inner_rings[end][k]))
    uneven = add_mesh("UnevenHandle", bm)
    unwrap_tube_object(uneven, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    uneven_pinch, uneven_collapsed, uneven_qa = qa_region(uneven, "uneven_handle")
    assert uneven_pinch == 0, uneven_pinch
    assert uneven_collapsed == 0, uneven_collapsed
    assert uneven_qa["angle_distortion_deg"]["p95"] < 12.0, uneven_qa["angle_distortion_deg"]

    fold_qa_obj = reverse_mesh("FoldedLipQA", folded)
    unwrap_tube_object(fold_qa_obj, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    fold_pinch, fold_collapsed, fold_qa = qa_region(fold_qa_obj, "folded_spout")
    assert fold_pinch <= 2, fold_pinch
    assert fold_collapsed == 0, fold_collapsed
    assert fold_qa["angle_distortion_deg"]["p95"] < 30.0, fold_qa["angle_distortion_deg"]

    # A small tube on a much larger mixed mesh. Density must cover only the
    # unwrapped faces, and the unwrap must not spend its time on the rest.
    bm = bmesh.new()
    grid_n = 180
    grid = []
    for i in range(grid_n):
        row = []
        for j in range(grid_n):
            row.append(bm.verts.new((2.0 + i * 0.01, j * 0.01, 0.0)))
        grid.append(row)
    bm.verts.ensure_lookup_table()
    for i in range(grid_n - 1):
        for j in range(grid_n - 1):
            if (i + j) % 5 == 0:
                bm.faces.new((grid[i][j], grid[i + 1][j], grid[i + 1][j + 1]))
                bm.faces.new((grid[i][j], grid[i + 1][j + 1], grid[i][j + 1]))
            else:
                bm.faces.new((grid[i][j], grid[i + 1][j], grid[i + 1][j + 1], grid[i][j + 1]))
    tube_centers_small = tube_centers(8, 0.4, 0.12)
    tube_rings = add_shell(bm, tube_centers_small, 0.02, 10)
    tube_faces = []
    # The tube faces are the ones created after the grid.
    grid_faces = (grid_n - 1) * (grid_n - 1) + sum(1 for i in range(grid_n - 1) for j in range(grid_n - 1) if (i + j) % 5 == 0)
    for index in range(len(tube_rings) - 1):
        for k in range(10):
            tube_faces.append(grid_faces + index * 10 + k)
    mixed = add_mesh("TubeInMixed", bm)
    from blinder.uv_metric import unwrap_metric_object, measure_metric_density
    unwrap_metric_object(mixed, TARGET, texture_size=TEXTURE)
    whole = measure_metric_density(mixed, texture_size=TEXTURE)
    assert whole["faces"] == len(mixed.data.polygons), whole
    mixed_started = time.perf_counter()
    mixed_report = unwrap_tube_object(
        mixed, faces=tube_faces, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0]
    )
    mixed_elapsed = time.perf_counter() - mixed_started
    assert mixed_report["faces_unwrapped"] == len(tube_faces), mixed_report["faces_unwrapped"]
    assert mixed_report["density"]["faces"] == len(tube_faces), mixed_report["density"]
    assert mixed_elapsed < 8.0, mixed_elapsed
    assert len(mixed.data.polygons) > len(tube_faces) * 20
    subset = measure_metric_density(mixed, texture_size=TEXTURE, faces=tube_faces)
    assert subset["faces"] == len(tube_faces), subset

    # Lone lid with a knob. It must stay one non-tube region and unwrap without raising.
    bm = bmesh.new()
    lathe(bm, [
        (0.050, 0.000),
        (0.052, 0.008),
        (0.040, 0.016),
        (0.018, 0.028),
        (0.016, 0.040),
        (0.008, 0.048),
        (0.000, 0.052),
    ], 24, np.array((0.0, 0.0, 0.0)))
    lone_lid = add_mesh("LoneLid", bm)
    _axis, lid_regions = detect_regions(lone_lid)
    lid_labels = [region["label"] for region in lid_regions]
    assert lid_labels == ["lid"], lid_labels
    assert lid_regions[0]["projection"] != "tube", lid_regions[0]
    lid_report = unwrap_region_object(lone_lid, density=TARGET, texture_size=TEXTURE)
    assert lid_report["labels"] == ["lid"], lid_report["labels"]

    # pattern_repeat V is arc length over the repeat. With the option off, V stays metric.
    plain_v = tapered_tube("PlainV", 0.030, 0.012, 0.4)
    unwrap_tube_object(plain_v, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
    plain_uv = _uv_array(plain_v.data.uv_layers.active, len(plain_v.data.loops))
    world, loop_verts, loop_start, loop_total = mesh_world(plain_v)
    line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start)))
    arcs, _closest, _tangent, _radius = _closest_on_polyline_many(world[loop_verts], line)
    scale = TARGET / TEXTURE
    assert np.max(np.abs(plain_uv[:, 1] - arcs * scale)) < 1e-5, float(np.max(np.abs(plain_uv[:, 1] - arcs * scale)))
    patterned_v = tapered_tube("PatternV", 0.030, 0.012, 0.4)
    unwrap_tube_object(
        patterned_v, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0], pattern_repeat=repeat
    )
    pattern_uv = _uv_array(patterned_v.data.uv_layers.active, len(patterned_v.data.loops))
    world, loop_verts, loop_start, loop_total = mesh_world(patterned_v)
    line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start)))
    arcs, _closest, _tangent, _radius = _closest_on_polyline_many(world[loop_verts], line)
    assert np.max(np.abs(pattern_uv[:, 1] - arcs / repeat)) < 1e-5, float(np.max(np.abs(pattern_uv[:, 1] - arcs / repeat)))
    assert float(np.min(pattern_uv[:, 0])) < 0.0 < float(np.max(pattern_uv[:, 0]))

    def shared_seam_gaps(obj, pattern):
        uv = _uv_array(obj.data.uv_layers.active, len(obj.data.loops))
        world, loop_verts, loop_start, loop_total = mesh_world(obj)
        edge_loops = {}
        for face_index in range(len(loop_start)):
            start = int(loop_start[face_index])
            count = int(loop_total[face_index])
            for offset in range(count):
                loop_a = start + offset
                loop_b = start + ((offset + 1) % count)
                vert_a = int(loop_verts[loop_a])
                vert_b = int(loop_verts[loop_b])
                key = (vert_a, vert_b) if vert_a < vert_b else (vert_b, vert_a)
                edge_loops.setdefault(key, []).append((loop_a, loop_b, vert_a, vert_b))
        v_bad = 0
        u_bad = 0
        shared = 0
        for items in edge_loops.values():
            if len(items) < 2:
                continue
            shared += 1
            left, right = items[0], items[1]
            for vert in (left[2], left[3]):
                def sample(item, vert):
                    loop_a, loop_b, vert_a, vert_b = item
                    return uv[loop_a if vert_a == vert else loop_b]
                left_uv = sample(left, vert)
                right_uv = sample(right, vert)
                if abs(float(left_uv[1] - right_uv[1])) > 1e-5:
                    v_bad += 1
                if pattern:
                    delta = abs(float(left_uv[0] - right_uv[0]))
                    if delta > 1e-4 and abs(delta - round(delta)) > 1e-3:
                        u_bad += 1
        return shared, v_bad, u_bad

    # Pattern seams: V is one value per vertex, and a U jump is a whole repeat.
    # The double-shell handle with end rings failed this on 4d9f0fab, where
    # end faces rewrote V per face. The folded lip is checked the same way.
    for seam_obj in (folded, uneven):
        unwrap_tube_object(
            seam_obj, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0], pattern_repeat=repeat
        )
        shared, v_bad, u_bad = shared_seam_gaps(seam_obj, True)
        seam_pinch, seam_collapsed, _seam_qa = qa_region(seam_obj, seam_obj.name + "_pattern")
        assert shared >= 8, (seam_obj.name, shared)
        assert v_bad == 0, (seam_obj.name, v_bad)
        assert u_bad == 0, (seam_obj.name, u_bad)
        assert seam_collapsed == 0, (seam_obj.name, seam_collapsed)
        if seam_obj.name == "UnevenHandle":
            assert seam_pinch == 0, (seam_obj.name, seam_pinch)
        else:
            assert seam_pinch <= 2, (seam_obj.name, seam_pinch)

    # Closed tube with end caps. The cap meets the wall without a V jump, and
    # the wall stays uncollapsed. Cap pinch is allowed at the pole.
    bm = bmesh.new()
    cap_centers = tube_centers(12, 0.6, 0.18)
    cap_rings = add_shell(bm, cap_centers, 0.016, 12)
    for end, ring in ((0, cap_rings[0]), (-1, cap_rings[-1])):
        pole = bm.verts.new(cap_centers[end].tolist())
        for k in range(12):
            k2 = (k + 1) % 12
            if end == 0:
                bm.faces.new((pole, ring[k2], ring[k]))
            else:
                bm.faces.new((pole, ring[k], ring[k2]))
    capped = add_mesh("ClosedCaps", bm)
    unwrap_tube_object(
        capped, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0], pattern_repeat=repeat
    )
    shared, v_bad, u_bad = shared_seam_gaps(capped, True)
    assert shared >= 8, shared
    assert v_bad == 0, v_bad
    assert u_bad == 0, u_bad
    cap_faces = []
    wall_faces = []
    for poly in capped.data.polygons:
        if poly.loop_total == 3:
            cap_faces.append(poly.index)
        else:
            wall_faces.append(poly.index)
    assert cap_faces and wall_faces
    assert collapsed_count(capped, wall_faces) == 0, collapsed_count(capped, wall_faces)
    wall_qa = uv_qa_object(
        capped,
        regions=[{"name": "wall", "label": "wall", "faces": wall_faces}],
        output_path="/tmp/closed_caps_wall_qa.png",
        cell_px=24,
        samples=1,
        texture_size=TEXTURE,
    )
    assert wall_qa["regions"][0]["pinched_faces"] == 0, wall_qa["regions"][0]["pinched_faces"]

    # Closed double-wall handle with angled, uneven caps. The centerline must
    # match the same handle with the caps removed, and must not depend on order.
    from blinder.uv_tube import extract_centerline, mesh_world, _closest_on_polyline_many

    def capped_frame(points, index):
        if index == 0:
            tangent = points[1] - points[0]
        elif index == len(points) - 1:
            tangent = points[-1] - points[-2]
        else:
            tangent = points[index + 1] - points[index - 1]
        tangent = tangent / np.linalg.norm(tangent)
        helper = np.array((1.0, 0.0, 0.0)) if abs(float(tangent[0])) < 0.9 else np.array((0.0, 1.0, 0.0))
        normal = np.cross(tangent, helper)
        normal = normal / np.linalg.norm(normal)
        return tangent, normal, np.cross(tangent, normal)

    def add_capped_shell(bm, points, radius, sides, flip=False):
        rings_local = []
        for index, center in enumerate(points):
            _tangent, normal, binormal = capped_frame(points, index)
            ring = []
            for k in range(sides):
                angle = 2.0 * math.pi * k / sides
                wobble = 1.0 + 0.08 * math.sin(3.0 * angle + 0.2 * index)
                point = center + radius * wobble * (math.cos(angle) * normal + 0.7 * math.sin(angle) * binormal)
                ring.append(bm.verts.new(point.tolist()))
            rings_local.append(ring)
        bm.verts.ensure_lookup_table()
        for index in range(len(rings_local) - 1):
            for k in range(sides):
                k2 = (k + 1) % sides
                if flip:
                    bm.faces.new((rings_local[index][k], rings_local[index + 1][k], rings_local[index + 1][k2], rings_local[index][k2]))
                else:
                    bm.faces.new((rings_local[index][k], rings_local[index][k2], rings_local[index + 1][k2], rings_local[index + 1][k]))
        return rings_local

    def add_angled_cap(bm, outer, inner, points, end, tilt):
        tangent, normal, _binormal = capped_frame(points, end)
        sign = -1.0 if end == 0 else 1.0
        direction = tangent * sign + tilt * normal
        direction = direction / np.linalg.norm(direction)
        prev_o, prev_i = outer, inner
        sides = len(outer)
        for step, frac in enumerate((0.35, 0.7)):
            ring_o = []
            ring_i = []
            for k in range(sides):
                po = np.array(outer[k].co)
                pi = np.array(inner[k].co)
                mid = 0.5 * (po + pi)
                ring_o.append(bm.verts.new((po * (1.0 - frac) + mid * frac + direction * (0.004 + 0.002 * step)).tolist()))
                ring_i.append(bm.verts.new((pi * (1.0 - frac) + mid * frac + direction * (0.003 + 0.002 * step)).tolist()))
            bm.verts.ensure_lookup_table()
            for k in range(sides):
                k2 = (k + 1) % sides
                bm.faces.new((prev_o[k], prev_o[k2], ring_o[k2], ring_o[k]))
                bm.faces.new((prev_i[k], ring_i[k], ring_i[k2], prev_i[k2]))
            prev_o, prev_i = ring_o, ring_i
        for k in range(sides):
            k2 = (k + 1) % sides
            bm.faces.new((prev_o[k], prev_o[k2], prev_i[k2], prev_i[k]))

    def line_gap(left, right):
        _arc, closest, _tangent, _radius = _closest_on_polyline_many(left, right)
        forward = float(np.linalg.norm(left - closest, axis=1).max())
        _arc, closest, _tangent, _radius = _closest_on_polyline_many(right, left)
        backward = float(np.linalg.norm(right - closest, axis=1).max())
        return max(forward, backward)

    def shuffled_object(obj, name, seed):
        rng = np.random.default_rng(seed)
        src = obj.data
        verts = [tuple(vert.co) for vert in src.vertices]
        faces = [tuple(poly.vertices) for poly in src.polygons]
        order = rng.permutation(len(verts))
        inverse = np.empty(len(verts), dtype=np.int32)
        inverse[order] = np.arange(len(verts), dtype=np.int32)
        new_verts = [verts[int(index)] for index in order]
        face_order = rng.permutation(len(faces))
        new_faces = [tuple(int(inverse[vert]) for vert in faces[int(index)]) for index in face_order]
        mesh = blinder.data.meshes.new(name)
        mesh.from_pydata(new_verts, [], new_faces)
        mesh.update()
        shuffled = blinder.data.objects.new(name, mesh)
        blinder.context.scene.collection.objects.link(shuffled)
        return shuffled

    handle_points = []
    for index in range(16):
        t = index / 15.0
        angle = -0.2 + t * math.pi * 1.05
        handle_points.append(np.array((0.0, -0.05 - 0.07 * math.cos(angle), 0.04 + 0.06 * math.sin(angle))))
    bm = bmesh.new()
    outer_rings = add_capped_shell(bm, handle_points, 0.016, 16)
    inner_rings = add_capped_shell(bm, handle_points, 0.009, 16, flip=True)
    wall_face_count = len(bm.faces)
    add_angled_cap(bm, outer_rings[0], inner_rings[0], handle_points, 0, 0.55)
    add_angled_cap(bm, outer_rings[-1], inner_rings[-1], handle_points, -1, -0.35)
    capped_handle = add_mesh("CappedHandle", bm)
    wall_faces = list(range(wall_face_count))
    cap_faces = list(range(wall_face_count, len(capped_handle.data.polygons)))
    assert wall_faces and cap_faces
    world, loop_verts, loop_start, loop_total = mesh_world(capped_handle)
    capped_line, capped_info = extract_centerline(
        world, loop_verts, loop_start, loop_total, np.arange(len(loop_start), dtype=np.int32)
    )
    wall_line, wall_info = extract_centerline(
        world, loop_verts, loop_start, loop_total, np.arange(wall_face_count, dtype=np.int32)
    )
    assert capped_info["closed"] is True, capped_info
    assert wall_info["ends"] == 2, wall_info
    match = line_gap(capped_line, wall_line)
    assert match < 0.0005, match
    shuffled = shuffled_object(capped_handle, "CappedHandleShuffle", 7)
    world_s, lv_s, ls_s, lt_s = mesh_world(shuffled)
    shuffled_line, shuffled_info = extract_centerline(
        world_s, lv_s, ls_s, lt_s, np.arange(len(ls_s), dtype=np.int32)
    )
    shuffle_gap = line_gap(capped_line, shuffled_line)
    assert shuffle_gap < 0.0005, shuffle_gap
    assert shuffled_info["samples"] == capped_info["samples"], (capped_info, shuffled_info)

    for mode, pattern in (("default", None), ("pattern", repeat)):
        target = capped_handle
        kwargs = dict(density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0])
        if pattern is not None:
            kwargs["pattern_repeat"] = pattern
        unwrap_tube_object(target, **kwargs)
        wall_collapsed = collapsed_count(target, wall_faces)
        cap_collapsed = collapsed_count(target, cap_faces)
        assert wall_collapsed == 0, (mode, wall_collapsed)
        assert cap_collapsed == 0, (mode, cap_collapsed)
        wall_qa = uv_qa_object(
            target,
            regions=[{"name": "wall", "label": "wall", "faces": wall_faces}],
            output_path="/tmp/capped_handle_%s_wall_qa.png" % mode,
            cell_px=24,
            samples=1,
            texture_size=TEXTURE,
        )
        assert wall_qa["regions"][0]["pinched_faces"] == 0, (mode, wall_qa["regions"][0]["pinched_faces"])
        if pattern is not None:
            shared, v_bad, u_bad = shared_seam_gaps(target, True)
            assert shared >= 8, shared
            assert v_bad == 0, v_bad
            assert u_bad == 0, u_bad

    # Capped tubes that unwrapped before the closed-handle walk, and then
    # failed with "closed loop has no ends". Built here, not loaded from a file.
    def capped_tube_mesh(shape, topology, sides, bent_sign, caps):
        rings = 17
        radius = 0.025
        verts = []
        faces = []
        for ring in range(rings):
            t = ring / float(rings - 1)
            if shape == "cylinder":
                center = np.array((0.0, 0.0, 0.20 * t))
                axis_u = np.array((1.0, 0.0, 0.0))
                axis_v = np.array((0.0, 1.0, 0.0))
            else:
                angle = t * math.pi / 2.0
                center = np.array((0.16 * (1.0 - math.cos(angle)), 0.0, 0.16 * math.sin(angle)))
                axis_u = np.array((math.cos(angle), 0.0, bent_sign * math.sin(angle)))
                axis_v = np.array((0.0, 1.0, 0.0))
            for k in range(sides):
                theta = 2.0 * math.pi * k / sides
                verts.append(tuple(center + radius * (math.cos(theta) * axis_u + math.sin(theta) * axis_v)))
        for ring in range(rings - 1):
            for k in range(sides):
                a = ring * sides + k
                b = ring * sides + (k + 1) % sides
                c = (ring + 1) * sides + (k + 1) % sides
                d = (ring + 1) * sides + k
                if topology == "quads" or caps == "grid":
                    faces.append((a, b, c, d))
                else:
                    faces.extend(((a, b, c), (a, c, d)))
        wall = len(faces)
        if caps == "grid" and topology == "quads":
            n = sides // 4
            for end in (0, 1):
                base = 0 if end == 0 else (rings - 1) * sides
                outer = list(range(base, base + sides))
                cap_center = np.mean([verts[i] for i in outer], axis=0)
                axis_u = (np.asarray(verts[outer[0]]) - cap_center) / radius
                axis_v = (np.asarray(verts[outer[2 * n]]) - cap_center) / radius
                grid = {}
                border = []
                for i in range(n):
                    border.append((i, 0))
                for j in range(n):
                    border.append((n, j))
                for i in range(n, 0, -1):
                    border.append((i, n))
                for j in range(n, 0, -1):
                    border.append((0, j))
                for k, (i, j) in enumerate(border):
                    grid[i, j] = outer[k]
                for j in range(1, n):
                    for i in range(1, n):
                        x = 2.0 * i / n - 1.0
                        y = 2.0 * j / n - 1.0
                        xx = x * math.sqrt(max(0.0, 1.0 - y * y / 2.0))
                        yy = y * math.sqrt(max(0.0, 1.0 - x * x / 2.0))
                        grid[i, j] = len(verts)
                        verts.append(tuple(cap_center + radius * (xx * axis_u + yy * axis_v)))
                for j in range(n):
                    for i in range(n):
                        quad = (grid[i, j], grid[i + 1, j], grid[i + 1, j + 1], grid[i, j + 1])
                        faces.append(tuple(reversed(quad)) if end == 0 else quad)
        elif topology == "quads":
            faces.append(tuple(reversed(range(sides))))
            faces.append(tuple((rings - 1) * sides + k for k in range(sides)))
        elif caps == "fan":
            for ring, reverse in ((range(sides), True), (range((rings - 1) * sides, rings * sides), False)):
                ring = list(ring)
                pole = len(verts)
                verts.append(tuple(np.mean([verts[i] for i in ring], axis=0)))
                for k in range(sides):
                    a = ring[k]
                    b = ring[(k + 1) % sides]
                    faces.append((pole, b, a) if reverse else (pole, a, b))
        if caps == "grid" and topology == "triangles":
            plain = capped_tube_mesh(shape, "quads", sides, bent_sign, "plain")
            verts = [tuple(vert.co) for vert in plain.data.vertices]
            faces = []
            for poly in plain.data.polygons:
                ids = list(poly.vertices)
                for k in range(1, len(ids) - 1):
                    faces.append((ids[0], ids[k], ids[k + 1]))
            plain_mesh = plain.data
            blinder.data.objects.remove(plain, do_unlink=True)
            blinder.data.meshes.remove(plain_mesh)
        mesh = blinder.data.meshes.new("CappedTube")
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        obj = blinder.data.objects.new("CappedTube", mesh)
        blinder.context.scene.collection.objects.link(obj)
        return obj

    regressed = (
        ("cylinder", "quads", 8, 1.0, "plain"),
        ("cylinder", "quads", 32, 1.0, "plain"),
        ("cylinder", "triangles", 8, 1.0, "plain"),
        ("bent", "quads", 8, 1.0, "plain"),
        ("bent", "quads", 32, 1.0, "plain"),
        ("bent", "triangles", 8, 1.0, "plain"),
        ("bent", "quads", 8, -1.0, "plain"),
        ("bent", "quads", 32, -1.0, "plain"),
        ("cylinder", "quads", 8, -1.0, "grid"),
        ("cylinder", "triangles", 8, -1.0, "grid"),
        ("cylinder", "triangles", 32, -1.0, "grid"),
        ("bent", "quads", 8, -1.0, "grid"),
        ("bent", "triangles", 8, -1.0, "grid"),
        ("bent", "triangles", 32, -1.0, "grid"),
    )
    for shape, topology, sides, bent_sign, caps in regressed:
        tube_obj = capped_tube_mesh(shape, topology, sides, bent_sign, caps)
        for repeat in (None, 0.02):
            unwrap_tube_object(
                tube_obj,
                density=1024.0 / 0.12,
                texture_size=TEXTURE,
                seam=[0.0, 1.0, 0.0],
                pattern_repeat=repeat,
            )
            uv = np.empty(len(tube_obj.data.loops) * 2, dtype=np.float64)
            tube_obj.data.uv_layers.active.data.foreach_get("uv", uv)
            assert np.isfinite(uv).all(), (shape, topology, sides, bent_sign, caps, repeat)
        mesh = tube_obj.data
        blinder.data.objects.remove(tube_obj, do_unlink=True)
        blinder.data.meshes.remove(mesh)

    # A closed loop with no ends is not a capped tube.
    bm = bmesh.new()
    major, minor, major_sides, minor_sides = 0.04, 0.012, 24, 12
    torus_rings = []
    for i in range(major_sides):
        major_angle = 2.0 * math.pi * i / major_sides
        ring = []
        for j in range(minor_sides):
            minor_angle = 2.0 * math.pi * j / minor_sides
            ring.append(bm.verts.new((
                (major + minor * math.cos(minor_angle)) * math.cos(major_angle),
                (major + minor * math.cos(minor_angle)) * math.sin(major_angle),
                minor * math.sin(minor_angle),
            )))
        torus_rings.append(ring)
    bm.verts.ensure_lookup_table()
    for i in range(major_sides):
        for j in range(minor_sides):
            bm.faces.new((
                torus_rings[i][j],
                torus_rings[(i + 1) % major_sides][j],
                torus_rings[(i + 1) % major_sides][(j + 1) % minor_sides],
                torus_rings[i][(j + 1) % minor_sides],
            ))
    torus = add_mesh("ClosedTorus", bm)
    world, loop_verts, loop_start, loop_total = mesh_world(torus)
    torus_error = ""
    try:
        extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start), dtype=np.int32))
    except ValueError as exc:
        torus_error = str(exc)
    assert "closed loop has no ends" in torus_error, torus_error
    tri_bm = bmesh.new()
    tri_rings = []
    for i in range(major_sides):
        major_angle = 2.0 * math.pi * i / major_sides
        ring = []
        for j in range(minor_sides):
            minor_angle = 2.0 * math.pi * j / minor_sides
            ring.append(tri_bm.verts.new((
                (major + minor * math.cos(minor_angle)) * math.cos(major_angle),
                (major + minor * math.cos(minor_angle)) * math.sin(major_angle),
                minor * math.sin(minor_angle),
            )))
        tri_rings.append(ring)
    tri_bm.verts.ensure_lookup_table()
    for i in range(major_sides):
        for j in range(minor_sides):
            a = tri_rings[i][j]
            b = tri_rings[(i + 1) % major_sides][j]
            c = tri_rings[(i + 1) % major_sides][(j + 1) % minor_sides]
            d = tri_rings[i][(j + 1) % minor_sides]
            tri_bm.faces.new((a, b, c))
            tri_bm.faces.new((a, c, d))
    torus_tri = add_mesh("ClosedTorusTriangles", tri_bm)
    world, loop_verts, loop_start, loop_total = mesh_world(torus_tri)
    torus_tri_error = ""
    try:
        extract_centerline(world, loop_verts, loop_start, loop_total, np.arange(len(loop_start), dtype=np.int32))
    except ValueError as exc:
        torus_tri_error = str(exc)
    assert "closed loop has no ends" in torus_tri_error, torus_tri_error
    print(
        "capped_handle_counts wall=%d cap=%d samples=%d shuffle_mm=%.4f"
        % (len(wall_faces), len(cap_faces), capped_info["samples"], shuffle_gap * 1000.0)
    )

    # Seam flags from a tube unwrap stay on the unwrapped faces.
    seam_before = [edge.use_seam for edge in mixed.data.edges]
    unwrap_tube_object(
        mixed, faces=tube_faces, density=TARGET, texture_size=TEXTURE, seam=[0.0, 1.0, 0.0]
    )
    tube_edges = set()
    for face_index in tube_faces:
        poly = mixed.data.polygons[int(face_index)]
        verts = list(poly.vertices)
        for offset, vert in enumerate(verts):
            nxt = verts[(offset + 1) % len(verts)]
            tube_edges.add((vert, nxt) if vert < nxt else (nxt, vert))
    for edge, before in zip(mixed.data.edges, seam_before):
        key = (int(edge.vertices[0]), int(edge.vertices[1]))
        key = key if key[0] < key[1] else (key[1], key[0])
        if key not in tube_edges:
            assert edge.use_seam == before, key

    spout = by_label["spout"]["density"]
    handle = by_label["handle"]["density"]
    print(
        "uv_tube_region_qa_test: "
        f"axis=({axis['origin'][0]:.5f},{axis['origin'][1]:.5f}) "
        f"labels={labels} "
        f"spout_density={spout['median']:.1f}/{spout['p15']:.1f}/{spout['p85']:.1f} "
        f"handle_density={handle['median']:.1f}/{handle['p15']:.1f}/{handle['p85']:.1f} "
        f"body_angle_p95={by_label['body']['angle_distortion_deg']['p95']:.2f} "
        f"lid_pinch={by_label['lid']['pinched_faces']} "
        f"uv_delta={uv_delta:.3e} "
        f"dense_faces={dense_faces} dense_s={dense_elapsed:.3f} "
        f"elapsed_s={elapsed:.3f}"
    )
    """
)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("uv_tube_region_qa_test needs a Blinder binary", file=sys.stderr)
        return 2
    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", SCRIPT],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "uv_tube_region_qa_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
