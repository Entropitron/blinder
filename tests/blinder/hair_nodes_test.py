#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Interpolate Curves and Deform Curves on Surface.

Checks registration, the node allowlist, and compile / inspect / patch.
Evaluates interpolated guides (including max neighbors, lengths, finiteness,
and a second run) and surface deformation of curve roots and strand
directions. Prints wall-clock evaluation times for 10k and 50k curves.

Usage:
    python3 tests/blinder/hair_nodes_test.py /path/to/blinder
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


MARKER = "BLINDER_HAIR_NODES_JSON:"

INNER = r"""
import json
import math
import time

import blinder
from blinder.node_allowlist import node_type_allowed

MARKER = "BLINDER_HAIR_NODES_JSON:"


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def new_mesh(name, verts, faces):
    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    link(obj)
    obj.location = (0.0, 0.0, 0.0)
    return obj


def new_host(name):
    # Curves host: a mesh host keeps the input mesh as evaluated.data.
    curves = blinder.data.hair_curves.new(name)
    obj = blinder.data.objects.new(name, curves)
    link(obj)
    obj.location = (0.0, 0.0, 0.0)
    return obj


def set_uvs_from_xy(mesh, name="UVMap"):
    layer = mesh.uv_layers.new(name=name)
    for poly in mesh.polygons:
        for loop_index, vert_index in zip(poly.loop_indices, poly.vertices):
            co = mesh.vertices[vert_index].co
            layer.data[loop_index].uv = (float(co.x), float(co.y))
    return layer


def set_rest_position(mesh):
    attr = mesh.attributes.new("rest_position", "FLOAT_VECTOR", "POINT")
    flat = []
    for vert in mesh.vertices:
        flat.extend((float(vert.co.x), float(vert.co.y), float(vert.co.z)))
    attr.data.foreach_set("vector", flat)


def new_curves(name, point_counts, positions, surface=None, uvs=None):
    curves = blinder.data.hair_curves.new(name)
    curves.add_curves(list(point_counts))
    curves.set_types(type="POLY")
    flat = []
    for point in positions:
        flat.extend((float(point[0]), float(point[1]), float(point[2])))
    curves.points.foreach_set("position", flat)
    obj = blinder.data.objects.new(name, curves)
    link(obj)
    obj.location = (0.0, 0.0, 0.0)
    if surface is not None:
        curves.surface = surface
        curves.surface_uv_map = "UVMap"
        attr = curves.attributes.new("surface_uv_coordinate", "FLOAT2", "CURVE")
        uv_flat = []
        for uv in uvs:
            uv_flat.extend((float(uv[0]), float(uv[1])))
        attr.data.foreach_set("vector", uv_flat)
    return obj


def view_update():
    blinder.context.view_layer.update()


def read_curves(obj):
    view_update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    data = evaluated.data
    if not hasattr(data, "curves"):
        raise RuntimeError(
            f"{obj.name} evaluated as {evaluated.type} ({type(data).__name__}), expected curves"
        )
    curves = []
    for curve in data.curves:
        curves.append([tuple(float(component) for component in point.position) for point in curve.points])
    return curves


def time_eval(obj):
    obj.update_tag()
    started = time.perf_counter()
    view_update()
    elapsed = time.perf_counter() - started
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    data = evaluated.data
    count = len(data.curves) if hasattr(data, "curves") else -1
    bad = 0
    if hasattr(data, "points") and len(data.points) > 0:
        flat = [0.0] * (len(data.points) * 3)
        data.points.foreach_get("position", flat)
        bad = sum(1 for value in flat if not math.isfinite(value))
    return elapsed, count, bad


def finite(curves):
    return all(math.isfinite(component) for curve in curves for point in curve for component in point)


def max_abs_curves(a, b):
    worst = 0.0
    if len(a) != len(b):
        return float("inf")
    for curve_a, curve_b in zip(a, b):
        if len(curve_a) != len(curve_b):
            return float("inf")
        for point_a, point_b in zip(curve_a, curve_b):
            for component_a, component_b in zip(point_a, point_b):
                worst = max(worst, abs(component_a - component_b))
    return worst


def polyline_length(points):
    total = 0.0
    for start, end in zip(points, points[1:]):
        total += math.dist(start, end)
    return total


def vector_node():
    return {"id": "up", "type": "FunctionNodeInputVector", "properties": {"vector": [0.0, 0.0, 1.0]}}


def guide_geometry():
    guide_a = [(0.0, 0.0, 0.0), (0.0, 0.0, 0.5), (0.0, 0.0, 1.0)]
    guide_b = [(2.0, 0.0, 0.0), (2.0, 0.4, 0.5), (2.0, 0.8, 1.0)]
    return guide_a, guide_b


def build_precise(max_neighbors, child_roots=None):
    guide_a, guide_b = guide_geometry()
    surface = new_mesh(
        "GuideSurface",
        [(0.0, -1.0, 0.0), (2.0, -1.0, 0.0), (2.0, 1.0, 0.0), (0.0, 1.0, 0.0)],
        [(0, 1, 2, 3)],
    )
    set_uvs_from_xy(surface.data)
    guides = new_curves(
        "Guides",
        [3, 3],
        guide_a + guide_b,
        surface=surface,
        uvs=[(0.0, 0.5), (1.0, 0.5)],
    )
    # An exact midpoint with max_neighbors=1 is equidistant, so both guides land on
    # the extra-neighbor cutoff and the node emits a one-point fallback. The
    # one-neighbor case uses a root closer to guide B instead.
    if child_roots is None:
        child_roots = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.2, 0.0, 0.0), (1.0, 0.0, 0.0)]
    new_mesh("ChildPoints", child_roots, [])
    host = new_host("InterpHost")
    spec = {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "guides_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "Guides", "As Instance": False},
            },
            {
                "id": "points_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "ChildPoints", "As Instance": False},
            },
            vector_node(),
            {
                "id": "interp",
                "type": "GeometryNodeInterpolateCurves",
                "inputs": {"Max Neighbors": max_neighbors},
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["guides_info.Geometry", "interp.Guide Curves"],
            ["points_info.Geometry", "interp.Points"],
            ["up.Vector", "interp.Guide Up"],
            ["up.Vector", "interp.Point Up"],
            ["interp.Curves", "out.Geometry"],
        ],
    }
    built = blinder.build_geometry_nodes("InterpPrecise", spec, target=host, modifier_name="Interp")
    curves = read_curves(host)
    attachment = {
        "surface": guides.data.surface.name if guides.data.surface else None,
        "surface_uv_map": guides.data.surface_uv_map,
        "uv_attribute": "surface_uv_coordinate" in guides.data.attributes,
    }
    return {
        "built_types": [node["type"] for node in built["nodes"]],
        "curves": curves,
        "attachment": attachment,
        "host": host.name,
    }


def expected_translated(guide, root):
    origin = guide[0]
    return [tuple(root[axis] + point[axis] - origin[axis] for axis in range(3)) for point in guide]


def registration_report():
    names = ("GeometryNodeInterpolateCurves", "GeometryNodeDeformCurvesOnSurface")
    registered = {}
    for name in names:
        group = blinder.data.node_groups.new("reg_" + name, "GeometryNodeTree")
        node = group.nodes.new(name)
        registered[name] = {
            "allowed": node_type_allowed(name),
            "bl_idname": node.bl_idname,
            "inputs": [socket.name for socket in node.inputs],
            "outputs": [socket.name for socket in node.outputs],
        }
        blinder.data.node_groups.remove(group)
    blocked = {
        "GeometryNodeSimulationInput": node_type_allowed("GeometryNodeSimulationInput"),
        "GeometryNodeSimulationOutput": node_type_allowed("GeometryNodeSimulationOutput"),
        "GeometryNodeVolumeCube": node_type_allowed("GeometryNodeVolumeCube"),
        "GeometryNodeGreasePencil": node_type_allowed("GeometryNodeGreasePencil"),
        "GeometryNodeSDFGridFillet": node_type_allowed("GeometryNodeSDFGridFillet"),
        "GeometryNodeSampleGrid": node_type_allowed("GeometryNodeSampleGrid"),
        "GeometryNodeMeshGrid": node_type_allowed("GeometryNodeMeshGrid"),
    }
    return {"registered": registered, "blocked": blocked}


def roundtrip():
    host = new_mesh("RoundHost", [(0.0, 0.0, 0.0)], [])
    spec = {
        "interface": {
            "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
            "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
        },
        "nodes": [
            {"id": "in", "type": "NodeGroupInput"},
            {"id": "interp", "type": "GeometryNodeInterpolateCurves", "inputs": {"Max Neighbors": 2}},
            {"id": "deform", "type": "GeometryNodeDeformCurvesOnSurface"},
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["in.Geometry", "interp.Guide Curves"],
            ["interp.Curves", "deform.Curves"],
            ["deform.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("HairRound", spec, target=host, modifier_name="HairGN")
    inspected = blinder.inspect_node_tree(host, tree_type="GEOMETRY", modifier_name="HairGN")
    patched = blinder.patch_node_tree(
        host,
        {"update_nodes": {"interp": {"inputs": {"Max Neighbors": 6}}}},
        tree_type="GEOMETRY",
        modifier_name="HairGN",
    )
    again = blinder.inspect_node_tree(host, tree_type="GEOMETRY", modifier_name="HairGN")
    interp = next(node for node in again["nodes"] if node["id"] == "interp")
    return {
        "types": sorted(node["type"] for node in inspected["nodes"]),
        "patched": patched["changes"]["updated_nodes"],
        "max_neighbors": interp["inputs"].get("Max Neighbors"),
        "links": inspected["link_count"],
    }


def distribute_case():
    surface = new_mesh(
        "DistSurface",
        [(0.0, -1.0, 0.0), (2.0, -1.0, 0.0), (2.0, 1.0, 0.0), (0.0, 1.0, 0.0)],
        [(0, 1, 2, 3)],
    )
    set_uvs_from_xy(surface.data)
    guide_a, guide_b = guide_geometry()
    new_curves(
        "DistGuides",
        [3, 3],
        guide_a + guide_b,
        surface=surface,
        uvs=[(0.0, 0.5), (1.0, 0.5)],
    )
    host = new_host("DistHost")
    spec = {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "surface_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "DistSurface", "As Instance": False},
            },
            {
                "id": "guides_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "DistGuides", "As Instance": False},
            },
            {
                "id": "dist",
                "type": "GeometryNodeDistributePointsOnFaces",
                "properties": {"distribute_method": "RANDOM"},
                "inputs": {"Density": 8.0, "Seed": 3},
            },
            vector_node(),
            {
                "id": "interp",
                "type": "GeometryNodeInterpolateCurves",
                "inputs": {"Max Neighbors": 2},
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["surface_info.Geometry", "dist.Mesh"],
            ["dist.Points", "interp.Points"],
            ["guides_info.Geometry", "interp.Guide Curves"],
            ["up.Vector", "interp.Guide Up"],
            ["up.Vector", "interp.Point Up"],
            ["interp.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("InterpDist", spec, target=host, modifier_name="DistInterp")
    first = read_curves(host)
    second = read_curves(host)
    return {
        "count": len(first),
        "points": [len(curve) for curve in first[:4]],
        "finite": finite(first),
        "rerun_delta": max_abs_curves(first, second),
        "lengths": [polyline_length(curve) for curve in first[:4]],
    }


def resample_case():
    short = [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
    long = [(3.0, 0.0, 0.0), (3.0, 0.2, 0.25), (3.0, 0.4, 0.5), (3.0, 0.6, 0.75), (3.0, 0.8, 1.0)]
    new_curves("ResampleGuides", [2, 5], short + long)
    new_mesh("ResamplePoints", [(0.0, 0.0, 0.0)], [])
    host = new_host("ResampleHost")
    spec = {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "guides_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "ResampleGuides", "As Instance": False},
            },
            {
                "id": "points_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "ResamplePoints", "As Instance": False},
            },
            vector_node(),
            {
                "id": "interp",
                "type": "GeometryNodeInterpolateCurves",
                "inputs": {"Max Neighbors": 1},
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["guides_info.Geometry", "interp.Guide Curves"],
            ["points_info.Geometry", "interp.Points"],
            ["up.Vector", "interp.Guide Up"],
            ["up.Vector", "interp.Point Up"],
            ["interp.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("InterpResample", spec, target=host, modifier_name="Resample")
    curves = read_curves(host)
    return {"count": len(curves), "points": len(curves[0]) if curves else 0, "curve": curves[0] if curves else []}


def deform_case():
    surface = new_mesh(
        "DeformSurface",
        [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
        [(0, 1, 2)],
    )
    set_uvs_from_xy(surface.data)
    set_rest_position(surface.data)
    basis = surface.shape_key_add(name="Basis")
    lift = surface.shape_key_add(name="Lift")
    lift.data[0].co = (0.0, 0.0, 1.0)
    lift.value = 0.0
    del basis
    uvs = [(0.25, 0.25), (0.1, 0.2)]
    roots = [(0.25, 0.25, 0.0), (0.1, 0.2, 0.0)]
    positions = []
    for root in roots:
        positions.append(root)
        positions.append((root[0], root[1], root[2] + 1.0))
    curves_obj = new_curves("DeformStrands", [2, 2], positions, surface=surface, uvs=uvs)
    spec = {
        "interface": {
            "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
            "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
        },
        "nodes": [
            {"id": "in", "type": "NodeGroupInput"},
            {"id": "deform", "type": "GeometryNodeDeformCurvesOnSurface"},
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["in.Geometry", "deform.Curves"],
            ["deform.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("SurfaceDeform", spec, target=curves_obj, modifier_name="Deform")
    rest = read_curves(curves_obj)
    lift.value = 1.0
    posed = read_curves(curves_obj)
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated_surface = surface.evaluated_get(depsgraph).data
    attribute_names = [attr.name for attr in evaluated_surface.attributes]
    return {
        "rest": rest,
        "posed": posed,
        "surface_attributes": attribute_names,
        "attachment": {
            "surface": curves_obj.data.surface.name,
            "surface_uv_map": curves_obj.data.surface_uv_map,
        },
    }


def grid_positions(count, spacing):
    side = int(math.ceil(math.sqrt(count)))
    positions = []
    for index in range(count):
        positions.append(((index % side) * spacing, (index // side) * spacing, 0.0))
    return positions


def time_interpolate(count):
    blinder.ops.wm.read_factory_settings(use_empty=True)
    guides = []
    for index in range(8):
        root = (index * 0.35, 0.0, 0.0)
        guides.extend(
            [
                root,
                (root[0], 0.02 * index, 0.08),
                (root[0], 0.04 * index, 0.16),
                (root[0] + 0.01 * index, 0.05 * index, 0.24),
            ]
        )
    new_curves("TimeGuides", [4] * 8, guides)
    new_mesh("TimePoints", grid_positions(count, 0.02), [])
    host = new_host("TimeHost")
    spec = {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "guides_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "TimeGuides", "As Instance": False},
            },
            {
                "id": "points_info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": "TimePoints", "As Instance": False},
            },
            vector_node(),
            {
                "id": "interp",
                "type": "GeometryNodeInterpolateCurves",
                "inputs": {"Max Neighbors": 4},
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["guides_info.Geometry", "interp.Guide Curves"],
            ["points_info.Geometry", "interp.Points"],
            ["up.Vector", "interp.Guide Up"],
            ["up.Vector", "interp.Point Up"],
            ["interp.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("TimeInterp", spec, target=host, modifier_name="TimeInterp")
    warmup, warmup_count, warmup_bad = time_eval(host)
    elapsed, count_out, bad = time_eval(host)
    return {
        "requested": count,
        "warmup_s": warmup,
        "eval_s": elapsed,
        "curves": count_out,
        "nonfinite": bad,
        "warmup_curves": warmup_count,
        "warmup_nonfinite": warmup_bad,
    }


def time_deform(count):
    blinder.ops.wm.read_factory_settings(use_empty=True)
    surface = new_mesh(
        "TimeSurface",
        [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
        [(0, 1, 2)],
    )
    set_uvs_from_xy(surface.data)
    set_rest_position(surface.data)
    surface.shape_key_add(name="Basis")
    lift = surface.shape_key_add(name="Lift")
    lift.data[0].co = (0.0, 0.0, 1.0)
    lift.value = 1.0
    side = int(math.ceil(math.sqrt(count)))
    positions = []
    uvs = []
    for index in range(count):
        u = ((index % side) + 0.5) / side * 0.4
        v = ((index // side) + 0.5) / side * 0.4
        uvs.append((u, v))
        positions.append((u, v, 0.0))
        positions.append((u, v, 0.05))
        positions.append((u, v * 0.2, 0.12))
        positions.append((u * 0.5, v, 0.2))
    curves_obj = new_curves("TimeStrands", [4] * count, positions, surface=surface, uvs=uvs)
    spec = {
        "interface": {
            "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
            "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
        },
        "nodes": [
            {"id": "in", "type": "NodeGroupInput"},
            {"id": "deform", "type": "GeometryNodeDeformCurvesOnSurface"},
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["in.Geometry", "deform.Curves"],
            ["deform.Curves", "out.Geometry"],
        ],
    }
    blinder.build_geometry_nodes("TimeDeform", spec, target=curves_obj, modifier_name="TimeDeform")
    warmup, warmup_count, warmup_bad = time_eval(curves_obj)
    elapsed, count_out, bad = time_eval(curves_obj)
    return {
        "requested": count,
        "warmup_s": warmup,
        "eval_s": elapsed,
        "curves": count_out,
        "nonfinite": bad,
        "warmup_curves": warmup_count,
        "warmup_nonfinite": warmup_bad,
    }


def main():
    blinder.ops.wm.read_factory_settings(use_empty=True)
    report = {"registration": registration_report(), "roundtrip": roundtrip()}

    roots_one = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.2, 0.0, 0.0), (1.6, 0.0, 0.0)]
    blinder.ops.wm.read_factory_settings(use_empty=True)
    precise_one = build_precise(1, roots_one)
    blinder.ops.wm.read_factory_settings(use_empty=True)
    precise_one_again = build_precise(1, roots_one)
    blinder.ops.wm.read_factory_settings(use_empty=True)
    precise_four = build_precise(4)
    blinder.ops.wm.read_factory_settings(use_empty=True)
    report["distribute"] = distribute_case()
    blinder.ops.wm.read_factory_settings(use_empty=True)
    report["resample"] = resample_case()
    blinder.ops.wm.read_factory_settings(use_empty=True)
    report["deform"] = deform_case()
    report["interpolate"] = {
        "neighbors_1": precise_one["curves"],
        "neighbors_1_again": precise_one_again["curves"],
        "neighbors_4": precise_four["curves"],
        "attachment": precise_one["attachment"],
        "built_types": precise_one["built_types"],
        "rerun_delta": max_abs_curves(precise_one["curves"], precise_one_again["curves"]),
    }
    report["timing"] = {
        "interpolate_10k": time_interpolate(10000),
        "interpolate_50k": time_interpolate(50000),
        "deform_10k": time_deform(10000),
        "deform_50k": time_deform(50000),
    }
    print(MARKER + json.dumps(report))


main()
"""


def run_blinder(blinder_bin: str, script: str, timeout: int) -> subprocess.CompletedProcess[str]:
    tmp = tempfile.mkdtemp(prefix="blinder_hair_nodes_")
    script_path = os.path.join(tmp, "hair_nodes.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(script)
        return subprocess.run(
            [blinder_bin, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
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


def assert_close(actual: list[list[float]], expected: list[tuple[float, float, float]], tol: float, label: str) -> None:
    assert len(actual) == len(expected), (label, len(actual), len(expected), actual)
    for index, (point, want) in enumerate(zip(actual, expected)):
        for axis, (got, target) in enumerate(zip(point, want)):
            assert abs(got - target) <= tol, (label, index, axis, point, want)


def direction(root: list[float], tip: list[float]) -> tuple[float, float, float]:
    delta = tuple(tip[axis] - root[axis] for axis in range(3))
    length = math.sqrt(sum(component * component for component in delta))
    assert length > 1e-8, (root, tip)
    return tuple(component / length for component in delta)


def test_hair_nodes(blinder_bin: str) -> dict[str, Any]:
    started = time.monotonic()
    proc = run_blinder(blinder_bin, textwrap.dedent(INNER).lstrip("\n"), timeout=900)
    if proc.returncode != 0:
        raise AssertionError(
            f"hair node script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    report = extract_report(proc.stdout)

    registered = report["registration"]["registered"]
    for name in ("GeometryNodeInterpolateCurves", "GeometryNodeDeformCurvesOnSurface"):
        info = registered[name]
        assert info["allowed"] is True, info
        assert info["bl_idname"] == name, info
    interp_inputs = registered["GeometryNodeInterpolateCurves"]["inputs"]
    assert "Guide Curves" in interp_inputs and "Max Neighbors" in interp_inputs, interp_inputs
    deform_inputs = registered["GeometryNodeDeformCurvesOnSurface"]["inputs"]
    assert deform_inputs == ["Curves"], deform_inputs
    blocked = report["registration"]["blocked"]
    assert blocked["GeometryNodeMeshGrid"] is True, blocked
    for name, allowed in blocked.items():
        if name != "GeometryNodeMeshGrid":
            assert allowed is False, (name, blocked)

    roundtrip = report["roundtrip"]
    assert "GeometryNodeInterpolateCurves" in roundtrip["types"], roundtrip
    assert "GeometryNodeDeformCurvesOnSurface" in roundtrip["types"], roundtrip
    assert roundtrip["patched"] == ["interp"], roundtrip
    assert roundtrip["max_neighbors"] == 6, roundtrip
    assert roundtrip["links"] == 3, roundtrip

    guide_a = [(0.0, 0.0, 0.0), (0.0, 0.0, 0.5), (0.0, 0.0, 1.0)]
    guide_b = [(2.0, 0.0, 0.0), (2.0, 0.4, 0.5), (2.0, 0.8, 1.0)]
    interpolated = report["interpolate"]
    assert interpolated["attachment"] == {
        "surface": "GuideSurface",
        "surface_uv_map": "UVMap",
        "uv_attribute": True,
    }, interpolated["attachment"]
    assert "GeometryNodeInterpolateCurves" in interpolated["built_types"]
    curves_one = interpolated["neighbors_1"]
    assert len(curves_one) == 4, curves_one
    assert all(len(curve) == 3 for curve in curves_one), curves_one
    assert all(math.isfinite(component) for curve in curves_one for point in curve for component in point)
    assert_close(curves_one[0], guide_a, 1e-4, "guide A root, max_neighbors=1")
    assert_close(curves_one[1], guide_b, 1e-4, "guide B root, max_neighbors=1")
    near = [(0.2, 0.0, 0.0), (0.2, 0.0, 0.5), (0.2, 0.0, 1.0)]
    assert_close(curves_one[2], near, 1e-4, "near A ignores the far guide")
    near_b = [(1.6, 0.0, 0.0), (1.6, 0.4, 0.5), (1.6, 0.8, 1.0)]
    assert_close(curves_one[3], near_b, 1e-4, "near B, max_neighbors=1")
    assert interpolated["rerun_delta"] < 1e-6, interpolated["rerun_delta"]
    assert max(
        abs(a - b)
        for curve_a, curve_b in zip(curves_one, interpolated["neighbors_1_again"])
        for point_a, point_b in zip(curve_a, curve_b)
        for a, b in zip(point_a, point_b)
    ) < 1e-6

    curves_four = interpolated["neighbors_4"]
    assert len(curves_four) == 4, curves_four
    # Inverse-distance blend of the two equal-length guides at the midpoint.
    mid = [(1.0, 0.0, 0.0), (1.0, 0.2, 0.5), (1.0, 0.4, 1.0)]
    assert_close(curves_four[3], mid, 1e-3, "midpoint blends both guides")
    # Point at x=0.2 is 0.2 from A and 1.8 from B, so weights are 0.9 and 0.1.
    blended_near = [(0.2, 0.0, 0.0), (0.2, 0.04, 0.5), (0.2, 0.08, 1.0)]
    assert_close(curves_four[2], blended_near, 1e-3, "max_neighbors=4 includes the far guide")
    assert abs(curves_one[2][2][1]) < 1e-4
    assert curves_four[2][2][1] > 0.05
    length_a = math.dist(guide_a[0], guide_a[1]) + math.dist(guide_a[1], guide_a[2])
    length_child = math.dist(curves_one[0][0], curves_one[0][1]) + math.dist(curves_one[0][1], curves_one[0][2])
    assert abs(length_child - length_a) < 1e-4, (length_child, length_a)

    distributed = report["distribute"]
    assert distributed["count"] >= 8, distributed
    assert distributed["finite"] is True, distributed
    assert distributed["rerun_delta"] < 1e-6, distributed
    assert distributed["points"][0] == 3, distributed

    resampled = report["resample"]
    assert resampled["count"] == 1 and resampled["points"] == 2, resampled
    assert_close(resampled["curve"], [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)], 1e-4, "resampled short guide")

    deform = report["deform"]
    assert deform["attachment"]["surface"] == "DeformSurface"
    assert deform["attachment"]["surface_uv_map"] == "UVMap"
    assert "rest_position" in deform["surface_attributes"], deform["surface_attributes"]
    rest = deform["rest"]
    posed = deform["posed"]
    assert_close(rest[0], [(0.25, 0.25, 0.0), (0.25, 0.25, 1.0)], 1e-4, "undeformed strand 0")
    assert_close(rest[1], [(0.1, 0.2, 0.0), (0.1, 0.2, 1.0)], 1e-4, "undeformed strand 1")
    assert_close([posed[0][0]], [(0.25, 0.25, 0.5)], 1e-3, "deformed root 0")
    assert_close([posed[1][0]], [(0.1, 0.2, 0.7)], 1e-3, "deformed root 1")
    normal = tuple(component / math.sqrt(3.0) for component in (1.0, 1.0, 1.0))
    for index, strand in enumerate(posed):
        strand_dir = direction(strand[0], strand[1])
        dot = sum(strand_dir[axis] * normal[axis] for axis in range(3))
        assert dot > 0.999, (index, strand_dir, normal, dot, strand)
        assert all(math.isfinite(component) for point in strand for component in point)

    timing = report["timing"]
    for key in ("interpolate_10k", "interpolate_50k", "deform_10k", "deform_50k"):
        sample = timing[key]
        assert sample["curves"] == sample["requested"], sample
        assert sample["nonfinite"] == 0, sample
        assert sample["eval_s"] > 0.0, sample

    elapsed = time.monotonic() - started
    interp_10 = timing["interpolate_10k"]["eval_s"]
    interp_50 = timing["interpolate_50k"]["eval_s"]
    deform_10 = timing["deform_10k"]["eval_s"]
    deform_50 = timing["deform_50k"]["eval_s"]
    print(
        f"[PASS] test_hair_nodes ({elapsed:.3f}s): "
        f"interpolate 10k={interp_10:.4f}s 50k={interp_50:.4f}s; "
        f"deform 10k={deform_10:.4f}s 50k={deform_50:.4f}s"
    )
    print(
        "evaluation timings (second view-layer update, seconds): "
        f"interpolate_10k={interp_10:.6f} interpolate_50k={interp_50:.6f} "
        f"deform_10k={deform_10:.6f} deform_50k={deform_50:.6f}"
    )
    print(
        "warmup timings (first view-layer update, seconds): "
        f"interpolate_10k={timing['interpolate_10k']['warmup_s']:.6f} "
        f"interpolate_50k={timing['interpolate_50k']['warmup_s']:.6f} "
        f"deform_10k={timing['deform_10k']['warmup_s']:.6f} "
        f"deform_50k={timing['deform_50k']['warmup_s']:.6f}"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_hair_nodes(args.blinder)


if __name__ == "__main__":
    main()
