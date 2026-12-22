#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GNM Body v4 builder, tool surface, and skinned export.

The fixture is a synthetic archive. This test does not download weights.

    python3 tests/blinder/gnm_body_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

ROOT = Path(__file__).resolve().parents[2]
MARKER = "BLINDER_GNM_BODY_JSON:"

CONTROL_JOINTS = (
    "hips",
    "spine_1",
    "spine_2",
    "spine_3",
    "neck",
    "head",
    "left_eye",
    "right_eye",
    *(
        name
        for side in ("left", "right")
        for name in (
            f"{side}_shoulder",
            f"{side}_arm",
            f"{side}_elbow",
            f"{side}_hand",
            *(
                f"{side}_hand_{finger}_{segment}"
                for finger in ("thumb", "index", "middle", "ring", "pinky")
                for segment in range(1, 5)
            ),
        )
    ),
    *(
        name
        for side in ("left", "right")
        for name in (f"{side}_leg", f"{side}_knee", f"{side}_foot", f"{side}_toe_base")
    ),
)

IDENTITY_NAMES = (
    "skel_left_knee",
    "skel_right_knee",
    "skel_left_elbow",
    "body_000",
    "face_000",
    "teeth_000",
    "hand_000",
    "eyes_000",
)

EXPRESSION_NAMES = ("jaw_drop", "lip_pressor_l", "eyes_closed_l")

ARM_FRAME = (
    np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]], dtype=np.float64)
    if np is not None
    else None
)

SKELETAL_MAPPING = (
    np.array([[0.20, 0.00, 0.10], [0.10, 0.30, 0.00], [0.00, 0.40, 0.20]], dtype=np.float64)
    if np is not None
    else None
)


def load_gnm():
    modules = ROOT / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    from blinder.gnm import model, sampler

    return model, sampler


def _parents() -> dict[str, str]:
    parent = {
        "hips": "hips",
        "spine_1": "hips",
        "spine_2": "spine_1",
        "spine_3": "spine_2",
        "neck": "spine_3",
        "head": "neck",
        "left_eye": "head",
        "right_eye": "head",
    }
    for side in ("left", "right"):
        parent[f"{side}_shoulder"] = "spine_3"
        parent[f"{side}_arm"] = f"{side}_shoulder"
        parent[f"{side}_elbow"] = f"{side}_arm"
        parent[f"{side}_hand"] = f"{side}_elbow"
        for finger in ("thumb", "index", "middle", "ring", "pinky"):
            parent[f"{side}_hand_{finger}_1"] = f"{side}_hand"
            for segment in range(2, 5):
                parent[f"{side}_hand_{finger}_{segment}"] = f"{side}_hand_{finger}_{segment - 1}"
        parent[f"{side}_leg"] = "hips"
        parent[f"{side}_knee"] = f"{side}_leg"
        parent[f"{side}_foot"] = f"{side}_knee"
        parent[f"{side}_toe_base"] = f"{side}_foot"
    return parent


def _helpers() -> list[tuple[str, str, str, float]]:
    rows: list[tuple[str, str, str, float]] = []
    for side in ("left", "right"):
        for segment, driver in (
            ("arm", f"{side}_arm"),
            ("elbow", f"{side}_hand"),
            ("leg", f"{side}_leg"),
            ("knee", f"{side}_foot"),
        ):
            follow = f"{side}_{segment}"
            for step, fraction in ((1, 0.25), (2, 0.50), (3, 0.75)):
                rows.append((f"{side}_{segment}_twist_{step}", follow, driver, fraction))
    return rows


def write_body(path: Path) -> None:
    names = list(CONTROL_JOINTS)
    index = {name: offset for offset, name in enumerate(names)}
    parent_of = _parents()
    parents = np.array([index[parent_of[name]] for name in names], dtype=np.int32)
    joints = np.zeros((len(names), 3), dtype=np.float64)
    for offset in range(len(names)):
        joints[offset] = (0.01 * offset, 0.02 * offset, 0.0)
    joints[index["left_shoulder"]] = (0.2, 1.4, 0.0)
    joints[index["left_arm"]] = (0.2, 1.0, 0.0)
    joints[index["left_knee"]] = (0.1, 0.4, 0.0)
    joints[index["head"]] = (0.0, 1.6, 0.0)

    orientations = np.repeat(np.eye(3, dtype=np.float64)[None, :, :], len(names), axis=0)
    orientations[index["left_arm"]] = ARM_FRAME

    helpers = _helpers()
    deformation_names = names + [row[0] for row in helpers]
    control = np.concatenate(
        [
            np.arange(len(names), dtype=np.int32),
            np.array([index[row[1]] for row in helpers], dtype=np.int32),
        ]
    )
    drivers = np.full((len(deformation_names),), -1, dtype=np.int32)
    fractions = np.zeros((len(deformation_names),), dtype=np.float64)
    for side in ("left", "right"):
        for segment in ("arm", "leg"):
            drivers[index[f"{side}_{segment}"]] = index[f"{side}_{segment}"]
    for offset, (_name, _follow, driver, fraction) in enumerate(helpers):
        drivers[len(names) + offset] = index[driver]
        fractions[len(names) + offset] = fraction

    arm = joints[index["left_arm"]]
    vertices = np.array(
        [
            arm + np.array([0.10, 0.00, 0.00]),
            arm + np.array([0.14, 0.00, 0.00]),
            arm + np.array([0.14, 0.04, 0.00]),
            arm + np.array([0.10, 0.04, 0.00]),
            [0.00, 1.62, 0.04],
            [0.03, 1.62, 0.04],
            [0.03, 1.65, 0.04],
            [0.00, 1.65, 0.04],
            [0.00, 1.54, 0.02],
            [0.03, 1.54, 0.02],
            [0.03, 1.57, 0.02],
            [0.00, 1.57, 0.02],
            [0.00, 1.50, 0.01],
            [0.02, 1.50, 0.01],
            [0.02, 1.52, 0.01],
            [0.00, 1.52, 0.01],
        ],
        dtype=np.float64,
    )
    deform_weights = np.zeros((len(deformation_names), 16), dtype=np.float64)
    deform_weights[len(names) + [row[0] for row in helpers].index("left_arm_twist_2"), 0] = 1.0
    deform_weights[index["left_knee"], 1:4] = 1.0
    deform_weights[index["head"], 4:] = 1.0
    collapsed = np.zeros((len(names), 16), dtype=np.float64)
    collapsed[control] += deform_weights

    identity_dim = len(IDENTITY_NAMES)
    vertex_basis = np.zeros((identity_dim, 16, 3), dtype=np.float64)
    vertex_basis[0, 1:4, 1] = -0.05
    joint_basis = np.zeros((identity_dim, len(names), 3), dtype=np.float64)
    joint_basis[0, index["left_knee"]] = (0.0, -0.05, 0.0)
    expression = np.zeros((len(EXPRESSION_NAMES), 16, 3), dtype=np.float64)
    expression[0, 4, 2] = 0.04
    groups = np.zeros((4, 16), dtype=np.float64)
    groups[0, 0:4] = 1.0
    groups[1, 4:8] = 1.0
    groups[2, 8:12] = 1.0
    groups[3, 12:16] = 1.0
    corner = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    np.savez(
        path,
        version=np.array("4.0"),
        variant=np.array("body"),
        template_vertex_positions=vertices,
        template_joint_positions=joints,
        vertex_identity_basis=vertex_basis,
        joint_identity_basis=joint_basis,
        expression_basis=expression,
        skinning_weights=collapsed,
        joint_parent_indices=parents,
        quads=np.array([[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13, 14, 15]], dtype=np.int32),
        quad_uvs=np.stack([corner, corner, corner, corner]),
        joint_names=np.array(names),
        expression_names=np.array(EXPRESSION_NAMES),
        identity_names=np.array(IDENTITY_NAMES),
        skeletal_pca_mapping=SKELETAL_MAPPING,
        rotation_frame=np.array("bone_aligned"),
        bone_aligned_template_joint_orientations=orientations,
        vertex_group_names=np.array(["skin", "left_eye", "upper_teeth", "tongue"]),
        vertex_groups=groups,
        **{
            "deformation_rig/joint_names": np.array(deformation_names),
            "deformation_rig/skinning_weights": deform_weights,
            "deformation_rig/control_joint_indices": control,
            "deformation_rig/twist_driver_indices": drivers,
            "deformation_rig/twist_fractions": fractions,
        },
    )


def _install_file(source: Path, destination: Path) -> None:
    """Replace one installed file without exposing a partial write to other tests."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    if destination.is_file() and destination.read_bytes() == data:
        return
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.installing")
    temporary.write_bytes(data)
    os.replace(temporary, destination)


def install_package(blinder_bin: str) -> None:
    binary = Path(blinder_bin).resolve()
    candidates = [
        binary.parent / "resources" / "scripts" / "modules" / "blinder",
        binary.parent.parent / "resources" / "scripts" / "modules" / "blinder",
    ]
    destination = next((path for path in candidates if path.is_dir()), None)
    if destination is None:
        return
    source = ROOT / "scripts" / "modules" / "blinder"
    target = destination / "gnm"
    target.mkdir(parents=True, exist_ok=True)
    for path in (source / "gnm").rglob("*"):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        installed = target / path.relative_to(source / "gnm")
        if path.is_dir():
            installed.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            _install_file(path, installed)
    _install_file(source / "production.py", destination / "production.py")


def launch_script(blinder_bin: str, source: str) -> dict:
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_body_script_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = subprocess.run(
            [blinder_bin, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            raise AssertionError(f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        found = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                found = json.loads(line[len(MARKER) :])
        if found is None:
            raise AssertionError(f"missing marker\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return found
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_scene(blinder_bin: str) -> None:
    install_package(blinder_bin)
    model, sampler = load_gnm()
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_body_scene_"))
    try:
        path = directory / "synthetic_body.npz"
        write_body(path)
        body = model.load_model(path)
        sampled = sampler.sample_body_identity(body.identity_names, body.skeletal_pca_mapping, 3)
        twist = [0.0] * (64 * 3)
        arm = body.joint_names.index("left_arm")
        twist[arm * 3 + 2] = float(np.pi / 2.0)
        expected = model.posed_vertices(
            body,
            np.zeros(body.identity_dim),
            np.zeros(body.expression_dim),
            np.asarray(twist, dtype=np.float64).reshape(64, 3),
            np.zeros(3),
        )
        from blinder.gnm import math_core

        expected_blender = math_core.to_blender(expected[0])
        glb = directory / "body.glb"
        usd = directory / "body.usdc"
        usda = directory / "body.usda"
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import blinder
            import numpy as np
            from blinder.gnm.builder import update_head
            from blinder.gnm.lipsync import lipsync
            from blinder.production import TOOLS

            MARKER = {MARKER!r}
            created = TOOLS["blinder_gnm_head"].invoke(
                {{"model": {str(path)!r}, "variant": "body", "blendshapes": "all"}},
                None,
            )
            obj = blinder.data.objects[created["name"]]
            mesh = obj.data
            arm = blinder.data.objects[created["armature"]]
            bones = [bone.name for bone in arm.data.bones]
            groups = [group.name for group in obj.vertex_groups]
            helper = "left_arm_twist_2"
            weight = 0.0
            try:
                weight = obj.vertex_groups[helper].weight(0)
            except RuntimeError:
                weight = 0.0
            rest_helper = np.array(arm.pose.bones[helper].matrix.to_3x3())
            posed = TOOLS["blinder_gnm_update"].invoke(
                {{"name": created["name"], "rotations": {twist!r}}},
                None,
            )
            blinder.context.view_layer.update()
            deps = blinder.context.evaluated_depsgraph_get()
            evaluated = obj.evaluated_get(deps)
            shaped = evaluated.to_mesh()
            world = np.array(evaluated.matrix_world @ shaped.vertices[0].co)
            evaluated.to_mesh_clear()
            posed_helper = np.array(arm.pose.bones[helper].matrix.to_3x3())
            knee = arm.data.bones["left_knee"]
            knee_before = float((np.array(knee.tail_local) - np.array(knee.head_local)).dot(
                np.array(knee.tail_local) - np.array(knee.head_local)
            ))
            knee_head_before = np.array(knee.head_local)
            bounds_before = np.array([point.co[:] for point in mesh.shape_keys.key_blocks["Basis"].data])
            edited = TOOLS["blinder_gnm_update"].invoke(
                {{
                    "name": created["name"],
                    "rotations": [0.0] * {64 * 3},
                    "bone_edits": {{"left_knee": 1.5}},
                    "bone_units": "sigma",
                }},
                None,
            )
            knee_after = np.array(arm.data.bones["left_knee"].head_local)
            bounds_after = np.array([point.co[:] for point in mesh.shape_keys.key_blocks["Basis"].data])
            sampled = TOOLS["blinder_gnm_update"].invoke(
                {{"name": created["name"], "skeletal_sample": True, "seed": 3}},
                None,
            )
            sampled_identity = json.loads(obj["blinder_gnm"])["identity"]
            expressed = update_head(name=created["name"], expression=[1.0, 0.0, 0.0])
            jaw_value = float(mesh.shape_keys.key_blocks["jaw_drop"].value)
            synced = lipsync(
                name=created["name"],
                transcript="a",
                fps=24.0,
                blink=False,
                saccades=False,
                nods=False,
            )
            blinder.ops.export_scene.gltf(
                filepath={str(glb)!r},
                export_format="GLB",
                export_skins=True,
                export_morph=True,
            )
            blinder.ops.wm.usd_export(
                filepath={str(usd)!r},
                export_armatures=True,
                export_shapekeys=True,
            )
            blinder.ops.wm.usd_export(
                filepath={str(usda)!r},
                export_armatures=True,
                export_shapekeys=True,
            )
            print(MARKER + json.dumps({{
                "created": created,
                "posed": posed["ok"],
                "edited": edited["ok"],
                "sampled": sampled["ok"],
                "sampled_identity": sampled_identity,
                "expressed": expressed["ok"],
                "jaw": jaw_value,
                "synced": synced["ok"],
                "sync_shapes": synced["shapes"],
                "polygons": len(mesh.polygons),
                "quads": all(len(poly.vertices) == 4 for poly in mesh.polygons),
                "uvs": len(mesh.uv_layers),
                "materials": [slot.name for slot in mesh.materials],
                "bones": bones,
                "groups": groups,
                "helper_weight": weight,
                "world": world.tolist(),
                "helper_moved": float(np.max(np.abs(posed_helper - rest_helper))),
                "knee_before": knee_head_before.tolist(),
                "knee_after": knee_after.tolist(),
                "bounds_before": bounds_before.tolist(),
                "bounds_after": bounds_after.tolist(),
                "knee_span_before": knee_before,
            }}))
            """,
        )
        assert result["created"]["ok"] is True
        assert result["created"]["name"] == "GNMBody"
        assert result["created"]["variant"] == "body"
        assert len(result["created"]["joints"]) == 64
        assert len(result["created"]["deformation_joints"]) == 88
        assert result["polygons"] == 4
        assert result["quads"] is True
        assert result["uvs"] >= 1
        material_names = " ".join(result["materials"]).lower()
        assert "skin" in material_names
        assert "eye" in material_names
        assert "teeth" in material_names
        assert "tongue" in material_names
        assert len(result["bones"]) == 88
        assert sum(1 for name in result["bones"] if "_twist_" in name) == 24
        assert "left_arm_twist_2" in result["bones"]
        assert "left_arm_twist_2" in result["groups"]
        assert "skin" in result["groups"]
        assert abs(result["helper_weight"] - 1.0) < 1e-5
        np.testing.assert_allclose(result["world"], expected_blender, atol=1e-4)
        assert result["helper_moved"] > 1e-3
        knee_delta = np.linalg.norm(np.asarray(result["knee_after"]) - np.asarray(result["knee_before"]))
        assert knee_delta > 1e-4
        bounds_delta = np.max(np.abs(np.asarray(result["bounds_after"]) - np.asarray(result["bounds_before"])))
        assert bounds_delta > 1e-4
        assert result["sampled"] is True
        np.testing.assert_allclose(result["sampled_identity"], sampled, atol=1e-6)
        assert float(np.max(np.abs(sampled))) > 1e-4
        assert result["expressed"] is True
        assert abs(result["jaw"] - 1.0) < 1e-6
        assert result["synced"] is True
        assert "jaw_drop" in result["sync_shapes"]
        glb_bytes = glb.read_bytes()
        usd_bytes = usd.read_bytes()
        usda_text = usda.read_text(encoding="utf-8", errors="replace")
        assert glb_bytes[:4] == b"glTF"
        assert len(glb_bytes) > 100
        assert len(usd_bytes) > 100
        assert b"left_arm_twist_2" in glb_bytes
        assert "SkelRoot" in usda_text or "Skeleton" in usda_text
        assert "left_arm_twist_2" in usda_text
        print(
            "gnm_body_test: "
            f"bones={len(result['bones'])} quads={result['polygons']} "
            f"glb={len(glb_bytes)}B usd={len(usd_bytes)}B usda={len(usda_text)}B"
        )
        # Sampling is deterministic. The stored identity is checked by reloading the object state
        # through a second update that keeps the sampled coefficients.
        assert sampled.shape == (len(IDENTITY_NAMES),)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_body_host_")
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
            timeout=180,
        )
        if proc.returncode != 0 or "gnm_body_test:" not in proc.stdout:
            raise AssertionError(
                f"Blender re-entry failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if not binary:
        print("gnm_body_test needs a Blinder binary", file=sys.stderr)
        return 1
    if np is None:
        _run_under_blinder(binary)
        return 0
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        _run_under_blinder(binary)
        return 0
    test_scene(binary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_body_test FAILED: {exc}", file=sys.stderr)
        raise
