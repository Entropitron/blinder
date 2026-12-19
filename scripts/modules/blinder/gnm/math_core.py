# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""NumPy evaluation of a GNM head.

The mesh is the published linear model: template plus identity and expression
bases, pose-corrective offsets, then linear blend skinning. GNM is Y-up.
Blender receives the same points after a fixed root rotation into Z-up metres.
"""

from __future__ import annotations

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
) -> np.ndarray:
    """Posed vertices in GNM Y-up space."""
    vertices = bind_vertices(
        template_vertices, identity, identity_basis, expression, expression_basis
    )
    vertices = vertices + pose_correctives(rotations, pose_regressor, vertices.shape[0])
    joints = bind_joints(template_joints, identity, joint_basis)
    transforms = joint_transforms(joints, rotations, translation, parents)
    return linear_blend_skinning(vertices, joints, transforms, weights)
