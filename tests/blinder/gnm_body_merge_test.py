#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Quadruped body plus a retargeted snout, then pose and export.

    python3 tests/blinder/gnm_body_merge_test.py
    python3 tests/blinder/gnm_body_merge_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

ROOT = Path(__file__).resolve().parents[2]


def snout():
    """A small open-mouth snout with a back plate, Z-up, facing -Y."""
    ys = np.linspace(0.02, -0.22, 6)
    xs = np.array([-0.03, 0.0, 0.03])
    verts = []
    index = {}
    for side, z in (("upper", 0.012), ("lower", -0.012)):
        for yi, y in enumerate(ys):
            for xi, x in enumerate(xs):
                index[(side, yi, xi)] = len(verts)
                verts.append([x, y, z])
    for name, point in (
        ("hinge_l", [0.04, 0.04, -0.01]),
        ("hinge_r", [-0.04, 0.04, -0.01]),
        ("back", [0.0, 0.08, 0.02]),
        ("eye_l", [0.035, -0.01, 0.05]),
        ("eye_r", [-0.035, -0.01, 0.05]),
        ("ear_l", [0.06, 0.02, 0.09]),
        ("ear_r", [-0.06, 0.02, 0.09]),
    ):
        index[name] = len(verts)
        verts.append(point)
    faces = []
    for side in ("upper", "lower"):
        for yi in range(len(ys) - 1):
            for xi in range(len(xs) - 1):
                faces.append((
                    index[(side, yi, xi)],
                    index[(side, yi, xi + 1)],
                    index[(side, yi + 1, xi + 1)],
                    index[(side, yi + 1, xi)],
                ))
    faces.append((index[("upper", 0, 0)], index[("lower", 0, 0)], index[("lower", 0, 1)], index[("upper", 0, 1)]))
    faces.append((index[("upper", 0, 2)], index[("upper", 0, 1)], index[("lower", 0, 1)], index[("lower", 0, 2)]))
    faces.append((index["hinge_l"], index["back"], index["hinge_r"], index[("upper", 0, 1)]))
    vertices = np.asarray(verts, dtype=np.float64)
    posed = vertices.copy()
    hinge = 0.5 * (vertices[index["hinge_l"]] + vertices[index["hinge_r"]])
    for yi in range(len(ys)):
        for xi in range(len(xs)):
            vid = index[("lower", yi, xi)]
            posed[vid, 2] -= 0.03
    landmarks = {
        "jaw_hinge_left": index["hinge_l"],
        "jaw_hinge_right": index["hinge_r"],
        "chin": index[("lower", len(ys) - 1, 1)],
        "jaw_tip": index[("lower", len(ys) - 1, 1)],
        "nose_tip": index[("upper", len(ys) - 1, 1)],
        "upper_lip_mid": index[("upper", 3, 1)],
        "lower_lip_mid": index[("lower", 3, 1)],
        "upper_lip_left": index[("upper", 3, 2)],
        "upper_lip_right": index[("upper", 3, 0)],
        "lower_lip_left": index[("lower", 3, 2)],
        "lower_lip_right": index[("lower", 3, 0)],
        "mouth_corner_left": index[("upper", 0, 2)],
        "mouth_corner_right": index[("upper", 0, 0)],
        "left_eye_outer": index["eye_l"],
        "left_eye_inner": index["eye_l"],
        "right_eye_outer": index["eye_r"],
        "right_eye_inner": index["eye_r"],
        "ear_l": index["ear_l"],
        "ear_r": index["ear_r"],
    }
    upper = [index[("upper", yi, xi)] for yi in range(len(ys)) for xi in range(len(xs))]
    lower = [index[("lower", yi, xi)] for yi in range(len(ys)) for xi in range(len(xs))]
    _ = hinge
    return vertices, faces, posed, landmarks, upper, lower


def _mesh_object(name, vertices, faces, posed):
    import blinder

    mesh = blinder.data.meshes.new(name + "Mesh")
    mesh.from_pydata(vertices.tolist(), [], [list(face) for face in faces])
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis", from_mix=False)
    for shape in ("jaw_drop", "eyes_look_left_l", "tongue_out"):
        key = obj.shape_key_add(name=shape, from_mix=False)
        for i, co in enumerate(posed):
            key.data[i].co = co
    return obj


def _body_mesh():
    import blinder

    # Standing quadruped volume, Z-up, facing +Y.
    verts = [
        (-0.12, 0.05, 0.15), (0.12, 0.05, 0.15), (0.12, 0.85, 0.15), (-0.12, 0.85, 0.15),
        (-0.12, 0.05, 0.55), (0.12, 0.05, 0.55), (0.12, 0.85, 0.55), (-0.12, 0.85, 0.55),
        (-0.06, 0.85, 0.62), (0.06, 0.85, 0.62), (0.06, 1.05, 0.70), (-0.06, 1.05, 0.70),
    ]
    faces = [
        (0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2),
        (2, 6, 7, 3), (3, 7, 4, 0), (8, 9, 10, 11),
    ]
    mesh = blinder.data.meshes.new("QuadBodyMesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new("QuadBody", mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _world_point(obj):
    import blinder

    blinder.context.view_layer.update()
    evaluated = obj.evaluated_get(blinder.context.evaluated_depsgraph_get())
    return evaluated.matrix_world.translation.copy()


def test_merge_armatures_and_arkit() -> None:
    import blinder
    from blinder.autorig import autorig
    from blinder.gnm.arkit import apply_arkit_aliases, map_arkit
    from blinder.gnm.body_merge import attach_body

    blinder.ops.wm.read_factory_settings(use_empty=True)
    body = _body_mesh()
    created = autorig(action={"create": {
        "mesh": body.name,
        "template": "quadruped",
        "name": "MergeRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True
    vertices, faces, posed, landmarks, upper, lower = snout()
    face = _mesh_object("MergeFace", vertices, faces, vertices)
    face.shape_key_add(name="eyes_closed_l", from_mix=False)
    mapped = map_arkit([block.name for block in face.data.shape_keys.key_blocks])
    assert mapped["mapped"]["jawOpen"] == "jaw_drop"
    assert mapped["mapped"]["eyeBlinkLeft"] == "eyes_closed_l"
    assert "cheekPuff" in mapped["unmapped"]
    aliased = apply_arkit_aliases(face.name)
    assert "jawOpen" in aliased["created"]
    assert "eyeBlinkLeft" in face.data.shape_keys.key_blocks
    attached = attach_body(face=face.name, body_rig="MergeRig", body_mesh=body.name, merge_armatures=True)
    assert attached["ok"] is True and attached["merged"] is True, attached
    assert attached["armatures"] == ["MergeRig"]
    removed = attached.get("removed_face_armature")
    assert removed and blinder.data.objects.get(removed) is None
    rig = blinder.data.objects["MergeRig"]
    assert any(name in rig.data.bones for name in ("jaw", "face_jaw", "head"))
    modifier = next(item for item in face.modifiers if item.type == "ARMATURE")
    assert modifier.object == rig
    _ = (posed, landmarks, upper, lower)


def test_merge_pose_and_export() -> None:
    import blinder
    from blinder.autorig import autorig
    from blinder.gnm.body_merge import attach_body
    from blinder.gnm.deform_transfer import retarget
    from blinder.groom import groom_on_surface

    blinder.ops.wm.read_factory_settings(use_empty=True)
    body = _body_mesh()
    created = autorig(action={"create": {
        "mesh": body.name,
        "template": "quadruped",
        "name": "QuadRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True
    assert "head" in blinder.data.objects["QuadRig"].data.bones

    vertices, faces, posed, landmarks, upper, lower = snout()
    _mesh_object("SnoutSource", vertices, faces, posed)
    face = _mesh_object("SnoutFace", vertices, faces, vertices)
    report = retarget(
        target_object=face.name,
        landmarks=landmarks,
        source_object="SnoutSource",
        source_landmarks=landmarks,
        shapes=["jaw_drop", "eyes_look_left_l", "tongue_out"],
        seam_masks={"upper_lip": upper, "lower_lip": lower},
        jaw_bone=True,
        creature_bones=True,
    )
    assert report["ok"] is True
    shapes_before = [block.name for block in face.data.shape_keys.key_blocks]
    face_arm_name = None
    for modifier in face.modifiers:
        if modifier.type == "ARMATURE":
            face_arm_name = modifier.object.name
    assert face_arm_name
    face_arm = blinder.data.objects[face_arm_name]
    parents_before = {
        bone.name: bone.parent.name if bone.parent else ""
        for bone in face_arm.data.bones
    }
    groom = groom_on_surface(face.name, count=4, points=3, length=0.02, seed=1, groom_name="SnoutGroom")
    groom_obj = blinder.data.objects[groom["groom"]]

    attached = attach_body(
        face=face.name,
        body_rig="QuadRig",
        body_mesh=body.name,
        groom=groom_obj.name,
    )
    assert attached["ok"] is True
    assert face_arm.parent == blinder.data.objects["QuadRig"]
    assert face_arm.parent_type == "BONE"
    assert face_arm.parent_bone == "head"
    assert [block.name for block in face.data.shape_keys.key_blocks] == shapes_before
    parents_after = {
        bone.name: bone.parent.name if bone.parent else ""
        for bone in face_arm.data.bones
    }
    assert parents_after == parents_before
    assert parents_after["jaw"] == "head"
    assert parents_after["tongue"] == "jaw"
    assert parents_after["eye_l"] == "head"
    assert groom_obj.data.surface == face
    assert groom_obj.parent == face

    rest = _world_point(face)
    rig = blinder.data.objects["QuadRig"]
    head = rig.pose.bones["head"]
    head.rotation_mode = "XYZ"
    head.rotation_euler = (0.0, 0.0, 0.0)
    head.keyframe_insert("rotation_euler", frame=1)
    leg = rig.pose.bones["shoulder_l"]
    leg.rotation_mode = "XYZ"
    leg.rotation_euler = (0.0, 0.0, 0.0)
    leg.keyframe_insert("rotation_euler", frame=1)
    head.rotation_euler = (0.45, 0.0, 0.2)
    head.keyframe_insert("rotation_euler", frame=8)
    leg.rotation_euler = (0.35, 0.0, 0.0)
    leg.keyframe_insert("rotation_euler", frame=8)
    jaw = face_arm.pose.bones["jaw"]
    jaw.rotation_mode = "XYZ"
    jaw.rotation_euler = (0.25, 0.0, 0.0)
    jaw.keyframe_insert("rotation_euler", frame=8)
    face.data.shape_keys.key_blocks["jaw_drop"].value = 0.0
    face.data.shape_keys.key_blocks["jaw_drop"].keyframe_insert("value", frame=1)
    face.data.shape_keys.key_blocks["jaw_drop"].value = 0.6
    face.data.shape_keys.key_blocks["jaw_drop"].keyframe_insert("value", frame=8)
    blinder.context.scene.frame_set(8)
    posed_at = _world_point(face)
    assert (posed_at - rest).length > 0.01
    assert groom_obj.data.surface == face
    assert [block.name for block in face.data.shape_keys.key_blocks] == shapes_before

    with tempfile.TemporaryDirectory(prefix="blinder_body_merge_") as tmp:
        glb = str(Path(tmp) / "merge.glb")
        usd = str(Path(tmp) / "merge.usda")
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            export_animations=True,
            export_morph=True,
            export_skins=True,
        )
        blinder.ops.wm.usd_export(
            filepath=usd,
            export_animation=True,
            export_shapekeys=True,
            export_armatures=True,
        )
        glb_bytes = Path(glb).read_bytes()
        usd_text = Path(usd).read_text(encoding="utf-8", errors="replace")
    assert b"jaw_drop" in glb_bytes
    assert b"jaw" in glb_bytes
    assert "jaw" in usd_text or "jaw_drop" in usd_text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_body_merge_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.path.insert(0, {str(ROOT / "tests" / "blinder")!r})
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "gnm_body_merge_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if np is None or "blinder" not in sys.modules or not hasattr(sys.modules.get("blinder"), "data"):
        try:
            import blinder
            inside = hasattr(blinder, "data")
        except ModuleNotFoundError:
            inside = False
        if not inside:
            if not binary:
                print("gnm_body_merge_test needs a Blinder binary", file=sys.stderr)
                return 1
            _run_under_blinder(binary)
            print("gnm_body_merge_test: quadruped snout merge, pose, and export passed")
            return 0
    test_merge_pose_and_export()
    test_merge_armatures_and_arkit()
    print("gnm_body_merge_test: quadruped snout merge, pose, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_body_merge_test FAILED: {exc}", file=sys.stderr)
        raise
