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

    def reference_tube_uv(obj, seam, density, texture_size):
        from blinder.uv_tube import extract_centerline, mesh_world, rotation_minimizing_frames
        world, loop_verts, loop_start, loop_total = mesh_world(obj)
        faces = np.arange(len(loop_start), dtype=np.int32)
        line, _info = extract_centerline(world, loop_verts, loop_start, loop_total, faces)
        tangents, normals, binormals = rotation_minimizing_frames(line, np.asarray(seam, dtype=np.float64) / np.linalg.norm(seam))
        scale = density / texture_size
        uv = np.zeros((len(loop_verts), 2), dtype=np.float64)
        for face_index in faces:
            start = int(loop_start[int(face_index)])
            count = int(loop_total[int(face_index)])
            angles = []
            arcs = []
            radii = []
            for offset in range(count):
                point = world[int(loop_verts[start + offset])]
                arc, closest, _tangent, radius = scalar_closest(point, line)
                normal, binormal = scalar_frame(line, normals, binormals, tangents, arc)
                radial = point - closest
                angles.append(math.atan2(float(np.dot(radial, binormal)), float(np.dot(radial, normal))))
                arcs.append(arc)
                radii.append(radius)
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
