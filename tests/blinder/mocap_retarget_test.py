#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mocap retarget: bone mapping, root motion, foot lock, and export.

    python3 tests/blinder/mocap_retarget_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_MIXAMO = {
    "pelvis": "Hips",
    "spine": "Spine",
    "chest": "Spine2",
    "neck": "Neck",
    "head": "Head",
    "thigh_l": "LeftUpLeg",
    "shin_l": "LeftLeg",
    "foot_l": "LeftFoot",
    "thigh_r": "RightUpLeg",
    "shin_r": "RightLeg",
    "foot_r": "RightFoot",
    "upper_arm_l": "LeftArm",
    "forearm_l": "LeftForeArm",
    "hand_l": "LeftHand",
    "upper_arm_r": "RightArm",
    "forearm_r": "RightForeArm",
    "hand_r": "RightHand",
}


def _body():
    import blinder

    parts = [
        blinder.create_cylinder("Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False),
        blinder.create_uv_sphere("Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False),
        blinder.create_cylinder("LegL", radius=0.04, depth=0.7, segments=6, location=(0.08, 0.0, 0.4), calc_uvs=False),
        blinder.create_cylinder("LegR", radius=0.04, depth=0.7, segments=6, location=(-0.08, 0.0, 0.4), calc_uvs=False),
    ]
    objects = []
    for item in parts:
        objects.append(blinder.data.objects[item] if isinstance(item, str) else item)
    bpy_join = objects[0]
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = bpy_join
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = "BipedBody"
    return body


def _source_from_target(target):
    import blinder

    data = blinder.data.armatures.new("MixamoSource")
    arm = blinder.data.objects.new("MixamoSource", data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        created = {}
        for target_name, source_name in _MIXAMO.items():
            if target_name not in target.data.bones:
                continue
            src = target.data.bones[target_name]
            bone = data.edit_bones.new(source_name)
            bone.head = src.head_local
            bone.tail = src.tail_local
            created[target_name] = bone
        for target_name, bone in created.items():
            parent = target.data.bones[target_name].parent
            if parent is not None and parent.name in created:
                bone.parent = created[parent.name]
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")
    arm.animation_data_create()
    action = blinder.data.actions.new("MixamoWalk")
    arm.animation_data.action = action
    hips = arm.pose.bones["Hips"]
    foot = arm.pose.bones["LeftFoot"]
    hips.rotation_mode = "XYZ"
    foot.rotation_mode = "XYZ"
    hips_rest = arm.data.bones["Hips"].matrix_local.inverted()
    foot_rest = arm.data.bones["LeftFoot"].matrix_local.inverted()
    for frame, shift, slide in ((1, 0.0, 0.0), (6, 0.12, 0.03), (12, 0.24, 0.06)):
        # World +Y is forward. A planted left foot also slides in world +X.
        hips.location = hips_rest.to_3x3() @ __import__("mathutils").Vector((0.0, shift, 0.0))
        foot.location = foot_rest.to_3x3() @ __import__("mathutils").Vector((slide, 0.0, 0.0))
        hips.keyframe_insert("location", frame=frame)
        foot.keyframe_insert("location", frame=frame)
    blinder.context.scene.frame_start = 1
    blinder.context.scene.frame_end = 12
    return arm


def _write_bvh(path: Path) -> None:
    path.write_text(
        "\n".join([
            "HIERARCHY",
            "ROOT Hips",
            "{",
            "OFFSET 0.0 0.9 0.0",
            "CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation",
            "JOINT LeftUpLeg",
            "{",
            "OFFSET 0.1 -0.1 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "JOINT LeftLeg",
            "{",
            "OFFSET 0.0 -0.4 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "JOINT LeftFoot",
            "{",
            "OFFSET 0.0 -0.4 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "End Site",
            "{",
            "OFFSET 0.0 -0.05 0.1",
            "}",
            "}",
            "}",
            "}",
            "}",
            "MOTION",
            "Frames: 3",
            "Frame Time: 0.0416667",
            "0 0.9 0 0 0 0  0 0 0  0 0 0  0 0 0",
            "0 0.9 0.1 0 0 0  0 0 0  0 0 0  0 0 0",
            "0 0.9 0.2 0 0 0  0 0 0  0 0 0  0 0 0",
            "",
        ]),
        encoding="utf-8",
    )


def test_retarget() -> None:
    import blinder
    from blinder.autorig import autorig
    from blinder.motion_qa import inspect_motion
    from blinder.retarget import map_bones, parse_bvh, retarget

    blinder.ops.wm.read_factory_settings(use_empty=True)
    body = _body()
    created = autorig(action={"create": {
        "mesh": body.name,
        "template": "biped",
        "name": "BipedRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created
    target = blinder.data.objects["BipedRig"]
    source = _source_from_target(target)
    mapped = map_bones(source, target)
    assert mapped["foot_l"] == "LeftFoot"
    assert mapped["thigh_r"] == "RightUpLeg"
    assert mapped["pelvis"] == "Hips"

    loose = retarget(target=target.name, source=source.name, foot_lock=False, root_scale=1.0)
    assert loose["ok"] is True
    assert loose["mapping"]["foot_l"] == "LeftFoot"
    blinder.context.scene.frame_set(1)
    blinder.context.view_layer.update()
    root_start = (target.matrix_world @ target.pose.bones["pelvis"].head).copy()
    blinder.context.scene.frame_set(12)
    blinder.context.view_layer.update()
    root_end = target.matrix_world @ target.pose.bones["pelvis"].head
    assert abs(float(root_end.y - root_start.y)) > 0.05
    assert loose["root_travel_m"] > 0.05
    locked = retarget(target=target.name, source=source.name, foot_lock=True, root_scale=1.0)
    assert locked["ok"] is True
    assert locked["foot_skate_before_m"] is not None
    assert locked["foot_skate_before_m"] > 1.0
    assert locked["foot_skate_m"] < locked["foot_skate_before_m"] * 0.25
    assert locked["foot_skate_m"] < 0.25

    qa = inspect_motion(armature=target.name, meshes=[body.name], frames={"start": 1, "end": 12})
    assert isinstance(qa, dict)

    with tempfile.TemporaryDirectory(prefix="blinder_mocap_") as tmp:
        bvh = Path(tmp) / "walk.bvh"
        _write_bvh(bvh)
        parsed = parse_bvh(bvh.read_text(encoding="utf-8"))
        assert parsed["joints"][0]["name"] == "Hips"
        assert parsed["joints"][0]["channels"] == [
            "Xposition", "Yposition", "Zposition", "Zrotation", "Xrotation", "Yrotation",
        ]
        assert parsed["joints"][1]["channels"] == ["Zrotation", "Xrotation", "Yrotation"]
        assert parsed["frames"].shape[0] == 3
        bvh_report = retarget(target=target.name, filepath=str(bvh), foot_lock=True)
        assert bvh_report["ok"] is True
        assert bvh_report["mapping"]["pelvis"] == "Hips"
        glb = str(Path(tmp) / "retarget.glb")
        usd = str(Path(tmp) / "retarget.usda")
        blinder.context.scene.frame_start = 1
        blinder.context.scene.frame_end = 12
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            export_animations=True,
            export_skins=True,
        )
        blinder.ops.wm.usd_export(
            filepath=usd,
            export_animation=True,
            export_armatures=True,
        )
        assert Path(glb).stat().st_size > 64
        usd_text = Path(usd).read_text(encoding="utf-8", errors="replace")
        assert "foot_l" in usd_text or "BipedRig" in usd_text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_mocap_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "mocap_retarget_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _load_retarget():
    import importlib.util

    path = ROOT / "scripts/modules/blinder/retarget.py"
    spec = importlib.util.spec_from_file_location("blinder_retarget_pure", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_bvh_channel_order() -> None:
    retarget = _load_retarget()
    with tempfile.TemporaryDirectory(prefix="blinder_mocap_parse_") as tmp:
        bvh = Path(tmp) / "walk.bvh"
        _write_bvh(bvh)
        parsed = retarget.parse_bvh(bvh.read_text(encoding="utf-8"))
        assert parsed["joints"][0]["channels"] == [
            "Xposition", "Yposition", "Zposition", "Zrotation", "Xrotation", "Yrotation",
        ]
        assert parsed["joints"][1]["channels"] == ["Zrotation", "Xrotation", "Yrotation"]
        zxy = retarget.compose_bvh_rotation(
            ["Zrotation", "Xrotation", "Yrotation"],
            [25.0, 40.0, 15.0],
        )
        xyz = retarget.compose_bvh_rotation(
            ["Xrotation", "Yrotation", "Zrotation"],
            [40.0, 15.0, 25.0],
        )
        assert zxy != xyz
        identity = retarget.compose_bvh_rotation(["Zrotation", "Xrotation", "Yrotation"], [0.0, 0.0, 0.0])
        assert identity == (1.0, 0.0, 0.0, 0.0)
        folded = {"".join(ch for ch in alias.lower() if ch.isalnum()) for alias in retarget._ALIASES["paw_l"]}
        assert "frontleftfoot" in folded
        assert "lffoot" in folded
        assert "pawl" in folded
        assert retarget._LEGS[2] == ("shoulder_l", "elbow_l", "carpus_l", "paw_l")
        assert retarget._LEGS[4] == ("hip_l", "stifle_l", "hock_l", "hind_paw_l")


def test_npz_parents() -> None:
    import numpy as np

    retarget = _load_retarget()
    names = ["Hips", "Spine", "Head"]
    with tempfile.TemporaryDirectory(prefix="blinder_mocap_parents_") as tmp:
        missing = Path(tmp) / "missing.npz"
        np.savez(missing, names=np.array(names), positions=np.zeros((2, 3, 3)))
        payload = np.load(missing, allow_pickle=False)
        try:
            retarget._npz_parents(payload, names)
            raise AssertionError("missing npz parents should fail")
        except ValueError as exc:
            assert "missing parents" in str(exc), exc

        numeric = Path(tmp) / "numeric.npz"
        np.savez(numeric, parents=np.array([-1, 0, 1], dtype=np.int32))
        payload = np.load(numeric, allow_pickle=False)
        assert retarget._npz_parents(payload, names) == [-1, 0, 1]

        named = Path(tmp) / "named.npz"
        np.savez(named, parents=np.array(["", "Hips", "Spine"]))
        payload = np.load(named, allow_pickle=False)
        assert retarget._npz_parents(payload, names) == [-1, 0, 1]

        unknown = Path(tmp) / "unknown.npz"
        np.savez(unknown, parents=np.array(["", "Hips", "MissingJoint"]))
        payload = np.load(unknown, allow_pickle=False)
        try:
            retarget._npz_parents(payload, names)
            raise AssertionError("unknown npz parent names should fail")
        except ValueError as exc:
            assert "unknown joint" in str(exc), exc
            assert "MissingJoint" in str(exc), exc


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if binary:
            _run_under_blinder(binary)
            print("mocap_retarget_test: mapping, root motion, foot lock, and export passed")
            return 0
        try:
            import numpy  # noqa: F401
        except ModuleNotFoundError:
            print("mocap_retarget_test: parse and bake skipped without numpy or a Blinder binary")
            return 0
        test_parse_bvh_channel_order()
        test_npz_parents()
        print("mocap_retarget_test: parse_bvh channel order passed; bake skipped without a Blinder binary")
        return 0
    test_parse_bvh_channel_order()
    test_npz_parents()
    test_retarget()
    print("mocap_retarget_test: mapping, root motion, foot lock, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"mocap_retarget_test FAILED: {exc}", file=sys.stderr)
        raise
