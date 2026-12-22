# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""NumPy evaluation of a GNM head or body.

The mesh is the published linear model: template plus identity and expression
bases, pose-corrective offsets, then linear blend skinning. GNM is Y-up.
Blender receives the same points after a fixed root rotation into Z-up metres.

GNM Body v4 stores bone-aligned axis-angle rotations and an optional
swing-twist deformation rig. Those helpers follow the Apache-2.0 Google GNM
reference (`gnm/shape/gnm_deformation_rig.py`, `gnm/shape/gnm_xnp.py`).
Copyright 2026 Google LLC. Licensed under the Apache License, Version 2.0.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Column vector (x, y, z) in Y-up becomes (x, -z, y) in Z-up.
TO_BLENDER = np.array(
    [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]],
    dtype=np.float64,
)

_AXIS_EPSILON = 1e-12


def to_blender(points: np.ndarray) -> np.ndarray:
    """Map Y-up points to Blender Z-up. Leading dimensions are preserved."""
    array = np.asarray(points, dtype=np.float64)
    return np.matmul(array, TO_BLENDER.T)


def from_blender(points: np.ndarray) -> np.ndarray:
    """Inverse of :func:`to_blender`."""
    array = np.asarray(points, dtype=np.float64)
    return np.matmul(array, TO_BLENDER)


def axis_angle_to_matrix(axis_angle: np.ndarray) -> np.ndarray:
    """Rodrigues map from axis-angle ``(..., 3)`` to rotation matrices."""
    raw = np.asarray(axis_angle, dtype=np.float64)
    flat = raw.reshape(-1, 3)
    out = np.empty((flat.shape[0], 3, 3), dtype=np.float64)
    eye = np.eye(3, dtype=np.float64)
    for index, vector in enumerate(flat):
        theta = float(np.linalg.norm(vector))
        if theta < _AXIS_EPSILON:
            out[index] = eye
            continue
        axis = vector / theta
        skew = np.array(
            [
                [0.0, -axis[2], axis[1]],
                [axis[2], 0.0, -axis[0]],
                [-axis[1], axis[0], 0.0],
            ],
            dtype=np.float64,
        )
        sin_theta = np.sin(theta)
        cos_theta = np.cos(theta)
        out[index] = eye + sin_theta * skew + (1.0 - cos_theta) * (skew @ skew)
    return out.reshape(raw.shape[:-1] + (3, 3))


def apply_basis(coefficients: np.ndarray, basis: np.ndarray) -> np.ndarray:
    """``coefficients (I,)`` times ``basis (I, N, 3)`` -> ``(N, 3)``."""
    coeffs = np.asarray(coefficients, dtype=np.float64)
    return np.einsum("i,ijk->jk", coeffs, np.asarray(basis, dtype=np.float64))


def bind_vertices(
    template: np.ndarray,
    identity: np.ndarray,
    identity_basis: np.ndarray,
    expression: np.ndarray,
    expression_basis: np.ndarray,
) -> np.ndarray:
    """Template plus identity and expression displacements."""
    return (
        np.asarray(template, dtype=np.float64)
        + apply_basis(identity, identity_basis)
        + apply_basis(expression, expression_basis)
    )


def bind_joints(
    template: np.ndarray,
    identity: np.ndarray,
    identity_basis: np.ndarray,
) -> np.ndarray:
    """Template joints plus the identity regressor."""
    return np.asarray(template, dtype=np.float64) + apply_basis(identity, identity_basis)


def pose_correctives(
    rotations: np.ndarray,
    regressor: np.ndarray | None,
    vertex_count: int,
) -> np.ndarray:
    """Vertex offsets from ``(R - I)`` features. ``regressor`` is ``(9J, 3V)``."""
    if regressor is None:
        return np.zeros((vertex_count, 3), dtype=np.float64)
    matrices = axis_angle_to_matrix(rotations)
    features = (matrices - np.eye(3, dtype=np.float64)).reshape(-1)
    table = np.asarray(regressor, dtype=np.float64)
    if table.shape[0] != features.shape[0]:
        raise ValueError(
            f"pose corrective regressor has {table.shape[0]} rows, expected {features.shape[0]}"
        )
    if table.shape[1] != vertex_count * 3:
        raise ValueError(
            f"pose corrective regressor has {table.shape[1]} columns, expected {vertex_count * 3}"
        )
    return (features @ table).reshape(vertex_count, 3)


def joint_transforms(
    joints: np.ndarray,
    rotations: np.ndarray,
    translation: np.ndarray,
    parents: np.ndarray,
) -> np.ndarray:
    """World 4x4 joint transforms. ``parents[0]`` is ignored."""
    joints = np.asarray(joints, dtype=np.float64)
    parents = np.asarray(parents, dtype=np.int32)
    matrices = axis_angle_to_matrix(rotations)
    count = joints.shape[0]
    if parents.shape[0] != count or matrices.shape[0] != count:
        raise ValueError("joints, rotations, and parents must share a joint count")
    local = np.zeros((count, 4, 4), dtype=np.float64)
    local[:, 3, 3] = 1.0
    local[:, :3, :3] = matrices
    local[0, :3, 3] = joints[0] + np.asarray(translation, dtype=np.float64)
    for index in range(1, count):
        parent = int(parents[index])
        local[index, :3, 3] = joints[index] - joints[parent]
    world = np.empty_like(local)
    world[0] = local[0]
    for index in range(1, count):
        world[index] = world[int(parents[index])] @ local[index]
    return world


def linear_blend_skinning(
    vertices: np.ndarray,
    joints: np.ndarray,
    transforms: np.ndarray,
    weights: np.ndarray,
) -> np.ndarray:
    """Skin ``vertices (V, 3)`` with weights ``(J, V)`` and world transforms."""
    rotation = transforms[:, :3, :3]
    translation = transforms[:, :3, 3]
    rotated_joints = np.einsum("jab,jb->ja", rotation, joints)
    bind_to_world = translation - rotated_joints
    blended_rotation = np.einsum("jv,jab->vab", weights, rotation)
    blended_translation = np.einsum("jv,ja->va", weights, bind_to_world)
    return np.einsum("vab,vb->va", blended_rotation, vertices) + blended_translation


# Value of ``DeformationRig.twist_driver_indices`` for joints without twist.
NO_TWIST_DRIVER = -1

# Prefix of the five deformation-rig arrays stored in a GNM Body ``.npz``.
DEFORMATION_RIG_PREFIX = "deformation_rig/"

# Squared half-angle below which the swing-twist quaternion uses a Taylor
# expansion. Matches the Google GNM reference threshold.
_SMALL_HALF_ANGLE_SQUARED = 1e-5

_DEFORMATION_RIG_FIELDS = (
    "joint_names",
    "skinning_weights",
    "control_joint_indices",
    "twist_driver_indices",
    "twist_fractions",
)


@dataclass(frozen=True)
class DeformationRig:
    """D skinning joints that follow J control joints, with optional twist."""

    joint_names: tuple[str, ...]
    skinning_weights: np.ndarray
    control_joint_indices: np.ndarray
    twist_driver_indices: np.ndarray
    twist_fractions: np.ndarray

    @property
    def num_control_joints(self) -> int:
        return _leading_control_count(self.control_joint_indices)

    @property
    def num_deformation_joints(self) -> int:
        return len(self.joint_names)

    @property
    def has_helper_joints(self) -> bool:
        return self.num_deformation_joints > self.num_control_joints


def _leading_control_count(indices: np.ndarray) -> int:
    count = 0
    for index, value in enumerate(np.asarray(indices).reshape(-1)):
        if int(value) != index:
            break
        count += 1
    return count


def _as_names(values) -> tuple[str, ...]:
    names: list[str] = []
    for item in np.asarray(values).reshape(-1):
        if isinstance(item, bytes):
            names.append(item.decode("utf-8"))
        else:
            names.append(str(item))
    return tuple(names)


def load_deformation_rig(archive, vertex_count: int, joint_names: tuple[str, ...]) -> DeformationRig | None:
    """Read the flattened ``deformation_rig/`` arrays, or ``None`` when absent."""
    present = [key for key in archive.files if key.startswith(DEFORMATION_RIG_PREFIX)]
    if not present:
        return None
    expected = {f"{DEFORMATION_RIG_PREFIX}{field}" for field in _DEFORMATION_RIG_FIELDS}
    unknown = sorted(key for key in present if key not in expected)
    if unknown:
        raise ValueError(f"unknown deformation rig keys: {', '.join(unknown)}")
    missing = sorted(key for key in expected if key not in archive.files)
    if missing:
        raise ValueError(f"missing deformation rig keys: {', '.join(missing)}")
    names = _as_names(archive[f"{DEFORMATION_RIG_PREFIX}joint_names"])
    weights = np.asarray(archive[f"{DEFORMATION_RIG_PREFIX}skinning_weights"], dtype=np.float64)
    control = np.asarray(archive[f"{DEFORMATION_RIG_PREFIX}control_joint_indices"], dtype=np.int32).reshape(-1)
    drivers = np.asarray(archive[f"{DEFORMATION_RIG_PREFIX}twist_driver_indices"], dtype=np.int32).reshape(-1)
    fractions = np.asarray(archive[f"{DEFORMATION_RIG_PREFIX}twist_fractions"], dtype=np.float64).reshape(-1)
    count = len(names)
    if control.shape != (count,) or drivers.shape != (count,) or fractions.shape != (count,):
        raise ValueError("deformation rig arrays must have one entry per deformation joint")
    if weights.shape != (count, vertex_count):
        raise ValueError(f"deformation skinning weights must be ({count}, {vertex_count})")
    if not np.all(np.isfinite(weights)) or not np.all(np.isfinite(fractions)):
        raise ValueError("deformation rig weights and twist fractions must be finite")
    control_count = _leading_control_count(control)
    if control_count != len(joint_names):
        raise ValueError(
            f"deformation rig has {control_count} control joints, model has {len(joint_names)}"
        )
    if names[:control_count] != joint_names:
        raise ValueError("deformation rig control joint names do not match the model")
    helpers = control[control_count:]
    if helpers.size and (int(helpers.min()) < 0 or int(helpers.max()) >= control_count):
        raise ValueError("helper control joint index is outside the control skeleton")
    invalid_driver = (drivers != NO_TWIST_DRIVER) & ((drivers < 0) | (drivers >= control_count))
    if np.any(invalid_driver):
        raise ValueError("twist driver index is outside the control skeleton")
    return DeformationRig(
        joint_names=names,
        skinning_weights=weights,
        control_joint_indices=control,
        twist_driver_indices=drivers,
        twist_fractions=fractions,
    )


def bone_aligned_to_world_aligned_rotations(
    rotations: np.ndarray,
    orientations: np.ndarray | None,
) -> np.ndarray:
    """Convert bone-aligned axis-angle rotations to world-aligned space.

    ``r_world = B @ r_bone``, equivalent to ``R_world = B @ R_bone @ B.T``.
    Returns ``rotations`` unchanged when ``orientations`` is ``None``.
    """
    if orientations is None:
        return rotations
    raw = np.asarray(rotations, dtype=np.float64)
    frames = np.asarray(orientations, dtype=np.float64)
    return np.einsum("jmn,...jn->...jm", frames, raw)


def world_aligned_to_bone_aligned_rotations(
    rotations: np.ndarray,
    orientations: np.ndarray | None,
) -> np.ndarray:
    """Inverse of :func:`bone_aligned_to_world_aligned_rotations`.

    ``B`` is in SO(3), so ``r_bone = B.T @ r_world``.
    """
    if orientations is None:
        return rotations
    raw = np.asarray(rotations, dtype=np.float64)
    frames = np.asarray(orientations, dtype=np.float64)
    return np.einsum("jnm,...jn->...jm", frames, raw)


def twist_angles(rotations: np.ndarray, axes: np.ndarray) -> np.ndarray:
    """Swing-twist angles of axis-angle rotations about unit ``axes``.

    The rotation is the unit quaternion ``(cos(h), (0.5 * sin(h) / h) * r)``
    without flipping a negative real part. The twist is
    ``2 * atan2(v · axis, w)`` in ``[-2π, 2π]``.
    """
    raw = np.asarray(rotations, dtype=np.float64)
    axis = np.asarray(axes, dtype=np.float64)
    half_angle_squared = 0.25 * np.sum(np.square(raw), axis=-1)
    is_small = half_angle_squared <= _SMALL_HALF_ANGLE_SQUARED
    safe = np.where(is_small, 1.0, half_angle_squared)
    half_angles = np.sqrt(safe)
    real_small = 1.0 - half_angle_squared * (0.5 - half_angle_squared / 24.0)
    real = np.where(is_small, real_small, np.cos(half_angles))
    imaginary_small = 0.5 * (1.0 - half_angle_squared * (1.0 / 6.0 - half_angle_squared / 120.0))
    imaginary_scale = np.where(is_small, imaginary_small, 0.5 * np.sin(half_angles) / half_angles)
    along_axis = imaginary_scale * np.sum(raw * axis, axis=-1)
    return 2.0 * np.arctan2(along_axis, real)


def deformation_joint_transforms(
    joint_transforms_world: np.ndarray,
    rotations: np.ndarray,
    orientations: np.ndarray | None,
    rig: DeformationRig,
) -> np.ndarray:
    """World 4x4 transforms of the deformation joints.

    Each row starts from its followed control joint. A driven row then twists
    about that control joint's bone axis (the third column of ``orientations``).
    Self-driven rows twist by ``(fraction - 1) * angle``; other drivers twist
    by ``fraction * angle``. ``rotations`` are world-aligned.
    """
    transforms = np.asarray(joint_transforms_world, dtype=np.float64)
    control = np.asarray(rig.control_joint_indices, dtype=np.int32)
    drivers = np.asarray(rig.twist_driver_indices, dtype=np.int32)
    has_driver = drivers != NO_TWIST_DRIVER
    if not np.any(has_driver) and not rig.has_helper_joints:
        return transforms
    if not np.any(has_driver):
        return transforms[control]
    if orientations is None:
        raise ValueError("bone orientations are required when the deformation rig has twist drivers")
    followed = control[has_driver]
    driver = drivers[has_driver]
    scales = np.asarray(rig.twist_fractions, dtype=np.float64)[has_driver] - (driver == followed).astype(np.float64)
    bone_axes = np.asarray(orientations, dtype=np.float64)[:, :, 2]
    axes = bone_axes[followed]
    driver_rotations = np.asarray(rotations, dtype=np.float64)[driver]
    twists = scales * twist_angles(driver_rotations, axes)
    twist_matrices = axis_angle_to_matrix(axes * twists[..., None])
    followed_transforms = transforms[followed]
    twisted = np.array(followed_transforms, copy=True)
    twisted[:, :3, :3] = followed_transforms[:, :3, :3] @ twist_matrices
    control_count = rig.num_control_joints
    output_indices = np.where(
        has_driver,
        control_count + np.cumsum(has_driver, dtype=np.int32) - 1,
        control,
    )
    combined = np.concatenate([transforms, twisted], axis=0)
    return combined[output_indices]


def world_aligned_rotations(
    rotations: np.ndarray,
    rotation_frame: str,
    orientations: np.ndarray | None,
) -> np.ndarray:
    """Return rotations in the world-aligned frame used by forward kinematics."""
    if rotation_frame == "bone_aligned":
        return bone_aligned_to_world_aligned_rotations(rotations, orientations)
    if rotation_frame != "world_aligned":
        raise ValueError(f"rotation_frame must be world_aligned or bone_aligned, got {rotation_frame!r}")
    return rotations


def evaluate(
    template_vertices: np.ndarray,
    template_joints: np.ndarray,
    identity_basis: np.ndarray,
    joint_basis: np.ndarray,
    expression_basis: np.ndarray,
    weights: np.ndarray,
    parents: np.ndarray,
    identity: np.ndarray,
    expression: np.ndarray,
    rotations: np.ndarray,
    translation: np.ndarray,
    pose_regressor: np.ndarray | None = None,
    *,
    rotation_frame: str = "world_aligned",
    bone_orientations: np.ndarray | None = None,
    deformation_rig: DeformationRig | None = None,
) -> np.ndarray:
    """Posed vertices in GNM Y-up space.

    The default arguments are the v3 head path and stay numerically unchanged.
    Bone-aligned rotations and a deformation rig are used only when supplied.
    """
    vertices = bind_vertices(
        template_vertices, identity, identity_basis, expression, expression_basis
    )
    posed_rotations = world_aligned_rotations(rotations, rotation_frame, bone_orientations)
    vertices = vertices + pose_correctives(posed_rotations, pose_regressor, vertices.shape[0])
    joints = bind_joints(template_joints, identity, joint_basis)
    transforms = joint_transforms(joints, posed_rotations, translation, parents)
    if deformation_rig is None:
        return linear_blend_skinning(vertices, joints, transforms, weights)
    if deformation_rig.num_control_joints != joints.shape[0]:
        raise ValueError("deformation rig control joint count does not match the skeleton")
    deformation = deformation_joint_transforms(
        transforms, posed_rotations, bone_orientations, deformation_rig
    )
    skin_joints = joints[deformation_rig.control_joint_indices]
    return linear_blend_skinning(vertices, skin_joints, deformation, deformation_rig.skinning_weights)


def evaluate_joints(
    template_joints: np.ndarray,
    joint_basis: np.ndarray,
    parents: np.ndarray,
    identity: np.ndarray,
    rotations: np.ndarray,
    translation: np.ndarray,
    *,
    rotation_frame: str = "world_aligned",
    bone_orientations: np.ndarray | None = None,
) -> np.ndarray:
    """World positions of the control joints after forward kinematics."""
    joints = bind_joints(template_joints, identity, joint_basis)
    posed_rotations = world_aligned_rotations(rotations, rotation_frame, bone_orientations)
    transforms = joint_transforms(joints, posed_rotations, translation, parents)
    return transforms[:, :3, 3].copy()
