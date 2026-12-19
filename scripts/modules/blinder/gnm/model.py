# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Load a GNM shape archive and evaluate one pose."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import math_core
from .registry import verify_archive


def _as_names(values, count: int, prefix: str) -> tuple[str, ...]:
    if values is None:
        return tuple(f"{prefix}{index}" for index in range(count))
    names: list[str] = []
    for item in np.asarray(values).reshape(-1):
        if isinstance(item, bytes):
            names.append(item.decode("utf-8"))
        else:
            names.append(str(item))
    if len(names) != count:
        raise ValueError(f"expected {count} {prefix} names, found {len(names)}")
    return tuple(names)


def _optional(archive, key: str):
    if key not in archive.files:
        return None
    return archive[key]


@dataclass(frozen=True)
class HeadModel:
    """One GNM head topology and its linear bases."""

    path: Path
    sha256: str
    version: str
    variant: str
    template_vertices: np.ndarray
    template_joints: np.ndarray
    identity_basis: np.ndarray
    joint_basis: np.ndarray
    expression_basis: np.ndarray
    weights: np.ndarray
    parents: np.ndarray
    quads: np.ndarray
    quad_uvs: np.ndarray
    joint_names: tuple[str, ...]
    expression_names: tuple[str, ...]
    group_names: tuple[str, ...]
    groups: np.ndarray
    pose_regressor: np.ndarray | None

    @property
    def vertex_count(self) -> int:
        return int(self.template_vertices.shape[0])

    @property
    def joint_count(self) -> int:
        return int(self.template_joints.shape[0])

    @property
    def identity_dim(self) -> int:
        return int(self.identity_basis.shape[0])

    @property
    def expression_dim(self) -> int:
        return int(self.expression_basis.shape[0])


def load_model(path: Path) -> HeadModel:
    digest = verify_archive(path)
    with np.load(path, allow_pickle=False) as archive:
        required = (
            "template_vertex_positions",
            "template_joint_positions",
            "vertex_identity_basis",
            "joint_identity_basis",
            "expression_basis",
            "skinning_weights",
            "joint_parent_indices",
            "quads",
            "quad_uvs",
        )
        missing = [key for key in required if key not in archive.files]
        if missing:
            raise ValueError(f"{path.name} is missing {', '.join(missing)}")
        vertices = np.asarray(archive["template_vertex_positions"], dtype=np.float64)
        joints = np.asarray(archive["template_joint_positions"], dtype=np.float64)
        identity = np.asarray(archive["vertex_identity_basis"], dtype=np.float64)
        joint_basis = np.asarray(archive["joint_identity_basis"], dtype=np.float64)
        expression = np.asarray(archive["expression_basis"], dtype=np.float64)
        weights = np.asarray(archive["skinning_weights"], dtype=np.float64)
        parents = np.asarray(archive["joint_parent_indices"], dtype=np.int32).reshape(-1)
        quads = np.asarray(archive["quads"], dtype=np.int32)
        uvs = np.asarray(archive["quad_uvs"], dtype=np.float64)
        version_raw = _optional(archive, "version")
        variant_raw = _optional(archive, "variant")
        version = "unknown" if version_raw is None else str(np.asarray(version_raw).reshape(-1)[0])
        variant = "" if variant_raw is None else str(np.asarray(variant_raw).reshape(-1)[0])
        pose = _optional(archive, "pose_correctives_regressor")
        pose_regressor = None if pose is None else np.asarray(pose, dtype=np.float64)
        group_values = _optional(archive, "vertex_groups")
        groups = (
            np.zeros((0, vertices.shape[0]), dtype=np.float64)
            if group_values is None
            else np.asarray(group_values, dtype=np.float64)
        )
        joint_names = _as_names(_optional(archive, "joint_names"), joints.shape[0], "joint_")
        expression_names = _as_names(
            _optional(archive, "expression_names"), expression.shape[0], "expr_"
        )
        group_names = _as_names(_optional(archive, "vertex_group_names"), groups.shape[0], "group_")
    _validate(path, vertices, joints, identity, joint_basis, expression, weights, parents, quads, uvs, groups)
    return HeadModel(
        path=path,
        sha256=digest,
        version=version,
        variant=variant,
        template_vertices=vertices,
        template_joints=joints,
        identity_basis=identity,
        joint_basis=joint_basis,
        expression_basis=expression,
        weights=weights,
        parents=parents,
        quads=quads,
        quad_uvs=uvs,
        joint_names=joint_names,
        expression_names=expression_names,
        group_names=group_names,
        groups=groups,
        pose_regressor=pose_regressor,
    )


def _validate(path, vertices, joints, identity, joint_basis, expression, weights, parents, quads, uvs, groups) -> None:
    vertex_count = vertices.shape[0]
    joint_count = joints.shape[0]
    if vertices.ndim != 2 or vertices.shape[1] != 3:
        raise ValueError(f"{path.name} template vertices must be (V, 3)")
    if joints.shape != (joint_count, 3):
        raise ValueError(f"{path.name} template joints must be (J, 3)")
    if identity.ndim != 3 or identity.shape[1:] != (vertex_count, 3):
        raise ValueError(f"{path.name} identity basis must be (I, V, 3)")
    if joint_basis.shape != (identity.shape[0], joint_count, 3):
        raise ValueError(f"{path.name} joint identity basis must be (I, J, 3)")
    if expression.ndim != 3 or expression.shape[1:] != (vertex_count, 3):
        raise ValueError(f"{path.name} expression basis must be (E, V, 3)")
    if weights.shape != (joint_count, vertex_count):
        raise ValueError(f"{path.name} skinning weights must be (J, V)")
    if parents.shape != (joint_count,):
        raise ValueError(f"{path.name} parent indices must have one entry per joint")
    if np.any((parents < 0) | (parents >= joint_count)):
        raise ValueError(f"{path.name} parent index is outside the joint list")
    if quads.ndim != 2 or quads.shape[1] != 4:
        raise ValueError(f"{path.name} quads must be (Q, 4)")
    if uvs.shape != (quads.shape[0], 4, 2):
        raise ValueError(f"{path.name} quad UVs must be (Q, 4, 2)")
    if quads.size and (int(quads.min()) < 0 or int(quads.max()) >= vertex_count):
        raise ValueError(f"{path.name} quad index is outside the vertex list")
    if groups.size and groups.shape != (groups.shape[0], vertex_count):
        raise ValueError(f"{path.name} vertex groups must be (G, V)")


def zeros(count: int) -> np.ndarray:
    return np.zeros((count,), dtype=np.float64)


def coefficients(values, count: int, label: str) -> np.ndarray:
    if values is None:
        return zeros(count)
    array = np.asarray(values, dtype=np.float64).reshape(-1)
    if array.shape != (count,):
        raise ValueError(f"{label} must have length {count}, got {array.shape[0]}")
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{label} must be finite")
    return array


def rotation_rows(values, joint_count: int) -> np.ndarray:
    if values is None:
        return np.zeros((joint_count, 3), dtype=np.float64)
    array = np.asarray(values, dtype=np.float64).reshape(-1)
    if array.shape != (joint_count * 3,):
        raise ValueError(f"rotations must be {joint_count} axis-angle vectors, got {array.shape[0]} numbers")
    if not np.all(np.isfinite(array)):
        raise ValueError("rotations must be finite")
    return array.reshape(joint_count, 3)


def translation_vector(values) -> np.ndarray:
    if values is None:
        return np.zeros((3,), dtype=np.float64)
    array = np.asarray(values, dtype=np.float64).reshape(-1)
    if array.shape != (3,) or not np.all(np.isfinite(array)):
        raise ValueError("translation must be three finite numbers")
    return array


def posed_vertices(
    head: HeadModel,
    identity: np.ndarray,
    expression: np.ndarray,
    rotations: np.ndarray,
    translation: np.ndarray,
) -> np.ndarray:
    """Posed vertices in GNM Y-up space."""
    return math_core.evaluate(
        head.template_vertices,
        head.template_joints,
        head.identity_basis,
        head.joint_basis,
        head.expression_basis,
        head.weights,
        head.parents,
        identity,
        expression,
        rotations,
        translation,
        head.pose_regressor,
    )
