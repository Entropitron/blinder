#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GNM Body v4 loader, skeletal sampling, and swing-twist math.

The fixture is a synthetic archive. This test does not download weights.

    python3 tests/blinder/gnm_body_math_test.py
    python3 tests/blinder/gnm_body_math_test.py /path/to/blinder
"""

from __future__ import annotations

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

# Columns are the bone frame. The third column is the bone axis, here +Y.
ARM_FRAME = np.array(
    [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]],
    dtype=np.float64,
) if np is not None else None

SKELETAL_MAPPING = (
    np.array(
        [
            [0.20, 0.00, 0.10],
            [0.10, 0.30, 0.00],
            [0.00, 0.40, 0.20],
        ],
        dtype=np.float64,
    )
    if np is not None
    else None
)


def load_gnm():
    """Import the package without executing Blinder's ``_bpy`` startup."""
    modules = ROOT / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    from blinder.gnm import math_core, model, registry, sampler

    return math_core, model, registry, sampler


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
    for offset, name in enumerate(names):
        joints[offset] = (0.01 * offset, 0.02 * offset, 0.0)
    joints[index["left_shoulder"]] = (0.2, 1.4, 0.0)
    joints[index["left_arm"]] = (0.2, 1.0, 0.0)
    joints[index["left_knee"]] = (0.1, 0.4, 0.0)

    orientations = np.repeat(np.eye(3, dtype=np.float64)[None, :, :], len(names), axis=0)
    orientations[index["left_arm"]] = ARM_FRAME
    orientations[index["left_elbow"]] = ARM_FRAME

    helpers = _helpers()
    deformation_names = names + [row[0] for row in helpers]
    control = np.concatenate(
        [np.arange(len(names), dtype=np.int32), np.array([index[row[1]] for row in helpers], dtype=np.int32)]
    )
    drivers = np.full((len(deformation_names),), -1, dtype=np.int32)
    fractions = np.zeros((len(deformation_names),), dtype=np.float64)
    for side in ("left", "right"):
        for segment in ("arm", "leg"):
            drivers[index[f"{side}_{segment}"]] = index[f"{side}_{segment}"]
            fractions[index[f"{side}_{segment}"]] = 0.0
    for offset, (_name, _follow, driver, fraction) in enumerate(helpers):
        drivers[len(names) + offset] = index[driver]
        fractions[len(names) + offset] = fraction

    arm = joints[index["left_arm"]]
    vertices = np.array(
        [
            arm + np.array([0.1, 0.0, 0.0]),
            arm + np.array([0.1, 0.0, 0.0]),
            [0.0, 0.0, 0.0],
            [0.05, 0.0, 0.0],
        ],
        dtype=np.float64,
    )
    deform_weights = np.zeros((len(deformation_names), 4), dtype=np.float64)
    deform_weights[len(names) + [row[0] for row in helpers].index("left_arm_twist_2"), 0] = 1.0
    deform_weights[index["left_arm"], 1] = 1.0
    deform_weights[index["hips"], 2:] = 1.0
    collapsed = np.zeros((len(names), 4), dtype=np.float64)
    collapsed[control] += deform_weights

    identity_dim = len(IDENTITY_NAMES)
    vertex_basis = np.zeros((identity_dim, 4, 3), dtype=np.float64)
    joint_basis = np.zeros((identity_dim, len(names), 3), dtype=np.float64)
    joint_basis[0, index["left_knee"]] = (0.0, -0.05, 0.0)
    expression = np.zeros((1, 4, 3), dtype=np.float64)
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
        quads=np.array([[0, 1, 2, 3]], dtype=np.int32),
        quad_uvs=corner[None, ...],
        joint_names=np.array(names),
        expression_names=np.array(["neutral"]),
        identity_names=np.array(IDENTITY_NAMES),
        skeletal_pca_mapping=SKELETAL_MAPPING,
        rotation_frame=np.array("bone_aligned"),
        bone_aligned_template_joint_orientations=orientations,
        **{
            "deformation_rig/joint_names": np.array(deformation_names),
            "deformation_rig/skinning_weights": deform_weights,
            "deformation_rig/control_joint_indices": control,
            "deformation_rig/twist_driver_indices": drivers,
            "deformation_rig/twist_fractions": fractions,
        },
    )


def write_head(path: Path) -> None:
    template = np.array(
        [
            [0.0, 0.2, 0.1],
            [0.05, 0.2, 0.1],
            [0.05, 0.2, 0.15],
            [0.0, 0.2, 0.15],
        ],
        dtype=np.float64,
    )
    weights = np.zeros((2, 4), dtype=np.float64)
    weights[1, :] = 1.0
    corner = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    np.savez(
        path,
        version=np.array("3.0"),
        variant=np.array("head"),
        template_vertex_positions=template,
        template_joint_positions=np.array([[0.0, 0.0, 0.0], [0.0, 0.2, 0.0]]),
        vertex_identity_basis=np.zeros((1, 4, 3)),
        joint_identity_basis=np.zeros((1, 2, 3)),
        expression_basis=np.zeros((1, 4, 3)),
        skinning_weights=weights,
        joint_parent_indices=np.array([0, 0], dtype=np.int32),
        quads=np.array([[0, 1, 2, 3]], dtype=np.int32),
        quad_uvs=corner[None, ...],
        joint_names=np.array(["neck", "head"]),
        expression_names=np.array(["smile"]),
        pose_correctives_regressor=np.zeros((18, 12), dtype=np.float64),
    )


def test_registry(registry, model) -> None:
    assert registry.VARIANT_FILES["body"] == "gnm_body.npz"
    assert registry.KNOWN_SHA256["gnm_body.npz"] == (
        "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353"
    )
    assert registry.known_hashes("gnm_head.npz") == (
        "2c2a86cfcc511bc636af4f1b5467b36c78fc0af36f9d65f72e28bb69ae62159d",
        "89bfb586614cf9baf7afbbe552877d6e96ea9d1877117fb8d01ebca0b0a2fc44",
    )
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_body_hash_"))
    try:
        forged = directory / "gnm_body.npz"
        np.savez(forged, version=np.array("4.0"))
        try:
            registry.verify_archive(forged)
        except ValueError as exc:
            assert "published archive" in str(exc)
        else:
            raise AssertionError("a renamed synthetic body archive matched the published sha256")
        found = registry.resolve_model(str(directory), "body")
        assert found == forged
        synthetic = directory / "synthetic_body.npz"
        write_body(synthetic)
        registry.verify_archive(synthetic)
        loaded = model.load_model(synthetic)
        assert loaded.variant == "body"
        assert loaded.pose_regressor is None
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_loader_and_sampling(model, sampler) -> None:
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_body_load_"))
    try:
        path = directory / "synthetic_body.npz"
        write_body(path)
        body = model.load_model(path)
        assert model.BodyModel is model.HeadModel
        assert body.rotation_frame == "bone_aligned"
        assert body.identity_names == IDENTITY_NAMES
        assert body.joint_count == 64
        assert body.deformation_joint_count == 88
        assert body.deformation_rig is not None
        assert body.skeletal_pca_mapping is not None
        np.testing.assert_allclose(body.skeletal_pca_mapping, SKELETAL_MAPPING)
        regions = sampler.region_to_component_indices(body.identity_names)
        assert list(regions) == ["skel", "body", "face", "teeth", "hand", "eyes"]
        np.testing.assert_array_equal(regions["skel"], [0, 1, 2])
        np.testing.assert_array_equal(regions["eyes"], [7])

        latent = np.array([1.0, -0.5, 0.25])
        correlated = sampler.sample_skeletal_proportions(latent, body.skeletal_pca_mapping)
        np.testing.assert_allclose(correlated, latent @ SKELETAL_MAPPING, atol=1e-12)
        sigmas = sampler.bone_scale_sigmas(body.skeletal_pca_mapping)
        np.testing.assert_allclose(sigmas, np.linalg.norm(SKELETAL_MAPPING, axis=0), atol=1e-12)

        sampled = sampler.sample_body_identity(body.identity_names, body.skeletal_pca_mapping, 4)
        rng = np.random.default_rng(4)
        expected = np.zeros(len(IDENTITY_NAMES))
        expected[regions["skel"]] = rng.standard_normal(3) @ SKELETAL_MAPPING
        for region in ("body", "face", "teeth", "hand", "eyes"):
            expected[regions[region]] = rng.standard_normal(regions[region].shape[0])
        np.testing.assert_allclose(sampled, expected, atol=1e-12)

        edited = sampler.edit_bone_scale(
            np.zeros(len(IDENTITY_NAMES)),
            body.identity_names,
            body.skeletal_pca_mapping,
            "left_knee",
            1.5,
            units="sigma",
        )
        assert abs(edited[0] - 1.5 * sigmas[0]) < 1e-12
        assert np.count_nonzero(edited) == 1
        raw = sampler.edit_bone_scale(edited, body.identity_names, body.skeletal_pca_mapping, "skel_right_knee", 0.25, units="delta")
        assert abs(raw[1] - 0.25) < 1e-12
        joints = model.posed_joints(body, raw, np.zeros((64, 3)), np.zeros(3))
        knee = body.joint_names.index("left_knee")
        np.testing.assert_allclose(
            joints[knee],
            body.template_joints[knee] + raw[0] * body.joint_basis[0, knee],
            atol=1e-12,
        )
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_rotations_and_skinning(math_core, model) -> None:
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_body_pose_"))
    try:
        path = directory / "synthetic_body.npz"
        write_body(path)
        body = model.load_model(path)
        orientations = body.bone_aligned_template_joint_orientations
        bone = np.zeros((64, 3), dtype=np.float64)
        bone[body.joint_names.index("left_arm")] = (0.3, -0.2, 0.7)
        bone[body.joint_names.index("left_hand")] = (-0.1, 0.4, 0.2)
        world = math_core.bone_aligned_to_world_aligned_rotations(bone, orientations)
        restored = math_core.world_aligned_to_bone_aligned_rotations(world, orientations)
        np.testing.assert_allclose(restored, bone, atol=1e-12)
        arm = body.joint_names.index("left_arm")
        np.testing.assert_allclose(world[arm], ARM_FRAME @ bone[arm], atol=1e-12)

        rest = model.posed_vertices(
            body, np.zeros(body.identity_dim), np.zeros(body.expression_dim), np.zeros((64, 3)), np.zeros(3)
        )
        np.testing.assert_allclose(rest, body.template_vertices, atol=1e-12)

        twist = np.zeros((64, 3), dtype=np.float64)
        twist[arm] = (0.0, 0.0, np.pi / 2.0)
        posed = model.posed_vertices(
            body, np.zeros(body.identity_dim), np.zeros(body.expression_dim), twist, np.zeros(3)
        )
        half = np.pi / 4.0
        offset = np.array([0.1 * np.cos(half), 0.0, -0.1 * np.sin(half)])
        expected = body.template_joints[arm] + offset
        np.testing.assert_allclose(posed[0], expected, atol=1e-8)
        np.testing.assert_allclose(posed[1], body.template_vertices[1], atol=1e-8)

        joints = math_core.bind_joints(body.template_joints, np.zeros(body.identity_dim), body.joint_basis)
        world_twist = math_core.bone_aligned_to_world_aligned_rotations(twist, orientations)
        transforms = math_core.joint_transforms(joints, world_twist, np.zeros(3), body.parents)
        deformation = math_core.deformation_joint_transforms(
            transforms, world_twist, orientations, body.deformation_rig
        )
        assert deformation.shape == (88, 4, 4)
        helper = body.deformation_rig.joint_names.index("left_arm_twist_2")
        elbow_helper = body.deformation_rig.joint_names.index("left_elbow_twist_1")
        assert body.deformation_rig.twist_driver_indices[elbow_helper] == body.joint_names.index("left_hand")
        assert abs(body.deformation_rig.twist_fractions[helper] - 0.5) < 1e-6
        np.testing.assert_allclose(deformation[helper, :3, 3], transforms[arm, :3, 3], atol=1e-12)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_head_unchanged(math_core, model) -> None:
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_body_head_"))
    try:
        path = directory / "synthetic_head.npz"
        write_head(path)
        head = model.load_model(path)
        assert head.rotation_frame == "world_aligned"
        assert head.deformation_rig is None
        assert head.identity_names == ()
        assert head.skeletal_pca_mapping is None
        rotation = np.zeros((2, 3))
        rotation[1, 0] = np.pi / 2.0
        posed = model.posed_vertices(head, np.zeros(1), np.zeros(1), rotation, np.zeros(3))
        legacy = math_core.evaluate(
            head.template_vertices,
            head.template_joints,
            head.identity_basis,
            head.joint_basis,
            head.expression_basis,
            head.weights,
            head.parents,
            np.zeros(1),
            np.zeros(1),
            rotation,
            np.zeros(3),
            head.pose_regressor,
        )
        np.testing.assert_allclose(posed, legacy, atol=0.0)
        np.testing.assert_allclose(posed[0], [0.0, 0.1, 0.0], atol=1e-8)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _run_under_blinder(binary: str) -> None:
    """Re-enter this file with Blender's Python, which provides NumPy."""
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
        proc = subprocess.run([binary, "--python", script_path], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender re-entry failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        if "gnm_body_math_test:" not in proc.stdout:
            raise AssertionError(f"Blender re-entry did not finish the body math check.\nSTDOUT:\n{proc.stdout}")
        print(proc.stdout, end="")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if np is None:
        if not binary:
            print("gnm_body_math_test needs NumPy, or a Blinder binary whose Python has it", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    math_core, model, registry, sampler = load_gnm()
    test_registry(registry, model)
    test_loader_and_sampling(model, sampler)
    test_rotations_and_skinning(math_core, model)
    test_head_unchanged(math_core, model)
    print("gnm_body_math_test: registry, loader, sampling, rotations, and swing-twist passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_body_math_test FAILED: {exc}", file=sys.stderr)
        raise
