#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Capsule-limb biped proof for blinder_autorig.

Usage:
    python3 tests/blinder/autorig_test.py /path/to/blinder
    python3 tests/blinder/autorig_test.py --contract
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_AUTORIG_JSON:"
BIPED_JOINTS = (
    "root", "pelvis", "spine", "chest", "neck", "head",
    "shoulder_l", "upper_arm_l", "forearm_l", "hand_l",
    "shoulder_r", "upper_arm_r", "forearm_r", "hand_r",
    "thigh_l", "shin_l", "foot_l",
    "thigh_r", "shin_r", "foot_r",
)
TOLERANCE_M = 1e-4

INNER = r"""
import json
import math
import os
import struct

import numpy as np

import blinder
import blinder.autorig
from blinder.autorig.checks import vertex_weight_rows
from blinder.autorig.weights import linear_blend_skin

OUT = __OUTDIR_JSON__
NAMES = __NAMES_JSON__
TOLERANCE = 1e-4
MARKER = "BLINDER_AUTORIG_JSON:"


def require(cond, message):
    if not cond:
        raise AssertionError(message)


def capsule():
    blinder.ops.wm.read_factory_settings(use_empty=True)
    parts = []
    parts.append(blinder.create_cylinder(
        "Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False,
    ))
    parts.append(blinder.create_uv_sphere(
        "Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False,
    ))
    arm = (0.0, math.pi / 2.0, 0.0)
    parts.append(blinder.create_cylinder(
        "UpperArmL", radius=0.035, depth=0.18, segments=6,
        location=(-0.20, 0.0, 1.08), rotation=arm, calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "ForearmL", radius=0.03, depth=0.16, segments=6,
        location=(-0.36, 0.0, 1.08), rotation=arm, calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "UpperArmR", radius=0.035, depth=0.18, segments=6,
        location=(0.20, 0.0, 1.08), rotation=arm, calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "ForearmR", radius=0.03, depth=0.16, segments=6,
        location=(0.36, 0.0, 1.08), rotation=arm, calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "ThighL", radius=0.045, depth=0.28, segments=6, location=(-0.08, 0.0, 0.58), calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "ShinL", radius=0.035, depth=0.26, segments=6, location=(-0.08, 0.0, 0.30), calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "ThighR", radius=0.045, depth=0.28, segments=6, location=(0.08, 0.0, 0.58), calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "ShinR", radius=0.035, depth=0.26, segments=6, location=(0.08, 0.0, 0.30), calc_uvs=False,
    ))
    foot = (-math.pi / 2.0, 0.0, 0.0)
    parts.append(blinder.create_cylinder(
        "FootL", radius=0.03, depth=0.12, segments=6,
        location=(-0.08, 0.08, 0.05), rotation=foot, calc_uvs=False,
    ))
    parts.append(blinder.create_cylinder(
        "FootR", radius=0.03, depth=0.12, segments=6,
        location=(0.08, 0.08, 0.05), rotation=foot, calc_uvs=False,
    ))
    blinder.sync()
    vertices = []
    faces = []
    offset = 0
    for obj in parts:
        matrix = obj.matrix_world
        for vert in obj.data.vertices:
            world = matrix @ vert.co
            vertices.append((float(world.x), float(world.y), float(world.z)))
        for poly in obj.data.polygons:
            faces.append([int(index) + offset for index in poly.vertices])
        offset += len(obj.data.vertices)
    blinder.delete(parts)
    mesh = blinder.create_mesh("Biped", vertices, faces)
    blinder.sync()
    require(len(mesh.data.vertices) < 400, f"capsule has {len(mesh.data.vertices)} vertices")
    return mesh


def call(action, dry_run=False):
    result = blinder.autorig.autorig(action=action, dry_run=dry_run, checkpoint=False, seed=0)
    require(result.get("ok") is True, json.dumps(result))
    return result


def weight_report(mesh, arm):
    names = {bone.name for bone in arm.data.bones}
    rows = vertex_weight_rows(mesh, names)
    sum_error = 0.0
    influences = 0
    zero = 0
    for row in rows:
        if not row:
            zero += 1
            sum_error = max(sum_error, 1.0)
            continue
        total = float(np.sum(list(row.values())))
        sum_error = max(sum_error, abs(total - 1.0))
        influences = max(influences, len(row))
    modifiers = [
        mod for mod in mesh.modifiers
        if mod.type == "ARMATURE" and mod.object == arm
    ]
    return {
        "sum_error_max": sum_error,
        "influences_max": influences,
        "zero_weight_verts": zero,
        "armature_modifiers": len(modifiers),
        "vertex_count": len(rows),
    }


def matrix_list(matrix):
    return [[float(matrix[row][col]) for col in range(4)] for row in range(4)]


def bone_arrays(arm):
    names = [bone.name for bone in arm.data.bones]
    rest = []
    pose = []
    for name in names:
        rest.append(matrix_list(arm.data.bones[name].matrix_local))
        pose.append(matrix_list(arm.pose.bones[name].matrix))
    return names, np.array(rest, dtype=np.float64), np.array(pose, dtype=np.float64)


def influence_arrays(mesh, names):
    rows = vertex_weight_rows(mesh, set(names))
    lookup = {name: index for index, name in enumerate(names)}
    index = np.zeros((len(rows), 4), dtype=np.int32)
    weight = np.zeros((len(rows), 4), dtype=np.float64)
    for vertex, row in enumerate(rows):
        items = sorted(row.items(), key=lambda item: -item[1])[:4]
        for slot, (name, value) in enumerate(items):
            index[vertex, slot] = lookup[name]
            weight[vertex, slot] = float(value)
    return index, weight


def rest_armature_points(mesh, arm):
    blinder.sync()
    to_arm = arm.matrix_world.inverted() @ mesh.matrix_world
    points = []
    for vert in mesh.data.vertices:
        point = to_arm @ vert.co
        points.append((float(point.x), float(point.y), float(point.z)))
    return np.array(points, dtype=np.float64)


def evaluated_world(mesh):
    blinder.sync()
    deps = blinder.context.evaluated_depsgraph_get()
    evaluated = mesh.evaluated_get(deps)
    shape = evaluated.to_mesh()
    try:
        matrix = evaluated.matrix_world
        points = []
        for vert in shape.vertices:
            point = matrix @ vert.co
            points.append((float(point.x), float(point.y), float(point.z)))
    finally:
        evaluated.to_mesh_clear()
    return np.array(points, dtype=np.float64)


def lbs_world(mesh, arm):
    names, rest, pose = bone_arrays(arm)
    index, weight = influence_arrays(mesh, names)
    posed = linear_blend_skin(rest_armature_points(mesh, arm), index, weight, rest, pose)
    world = []
    matrix = arm.matrix_world
    from mathutils import Vector
    for point in posed:
        placed = matrix @ Vector((float(point[0]), float(point[1]), float(point[2])))
        world.append((float(placed.x), float(placed.y), float(placed.z)))
    return np.array(world, dtype=np.float64)


def position_error(mesh, arm):
    numpy_points = lbs_world(mesh, arm)
    blender_points = evaluated_world(mesh)
    require(
        len(numpy_points) == len(blender_points),
        f"vertex count numpy {len(numpy_points)} evaluated {len(blender_points)}",
    )
    delta = np.linalg.norm(numpy_points - blender_points, axis=1)
    return float(np.max(delta)) if len(delta) else 0.0


def world_heads(arm):
    heads = {}
    for bone in arm.data.bones:
        if bone.name.endswith("_leaf"):
            continue
        point = arm.matrix_world @ bone.head_local
        heads[bone.name] = [float(point.x), float(point.y), float(point.z)]
    return heads


def head_error(stored, arm):
    current = world_heads(arm)
    missing = [name for name in stored if name not in current]
    require(not missing, f"imported armature is missing {missing}; has {sorted(current)}")
    worst = 0.0
    for name, point in stored.items():
        delta = np.array(point, dtype=np.float64) - np.array(current[name], dtype=np.float64)
        worst = max(worst, float(np.linalg.norm(delta)))
    return worst


def expected_inverse_bind(arm):
    from mathutils import Matrix
    axis = Matrix((
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, -1.0, 0.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    found = {}
    for bone in arm.data.bones:
        if bone.name.endswith("_leaf"):
            continue
        inverse = (axis @ (arm.matrix_world @ bone.matrix_local)).inverted_safe()
        found[bone.name] = matrix_list(inverse)
    return found


def parse_glb_skin(path):
    data = open(path, "rb").read()
    magic, version, length = struct.unpack_from("<III", data, 0)
    require(magic == 0x46546C67 and version == 2, f"not a GLB: magic {magic:#x} version {version}")
    offset = 12
    chunks = {}
    while offset + 8 <= min(length, len(data)):
        chunk_length, chunk_type = struct.unpack_from("<I4s", data, offset)
        offset += 8
        chunks[chunk_type] = data[offset:offset + chunk_length]
        offset += chunk_length
    gltf = json.loads(chunks[b"JSON"].decode("utf-8").rstrip(" \x00"))
    blob = chunks.get(b"BIN\x00", b"")
    skins = gltf.get("skins") or []
    require(skins, "GLB has no skin")
    skin = max(skins, key=lambda item: len(item.get("joints") or []))
    accessor = gltf["accessors"][skin["inverseBindMatrices"]]
    require(accessor.get("componentType") == 5126 and accessor.get("type") == "MAT4", "inverse bind is not float MAT4")
    view = gltf["bufferViews"][accessor["bufferView"]]
    start = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
    stride = int(view.get("byteStride", 64))
    matrices = []
    for index in range(int(accessor["count"])):
        flat = struct.unpack_from("<16f", blob, start + index * stride)
        matrices.append([[flat[col * 4 + row] for col in range(4)] for row in range(4)])
    require(len(skin["joints"]) == len(matrices), "GLB joint count does not match inverse bind matrices")
    joints = []
    for node_index, matrix in zip(skin["joints"], matrices):
        name = gltf["nodes"][node_index].get("name", "")
        if name.endswith("_leaf"):
            continue
        joints.append((name, matrix))
    return joints


def ibm_error(arm, path):
    expected = expected_inverse_bind(arm)
    parsed = dict(parse_glb_skin(path))
    missing = [name for name in expected if name not in parsed]
    require(not missing, f"GLB joints missing {missing}; has {sorted(parsed)}")
    worst = 0.0
    for name, matrix in expected.items():
        other = parsed[name]
        for row in range(4):
            for col in range(4):
                worst = max(worst, abs(matrix[row][col] - other[row][col]))
    return worst, sorted(parsed)


def pick_pair(imported):
    meshes = [obj for obj in imported if obj.type == "MESH"]
    arms = [obj for obj in imported if obj.type == "ARMATURE"]
    require(meshes and arms, "import objects: " + ", ".join(f"{obj.name}:{obj.type}" for obj in imported))
    mesh = meshes[0]
    for candidate in meshes:
        if any(mod.type == "ARMATURE" and mod.object is not None for mod in candidate.modifiers):
            mesh = candidate
            break
    arm = arms[0]
    for mod in mesh.modifiers:
        if mod.type == "ARMATURE" and mod.object is not None:
            arm = mod.object
            break
    return mesh, arm


def round_trip_pose(path, stored_heads):
    imported = blinder.import_asset(path)
    mesh, arm = pick_pair(imported)
    blinder.sync()
    heads = head_error(stored_heads, arm)
    blinder.reset_pose(arm)
    blinder.sync()
    rest = position_error(mesh, arm)
    blinder.set_pose(arm, {"forearm_l": {"rotation_degrees": [30.0, 0.0, 0.0]}})
    blinder.sync()
    posed = position_error(mesh, arm)
    blinder.delete(imported)
    return heads, rest, posed


def main():
    mesh = capsule()
    listed = call({"templates": {}})
    template_names = [item["name"] for item in listed["templates"]]
    for name in ("biped", "quadruped", "bird", "custom"):
        require(name in template_names, f"templates missing {name}: {template_names}")
    dry = call({"create": {"mesh": "Biped", "template": "biped", "name": "BipedRig"}}, dry_run=True)
    require(dry["committed"] is False, "dry_run committed")
    require(dry["joint_names"] == NAMES, f"dry names {dry['joint_names']}")
    require(blinder.data.objects.get("BipedRig") is None, "dry_run created an armature")
    created = call({"create": {"mesh": "Biped", "template": "biped", "name": "BipedRig"}})
    require(created["joint_names"] == NAMES, f"names {created['joint_names']}")
    require(created["bones"] == len(NAMES), f"bone count {created['bones']}")
    arm = blinder.data.objects["BipedRig"]
    require(sum(1 for obj in blinder.data.objects if obj.type == "ARMATURE") == 1, "more than one armature")
    stats = weight_report(mesh, arm)
    require(stats["sum_error_max"] <= TOLERANCE, stats)
    require(stats["influences_max"] <= 4, stats)
    require(stats["zero_weight_verts"] == 0, stats)
    require(stats["armature_modifiers"] == 1, stats)
    checked = call({"check": {"mesh": "Biped", "rig": "BipedRig"}})
    require(checked["verdict"] == "ok", checked)
    require(checked["weights"]["sum_error_max"] <= TOLERANCE, checked["weights"])
    require(checked["weights"]["influences_max"] <= 4, checked["weights"])
    require(checked["weights"]["zero_weight_verts"] == 0, checked["weights"])
    rebound = call({"weights": {"mesh": "Biped", "rig": "BipedRig"}})
    stats = weight_report(mesh, arm)
    require(rebound["weights"]["armature_modifiers"] == 1, rebound["weights"])
    require(stats["armature_modifiers"] == 1, stats)
    require(stats["sum_error_max"] <= TOLERANCE, stats)
    blinder.reset_pose(arm)
    blinder.sync()
    source_rest = position_error(mesh, arm)
    blinder.set_pose(arm, {"forearm_l": {"rotation_degrees": [30.0, 0.0, 0.0]}})
    blinder.sync()
    source_pose = position_error(mesh, arm)
    blinder.reset_pose(arm)
    blinder.sync()
    heads = world_heads(arm)
    glb_path = os.path.join(OUT, "biped.glb")
    usdz_path = os.path.join(OUT, "biped.usdz")
    blinder.export_gltf(
        glb_path,
        targets=[mesh, arm],
        export_format="GLB",
        export_skins=True,
        export_yup=True,
        export_apply=False,
        export_animations=False,
        export_morph=False,
        export_materials="NONE",
        export_influence_nb=4,
        export_all_influences=False,
    )
    ibm, glb_joints = ibm_error(arm, glb_path)
    blinder.export_usd(usdz_path, targets=[mesh, arm])
    glb_heads, glb_rest, glb_pose = round_trip_pose(glb_path, heads)
    usdz_heads, usdz_rest, usdz_pose = round_trip_pose(usdz_path, heads)
    mesh = blinder.data.objects["Biped"]
    arm = blinder.data.objects["BipedRig"]
    before = world_heads(arm)["hand_l"]
    adjusted = call({"adjust": {"rig": "BipedRig", "joints": [{"name": "hand_l", "position": [
        before[0] - 0.02, before[1], before[2],
    ]}]}})
    after = adjusted["heads"]["hand_l"]
    require(abs(after[0] - (before[0] - 0.02)) <= 1e-4, {"before": before, "after": after})
    edited = call({"edit_weights": {"object": "Biped", "bone": "pelvis", "op": "normalize", "region": {"vertices": [0]}}})
    require(edited["committed"] is True, edited)
    saved = call({"template_save": {"rig": "BipedRig", "name": "capsule_biped", "description": "capsule proof"}})
    require(os.path.isfile(saved["path"]), saved)
    document = json.loads(open(saved["path"], encoding="utf-8").read())
    saved_names = [joint["name"] for joint in document["joints"]]
    require(sorted(saved_names) == sorted(NAMES), saved_names)
    removed = call({"remove": {"rig": "BipedRig"}})
    require(blinder.data.objects.get("BipedRig") is None, "armature remained after remove")
    require(not any(mod.type == "ARMATURE" for mod in blinder.data.objects["Biped"].modifiers), "modifier remained")
    report = {
        "ok": True,
        "joint_names": NAMES,
        "bones": len(NAMES),
        "sum_error_max": stats["sum_error_max"],
        "influences_max": stats["influences_max"],
        "zero_weight_verts": stats["zero_weight_verts"],
        "armature_modifiers": stats["armature_modifiers"],
        "armature_count": 1,
        "vertex_count": stats["vertex_count"],
        "check_verdict": checked["verdict"],
        "source_rest_m": source_rest,
        "source_pose_m": source_pose,
        "ibm_error": ibm,
        "glb_joints": glb_joints,
        "glb_head_m": glb_heads,
        "glb_rest_m": glb_rest,
        "glb_pose_m": glb_pose,
        "usdz_head_m": usdz_heads,
        "usdz_rest_m": usdz_rest,
        "usdz_pose_m": usdz_pose,
        "removed": removed["committed"] is True,
    }
    print(MARKER + json.dumps(report))


if __name__ == "__main__":
    main()
"""


def data_dir() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder", "autorig", "data"))


def contract() -> None:
    folder = data_dir()
    biped_path = os.path.join(folder, "biped.json")
    with open(biped_path, encoding="utf-8") as handle:
        biped = json.load(handle)
    names = [joint["name"] for joint in biped["joints"]]
    if names != list(BIPED_JOINTS):
        raise AssertionError(f"biped template names {names}")
    for name in ("quadruped", "bird", "custom"):
        path = os.path.join(folder, f"{name}.json")
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        joints = [joint["name"] for joint in document["joints"]]
        if len(joints) < 4 or len(joints) != len(set(joints)):
            raise AssertionError(f"{name} joints {joints}")
        known = set(joints)
        for joint in document["joints"]:
            parent = joint.get("parent")
            if parent is not None and parent not in known:
                raise AssertionError(f"{name} joint {joint['name']} parent {parent}")


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER):])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_autorig_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_autorig(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_autorig_out_")
    try:
        source = INNER.replace("__OUTDIR_JSON__", json.dumps(tmp)).replace("__NAMES_JSON__", json.dumps(list(BIPED_JOINTS)))
        result = launch_script(blinder_bin, source)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if result.get("ok") is not True:
        raise AssertionError(result)
    if result["joint_names"] != list(BIPED_JOINTS):
        raise AssertionError(result["joint_names"])
    if result["bones"] != len(BIPED_JOINTS):
        raise AssertionError(result["bones"])
    if result["sum_error_max"] > TOLERANCE_M:
        raise AssertionError(result["sum_error_max"])
    if result["influences_max"] > 4 or result["zero_weight_verts"] != 0:
        raise AssertionError(result)
    if result["armature_modifiers"] != 1 or result["armature_count"] != 1:
        raise AssertionError(result)
    if result["vertex_count"] >= 400:
        raise AssertionError(result["vertex_count"])
    if result["check_verdict"] != "ok":
        raise AssertionError(result["check_verdict"])
    if set(result["glb_joints"]) != set(BIPED_JOINTS):
        raise AssertionError(result["glb_joints"])
    for key in ("ibm_error", "source_rest_m", "source_pose_m", "glb_head_m", "glb_rest_m", "glb_pose_m", "usdz_head_m", "usdz_rest_m", "usdz_pose_m"):
        if result[key] > TOLERANCE_M:
            raise AssertionError(f"{key}={result[key]}")
    if result["removed"] is not True:
        raise AssertionError(result)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", nargs="?")
    parser.add_argument("--contract", action="store_true")
    args = parser.parse_args()
    contract()
    if args.contract:
        return
    if not args.blinder:
        parser.error("blinder binary is required")
    test_autorig(args.blinder)


if __name__ == "__main__":
    main()
