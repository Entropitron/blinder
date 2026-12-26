#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bent-limb proof for blinder_pose.

Usage:
    python3 tests/blinder/pose_test.py /path/to/blinder
    python3 tests/blinder/pose_test.py --contract
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
from typing import Any


MARKER = "BLINDER_POSE_JSON:"
VOLUME_LOSS_PCT = 15.0
STRETCH_P99_LIMIT = 1.6
REST_ROUNDTRIP_M = 1e-5
GLB_POSE_DELTA = 0.05
IK_RESIDUAL_M = 1e-2

INNER = r"""
import json
import math
import os
import struct
import sys

import numpy as np

import blinder
import blinder.autorig
from blinder.rig_controls import bake_pose

pose_api = sys.modules["blinder.autorig.pose"]
OUT = __OUTDIR_JSON__
MARKER = "BLINDER_POSE_JSON:"


def require(cond, message):
    if not cond:
        raise AssertionError(message)


def run(action, dry_run=False):
    result = pose_api.pose(action=action, dry_run=dry_run, checkpoint=False, seed=0)
    require(result.get("ok") is True, json.dumps(result))
    return result


def euler_x(arm, bone):
    return math.degrees(float(arm.pose.bones[bone].rotation_euler.x))


def write_delta(mesh, name, tip):
    count = len(mesh.data.vertices)
    data = np.zeros(count * 3, dtype=np.float32)
    data[tip * 3 + 1] = np.float32(0.002)
    existing = mesh.data.attributes.get(name)
    if existing is not None:
        mesh.data.attributes.remove(existing)
    attr = mesh.data.attributes.new(name=name, type="FLOAT_VECTOR", domain="POINT")
    attr.data.foreach_set("vector", data)


def read_accessor(gltf, blob, index):
    accessor = gltf["accessors"][index]
    view = gltf["bufferViews"][accessor["bufferView"]]
    components = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[accessor["type"]]
    require(accessor.get("componentType") == 5126, "animation accessor is not float")
    start = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
    stride = int(view.get("byteStride", components * 4))
    values = []
    for item in range(int(accessor["count"])):
        values.extend(struct.unpack_from("<" + "f" * components, blob, start + item * stride))
    return values


def quat_delta(quat):
    x, y, z, w = quat
    ident = math.sqrt(x * x + y * y + z * z + (w - 1.0) * (w - 1.0))
    neg = math.sqrt(x * x + y * y + z * z + (w + 1.0) * (w + 1.0))
    return min(ident, neg)


def glb_lower_delta(path):
    data = open(path, "rb").read()
    magic, version, length = struct.unpack_from("<III", data, 0)
    require(magic == 0x46546C67 and version == 2, f"not a GLB: magic {magic:#x}")
    offset = 12
    chunks = {}
    while offset + 8 <= min(length, len(data)):
        chunk_length, chunk_type = struct.unpack_from("<I4s", data, offset)
        offset += 8
        chunks[chunk_type] = data[offset:offset + chunk_length]
        offset += chunk_length
    gltf = json.loads(chunks[b"JSON"].decode("utf-8").rstrip(" \x00"))
    blob = chunks.get(b"BIN\x00", b"")
    lower = [
        index for index, node in enumerate(gltf.get("nodes") or [])
        if node.get("name") == "lower"
    ]
    require(lower, "GLB has no lower node")
    best = 0.0
    found = False
    for anim in gltf.get("animations") or []:
        for channel in anim.get("channels") or []:
            target = channel.get("target") or {}
            if target.get("path") != "rotation" or target.get("node") not in lower:
                continue
            found = True
            values = read_accessor(gltf, blob, anim["samplers"][channel["sampler"]]["output"])
            for cursor in range(0, len(values), 4):
                best = max(best, quat_delta(values[cursor:cursor + 4]))
    require(found, "GLB animation has no lower rotation")
    return best


def joint_present(names, want):
    return any(name == want or name.endswith("/" + want) or name.endswith(":" + want) for name in names)


def main():
    blinder.ops.wm.read_factory_settings(use_empty=True)
    fixture = pose_api.limb_fixture()
    require(fixture["vertex_count"] < 64, fixture["vertex_count"])
    mesh = blinder.create_mesh("Limb", fixture["vertices"], fixture["faces"])
    blinder.create_armature("LimbRig", fixture["bones"])
    blinder.bind_skinned(
        "Limb", "LimbRig", method="envelope", max_influences=2, weight_locks=fixture["locks"],
    )
    blinder.sync()
    arm = blinder.data.objects["LimbRig"]
    listed = run({"library": {"op": "list", "template": "limb"}})
    names = [item["name"] for item in listed["poses"]]
    require("bend" in names and "rest" in names, names)
    bent = run({"set": {"rig": "LimbRig", "pose": "bend", "template": "limb"}})
    require(bent["committed"] is True, bent)
    require(abs(euler_x(arm, "lower") - fixture["angle_deg"]) < 0.05, euler_x(arm, "lower"))
    evaluated = run({"evaluate": {"rig": "LimbRig", "mesh": "Limb", "output": "none"}})["evaluated"]
    require(evaluated["volume_valid"] is True, evaluated)
    require(evaluated["volume_ok"] is True, evaluated)
    require(evaluated["stretch_ok"] is True, evaluated)
    require(evaluated["max_disp_m"] > 1e-3, evaluated)
    tip = max(range(len(mesh.data.vertices)), key=lambda index: mesh.data.vertices[index].co.x)
    write_delta(mesh, "posed_edit", tip)
    restored = run({"to_rest": {"rig": "LimbRig", "mesh": "Limb", "posed_deltas": "posed_edit"}})
    require(restored["to_rest"]["singular_verts"] == 0, restored)
    require(restored["to_rest"]["max_err_m"] <= 1e-5, restored["to_rest"])
    saved = run({"library": {"op": "save", "rig": "LimbRig", "name": "held", "template": "limb"}})
    require(os.path.isfile(saved["path"]), saved)
    run({"reset": {"rig": "LimbRig"}})
    require(abs(euler_x(arm, "lower")) < 0.05, euler_x(arm, "lower"))
    run({"library": {"op": "load", "rig": "LimbRig", "name": "held", "template": "limb"}})
    require(abs(euler_x(arm, "lower") - fixture["angle_deg"]) < 0.05, euler_x(arm, "lower"))
    mirrored = run({"library": {"op": "mirror", "template": "biped", "name": "reach"}})
    reach = mirrored["rotations_deg"]["upper_arm_r"]
    require(abs(reach[0] - 15.0) < 1e-6 and abs(reach[1] + 25.0) < 1e-6 and abs(reach[2] + 10.0) < 1e-6, reach)
    blended = run({"library": {"op": "blend", "template": "limb", "from": "rest", "to": "bend", "weight": 0.5}})
    require(abs(blended["rotations_deg"]["lower"][0] - 10.0) < 1e-6, blended)
    exported = os.path.join(OUT, "held.pose.json")
    dumped = run({"library": {"op": "export", "template": "limb", "name": "bend", "path": exported}})
    require(os.path.isfile(dumped["path"]), dumped)
    retargeted = run({"library": {
        "op": "retarget", "template": "limb", "name": "bend", "rig": "LimbRig",
        "mapping": {"lower": "lower"},
    }})
    require(retargeted["committed"] is True, retargeted)
    require(abs(euler_x(arm, "lower") - 20.0) < 0.05, euler_x(arm, "lower"))
    image = run({"from_image": {"rig": "LimbRig", "keypoints": [
        {"joint": "upper", "image_px": [0, 0]},
        {"joint": "lower", "image_px": [40, 10]},
    ]}}, dry_run=True)
    require(image["from_image"]["ambiguous"] is True, image)
    require(image["from_image"]["keypoint_error_px"] < 1e-4, image)
    missing = pose_api.pose(
        action={"from_image": {"rig": "LimbRig", "keypoints": {"estimator": "none"}}},
        checkpoint=False,
    )
    require(missing.get("ok") is False and missing["error"]["code"] == "ESTIMATOR_MISSING", missing)
    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = 1
    scene.frame_set(1)
    baked = bake_pose("LimbRig", 1, 1, bones=["upper", "lower"], channels=["rotation"])
    require(baked["keyframe_count"] > 0, baked)
    glb_path = os.path.join(OUT, "limb.glb")
    usdz_path = os.path.join(OUT, "limb.usdz")
    blinder.export_gltf(
        glb_path,
        targets=[mesh, arm],
        export_format="GLB",
        export_skins=True,
        export_yup=True,
        export_apply=False,
        export_animations=True,
        export_current_frame=False,
        export_morph=False,
        export_materials="NONE",
        export_influence_nb=4,
        export_all_influences=False,
    )
    glb_delta = glb_lower_delta(glb_path)
    require(glb_delta > 0.05, glb_delta)
    blinder.export_usd(usdz_path, targets=[mesh, arm])
    imported = blinder.import_asset(usdz_path)
    arms = [obj for obj in imported if obj.type == "ARMATURE"]
    meshes = [obj for obj in imported if obj.type == "MESH"]
    require(arms and meshes, "USD import missing skin objects")
    usd_names = [bone.name for bone in arms[0].data.bones if not bone.name.endswith("_leaf")]
    usd_upper = joint_present(usd_names, "upper")
    usd_lower = joint_present(usd_names, "lower")
    require(usd_upper and usd_lower, usd_names)
    groups = [group.name for group in meshes[0].vertex_groups]
    mods = [mod.type for mod in meshes[0].modifiers]
    usd_skin = "ARMATURE" in mods or joint_present(groups, "upper") or joint_present(groups, "lower")
    require(usd_skin, {"groups": groups, "modifiers": mods})
    ik = run({"ik": {"rig": "LimbRig", "targets": [{"chain": "lower", "target": [0.17, 0.0, 0.05]}]}})
    require(ik["ik"]["residual_m"] < 1e-2, ik["ik"])
    report = {
        "ok": True,
        "vertex_count": fixture["vertex_count"],
        "angle_deg": fixture["angle_deg"],
        "volume_loss_pct": evaluated["volume_loss_pct"],
        "volume_valid": evaluated["volume_valid"],
        "volume_ok": evaluated["volume_ok"],
        "stretch_p99": evaluated["stretch_p99"],
        "stretch_ok": evaluated["stretch_ok"],
        "max_disp_m": evaluated["max_disp_m"],
        "tolerances": evaluated["tolerances"],
        "to_rest_max_err_m": restored["to_rest"]["max_err_m"],
        "singular_verts": restored["to_rest"]["singular_verts"],
        "library_roundtrip": True,
        "mirror_upper_arm_r": reach,
        "from_image_error_px": image["from_image"]["keypoint_error_px"],
        "baked_keyframes": baked["keyframe_count"],
        "glb_pose_delta": glb_delta,
        "usd_upper": usd_upper,
        "usd_lower": usd_lower,
        "usd_skin": usd_skin,
        "usd_joints": usd_names,
        "ik_residual_m": ik["ik"]["residual_m"],
    }
    print(MARKER + json.dumps(report))


if __name__ == "__main__":
    main()
"""


def data_dir() -> str:
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder", "autorig", "data", "poses")
    )


def load_pose():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules"))
    blinder_path = os.path.join(root, "blinder")
    autorig_path = os.path.join(blinder_path, "autorig")
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [blinder_path]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    if "blinder.autorig" not in sys.modules:
        package = types.ModuleType("blinder.autorig")
        package.__path__ = [autorig_path]
        package.__package__ = "blinder.autorig"
        sys.modules["blinder.autorig"] = package
    name = "blinder.autorig.pose"
    cached = sys.modules.get(name)
    if cached is not None and hasattr(cached, "bent_limb_report"):
        return cached
    spec = importlib.util.spec_from_file_location(name, os.path.join(autorig_path, "pose.py"))
    if spec is None or spec.loader is None:
        raise AssertionError("could not load pose.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _near(actual: float, expected: float, tol: float = 1e-6) -> bool:
    return abs(actual - expected) <= tol


def check_locks(locks: list[dict[str, Any]], vertex_count: int) -> None:
    seen: set[int] = set()
    for lock in locks:
        if set(lock) != {"vertices", "weights"}:
            raise AssertionError(lock)
        if not lock["vertices"]:
            raise AssertionError("empty lock")
        total = 0.0
        for name, weight in lock["weights"].items():
            if type(weight) is not float or not 0.0 < weight <= 1.0:
                raise AssertionError((name, weight, type(weight)))
            total += weight
        if abs(math.fsum(lock["weights"].values()) - 1.0) > 1e-6:
            raise AssertionError(lock["weights"])
        for index in lock["vertices"]:
            if type(index) is not int or index in seen or not 0 <= index < vertex_count:
                raise AssertionError(index)
            seen.add(index)
        _ = total
    if len(seen) != vertex_count:
        raise AssertionError(f"locks cover {len(seen)} of {vertex_count}")


def contract() -> None:
    folder = data_dir()
    expected = {
        ("limb", "bend"),
        ("limb", "rest"),
        ("biped", "rest"),
        ("biped", "reach"),
    }
    found = set()
    documents = {}
    for template, name in expected:
        path = os.path.join(folder, template, f"{name}.pose.json")
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        if document.get("name") != name or document.get("template") != template:
            raise AssertionError(document)
        if not isinstance(document.get("bones"), dict) or not document["bones"]:
            raise AssertionError(document)
        for bone, channels in document["bones"].items():
            rot = channels.get("rot_deg")
            if not isinstance(rot, list) or len(rot) != 3:
                raise AssertionError((bone, channels))
        found.add((template, name))
        documents[(template, name)] = document
    if found != expected:
        raise AssertionError(found)
    bend = documents[("limb", "bend")]["bones"]["lower"]["rot_deg"]
    if not (10.0 <= bend[0] <= 45.0 and bend[1] == 0.0 and bend[2] == 0.0):
        raise AssertionError(bend)
    # The suite runs this file with the system interpreter, which has no numpy.
    # The numeric contract stays on interpreters that can import pose.py. Blender
    # runs the same checks inside INNER.
    try:
        import numpy  # noqa: F401
    except ImportError:
        return
    pose_api = load_pose()
    mirrored = pose_api.mirror_channels(documents[("biped", "reach")]["bones"])
    reach = mirrored["upper_arm_r"]["rot_deg"]
    forearm = mirrored["forearm_r"]["rot_deg"]
    if not (_near(reach[0], 15.0) and _near(reach[1], -25.0) and _near(reach[2], -10.0)):
        raise AssertionError(reach)
    if not (_near(forearm[0], 20.0) and _near(forearm[1], 0.0) and _near(forearm[2], 0.0)):
        raise AssertionError(forearm)
    center = pose_api.mirror_channels({"lower": {"rot_deg": [20.0, 0.0, 0.0]}})
    if center["lower"]["rot_deg"] != [20.0, -0.0, -0.0] and center["lower"]["rot_deg"] != [20.0, 0.0, 0.0]:
        raise AssertionError(center)
    fixture = pose_api.limb_fixture()
    if fixture["vertex_count"] >= 64 or fixture["angle_deg"] != bend[0]:
        raise AssertionError(fixture)
    check_locks(fixture["locks"], fixture["vertex_count"])
    report = pose_api.bent_limb_report()
    if report["vertex_count"] >= 64:
        raise AssertionError(report["vertex_count"])
    if not report["volume_valid"] or not report["volume_ok"] or not report["stretch_ok"]:
        raise AssertionError(report)
    if abs(report["volume_loss_pct"]) > VOLUME_LOSS_PCT or report["stretch_p99"] > STRETCH_P99_LIMIT:
        raise AssertionError(report)
    if report["max_disp_m"] <= 1e-3:
        raise AssertionError(report)
    if report["lbs_match_m"] > 1e-8:
        raise AssertionError(report["lbs_match_m"])
    if report["to_rest_max_err_m"] > REST_ROUNDTRIP_M or report["singular_verts"] != 0:
        raise AssertionError(report)
    if report["tolerances"]["volume_loss_pct"] != VOLUME_LOSS_PCT:
        raise AssertionError(report["tolerances"])
    if report["tolerances"]["stretch_p99"] != STRETCH_P99_LIMIT:
        raise AssertionError(report["tolerances"])
    import numpy as np

    singular = np.repeat(np.eye(4)[None, :, :], 1, axis=0).copy()
    singular[0, 0, 0] = 0.0
    try:
        pose_api.map_to_rest(np.zeros((1, 3)), singular, np.array([[0.01, 0.0, 0.0]]))
    except pose_api.PoseError as exc:
        if exc.code != "SINGULAR_SKIN" or exc.details.get("singular_verts") != 1:
            raise AssertionError(exc.details) from exc
    else:
        raise AssertionError("singular skin was accepted")
    try:
        pose_api.prepare_from_image({"rig": "LimbRig", "keypoints": {"estimator": "none"}})
    except pose_api.PoseError as exc:
        if exc.code != "ESTIMATOR_MISSING":
            raise AssertionError(exc.code) from exc
    else:
        raise AssertionError("estimator was accepted")
    solved = pose_api.prepare_from_image({
        "rig": "LimbRig",
        "keypoints": [
            {"joint": "upper", "image_px": [0, 0]},
            {"joint": "lower", "image_px": [40, 0]},
            {"joint": "tip", "image_px": [40, 30]},
        ],
    })
    if solved["keypoint_error_px"] > 1e-6 or solved["ambiguous"] is not True:
        raise AssertionError(solved)
    if abs(solved["bones"]["lower"]["rot_deg"][2]) > 1e-6:
        raise AssertionError(solved["bones"])
    if abs(solved["bones"]["tip"]["rot_deg"][2] - 90.0) > 1e-4:
        raise AssertionError(solved["bones"])
    print(
        "pose_test contract: ok "
        f"verts={report['vertex_count']} "
        f"volume_loss_pct={report['volume_loss_pct']:.6g} "
        f"stretch_p99={report['stretch_p99']:.6g} "
        f"to_rest_m={report['to_rest_max_err_m']:.3g}"
    )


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
    tmp = tempfile.mkdtemp(prefix="blinder_pose_")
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


def test_pose(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_pose_out_")
    try:
        source = INNER.replace("__OUTDIR_JSON__", json.dumps(tmp))
        result = launch_script(blinder_bin, source)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if result.get("ok") is not True:
        raise AssertionError(result)
    if result["vertex_count"] >= 64:
        raise AssertionError(result["vertex_count"])
    if result["volume_valid"] is not True or result["volume_ok"] is not True or result["stretch_ok"] is not True:
        raise AssertionError(result)
    if abs(result["volume_loss_pct"]) > VOLUME_LOSS_PCT or result["stretch_p99"] > STRETCH_P99_LIMIT:
        raise AssertionError(result)
    if result["tolerances"]["volume_loss_pct"] != VOLUME_LOSS_PCT or result["tolerances"]["stretch_p99"] != STRETCH_P99_LIMIT:
        raise AssertionError(result["tolerances"])
    if result["max_disp_m"] <= 1e-3:
        raise AssertionError(result["max_disp_m"])
    if result["to_rest_max_err_m"] > REST_ROUNDTRIP_M or result["singular_verts"] != 0:
        raise AssertionError(result)
    if result["library_roundtrip"] is not True:
        raise AssertionError(result)
    mirror = result["mirror_upper_arm_r"]
    if not (_near(mirror[0], 15.0) and _near(mirror[1], -25.0) and _near(mirror[2], -10.0)):
        raise AssertionError(mirror)
    if result["baked_keyframes"] <= 0 or result["glb_pose_delta"] <= GLB_POSE_DELTA:
        raise AssertionError(result)
    if not (result["usd_upper"] and result["usd_lower"] and result["usd_skin"]):
        raise AssertionError(result)
    if result["ik_residual_m"] >= IK_RESIDUAL_M:
        raise AssertionError(result["ik_residual_m"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", nargs="?")
    parser.add_argument("--contract", action="store_true")
    args = parser.parse_args()
    if args.contract:
        try:
            import numpy  # noqa: F401
        except ImportError as exc:
            raise SystemExit("pose_test --contract needs numpy") from exc
    contract()
    if args.contract:
        return
    if not args.blinder:
        parser.error("blinder binary is required")
    test_pose(args.blinder)


if __name__ == "__main__":
    main()
