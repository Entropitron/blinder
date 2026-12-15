#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native Blinder hair grooming nodes.

Checks registration, the node allowlist, and a chained Generate -> Part ->
Shape -> Clump -> Frizz Curl groom on a UV sphere: determinism, finite
values, taper, gravity, surface collision, clumping, parting, frizz, curl,
and density / length fields.

The default run stays small. Pass ``--bench`` (or set ``BLINDER_GROOM_BENCH=1``)
to time the full chain at 10k, 50k, and 200k strands.

Usage:
    python3 tests/blinder/groom_perf_test.py /path/to/blinder
    python3 tests/blinder/groom_perf_test.py --bench /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_GROOM_JSON:"

HAIR_NODES = (
    "GeometryNodeBlinderHairGenerate",
    "GeometryNodeBlinderHairShape",
    "GeometryNodeBlinderHairClump",
    "GeometryNodeBlinderHairFrizzCurl",
    "GeometryNodeBlinderHairPart",
)

INNER = r"""
import json
import math
import os
import time

import blinder
from blinder.node_allowlist import node_type_allowed

MARKER = "BLINDER_GROOM_JSON:"
HAIR_NODES = (
    "GeometryNodeBlinderHairGenerate",
    "GeometryNodeBlinderHairShape",
    "GeometryNodeBlinderHairClump",
    "GeometryNodeBlinderHairFrizzCurl",
    "GeometryNodeBlinderHairPart",
)


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def outward(verts, face):
    a, b, c = (verts[index] for index in face)
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    cx = (a[0] + b[0] + c[0]) / 3.0
    cy = (a[1] + b[1] + c[1]) / 3.0
    cz = (a[2] + b[2] + c[2]) / 3.0
    return nx * cx + ny * cy + nz * cz


def add_uv_sphere(name, segments, rings, radius):
    verts = [(0.0, 0.0, radius)]
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        for seg in range(segments):
            theta = 2.0 * math.pi * seg / segments
            verts.append(
                (
                    radius * math.sin(phi) * math.cos(theta),
                    radius * math.sin(phi) * math.sin(theta),
                    radius * math.cos(phi),
                )
            )
    verts.append((0.0, 0.0, -radius))

    def ring_index(ring, seg):
        return 1 + (ring - 1) * segments + (seg % segments)

    faces = []

    def add_face(face):
        if outward(verts, face) < 0.0:
            face = (face[0], face[2], face[1])
        faces.append(face)

    for seg in range(segments):
        add_face((0, 1 + seg, 1 + (seg + 1) % segments))
    for ring in range(1, rings - 1):
        for seg in range(segments):
            v00 = ring_index(ring, seg)
            v01 = ring_index(ring, seg + 1)
            v10 = ring_index(ring + 1, seg)
            v11 = ring_index(ring + 1, seg + 1)
            add_face((v00, v10, v11))
            add_face((v00, v11, v01))
    bottom = len(verts) - 1
    last = 1 + (rings - 2) * segments
    for seg in range(segments):
        add_face((bottom, last + (seg + 1) % segments, last + seg))

    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(verts, [], [list(face) for face in faces])
    mesh.update()
    layer = mesh.uv_layers.new(name="UVMap")
    loop_index = 0
    for face in faces:
        uvs = []
        for index in face:
            x, y, z = verts[index]
            u = math.atan2(y, x) / (2.0 * math.pi) + 0.5
            v = math.acos(max(-1.0, min(1.0, z / radius))) / math.pi
            uvs.append((u, v))
        if max(u for u, _v in uvs) - min(u for u, _v in uvs) > 0.5:
            uvs = [(u + 1.0 if u < 0.5 else u, v) for u, v in uvs]
        for u, v in uvs:
            layer.data[loop_index].uv = (u, v)
            loop_index += 1
    obj = blinder.data.objects.new(name, mesh)
    link(obj)
    obj.location = (0.0, 0.0, 0.0)
    return obj


def set_face_float(mesh, name, values):
    attr = mesh.attributes.new(name, "FLOAT", "FACE")
    attr.data.foreach_set("value", [float(value) for value in values])
    return attr


def face_centers(mesh):
    centers = []
    for poly in mesh.polygons:
        center = poly.center
        centers.append((float(center.x), float(center.y), float(center.z)))
    return centers


def new_host(name):
    curves = blinder.data.hair_curves.new(name)
    obj = blinder.data.objects.new(name, curves)
    link(obj)
    obj.location = (0.0, 0.0, 0.0)
    return obj


def view_update():
    blinder.context.view_layer.update()


def evaluated_curves(obj):
    view_update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    data = evaluated.data
    if not hasattr(data, "curves"):
        raise RuntimeError(
            f"{obj.name} evaluated as {evaluated.type} ({type(data).__name__}), expected curves"
        )
    return data


def read_curve_arrays(data):
    point_count = len(data.points)
    positions = [0.0] * (point_count * 3)
    radii = [0.0] * point_count
    if point_count:
        data.points.foreach_get("position", positions)
        data.points.foreach_get("radius", radii)
    offsets = [0]
    for curve in data.curves:
        offsets.append(offsets[-1] + len(curve.points))
    return positions, radii, offsets


def attr_values(data, name, count):
    attr = data.attributes[name]
    values = [0] * count
    try:
        attr.data.foreach_get("value", values)
    except Exception:
        values = [0.0] * count
        attr.data.foreach_get("vector", values)
    return values


def curve_points(positions, offsets, curve_index):
    start = offsets[curve_index]
    end = offsets[curve_index + 1]
    return [
        (positions[index * 3], positions[index * 3 + 1], positions[index * 3 + 2])
        for index in range(start, end)
    ]


def finite_numbers(values):
    return all(math.isfinite(value) for value in values)


def retag(obj, node):
    node.id_data.update_tag()
    obj.update_tag()
    for modifier in obj.modifiers:
        if modifier.type == "NODES" and modifier.node_group is not None:
            modifier.node_group.update_tag()


def time_update(obj, node):
    retag(obj, node)
    started = time.perf_counter()
    view_update()
    return (time.perf_counter() - started) * 1000.0


def rss_kb():
    rss = hwm = 0
    with open("/proc/self/status", encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1])
            elif line.startswith("VmHWM:"):
                hwm = int(line.split()[1])
    return rss, hwm


def registration_report():
    registered = {}
    for name in HAIR_NODES:
        group = blinder.data.node_groups.new("reg_" + name, "GeometryNodeTree")
        node = group.nodes.new(name)
        registered[name] = {
            "allowed": node_type_allowed(name),
            "rna": hasattr(blinder.types, name),
            "bl_idname": node.bl_idname,
            "inputs": [socket.name for socket in node.inputs],
            "outputs": [socket.name for socket in node.outputs],
        }
        blinder.data.node_groups.remove(group)
    blocked = {
        "GeometryNodeVolumeCube": node_type_allowed("GeometryNodeVolumeCube"),
        "GeometryNodeGreasePencilToCurves": node_type_allowed("GeometryNodeGreasePencilToCurves"),
        "GeometryNodeSimulationInput": node_type_allowed("GeometryNodeSimulationInput"),
        "GeometryNodeSDFGridBoolean": node_type_allowed("GeometryNodeSDFGridBoolean"),
        "GeometryNodeSampleGrid": node_type_allowed("GeometryNodeSampleGrid"),
        "GeometryNodeHair": node_type_allowed("GeometryNodeHair"),
        "ShaderNodeBsdfHair": node_type_allowed("ShaderNodeBsdfHair"),
        "GeometryNodeMeshGrid": node_type_allowed("GeometryNodeMeshGrid"),
    }
    return {"registered": registered, "blocked": blocked}


def chain_nodes(sphere_name, generate, part, shape, clump, frizz, extra_links=None, extra_nodes=None):
    nodes = [
        {
            "id": "sphere_info",
            "type": "GeometryNodeObjectInfo",
            "inputs": {"Object": sphere_name, "As Instance": False},
        },
        {"id": "gen", "type": "GeometryNodeBlinderHairGenerate", "inputs": generate},
        {"id": "part", "type": "GeometryNodeBlinderHairPart", "inputs": part},
        {"id": "shape", "type": "GeometryNodeBlinderHairShape", "inputs": shape},
        {"id": "clump", "type": "GeometryNodeBlinderHairClump", "inputs": clump},
        {"id": "frizz", "type": "GeometryNodeBlinderHairFrizzCurl", "inputs": frizz},
        {"id": "out", "type": "NodeGroupOutput"},
    ]
    if extra_nodes:
        nodes[1:1] = extra_nodes
    links = [
        ["sphere_info.Geometry", "gen.Mesh"],
        ["gen.Curves", "part.Curves"],
        ["part.Curves", "shape.Curves"],
        ["sphere_info.Geometry", "shape.Surface"],
        ["shape.Curves", "clump.Curves"],
        ["clump.Curves", "frizz.Curves"],
        ["frizz.Curves", "out.Geometry"],
    ]
    if extra_links:
        links.extend(extra_links)
    return {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": nodes,
        "links": links,
    }


def build_chain(name, sphere_name, **kwargs):
    host = new_host(name + "Host")
    spec = chain_nodes(sphere_name, **kwargs)
    blinder.build_geometry_nodes(name, spec, target=host, modifier_name="Groom")
    group = blinder.data.node_groups[name]
    nodes = {node.name: node for node in group.nodes}
    # build_geometry_nodes names nodes from the spec id.
    by_id = {}
    for node in group.nodes:
        by_id[node.name] = node
    return host, group, by_id


def default_inputs(seed=7, count=400):
    return {
        "generate": {
            "Count": count,
            "Points Per Strand": 8,
            "Length": 0.3,
            "Length Jitter": 0.0,
            "Root Radius": 0.002,
            "Tip Radius": 0.0003,
            "Taper Power": 1.0,
            "Seed": seed,
            "Curve Type": 0,
        },
        "part": {
            "Parting Plane Point": (0.0, 0.0, 0.0),
            "Parting Plane Normal": (1.0, 0.0, 0.0),
            "Parting ID": -1,
            "Push Strength": 0.0,
            "Push Width": 0.05,
        },
        "shape": {
            "Gravity": (0.0, 0.0, -1.0),
            "Gravity Strength": 1.0,
            "Stiffness": 0.2,
            "Surface Collision": True,
            "Collision Offset": 0.002,
            "Root Radius": -1.0,
            "Tip Radius": -1.0,
            "Taper Power": 1.0,
            "Seed": seed,
        },
        "clump": {
            "Clump Count": 12,
            "Clump Strength": 0.85,
            "Clump Shape": 0.4,
            "Clump Noise": 0.0,
            "Preserve Length": True,
            "Seed": seed,
        },
        "frizz": {
            "Frizz Amplitude": 0.02,
            "Frizz Frequency": 4.0,
            "Frizz Root Fade": 0.25,
            "Curl Amplitude": 0.015,
            "Curl Turns": 1.5,
            "Curl Phase Jitter": 1.0,
            "Preserve Length": True,
            "Seed": seed,
        },
    }


def node_by_label(group, bl_idname):
    found = [node for node in group.nodes if node.bl_idname == bl_idname]
    if len(found) != 1:
        raise RuntimeError(f"expected one {bl_idname}, found {len(found)}")
    return found[0]


def segment_lengths(points):
    lengths = []
    for start, end in zip(points, points[1:]):
        lengths.append(math.dist(start, end))
    return lengths


def functional(sphere):
    settings = default_inputs(seed=11, count=480)
    host, group, _nodes = build_chain("GroomFunc", sphere.name, **settings)
    data = evaluated_curves(host)
    positions, radii, offsets = read_curve_arrays(data)
    curve_count = len(offsets) - 1
    part_ids = [int(value) for value in attr_values(data, "part_id", curve_count)]
    clump_ids = [int(value) for value in attr_values(data, "clump_id", curve_count)]
    rest_lengths = [float(value) for value in attr_values(data, "rest_length", curve_count)]
    curve_ids = [int(value) for value in attr_values(data, "curve_id", curve_count)]
    root_normals = attr_values(data, "root_normal", curve_count * 3)
    uvs = attr_values(data, "surface_uv_coordinate", curve_count * 2)
    factors = [float(value) for value in attr_values(data, "spline_factor", len(radii))]

    gen = node_by_label(group, "GeometryNodeBlinderHairGenerate")
    gen.inputs["Seed"].default_value = 11
    retag(host, gen)
    data_again = evaluated_curves(host)
    positions_again, radii_again, _offsets_again = read_curve_arrays(data_again)
    gen.inputs["Seed"].default_value = 12
    retag(host, gen)
    data_other = evaluated_curves(host)
    positions_other, _radii_other, _offsets_other = read_curve_arrays(data_other)
    gen.inputs["Seed"].default_value = 11
    retag(host, gen)

    frizz = node_by_label(group, "GeometryNodeBlinderHairFrizzCurl")
    frizz.inputs["Frizz Amplitude"].default_value = 0.0
    frizz.inputs["Curl Amplitude"].default_value = 0.0
    retag(host, frizz)
    data_base = evaluated_curves(host)
    positions_base, _radii_base, offsets_base = read_curve_arrays(data_base)

    clump = node_by_label(group, "GeometryNodeBlinderHairClump")
    clump.inputs["Clump Strength"].default_value = 0.0
    retag(host, clump)
    data_loose = evaluated_curves(host)
    positions_loose, _radii_loose, offsets_loose = read_curve_arrays(data_loose)

    def tips_and_roots(pos, offs):
        roots = []
        tips = []
        dz = []
        for index in range(len(offs) - 1):
            points = curve_points(pos, offs, index)
            roots.append(points[0])
            tips.append(points[-1])
            dz.append(points[-1][2] - points[0][2])
        return roots, tips, dz

    _roots, _tips, _dz = tips_and_roots(positions, offsets)
    _roots_base, tips_base, dz_base = tips_and_roots(positions_base, offsets_base)
    _roots_loose, tips_loose, _dz_loose = tips_and_roots(positions_loose, offsets_loose)

    max_root_delta = 0.0
    displaced = 0
    max_length_error = 0.0
    for index in range(curve_count):
        groomed = curve_points(positions, offsets, index)
        base = curve_points(positions_base, offsets_base, index)
        for axis in range(3):
            max_root_delta = max(max_root_delta, abs(groomed[0][axis] - base[0][axis]))
        if groomed[1:] != base[1:]:
            displaced += 1
        for left, right in zip(segment_lengths(groomed), segment_lengths(base)):
            max_length_error = max(max_length_error, abs(left - right))

    def intra_variance(tips_in, ids):
        groups = {}
        for tip, clump_id in zip(tips_in, ids):
            groups.setdefault(clump_id, []).append(tip)
        variances = []
        for points in groups.values():
            if len(points) < 4:
                continue
            count = float(len(points))
            center = tuple(sum(point[axis] for point in points) / count for axis in range(3))
            variances.append(
                sum(
                    sum((point[axis] - center[axis]) ** 2 for axis in range(3))
                    for point in points
                )
                / count
            )
        if not variances:
            return None
        return sum(variances) / len(variances)

    clumped_variance = intra_variance(tips_base, clump_ids)
    loose_variance = intra_variance(tips_loose, clump_ids)

    parts = {}
    for part_id, clump_id in zip(part_ids, clump_ids):
        parts.setdefault(part_id, set()).add(clump_id)
    shared = set()
    if 0 in parts and 1 in parts:
        shared = parts[0] & parts[1]

    non_root = 0
    inside = 0
    min_radius = 1.0e9
    outward_ok = 0
    for index in range(curve_count):
        points = curve_points(positions, offsets, index)
        root = points[0]
        root_length = math.sqrt(root[0] ** 2 + root[1] ** 2 + root[2] ** 2)
        normal = (
            root_normals[index * 3],
            root_normals[index * 3 + 1],
            root_normals[index * 3 + 2],
        )
        normal_length = math.sqrt(sum(component ** 2 for component in normal))
        if root_length > 1.0e-8 and normal_length > 1.0e-8:
            dot = sum(root[axis] * normal[axis] for axis in range(3)) / (root_length * normal_length)
            if dot > 0.8:
                outward_ok += 1
        shaped = curve_points(positions_base, offsets_base, index)
        for point in shaped[1:]:
            non_root += 1
            radius = math.sqrt(point[0] ** 2 + point[1] ** 2 + point[2] ** 2)
            min_radius = min(min_radius, radius)
            if radius < 0.97:
                inside += 1

    taper_ok = 0
    for index in range(curve_count):
        start = offsets[index]
        end = offsets[index + 1]
        curve_radii = radii[start:end]
        if curve_radii[0] > curve_radii[-1] and abs(curve_radii[0] - 0.002) < 1.0e-6:
            if abs(curve_radii[-1] - 0.0003) < 1.0e-6 and all(
                curve_radii[i] >= curve_radii[i + 1] - 1.0e-8 for i in range(len(curve_radii) - 1)
            ):
                taper_ok += 1

    factor_ok = 0
    for index in range(curve_count):
        start = offsets[index]
        end = offsets[index + 1] - 1
        if abs(factors[start]) < 1.0e-6 and abs(factors[end] - 1.0) < 1.0e-6:
            factor_ok += 1

    return {
        "curve_count": curve_count,
        "identical": positions == positions_again and radii == radii_again,
        "seed_changes": positions != positions_other,
        "finite_positions": finite_numbers(positions),
        "finite_radii": finite_numbers(radii),
        "finite_uv": finite_numbers(uvs),
        "finite_normal": finite_numbers(root_normals),
        "uv_nonzero": any(abs(value) > 1.0e-4 for value in uvs),
        "outward_ok": outward_ok,
        "taper_ok": taper_ok,
        "factor_ok": factor_ok,
        "curve_ids_match": curve_ids == list(range(curve_count)),
        "rest_positive": all(value > 0.0 for value in rest_lengths),
        "mean_dz": sum(dz_base) / max(len(dz_base), 1),
        "inside": inside,
        "non_root": non_root,
        "min_radius": min_radius,
        "max_root_delta": max_root_delta,
        "displaced_curves": displaced,
        "max_length_error": max_length_error,
        "clumped_variance": clumped_variance,
        "loose_variance": loose_variance,
        "parts": sorted(parts),
        "shared_clumps": sorted(shared),
        "clump_written": len(set(clump_ids)) > 1,
    }


def density_case(sphere):
    centers = face_centers(sphere.data)
    set_face_float(sphere.data, "density", [0.0 if center[0] < 0.0 else 1.0 for center in centers])
    host = new_host("DensityHost")
    spec = {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "sphere_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": sphere.name, "As Instance": False},
            },
            {
                "id": "density_attr",
                "type": "GeometryNodeInputNamedAttribute",
                "inputs": {"Name": "density"},
            },
            {
                "id": "gen",
                "type": "GeometryNodeBlinderHairGenerate",
                "inputs": {
                    "Count": 700,
                    "Points Per Strand": 4,
                    "Length": 0.2,
                    "Length Jitter": 0.0,
                    "Seed": 4,
                },
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["sphere_info.Geometry", "gen.Mesh"],
            ["density_attr.Attribute", "gen.Density"],
            ["gen.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("GroomDensity", spec, target=host, modifier_name="Groom")
    data = evaluated_curves(host)
    positions, _radii, offsets = read_curve_arrays(data)
    roots = [curve_points(positions, offsets, index)[0] for index in range(len(offsets) - 1)]
    negative = sum(1 for root in roots if root[0] < -0.35)
    shallow_negative = sum(1 for root in roots if root[0] < 0.0)
    positive = sum(1 for root in roots if root[0] > 0.3)
    return {
        "count": len(roots),
        "deep_negative": negative,
        "shallow_negative": shallow_negative,
        "positive": positive,
        "min_x": min(root[0] for root in roots),
    }


def length_case(sphere):
    centers = face_centers(sphere.data)
    set_face_float(
        sphere.data,
        "length_scale",
        [1.0 if center[0] < 0.0 else 2.0 for center in centers],
    )
    host = new_host("LengthHost")
    spec = {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "sphere_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": sphere.name, "As Instance": False},
            },
            {
                "id": "scale_attr",
                "type": "GeometryNodeInputNamedAttribute",
                "inputs": {"Name": "length_scale"},
            },
            {
                "id": "gen",
                "type": "GeometryNodeBlinderHairGenerate",
                "inputs": {
                    "Count": 700,
                    "Points Per Strand": 4,
                    "Length": 0.2,
                    "Length Jitter": 0.0,
                    "Seed": 5,
                },
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["sphere_info.Geometry", "gen.Mesh"],
            ["scale_attr.Attribute", "gen.Length Scale"],
            ["gen.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("GroomLength", spec, target=host, modifier_name="Groom")
    data = evaluated_curves(host)
    positions, _radii, offsets = read_curve_arrays(data)
    curve_count = len(offsets) - 1
    rest = [float(value) for value in attr_values(data, "rest_length", curve_count)]
    negative = []
    positive = []
    for index in range(curve_count):
        root_x = positions[offsets[index] * 3]
        if root_x < -0.4:
            negative.append(rest[index])
        elif root_x > 0.4:
            positive.append(rest[index])
    neg_mean = sum(negative) / len(negative)
    pos_mean = sum(positive) / len(positive)
    return {
        "negative": len(negative),
        "positive": len(positive),
        "negative_mean": neg_mean,
        "positive_mean": pos_mean,
        "ratio": pos_mean / neg_mean,
    }


def push_case(sphere):
    host = new_host("PushHost")
    spec = chain_nodes(
        sphere.name,
        generate={
            "Count": 200,
            "Points Per Strand": 6,
            "Length": 0.2,
            "Length Jitter": 0.0,
            "Seed": 9,
        },
        part={
            "Parting Plane Point": (0.0, 0.0, 0.0),
            "Parting Plane Normal": (1.0, 0.0, 0.0),
            "Parting ID": -1,
            "Push Strength": 0.0,
            "Push Width": 0.25,
        },
        shape={"Gravity Strength": 0.0, "Surface Collision": False, "Seed": 9},
        clump={"Clump Strength": 0.0, "Clump Noise": 0.0, "Seed": 9},
        frizz={"Frizz Amplitude": 0.0, "Curl Amplitude": 0.0, "Seed": 9},
    )
    blinder.build_geometry_nodes("GroomPush", spec, target=host, modifier_name="Groom")
    group = blinder.data.node_groups["GroomPush"]
    part = node_by_label(group, "GeometryNodeBlinderHairPart")
    base = evaluated_curves(host)
    base_pos, _radii, base_offsets = read_curve_arrays(base)
    part.inputs["Push Strength"].default_value = 0.12
    retag(host, part)
    pushed = evaluated_curves(host)
    pushed_pos, _radii2, pushed_offsets = read_curve_arrays(pushed)
    root_delta = 0.0
    seam_moved = 0
    seam_total = 0
    for index in range(len(base_offsets) - 1):
        before = curve_points(base_pos, base_offsets, index)
        after = curve_points(pushed_pos, pushed_offsets, index)
        root_delta = max(root_delta, math.dist(before[0], after[0]))
        if abs(before[0][0]) < 0.2:
            seam_total += 1
            if abs(after[-1][0]) > abs(before[-1][0]) + 0.005:
                seam_moved += 1
    return {"root_delta": root_delta, "seam_total": seam_total, "seam_moved": seam_moved}


def bench(sphere):
    settings = default_inputs(seed=1, count=10000)
    settings["frizz"]["Frizz Amplitude"] = 0.01
    settings["frizz"]["Curl Amplitude"] = 0.0
    settings["clump"]["Clump Count"] = 64
    settings["clump"]["Clump Strength"] = 0.6
    settings["clump"]["Clump Noise"] = 0.1
    settings["shape"]["Gravity Strength"] = 0.5
    settings["shape"]["Stiffness"] = 0.35
    settings["generate"]["Length"] = 0.1
    settings["generate"]["Length Jitter"] = 0.15
    host, group, _nodes = build_chain("GroomBench", sphere.name, **settings)
    gen = node_by_label(group, "GeometryNodeBlinderHairGenerate")
    clump = node_by_label(group, "GeometryNodeBlinderHairClump")
    # Compile the tree once so the timed updates measure grooming, not registration.
    evaluated_curves(host)

    def time_full(count, seed):
        gen.inputs["Count"].default_value = count
        gen.inputs["Seed"].default_value = seed
        elapsed = time_update(host, gen)
        data = evaluated_curves(host)
        point_count = len(data.points)
        curve_count = len(data.curves)
        flat = [0.0] * (point_count * 3)
        if point_count:
            data.points.foreach_get("position", flat)
        bad = sum(1 for value in flat[::64] if not math.isfinite(value))
        return elapsed, curve_count, bad

    rss_before, _hwm_before = rss_kb()
    ms_10k, count_10k, bad_10k = time_full(10000, 2)
    ms_50k, count_50k, bad_50k = time_full(50000, 3)
    ms_200k, count_200k, bad_200k = time_full(200000, 4)
    rss_after, hwm_after = rss_kb()
    gen.inputs["Count"].default_value = 50000
    gen.inputs["Seed"].default_value = 3
    time_update(host, gen)
    clump.inputs["Clump Strength"].default_value = 0.25
    ms_tweak = time_update(host, clump)
    tweak_count = len(evaluated_curves(host).curves)
    return {
        "ms_10k": ms_10k,
        "count_10k": count_10k,
        "bad_10k": bad_10k,
        "ms_50k": ms_50k,
        "count_50k": count_50k,
        "bad_50k": bad_50k,
        "ms_200k": ms_200k,
        "count_200k": count_200k,
        "bad_200k": bad_200k,
        "ms_tweak_50k": ms_tweak,
        "tweak_count": tweak_count,
        "rss_before_kb": rss_before,
        "rss_after_kb": rss_after,
        "hwm_kb": hwm_after,
    }


def main():
    sphere = add_uv_sphere("GroomSphere", 24, 12, 1.0)
    report = {
        "registration": registration_report(),
        "functional": functional(sphere),
        "density": density_case(sphere),
        "length": length_case(sphere),
        "push": push_case(sphere),
    }
    if os.environ.get("BLINDER_GROOM_BENCH") == "1":
        bench_sphere = add_uv_sphere("BenchSphere", 16, 8, 1.0)
        report["bench"] = bench(bench_sphere)
    print(MARKER + json.dumps(report))


main()
"""


def run_blinder(blinder_bin: str, script: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_")
    script_path = os.path.join(tmp, "groom_perf.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(script)
        return subprocess.run(
            [blinder_bin, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=900,
            env=env,
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def extract_report(stdout: str) -> dict[str, Any]:
    found = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Missing {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def print_bench(bench: dict[str, Any]) -> None:
    rows = (
        ("10000 x 8", bench["ms_10k"], 40.0, bench["count_10k"]),
        ("50000 x 8", bench["ms_50k"], 180.0, bench["count_50k"]),
        ("200000 x 8", bench["ms_200k"], 750.0, bench["count_200k"]),
        ("50000 clump tweak", bench["ms_tweak_50k"], 120.0, bench["tweak_count"]),
    )
    print("GROOM_BENCH full chain Generate -> Part -> Shape -> Clump -> FrizzCurl")
    for label, elapsed, target, count in rows:
        status = "PASS" if elapsed < target else "MISS"
        print(
            f"GROOM_BENCH {label}: {elapsed:.2f} ms  target < {target:.0f} ms  "
            f"{status}  curves={count}"
        )
    print(
        f"GROOM_BENCH peak RSS {bench['hwm_kb'] / 1024.0:.1f} MiB  "
        f"RSS before 200k {bench['rss_before_kb'] / 1024.0:.1f} MiB  "
        f"RSS after 200k {bench['rss_after_kb'] / 1024.0:.1f} MiB"
    )


def check_report(report: dict[str, Any]) -> None:
    registered = report["registration"]["registered"]
    for name in HAIR_NODES:
        info = registered[name]
        assert info["allowed"] is True, info
        assert info["rna"] is True, info
        assert info["bl_idname"] == name, info
        assert info["outputs"] == ["Curves"], info
    generate_inputs = registered["GeometryNodeBlinderHairGenerate"]["inputs"]
    for socket in (
        "Mesh",
        "Count",
        "Points Per Strand",
        "Length",
        "Length Jitter",
        "Root Radius",
        "Tip Radius",
        "Taper Power",
        "Density",
        "Length Scale",
        "UV Map",
        "Curve Type",
        "Seed",
    ):
        assert socket in generate_inputs, generate_inputs
    blocked = report["registration"]["blocked"]
    assert blocked["ShaderNodeBsdfHair"] is True, blocked
    assert blocked["GeometryNodeMeshGrid"] is True, blocked
    for name, allowed in blocked.items():
        if name not in {"ShaderNodeBsdfHair", "GeometryNodeMeshGrid"}:
            assert allowed is False, (name, blocked)

    func = report["functional"]
    assert func["curve_count"] == 480, func
    assert func["identical"] is True, func
    assert func["seed_changes"] is True, func
    assert func["finite_positions"] and func["finite_radii"], func
    assert func["finite_uv"] and func["finite_normal"] and func["uv_nonzero"], func
    assert func["outward_ok"] == func["curve_count"], func
    assert func["taper_ok"] == func["curve_count"], func
    assert func["factor_ok"] == func["curve_count"], func
    assert func["curve_ids_match"] is True, func
    assert func["rest_positive"] is True, func
    assert func["mean_dz"] < -0.02, func
    assert func["non_root"] > 0 and func["inside"] / func["non_root"] < 0.01, func
    assert func["max_root_delta"] < 1.0e-6, func
    assert func["displaced_curves"] > func["curve_count"] * 0.9, func
    assert func["max_length_error"] < 1.0e-4, func
    assert func["clumped_variance"] is not None and func["loose_variance"] is not None, func
    assert func["clumped_variance"] < func["loose_variance"] * 0.85, func
    assert func["clump_written"] is True, func
    assert func["shared_clumps"] == [], func
    assert func["parts"] == [0, 1], func

    density = report["density"]
    assert density["count"] == 700, density
    assert density["deep_negative"] == 0, density
    assert density["positive"] > 100, density
    assert density["shallow_negative"] / density["count"] < 0.2, density

    length = report["length"]
    assert length["negative"] > 40 and length["positive"] > 40, length
    assert 1.7 <= length["ratio"] <= 2.3, length

    push = report["push"]
    assert push["root_delta"] < 1.0e-6, push
    assert push["seam_total"] > 10, push
    assert push["seam_moved"] / push["seam_total"] > 0.5, push

    if "bench" in report:
        bench = report["bench"]
        assert bench["count_10k"] == 10000, bench
        assert bench["count_50k"] == 50000, bench
        assert bench["count_200k"] == 200000, bench
        assert bench["tweak_count"] == 50000, bench
        assert bench["bad_10k"] == bench["bad_50k"] == bench["bad_200k"] == 0, bench
        print_bench(bench)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    parser.add_argument("--bench", action="store_true")
    args = parser.parse_args()
    env = os.environ.copy()
    if args.bench:
        env["BLINDER_GROOM_BENCH"] = "1"
    started = time.monotonic()
    proc = run_blinder(args.blinder, textwrap.dedent(INNER).lstrip("\n"), env)
    if proc.returncode != 0:
        raise AssertionError(
            f"groom script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    report = extract_report(proc.stdout)
    check_report(report)
    elapsed = time.monotonic() - started
    print(f"groom_perf_test: ok ({elapsed:.1f}s)")


if __name__ == "__main__":
    main()
