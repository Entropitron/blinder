#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""USD round-trip for evaluated, animated hair curves and Principled Hair materials.

Builds a UV sphere driven by a 2-bone armature, grooms it with
Generate -> Part -> Shape -> Clump -> Frizz Curl -> Deform Curves on Surface,
and exports an animated .usdc. The default run stays small. Pass ``--bench`` to
time 50,000 Catmull-Rom strands (8 points) for one frame and for 24 deformed frames.

Usage:
    python3 tests/blinder/usd_hair_roundtrip_test.py /path/to/blinder
    python3 tests/blinder/usd_hair_roundtrip_test.py --bench /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from typing import Any


MARKER = "USD_HAIR_REPORT "
POINT_TOLERANCE = 1.0e-4
SURFACE_TOLERANCE = 1.0e-3
WIDTH_TOLERANCE = 1.0e-5
RADIUS_TOLERANCE = 1.0e-5
COLOR_TOLERANCE = 2.0e-4
ROOT_RADIUS = 0.003
TIP_RADIUS = 0.0004
GRAY = ((0.18, 0.18, 0.18), (0.8, 0.8, 0.8))


def hair_roughness_factor(azimuthal: float) -> float:
    x = azimuthal
    return (((((0.245 * x) + 5.574) * x - 10.73) * x + 2.532) * x - 0.215) * x + 5.969


def hair_melanin_reflectance(
    melanin: float,
    redness: float,
    tint: tuple[float, float, float],
    radial: float,
) -> tuple[float, float, float]:
    """Cycles melanin absorption, viewed as exp(-sigma * 2)."""
    melanin = min(1.0, max(0.0, melanin))
    redness = min(1.0, max(0.0, redness))
    melanin_lin = -math.log(max(1.0 - melanin, 0.0001))
    eumelanin = melanin_lin * (1.0 - redness)
    pheomelanin = melanin_lin * redness
    sigma = [
        eumelanin * 0.506 + pheomelanin * 0.343,
        eumelanin * 0.841 + pheomelanin * 0.733,
        eumelanin * 1.653 + pheomelanin * 1.924,
    ]
    factor = hair_roughness_factor(radial) or 1.0
    for index, component in enumerate(tint):
        safe = max(component, 1.0e-5)
        tint_sigma = math.log(safe) / factor
        sigma[index] += tint_sigma * tint_sigma
    return tuple(math.exp(-component * 2.0) for component in sigma)


def hair_absorption_reflectance(
    coefficient: tuple[float, float, float],
) -> tuple[float, float, float]:
    return tuple(math.exp(-max(component, 0.0) * 0.5) for component in coefficient)


def expected_diffuse(groom: dict[str, Any]) -> tuple[float, float, float]:
    if groom["parametrization"] == "MELANIN":
        return hair_melanin_reflectance(
            groom["melanin"],
            groom["redness"],
            tuple(groom["tint"]),
            groom["radial"],
        )
    if groom["parametrization"] == "ABSORPTION":
        return hair_absorption_reflectance(tuple(groom["absorption"]))
    return tuple(groom["color"])


def is_gray(color: list[float] | None) -> bool:
    if color is None or len(color) < 3:
        return True
    return any(all(abs(color[channel] - gray[channel]) < 1.0e-4 for channel in range(3)) for gray in GRAY)


def run_blinder(blinder_bin: str, script: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    tmp = tempfile.mkdtemp(prefix="blinder_usd_hair_")
    script_path = os.path.join(tmp, "usd_hair_roundtrip.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(script)
        return subprocess.run(
            [blinder_bin, "--background", "--factory-startup", "--python", script_path],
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


def check_report(report: dict[str, Any], logs: str) -> None:
    failures: list[str] = list(report.get("errors") or [])
    for name in ("usd_standard", "usd_ascii", "usd_arkit"):
        profile = report["profiles"][name]
        for key in ("export_hair", "export_curves", "export_materials", "generate_preview_surface"):
            if profile.get(key) is not True:
                failures.append(f"{name}.{key} is {profile.get(key)!r}")
    if report["scalp_motion"] <= SURFACE_TOLERANCE:
        failures.append(f"armature did not deform the scalp ({report['scalp_motion']})")

    for groom in report["grooms"]:
        name = groom["name"]
        if groom["curve_count"] <= 0:
            failures.append(f"{name} exported no curves")
            continue
        if groom["points_per_curve"] != 8:
            failures.append(f"{name} points per curve {groom['points_per_curve']}")
        if groom["curve_type_usd"] == "cubic":
            if groom["basis"] != "catmullRom" or groom["wrap"] != "pinned":
                failures.append(f"{name} basis/wrap {groom['basis']} {groom['wrap']}")
            if groom["width_interp"] != "varying":
                failures.append(f"{name} width interpolation {groom['width_interp']}")
        else:
            if groom["curve_type_usd"] != "linear" or groom["wrap"] != "nonperiodic":
                failures.append(f"{name} linear type/wrap {groom['curve_type_usd']} {groom['wrap']}")
            if groom["width_interp"] != "vertex":
                failures.append(f"{name} width interpolation {groom['width_interp']}")
        if groom["time_samples"] != list(range(1, report["frames"] + 1)):
            failures.append(f"{name} time samples {groom['time_samples']}")
        if groom["max_point_error"] >= POINT_TOLERANCE:
            failures.append(f"{name} USD points differ from evaluated curves by {groom['max_point_error']}")
        if groom["max_surface_error"] >= SURFACE_TOLERANCE:
            failures.append(f"{name} roots left the deformed surface by {groom['max_surface_error']}")
        if groom["max_root_motion"] <= SURFACE_TOLERANCE:
            failures.append(f"{name} roots did not follow the animation ({groom['max_root_motion']})")
        if abs(groom["root_radius"] - ROOT_RADIUS) > RADIUS_TOLERANCE:
            failures.append(f"{name} root radius {groom['root_radius']}")
        if abs(groom["tip_radius"] - TIP_RADIUS) > RADIUS_TOLERANCE:
            failures.append(f"{name} tip radius {groom['tip_radius']}")
        if not groom["tip_narrower"]:
            failures.append(f"{name} tip width is not below the root width")
        if groom["max_width_error"] >= WIDTH_TOLERANCE:
            failures.append(f"{name} widths differ from 2*radius by {groom['max_width_error']}")
        for primvar in ("clump_id", "surface_uv_coordinate", "spline_factor", "part_id"):
            if not groom["primvars"].get(primvar):
                failures.append(f"{name} missing primvar {primvar}")
        expected = expected_diffuse(groom)
        for label in ("preview_diffuse", "materialx_diffuse"):
            actual = groom.get(label)
            if is_gray(actual):
                failures.append(f"{name} {label} is default gray {actual}")
                continue
            if actual is None or any(abs(actual[channel] - expected[channel]) > COLOR_TOLERANCE for channel in range(3)):
                failures.append(f"{name} {label} {actual} != {list(expected)}")
        if groom["parametrization"] == "MELANIN" and groom["melanin"] >= 0.8:
            if max(groom["preview_diffuse"]) >= 0.35:
                failures.append(f"{name} dark melanin exported as {groom['preview_diffuse']}")
        if groom["parametrization"] == "MELANIN" and groom["melanin"] <= 0.05:
            if min(groom["preview_diffuse"]) <= 0.55:
                failures.append(f"{name} low melanin exported as {groom['preview_diffuse']}")
        for socket, authored in (
            ("preview_roughness", groom["roughness"]),
            ("preview_clearcoat", groom["coat"]),
            ("preview_ior", groom["ior"]),
        ):
            value = groom.get(socket)
            if value is None or abs(value - authored) > 1.0e-4:
                failures.append(f"{name} {socket} {value} != {authored}")
        imported = groom["imported"]
        if imported["curve_count"] != groom["curve_count"] or imported["point_count"] != groom["point_count"]:
            failures.append(f"{name} reimport counts {imported}")
        if imported["max_radius_error"] >= RADIUS_TOLERANCE:
            failures.append(f"{name} reimport radius error {imported['max_radius_error']}")
        if imported["max_bounds_error"] >= POINT_TOLERANCE:
            failures.append(f"{name} reimport bounds error {imported['max_bounds_error']}")
        if imported["curve_types"] != [groom["curve_type_id"]] * groom["curve_count"]:
            failures.append(f"{name} reimport curve types {imported['curve_types']}")

    delivery = report["delivery"]
    groom_count = len(report["grooms"])
    for key in ("animation", "cameras", "lights", "morphs", "curves", "animated_curves", "curves_with_widths"):
        if key not in delivery:
            failures.append(f"inspect_delivery missing {key}")
    if delivery.get("curves") != groom_count:
        failures.append(f"inspect_delivery curves {delivery.get('curves')} != {groom_count}")
    if delivery.get("animated_curves") != groom_count or delivery.get("curves_with_widths") != groom_count:
        failures.append(f"inspect_delivery curve flags {delivery}")

    topology = report["topology"]
    if topology["frame1_curves"] == topology["frame_last_curves"]:
        failures.append(f"topology driver did not change the curve count: {topology}")
    if "topology changed" not in logs:
        failures.append(f"topology warning was not reported: {topology}")

    if failures:
        raise AssertionError("usd hair round-trip failed:\n- " + "\n- ".join(failures))


def print_bench(bench: dict[str, Any]) -> None:
    rows = (
        ("50000 x 8 x 1 frame", bench["static_ms"], 400.0, bench["static_bytes"], bench["static_curves"]),
        ("50000 x 8 x 24 frames", bench["anim_ms"], 2500.0, bench["anim_bytes"], bench["anim_curves"]),
    )
    print("USD_HAIR_BENCH evaluated Catmull-Rom groom, deformed on an animated surface")
    for label, elapsed, target, size, count in rows:
        status = "PASS" if elapsed < target else "MISS"
        print(
            f"USD_HAIR_BENCH {label}: {elapsed:.1f} ms  target < {target:.0f} ms  {status}  "
            f"curves={count}  bytes={size}"
        )


INNER = r"""
import json
import math
import os
import sys
import tempfile
import time

import blinder
from blinder.delivery import inspect_delivery
from blinder.export import EXPORT_PROFILES
from blinder.nodes import build_geometry_nodes
from blinder.rigging import create_armature
from mathutils import Vector
from pxr import Usd, UsdGeom, UsdShade

MARKER = "USD_HAIR_REPORT "
FRAMES = 12
ROOT_RADIUS = 0.003
TIP_RADIUS = 0.0004


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def view_update():
    blinder.context.view_layer.update()


def evaluated_curves(obj):
    view_update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    data = evaluated.data
    if not hasattr(data, "curves"):
        raise RuntimeError(f"{obj.name} evaluated as {evaluated.type} ({type(data).__name__})")
    return evaluated, data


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


def curve_types(data):
    count = len(data.curves)
    if count == 0:
        return []
    # Catmull Rom is the curves default, so the attribute is omitted when every curve uses it.
    attr = data.attributes.get("curve_type")
    if attr is None:
        return [0] * count
    values = [0] * count
    attr.data.foreach_get("value", values)
    return [int(value) for value in values]


def dist3(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def bounds_of(values):
    xs = values[0::3]
    ys = values[1::3]
    zs = values[2::3]
    return [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]


def world_positions(obj, positions):
    matrix = obj.matrix_world
    world = []
    for index in range(0, len(positions), 3):
        point = matrix @ Vector((positions[index], positions[index + 1], positions[index + 2]))
        world.extend((float(point.x), float(point.y), float(point.z)))
    return world


def add_sphere(name):
    blinder.ops.mesh.primitive_uv_sphere_add(
        segments=24, ring_count=12, radius=1.0, location=(0.0, 0.0, 0.0)
    )
    obj = blinder.context.active_object
    obj.name = name
    obj.data.name = name + "Mesh"
    return obj


def weight_scalp(scalp):
    root = scalp.vertex_groups.new(name="Root")
    tip = scalp.vertex_groups.new(name="Tip")
    for vert in scalp.data.vertices:
        blend = max(0.0, min(1.0, (vert.co.z + 1.0) * 0.5))
        root.add([vert.index], 1.0 - blend, "REPLACE")
        tip.add([vert.index], blend, "REPLACE")


def animate_armature(arm, frames):
    bone = arm.pose.bones["Tip"]
    bone.rotation_mode = "XYZ"
    for frame in range(1, frames + 1):
        angle = 0.7 * (frame - 1) / max(frames - 1, 1)
        bone.rotation_euler = (angle, 0.0, 0.0)
        bone.keyframe_insert("rotation_euler", frame=frame)


def scalp_vertex_motion(scalp, index, frames):
    scene = blinder.context.scene

    def position(frame):
        scene.frame_set(frame)
        _evaluated, mesh = None, None
        depsgraph = blinder.context.evaluated_depsgraph_get()
        evaluated = scalp.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        co = mesh.vertices[index].co.copy()
        evaluated.to_mesh_clear()
        return co

    start = position(1)
    end = position(frames)
    return (end - start).length


def groom_spec(rest_name, uv_name, count, curve_type, seed):
    return {
        "interface": {"inputs": [], "outputs": [{"name": "Geometry", "type": "GEOMETRY"}]},
        "nodes": [
            {
                "id": "info",
                "type": "GeometryNodeObjectInfo",
                "inputs": {"Object": rest_name, "As Instance": False},
            },
            {
                "id": "gen",
                "type": "GeometryNodeBlinderHairGenerate",
                "inputs": {
                    "Count": count,
                    "Points Per Strand": 8,
                    "Length": 0.2,
                    "Length Jitter": 0.0,
                    "Root Radius": ROOT_RADIUS,
                    "Tip Radius": TIP_RADIUS,
                    "Taper Power": 1.0,
                    "Seed": seed,
                    "Curve Type": curve_type,
                    "UV Map": uv_name,
                },
            },
            {"id": "part", "type": "GeometryNodeBlinderHairPart", "inputs": {"Push Strength": 0.0}},
            {
                "id": "shape",
                "type": "GeometryNodeBlinderHairShape",
                "inputs": {
                    "Root Radius": -1.0,
                    "Tip Radius": -1.0,
                    "Gravity Strength": 1.0,
                    "Stiffness": 0.5,
                    "Surface Collision": True,
                },
            },
            {
                "id": "clump",
                "type": "GeometryNodeBlinderHairClump",
                "inputs": {"Clump Strength": 0.2, "Clump Count": 4},
            },
            {
                "id": "frizz",
                "type": "GeometryNodeBlinderHairFrizzCurl",
                "inputs": {"Frizz Amplitude": 0.01, "Curl Amplitude": 0.02, "Curl Turns": 0.5},
            },
            {"id": "deform", "type": "GeometryNodeDeformCurvesOnSurface"},
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["info.Geometry", "gen.Mesh"],
            ["gen.Curves", "part.Curves"],
            ["part.Curves", "shape.Curves"],
            ["info.Geometry", "shape.Surface"],
            ["shape.Curves", "clump.Curves"],
            ["clump.Curves", "frizz.Curves"],
            ["frizz.Curves", "deform.Curves"],
            ["deform.Curves", "out.Geometry"],
        ],
    }


def new_host(name, scalp, uv_name):
    curves = blinder.data.hair_curves.new(name)
    obj = blinder.data.objects.new(name, curves)
    link(obj)
    obj.location = (0.0, 0.0, 0.0)
    curves.surface = scalp
    curves.surface_uv_map = uv_name
    return obj


def attach_groom(name, rest_name, scalp, uv_name, count, curve_type, seed=3):
    host = new_host(name, scalp, uv_name)
    build_geometry_nodes(
        name + "Nodes", groom_spec(rest_name, uv_name, count, curve_type, seed), target=host
    )
    return host


def make_material(name, parametrization, values, ramp_color=None):
    mat = blinder.data.materials.new(name)
    tree = mat.node_tree
    output = None
    for node in list(tree.nodes):
        if node.type == "OUTPUT_MATERIAL":
            output = node
        else:
            tree.nodes.remove(node)
    bsdf = tree.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.parametrization = parametrization
    bsdf.model = "CHIANG"
    sockets = {sock.name: sock for sock in bsdf.inputs}
    for key, value in values.items():
        sock = sockets.get(key)
        if sock is not None and sock.enabled:
            sock.default_value = value
    if ramp_color is not None:
        ramp = tree.nodes.new("ShaderNodeValToRGB")
        ramp.inputs["Fac"].default_value = 0.5
        for element in ramp.color_ramp.elements:
            element.color = (ramp_color[0], ramp_color[1], ramp_color[2], 1.0)
        bsdf.inputs["Color"].default_value = (0.8, 0.8, 0.8, 1.0)
        tree.links.new(ramp.outputs["Color"], bsdf.inputs["Color"])
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat


def assign_material(obj, mat):
    obj.data.materials.append(mat)
    if obj.material_slots:
        obj.material_slots[0].link = "OBJECT"
        obj.material_slots[0].material = mat


def sample_groom(obj, frames):
    scene = blinder.context.scene
    frames_out = []
    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        evaluated, data = evaluated_curves(obj)
        positions, radii, offsets = read_curve_arrays(data)
        depsgraph = blinder.context.evaluated_depsgraph_get()
        surface = obj.data.surface.evaluated_get(depsgraph)
        worst_surface = 0.0
        for curve_index in range(len(offsets) - 1):
            start = offsets[curve_index]
            root = Vector((positions[start * 3], positions[start * 3 + 1], positions[start * 3 + 2]))
            found, location, _normal, _index = surface.closest_point_on_mesh(root, depsgraph=depsgraph)
            if not found:
                worst_surface = 1.0e9
                break
            worst_surface = max(worst_surface, (root - location).length)
        frames_out.append(
            {
                "positions": positions,
                "radii": radii,
                "offsets": offsets,
                "surface_error": worst_surface,
                "matrix": [list(row) for row in evaluated.matrix_world],
            }
        )
    return frames_out


def export_usd(path, start, end, selected):
    scene = blinder.context.scene
    scene.frame_start = start
    scene.frame_end = end
    scene.frame_set(start)
    started = time.perf_counter()
    result = blinder.ops.wm.usd_export(
        filepath=path,
        check_existing=False,
        export_animation=True,
        selected_objects_only=selected,
        evaluation_mode="VIEWPORT",
        convert_orientation=False,
        export_materials=True,
        export_curves=True,
        export_hair=True,
        generate_preview_surface=True,
        generate_materialx_network=True,
        export_uvmaps=True,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if "FINISHED" not in set(result):
        raise RuntimeError(f"usd_export returned {set(result)} for {path}")
    return elapsed_ms


def select_only(obj):
    for other in blinder.context.view_layer.objects:
        other.select_set(other == obj)
    blinder.context.view_layer.objects.active = obj


def shader_color(shader, names):
    for name in names:
        socket = shader.GetInput(name)
        if not socket:
            continue
        value = socket.Get()
        if value is None:
            continue
        try:
            return [float(value[0]), float(value[1]), float(value[2])]
        except Exception:
            continue
    return None


def shader_float(shader, name):
    socket = shader.GetInput(name)
    if not socket:
        return None
    value = socket.Get()
    if value is None:
        return None
    return float(value)


def bound_shaders(prim):
    bound = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
    material = bound[0] if isinstance(bound, tuple) else bound
    shaders = []
    if not material or not material.GetPrim().IsValid():
        return shaders
    for child in Usd.PrimRange(material.GetPrim()):
        shader = UsdShade.Shader(child)
        identifier = shader.GetIdAttr().Get()
        if identifier:
            shaders.append((str(identifier), shader))
    return shaders


def inspect_prim(prim, frames, sample):
    basis = UsdGeom.BasisCurves(prim)
    points_attr = basis.GetPointsAttr()
    time_samples = [int(round(float(sample_time))) for sample_time in points_attr.GetTimeSamples()]
    curve_type = str(basis.GetTypeAttr().Get())
    basis_token = basis.GetBasisAttr().Get()
    wrap_token = basis.GetWrapAttr().Get()
    width_interp = str(basis.GetWidthsInterpolation())
    max_point = 0.0
    max_width = 0.0
    max_surface = 0.0
    root_radius = None
    tip_radius = None
    tip_narrower = True
    motion = 0.0
    first_roots = None
    last_roots = None
    for frame_index, frame in enumerate(frames):
        usd_points = points_attr.Get(float(frame))
        usd_widths = basis.GetWidthsAttr().Get(float(frame))
        positions = sample[frame_index]["positions"]
        radii = sample[frame_index]["radii"]
        offsets = sample[frame_index]["offsets"]
        max_surface = max(max_surface, sample[frame_index]["surface_error"])
        if usd_points is None or len(usd_points) * 3 != len(positions):
            max_point = 1.0e9
        else:
            for index, point in enumerate(usd_points):
                for axis in range(3):
                    max_point = max(max_point, abs(float(point[axis]) - positions[index * 3 + axis]))
        if usd_widths is None or len(usd_widths) != len(radii):
            max_width = 1.0e9
        else:
            for index, radius in enumerate(radii):
                max_width = max(max_width, abs(float(usd_widths[index]) - 2.0 * radius))
            roots = []
            for curve_index in range(len(offsets) - 1):
                start = offsets[curve_index]
                end = offsets[curve_index + 1] - 1
                root_radius = radii[start] if root_radius is None else root_radius
                tip_radius = radii[end] if tip_radius is None else tip_radius
                if not (radii[end] < radii[start] and float(usd_widths[end]) < float(usd_widths[start])):
                    tip_narrower = False
                roots.append((positions[start * 3], positions[start * 3 + 1], positions[start * 3 + 2]))
            if frame_index == 0:
                first_roots = roots
            last_roots = roots
    if first_roots and last_roots:
        motion = max(dist3(start, end) for start, end in zip(first_roots, last_roots))
    primvars = {}
    api = UsdGeom.PrimvarsAPI(prim)
    for name in ("clump_id", "surface_uv_coordinate", "spline_factor", "part_id"):
        primvar = api.GetPrimvar(name)
        primvars[name] = bool(primvar) and primvar.HasAuthoredValue()
    preview = None
    materialx = None
    roughness = clearcoat = ior = None
    for identifier, shader in bound_shaders(prim):
        if identifier == "UsdPreviewSurface" and preview is None:
            preview = shader_color(shader, ("diffuseColor",))
            roughness = shader_float(shader, "roughness")
            clearcoat = shader_float(shader, "clearcoat")
            ior = shader_float(shader, "ior")
        if "open_pbr" in identifier and materialx is None:
            materialx = shader_color(shader, ("base_color", "color"))
    offsets = sample[0]["offsets"]
    return {
        "curve_type_usd": curve_type,
        "basis": "" if basis_token is None else str(basis_token),
        "wrap": "" if wrap_token is None else str(wrap_token),
        "width_interp": width_interp,
        "curve_count": max(len(offsets) - 1, 0),
        "point_count": len(sample[0]["positions"]) // 3,
        "points_per_curve": 0 if len(offsets) < 2 else offsets[1] - offsets[0],
        "time_samples": time_samples,
        "max_point_error": max_point,
        "max_width_error": max_width,
        "max_surface_error": max_surface,
        "max_root_motion": motion,
        "root_radius": root_radius,
        "tip_radius": tip_radius,
        "tip_narrower": tip_narrower,
        "primvars": primvars,
        "preview_diffuse": preview,
        "preview_roughness": roughness,
        "preview_clearcoat": clearcoat,
        "preview_ior": ior,
        "materialx_diffuse": materialx,
    }


def wipe_scene():
    for obj in list(blinder.data.objects):
        blinder.data.objects.remove(obj, do_unlink=True)


def reimport(path, expected):
    wipe_scene()
    blinder.context.scene.frame_set(1)
    result = blinder.ops.wm.usd_import(filepath=path)
    if "FINISHED" not in set(result):
        raise RuntimeError(f"usd_import returned {set(result)}")
    view_update()
    snapshots = []
    for obj in blinder.data.objects:
        if obj.type != "CURVES":
            continue
        _evaluated, data = evaluated_curves(obj)
        positions, radii, offsets = read_curve_arrays(data)
        world = world_positions(obj, positions) if positions else []
        snapshots.append(
            {
                "name": obj.name,
                "curve_count": max(len(offsets) - 1, 0),
                "point_count": len(positions) // 3,
                "radii": radii,
                "bounds": bounds_of(world) if world else None,
                "types": curve_types(data),
            }
        )
    used = set()
    report = {}
    for name, spec in expected.items():
        best = None
        best_error = 1.0e9
        for index, snap in enumerate(snapshots):
            if index in used or snap["bounds"] is None:
                continue
            if snap["curve_count"] != spec["curve_count"]:
                continue
            error = max(abs(snap["bounds"][axis] - spec["bounds"][axis]) for axis in range(6))
            if error < best_error:
                best = index
                best_error = error
        if best is None:
            report[name] = {
                "curve_count": 0,
                "point_count": 0,
                "max_radius_error": 1.0e9,
                "max_bounds_error": 1.0e9,
                "curve_types": None,
                "found": [snap["name"] for snap in snapshots],
            }
            continue
        used.add(best)
        snap = snapshots[best]
        expected_radii = spec["radii"]
        if len(snap["radii"]) != len(expected_radii):
            radius_error = 1.0e9
        else:
            radius_error = max(
                abs(snap["radii"][index] - expected_radii[index]) for index in range(len(expected_radii))
            )
        report[name] = {
            "curve_count": snap["curve_count"],
            "point_count": snap["point_count"],
            "max_radius_error": radius_error,
            "max_bounds_error": best_error,
            "curve_types": snap["types"],
            "found": [snap["name"] for snap in snapshots],
        }
    return report


def topology_case(rest_name, scalp, uv_name, directory):
    host = attach_groom("Topo", rest_name, scalp, uv_name, 16, 0)
    group = host.modifiers[0].node_group
    fcurve = group.nodes["gen"].inputs["Count"].driver_add("default_value")
    fcurve.driver.type = "SCRIPTED"
    fcurve.driver.expression = "16 if frame < 3 else 40"
    scene = blinder.context.scene
    counts = {}
    for frame in (1, 4):
        scene.frame_set(frame)
        _evaluated, data = evaluated_curves(host)
        counts[frame] = len(data.curves)
    select_only(host)
    path = os.path.join(directory, "topology.usdc")
    export_usd(path, 1, 4, True)
    stage = Usd.Stage.Open(path)
    prim = next(prim for prim in stage.Traverse() if prim.GetTypeName() == "BasisCurves")
    counts_attr = UsdGeom.BasisCurves(prim).GetCurveVertexCountsAttr()
    return {
        "frame1_curves": counts[1],
        "frame_last_curves": counts[4],
        "usd_frame1": len(list(counts_attr.Get(1.0))),
        "usd_frame4": len(list(counts_attr.Get(4.0))),
    }


def bench_case(rest_name, scalp, uv_name, directory):
    host = attach_groom("Bench", rest_name, scalp, uv_name, 50000, 0)
    select_only(host)
    static_path = os.path.join(directory, "bench_static.usdc")
    anim_path = os.path.join(directory, "bench_anim.usdc")
    static_ms = export_usd(static_path, 1, 1, True)
    anim_ms = export_usd(anim_path, 1, 24, True)

    def curves_of(path):
        stage = Usd.Stage.Open(path)
        prim = next(prim for prim in stage.Traverse() if prim.GetTypeName() == "BasisCurves")
        basis = UsdGeom.BasisCurves(prim)
        counts = list(basis.GetCurveVertexCountsAttr().Get())
        return {
            "curves": len(counts),
            "points": counts[0] if counts else 0,
            "samples": len(basis.GetPointsAttr().GetTimeSamples()),
            "type": str(basis.GetTypeAttr().Get()),
            "basis": str(basis.GetBasisAttr().Get()),
        }

    static = curves_of(static_path)
    anim = curves_of(anim_path)
    return {
        "static_ms": static_ms,
        "anim_ms": anim_ms,
        "static_bytes": os.path.getsize(static_path),
        "anim_bytes": os.path.getsize(anim_path),
        "static_curves": static["curves"],
        "anim_curves": anim["curves"],
        "static_points": static["points"],
        "anim_samples": anim["samples"],
        "static_type": static["type"],
        "static_basis": static["basis"],
        "anim_type": anim["type"],
        "anim_basis": anim["basis"],
    }


def main():
    errors = []
    scene = blinder.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.render.fps = 24

    profiles = {}
    for name in ("usd_standard", "usd_ascii", "usd_arkit"):
        options = EXPORT_PROFILES[name]["options"]
        profiles[name] = {
            "export_hair": options.get("export_hair"),
            "export_curves": options.get("export_curves"),
            "export_materials": options.get("export_materials"),
            "generate_preview_surface": options.get("generate_preview_surface"),
            "generate_materialx_network": options.get("generate_materialx_network"),
        }

    rest = add_sphere("Rest")
    uv_name = rest.data.uv_layers[0].name
    scalp = rest.copy()
    scalp.data = rest.data
    scalp.name = "Scalp"
    link(scalp)
    weight_scalp(scalp)
    created = create_armature(
        "ScalpRig",
        [
            {"name": "Root", "head": [0.0, 0.0, -1.0], "tail": [0.0, 0.0, 0.0]},
            {
                "name": "Tip",
                "head": [0.0, 0.0, 0.0],
                "tail": [0.0, 0.0, 1.0],
                "parent": "Root",
                "connected": True,
            },
        ],
    )
    arm = blinder.data.objects[created["armature"]]
    modifier = scalp.modifiers.new("Armature", "ARMATURE")
    modifier.object = arm
    modifier.use_vertex_groups = True
    scalp.add_rest_position_attribute = True
    animate_armature(arm, 24)
    top_index = max(range(len(scalp.data.vertices)), key=lambda index: scalp.data.vertices[index].co.z)
    scalp_motion = scalp_vertex_motion(scalp, top_index, FRAMES)

    specs = [
        ("Dark", "MELANIN", 24, 0, 1, {"Melanin": 0.8, "Melanin Redness": 0.1}, None),
        ("Blonde", "MELANIN", 4, 0, 2, {"Melanin": 0.05, "Melanin Redness": 0.2}, None),
        (
            "Auburn",
            "MELANIN",
            4,
            0,
            11,
            {"Melanin": 0.35, "Melanin Redness": 0.9, "Tint": (1.0, 0.4, 0.2, 1.0)},
            None,
        ),
        ("Color", "COLOR", 6, 0, 4, {}, (0.62, 0.18, 0.06)),
        ("Absorption", "ABSORPTION", 4, 0, 5, {"Absorption Coefficient": (0.4, 1.6, 2.4)}, None),
        ("Poly", "COLOR", 4, 1, 6, {"Color": (0.25, 0.55, 0.2, 1.0)}, None),
    ]
    shared = {
        "Roughness": 0.42,
        "Coat": 0.25,
        "IOR": 1.8,
        "Radial Roughness": 0.3,
        "Tint": (1.0, 1.0, 1.0, 1.0),
    }
    hosts = {}
    meta = {}
    for name, parametrization, count, curve_type, seed, values, ramp in specs:
        sockets = dict(shared)
        sockets.update(values)
        host = attach_groom(name, rest.name, scalp, uv_name, count, curve_type, seed)
        assign_material(host, make_material(name + "Mat", parametrization, sockets, ramp))
        hosts[name] = host
        meta[name] = {
            "name": name,
            "parametrization": parametrization,
            "melanin": float(values.get("Melanin", 0.0)),
            "redness": float(values.get("Melanin Redness", 0.0)),
            "tint": list(values.get("Tint", shared["Tint"])[:3]),
            "radial": 0.3,
            "absorption": list(values["Absorption Coefficient"]) if "Absorption Coefficient" in values else None,
            "color": list(ramp) if ramp is not None else list(values.get("Color", (0.0, 0.0, 0.0, 1.0))[:3]),
            "roughness": 0.42,
            "coat": 0.25,
            "ior": 1.8,
            "curve_type_id": curve_type,
        }

    samples = {name: sample_groom(host, FRAMES) for name, host in hosts.items()}
    directory = tempfile.mkdtemp(prefix="usd_hair_")
    path = os.path.join(directory, "groom.usdc")
    export_usd(path, 1, FRAMES, False)
    stage = Usd.Stage.Open(path)
    prims = [prim for prim in stage.Traverse() if prim.GetTypeName() == "BasisCurves"]

    def prim_for(name):
        for prim in prims:
            if name in str(prim.GetPath()).split("/"):
                return prim
        return None

    grooms = []
    for name, spec in meta.items():
        prim = prim_for(name)
        if prim is None:
            errors.append(f"{name} missing from USD, found {[str(prim.GetPath()) for prim in prims]}")
            continue
        inspected = inspect_prim(prim, list(range(1, FRAMES + 1)), samples[name])
        inspected.update(spec)
        grooms.append(inspected)

    delivery = inspect_delivery(path)
    topology = topology_case(rest.name, scalp, uv_name, directory)
    if topology["usd_frame1"] != topology["frame1_curves"] or topology["usd_frame4"] != topology["frame_last_curves"]:
        errors.append(f"USD topology samples {topology}")

    bench = None
    if os.environ.get("BLINDER_USD_HAIR_BENCH") == "1":
        bench = bench_case(rest.name, scalp, uv_name, directory)
        if bench["static_curves"] != 50000 or bench["anim_curves"] != 50000:
            errors.append(f"bench curve count {bench}")
        if bench["static_points"] != 8 or bench["anim_samples"] != 24:
            errors.append(f"bench topology {bench}")
        if bench["static_type"] != "cubic" or bench["static_basis"] != "catmullRom":
            errors.append(f"bench basis {bench}")

    expected_import = {}
    for name, frames in samples.items():
        positions = frames[0]["positions"]
        expected_import[name] = {
            "radii": frames[0]["radii"],
            "bounds": bounds_of(world_positions(hosts[name], positions)),
            "curve_count": len(frames[0]["offsets"]) - 1,
        }
    imported = reimport(path, expected_import)
    for groom in grooms:
        groom["imported"] = imported.get(
            groom["name"],
            {
                "curve_count": 0,
                "point_count": 0,
                "max_radius_error": 1.0e9,
                "max_bounds_error": 1.0e9,
                "curve_types": None,
            },
        )

    report = {
        "frames": FRAMES,
        "scalp_motion": scalp_motion,
        "profiles": profiles,
        "grooms": grooms,
        "delivery": delivery,
        "topology": topology,
        "errors": errors,
        "bench": bench,
        "usd_bytes": os.path.getsize(path),
    }
    print(MARKER + json.dumps(report), flush=True)
    if errors:
        sys.exit(1)


main()
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    parser.add_argument("--bench", action="store_true")
    args = parser.parse_args()
    env = os.environ.copy()
    if args.bench:
        env["BLINDER_USD_HAIR_BENCH"] = "1"
    started = time.monotonic()
    proc = run_blinder(args.blinder, INNER, env)
    logs = f"{proc.stdout}\n{proc.stderr}"
    if MARKER not in proc.stdout:
        raise AssertionError(
            f"usd hair script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    report = extract_report(proc.stdout)
    check_report(report, logs)
    if proc.returncode != 0:
        raise AssertionError(
            f"usd hair script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    for groom in report["grooms"]:
        print(
            f"USD_HAIR {groom['name']}: type={groom['curve_type_usd']} basis={groom['basis']} "
            f"wrap={groom['wrap']} widths={groom['width_interp']} "
            f"point_err={groom['max_point_error']:.3e} surface_err={groom['max_surface_error']:.3e} "
            f"motion={groom['max_root_motion']:.4f} preview={groom['preview_diffuse']} "
            f"materialx={groom['materialx_diffuse']}"
        )
    if report.get("bench"):
        print_bench(report["bench"])
    elapsed = time.monotonic() - started
    print(f"usd_hair_roundtrip_test: ok ({elapsed:.1f}s, usd {report['usd_bytes']} bytes)")


if __name__ == "__main__":
    main()
