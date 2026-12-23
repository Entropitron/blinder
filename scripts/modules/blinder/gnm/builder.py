# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build and update a GNM head or body datablock.

The mesh stays in the bind pose. Expression components are relative shape keys
when the basis is small enough to author, and joint motion is an armature so
later grooms and modifiers survive an update. Pose correctives are one more
shape key because they are applied before skinning.

A body archive adds the deformation-rig helper bones. Control rotations stay
bone-aligned in the stored pose, and the armature is posed from the
swing-twist transforms so the skinned mesh matches the evaluator.
"""

from __future__ import annotations

import json

import numpy as np

from . import math_core, model, registry, sampler
from .model import HeadModel

PROP = "blinder_gnm"
_AUTO_KEY_LIMIT = 80
_LEAF_LENGTH = 0.03
_REGION_COLORS = {
    "skin": (0.76, 0.58, 0.48, 1.0),
    "eye": (0.90, 0.92, 0.94, 1.0),
    "teeth": (0.93, 0.91, 0.86, 1.0),
    "tongue": (0.62, 0.28, 0.32, 1.0),
}
# Vertex-group name substrings, first match wins. Tiles follow the GNM UDIM layout.
_TILES = (
    ("tongue", 1007),
    ("teeth", 1006),
    ("right_eye_exterior", 1005),
    ("right_eye", 1004),
    ("left_eye_exterior", 1003),
    ("left_eye", 1002),
    ("skin", 1001),
)


def create_head(
    name: str | None = None,
    model: str | None = None,
    version: str | None = None,
    variant: str | None = None,
    identity: list | None = None,
    gender: str | None = None,
    ethnicity: str | None = None,
    seed: int = 0,
    expression: list | None = None,
    expression_name: str | None = None,
    rotations: list | None = None,
    translation: list | None = None,
    blendshapes: str = "auto",
    build_rig: bool = True,
    materials: bool = True,
    skeletal_sample: bool = False,
    bone_edits: dict | None = None,
    bone_units: str = "sigma",
) -> dict:
    """Create a head or body from a local GNM archive."""
    try:
        head, identity_coeff, expression_coeff, rotation_rows, translation_row = _resolve(
            model,
            version,
            variant,
            identity,
            gender,
            ethnicity,
            seed,
            expression,
            expression_name,
            rotations,
            translation,
            skeletal_sample,
            bone_edits,
            bone_units,
        )
    except registry.MissingWeights as exc:
        return registry.dependency_report(str(exc))
    if blendshapes not in ("auto", "all", "none"):
        raise ValueError("blendshapes must be 'auto', 'all', or 'none'")
    if not isinstance(build_rig, bool) or not isinstance(materials, bool):
        raise TypeError("build_rig and materials must be booleans")
    if name is None:
        name = "GNMBody" if _is_body(head) else "GNMHead"
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a nonempty string")
    author_keys = _author_keys(blendshapes, head.expression_dim) and build_rig
    return _build(
        name,
        head,
        identity_coeff,
        expression_coeff,
        rotation_rows,
        translation_row,
        author_keys=author_keys,
        build_rig=build_rig,
        materials=materials,
        seed=int(seed),
    )


def update_head(
    name: str,
    identity: list | None = None,
    gender: str | None = None,
    ethnicity: str | None = None,
    seed: int | None = None,
    expression: list | None = None,
    expression_name: str | None = None,
    rotations: list | None = None,
    translation: list | None = None,
    skeletal_sample: bool = False,
    bone_edits: dict | None = None,
    bone_units: str = "sigma",
) -> dict:
    """Change identity, expression, or pose on a head this tool created."""
    import blinder

    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"No GNM mesh named {name!r}")
    if isinstance(expression, dict):
        from . import hybrid_jaw

        if hybrid_jaw.RETARGET_PROP not in obj:
            raise ValueError(f"{name!r} is not a retargeted GNM face")
        return hybrid_jaw.apply_expression(obj, expression)
    raw = obj.get(PROP)
    if not isinstance(raw, str):
        raise ValueError(f"{name!r} has no {PROP} provenance")
    state = json.loads(raw)
    head = model.load_model(_path(state["model"]))
    if head.sha256 != state["sha256"]:
        raise ValueError(f"{head.path.name} changed since {name!r} was built")
    next_seed = int(state.get("seed", 0) if seed is None else seed)
    identity_coeff = _maybe_identity(
        head, state, identity, gender, ethnicity, next_seed, skeletal_sample, bone_edits, bone_units
    )
    expression_coeff = _maybe_expression(head, state, expression, expression_name, next_seed)
    rotation_rows = (
        model.rotation_rows(rotations, head.joint_count)
        if rotations is not None
        else np.asarray(state["rotations"], dtype=np.float64)
    )
    translation_row = (
        model.translation_vector(translation)
        if translation is not None
        else np.asarray(state["translation"], dtype=np.float64)
    )
    _apply_existing(
        obj,
        head,
        state,
        identity_coeff,
        expression_coeff,
        rotation_rows,
        translation_row,
        next_seed,
    )
    return _report(obj, head, state["shape_keys"])


def _is_body(head: HeadModel) -> bool:
    return head.variant == "body" or head.deformation_rig is not None


def _resolve(
    model_path,
    version,
    variant,
    identity,
    gender,
    ethnicity,
    seed,
    expression,
    expression_name,
    rotations,
    translation,
    skeletal_sample=False,
    bone_edits=None,
    bone_units="sigma",
):
    path = registry.resolve_model(model_path, variant, version)
    head = model.load_model(path)
    if version and head.version not in ("unknown", "") and str(version) not in (head.version, head.version.split(".")[0]):
        raise ValueError(f"{path.name} is version {head.version}, not {version}")
    if variant and head.variant and head.variant != variant:
        raise ValueError(f"{path.name} is variant {head.variant}, not {variant}")
    identity_coeff = _identity_from_request(
        head, identity, gender, ethnicity, int(seed), skeletal_sample, bone_edits, bone_units
    )
    expression_coeff = _expression_from_request(head, expression, expression_name, int(seed))
    return (
        head,
        identity_coeff,
        expression_coeff,
        model.rotation_rows(rotations, head.joint_count),
        model.translation_vector(translation),
    )


def _identity_from_request(
    head: HeadModel,
    identity,
    gender,
    ethnicity,
    seed: int,
    skeletal_sample: bool = False,
    bone_edits=None,
    bone_units: str = "sigma",
) -> np.ndarray:
    if identity is not None and (gender or ethnicity or skeletal_sample):
        raise ValueError("pass identity coefficients or a sampler, not both")
    if skeletal_sample and (gender or ethnicity):
        raise ValueError("skeletal sampling and the identity decoder are separate requests")
    if gender or ethnicity:
        if not gender or not ethnicity:
            raise ValueError("gender and ethnicity are sampled together")
        decoder = registry.resolve_decoder(head.path, registry.IDENTITY_DECODER)
        sampled = sampler.sample_identity(decoder, gender, ethnicity, seed)
        coeff = model.coefficients(sampled, head.identity_dim, "identity decoder")
    elif skeletal_sample:
        if not head.identity_names or head.skeletal_pca_mapping is None:
            raise ValueError(f"{head.path.name} has no skeletal proportion mapping")
        coeff = sampler.sample_body_identity(head.identity_names, head.skeletal_pca_mapping, seed)
    else:
        coeff = model.coefficients(identity, head.identity_dim, "identity")
    return _apply_bone_edits(head, coeff, bone_edits, bone_units)


def _apply_bone_edits(head: HeadModel, identity: np.ndarray, bone_edits, bone_units: str) -> np.ndarray:
    if not bone_edits:
        return identity
    if not isinstance(bone_edits, dict):
        raise ValueError("bone_edits must be an object of bone names to scale values")
    if head.skeletal_pca_mapping is None or not head.identity_names:
        raise ValueError(f"{head.path.name} has no per-bone skeletal scales")
    edited = np.asarray(identity, dtype=np.float64).copy()
    for bone, value in bone_edits.items():
        edited = sampler.edit_bone_scale(
            edited, head.identity_names, head.skeletal_pca_mapping, str(bone), float(value), units=bone_units
        )
    return edited


def _expression_from_request(head: HeadModel, expression, expression_name, seed: int) -> np.ndarray:
    if expression is not None and expression_name:
        raise ValueError("pass expression coefficients or expression_name, not both")
    if expression_name:
        decoder = registry.resolve_decoder(head.path, registry.EXPRESSION_DECODER)
        sampled = sampler.sample_expression(decoder, expression_name, seed)
        return model.coefficients(sampled, head.expression_dim, "expression decoder")
    return model.coefficients(expression, head.expression_dim, "expression")


def _maybe_identity(
    head, state, identity, gender, ethnicity, seed: int, skeletal_sample=False, bone_edits=None, bone_units="sigma"
) -> np.ndarray:
    if identity is None and not gender and not ethnicity and not skeletal_sample and not bone_edits:
        return np.asarray(state["identity"], dtype=np.float64)
    if identity is None and not gender and not ethnicity and not skeletal_sample and bone_edits:
        return _apply_bone_edits(head, np.asarray(state["identity"], dtype=np.float64), bone_edits, bone_units)
    return _identity_from_request(head, identity, gender, ethnicity, seed, skeletal_sample, bone_edits, bone_units)


def _maybe_expression(head, state, expression, expression_name, seed: int) -> np.ndarray:
    if expression is None and not expression_name:
        return np.asarray(state["expression"], dtype=np.float64)
    return _expression_from_request(head, expression, expression_name, seed)


def _author_keys(blendshapes: str, expression_dim: int) -> bool:
    if blendshapes == "none":
        return False
    if blendshapes == "all":
        return True
    return expression_dim <= _AUTO_KEY_LIMIT


def _build(name, head, identity, expression, rotations, translation, *, author_keys, build_rig, materials, seed):
    import blinder

    if blinder.data.objects.get(name) is not None:
        raise ValueError(f"Object {name!r} already exists")
    bind = math_core.bind_vertices(
        head.template_vertices, identity, head.identity_basis, model.zeros(head.expression_dim), head.expression_basis
    )
    if not author_keys:
        bind = bind + math_core.apply_basis(expression, head.expression_basis)
    corrective = _correctives(head, rotations) if build_rig else None
    positions = math_core.to_blender(bind if build_rig else model.posed_vertices(head, identity, expression, rotations, translation))
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(positions.tolist(), [], head.quads.tolist())
    mesh.validate(verbose=False)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    tiles = _write_uvs(mesh, head)
    if materials:
        _write_materials(obj, head, tiles)
    _write_groups(obj, head)
    armature_name = ""
    if build_rig:
        armature_name = _write_rig(obj, head, identity, rotations, translation)
        _write_shape_keys(
            obj,
            head,
            head.expression_names if author_keys else (),
            expression if author_keys else np.zeros((0,), dtype=np.float64),
            corrective,
        )
    state = _state(head, identity, expression, rotations, translation, author_keys, build_rig, armature_name, seed)
    obj[PROP] = json.dumps(state)
    return _report(obj, head, author_keys)


def _write_uvs(mesh, head: HeadModel) -> np.ndarray:
    tiles = _quad_tiles(head)
    u_tile = (tiles - 1001) % 10
    v_tile = (tiles - 1001) // 10
    uvs = np.array(head.quad_uvs, dtype=np.float64, copy=True)
    uvs[..., 0] += u_tile[:, None]
    uvs[..., 1] += v_tile[:, None]
    layer = mesh.uv_layers.new(name="UVMap")
    flat = np.ascontiguousarray(uvs.reshape(-1, 2), dtype=np.float32)
    if len(layer.data) != flat.shape[0]:
        raise RuntimeError(f"UV loop count {len(layer.data)} does not match {flat.shape[0]} quad corners")
    layer.data.foreach_set("uv", flat.reshape(-1))
    return tiles


def _quad_tiles(head: HeadModel) -> np.ndarray:
    tiles = np.full((head.quads.shape[0],), 1001, dtype=np.int32)
    if not head.group_names:
        return tiles
    claimed = np.zeros((head.quads.shape[0],), dtype=bool)
    for needle, tile in _TILES:
        rows = [index for index, name in enumerate(head.group_names) if needle in name.lower()]
        if not rows:
            continue
        mask = np.any(head.groups[rows] > 0.5, axis=0)
        covered = np.all(mask[head.quads], axis=1)
        overlap = claimed & covered
        if np.any(overlap):
            raise ValueError(f"vertex groups claim quad {int(np.flatnonzero(overlap)[0])} twice")
        tiles[covered] = tile
        claimed |= covered
    return tiles


def _write_materials(obj, head: HeadModel, tiles: np.ndarray) -> None:
    import blinder

    used = list(dict.fromkeys(int(tile) for tile in tiles.tolist()))
    by_tile = {}
    for tile in used:
        label = _tile_label(tile)
        material = blinder.data.materials.new(name=f"{obj.name}_{label}")
        material.use_nodes = True
        tree = material.node_tree
        bsdf = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
        color = _REGION_COLORS.get(label.split("_")[0], (0.7, 0.7, 0.7, 1.0))
        if label.startswith("eye") or "eye" in label:
            color = _REGION_COLORS["eye"]
        if bsdf is not None:
            _apply_region_shader(bsdf, label, color)
        obj.data.materials.append(material)
        by_tile[tile] = len(by_tile)
    indices = np.array([by_tile[int(tile)] for tile in tiles.tolist()], dtype=np.int32)
    obj.data.polygons.foreach_set("material_index", indices)


def _apply_region_shader(bsdf, label: str, color) -> None:
    """Default facial shaders. Skin uses subsurface, cornea uses transmission."""
    def set_input(name, value):
        socket = bsdf.inputs.get(name)
        if socket is not None:
            socket.default_value = value

    set_input("Base Color", color)
    if label == "skin":
        set_input("Roughness", 0.45)
        set_input("Subsurface Weight", 0.35)
        set_input("Subsurface Radius", (1.0, 0.2, 0.1))
        set_input("Subsurface Scale", 0.01)
        return
    if label.endswith("exterior"):
        set_input("Base Color", (1.0, 1.0, 1.0, 1.0))
        set_input("Roughness", 0.02)
        set_input("Transmission Weight", 1.0)
        set_input("IOR", 1.376)
        set_input("Alpha", 0.15)
        return
    if "eye" in label:
        set_input("Roughness", 0.25)
        set_input("Specular IOR Level", 0.5)
        return
    if "teeth" in label:
        set_input("Roughness", 0.28)
        set_input("Coat Weight", 0.45)
        set_input("Coat Roughness", 0.08)
        return
    if label == "tongue":
        set_input("Roughness", 0.4)
        set_input("Subsurface Weight", 0.2)
        set_input("Subsurface Radius", (0.8, 0.2, 0.15))
        return
    set_input("Roughness", 0.45)


def _tile_label(tile: int) -> str:
    for needle, number in _TILES:
        if number == tile:
            return needle
    return f"tile_{tile}"


def _skin_rows(head: HeadModel):
    if head.deformation_rig is not None:
        return head.deformation_rig.joint_names, head.deformation_rig.skinning_weights
    return head.joint_names, head.weights


def _write_groups(obj, head: HeadModel) -> None:
    names, weights = _skin_rows(head)
    for name, row in zip(names, weights):
        group = obj.vertex_groups.new(name=name)
        indices = np.flatnonzero(row > 1e-8)
        for index in indices.tolist():
            group.add([int(index)], float(row[index]), "REPLACE")
    for name, row in zip(head.group_names, head.groups):
        if name in obj.vertex_groups:
            continue
        group = obj.vertex_groups.new(name=name)
        indices = np.flatnonzero(row > 1e-8)
        for index in indices.tolist():
            group.add([int(index)], float(row[index]), "REPLACE")


def _write_rig(obj, head, identity, rotations, translation) -> str:
    import blinder
    from mathutils import Matrix

    gnm_joints = math_core.bind_joints(head.template_joints, identity, head.joint_basis)
    joints = math_core.to_blender(gnm_joints)
    arm_data = blinder.data.armatures.new(f"{obj.name}Rig")
    arm = blinder.data.objects.new(arm_data.name, arm_data)
    blinder.context.scene.collection.objects.link(arm)
    _activate(arm)
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        _edit_rest_bones(arm_data, head, joints)
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")
    _pose_armature(arm, head, gnm_joints, rotations)
    arm.location = math_core.to_blender(translation).tolist()
    modifier = obj.modifiers.new(name="GNM", type="ARMATURE")
    modifier.object = arm
    modifier.use_vertex_groups = True
    modifier.use_bone_envelopes = False
    obj.parent = arm
    obj.matrix_parent_inverse = Matrix.Identity(4)
    return arm.name


def _children(parents: np.ndarray) -> list[list[int]]:
    children = [[] for _ in range(parents.shape[0])]
    for index, parent in enumerate(parents.tolist()):
        if index != 0 and parent != index:
            children[int(parent)].append(index)
    return children


def _tail(index: int, joints: np.ndarray, children: list[list[int]]) -> np.ndarray:
    if children[index]:
        target = np.mean(joints[children[index]], axis=0)
        if float(np.linalg.norm(target - joints[index])) > 1e-5:
            return target
    return joints[index] + np.array([0.0, 0.0, _LEAF_LENGTH])


def _correctives(head: HeadModel, rotations: np.ndarray) -> np.ndarray:
    posed = math_core.world_aligned_rotations(
        rotations, head.rotation_frame, head.bone_aligned_template_joint_orientations
    )
    return math_core.pose_correctives(posed, head.pose_regressor, head.vertex_count)


def _skin_transforms(head: HeadModel, gnm_joints: np.ndarray, rotations: np.ndarray) -> tuple[tuple[str, ...], np.ndarray]:
    posed = math_core.world_aligned_rotations(
        rotations, head.rotation_frame, head.bone_aligned_template_joint_orientations
    )
    transforms = math_core.joint_transforms(gnm_joints, posed, np.zeros(3), head.parents)
    if head.deformation_rig is None:
        return head.joint_names, transforms
    deformation = math_core.deformation_joint_transforms(
        transforms, posed, head.bone_aligned_template_joint_orientations, head.deformation_rig
    )
    return head.deformation_rig.joint_names, deformation


def _edit_rest_bones(arm_data, head: HeadModel, joints: np.ndarray) -> None:
    children = _children(head.parents)
    for index, name in enumerate(head.joint_names):
        bone = arm_data.edit_bones.get(name) or arm_data.edit_bones.new(name)
        bone.head = joints[index].tolist()
        bone.tail = _tail(index, joints, children).tolist()
        bone.use_deform = True
        parent = int(head.parents[index])
        if index != 0 and parent != index:
            bone.parent = arm_data.edit_bones[head.joint_names[parent]]
    rig = head.deformation_rig
    if rig is None:
        return
    orientations = head.bone_aligned_template_joint_orientations
    for offset, name in enumerate(rig.joint_names[rig.num_control_joints :], start=rig.num_control_joints):
        follow = int(rig.control_joint_indices[offset])
        bone = arm_data.edit_bones.get(name) or arm_data.edit_bones.new(name)
        bone.head = joints[follow].tolist()
        axis = np.array([0.0, 0.0, 1.0])
        if orientations is not None:
            axis = math_core.to_blender(orientations[follow, :, 2])
        if float(np.linalg.norm(axis)) < 1e-8:
            axis = np.array([0.0, 0.0, 1.0])
        bone.tail = (joints[follow] + axis / np.linalg.norm(axis) * _LEAF_LENGTH).tolist()
        bone.use_deform = True
        bone.parent = arm_data.edit_bones[head.joint_names[follow]]


def _pose_armature(arm, head: HeadModel, gnm_joints: np.ndarray, rotations: np.ndarray) -> None:
    """Set each bone's armature-space matrix from the GNM world rotation.

    The bone head stays on the posed joint. The bone's rest orientation is
    premultiplied by that rotation so linear blend skinning matches the
    evaluator. Root translation is the armature location, not this matrix.
    Body helper bones use the swing-twist deformation transforms.
    """
    import blinder
    from mathutils import Matrix

    names, transforms = _skin_transforms(head, gnm_joints, rotations)
    blinder.context.view_layer.objects.active = arm
    order = list(_hierarchy(head.parents))
    order.extend(range(len(head.joint_names), len(names)))
    for index in order:
        pose_bone = arm.pose.bones[names[index]]
        rest = pose_bone.bone.matrix_local.copy()
        world = transforms[index]
        rotation = math_core.TO_BLENDER @ world[:3, :3] @ math_core.TO_BLENDER.T
        posed = rest.copy()
        posed_rotation = Matrix(rotation.tolist()) @ rest.to_3x3()
        for row in range(3):
            for column in range(3):
                posed[row][column] = posed_rotation[row][column]
        posed.translation = math_core.to_blender(world[:3, 3]).tolist()
        pose_bone.matrix = posed
        blinder.context.view_layer.update()


def _write_shape_keys(obj, head: HeadModel, names, values, corrective) -> None:
    basis = obj.shape_key_add(name="Basis", from_mix=False)
    basis_co = _coords(basis)
    for index, name in enumerate(names):
        key = obj.shape_key_add(name=name, from_mix=False)
        _set_coords(key, basis_co + math_core.to_blender(head.expression_basis[index]))
        _set_key_value(key, float(values[index]))
    if corrective is not None and float(np.max(np.abs(corrective))) > 0.0:
        key = obj.shape_key_add(name="pose_corrective", from_mix=False)
        _set_coords(key, basis_co + math_core.to_blender(corrective))
        key.value = 1.0


def _hierarchy(parents: np.ndarray) -> list[int]:
    order: list[int] = []
    seen: set[int] = set()

    def visit(index: int) -> None:
        if index in seen:
            return
        parent = int(parents[index])
        if parent != index:
            visit(parent)
        seen.add(index)
        order.append(index)

    for index in range(parents.shape[0]):
        visit(index)
    return order


def _coords(key) -> np.ndarray:
    flat = np.empty(len(key.data) * 3, dtype=np.float32)
    key.data.foreach_get("co", flat)
    return flat.reshape(-1, 3).astype(np.float64)


def _set_key_value(key, value: float) -> None:
    """Shape-key sliders default to 0..1. PCA coefficients sit outside that."""
    if value < float(key.slider_min):
        key.slider_min = value
    if value > float(key.slider_max):
        key.slider_max = value
    key.value = value


def _set_coords(key, coords: np.ndarray) -> None:
    flat = np.ascontiguousarray(coords, dtype=np.float32).reshape(-1)
    key.data.foreach_set("co", flat)


def _set_vertices(mesh, coords: np.ndarray) -> None:
    flat = np.ascontiguousarray(coords, dtype=np.float32).reshape(-1)
    mesh.vertices.foreach_set("co", flat)
    mesh.update()


def _state(head, identity, expression, rotations, translation, shape_keys, build_rig, armature, seed) -> dict:
    return {
        "version": 1,
        "model": str(head.path),
        "sha256": head.sha256,
        "gnm_version": head.version,
        "variant": head.variant,
        "identity": np.asarray(identity, dtype=np.float64).tolist(),
        "expression": np.asarray(expression, dtype=np.float64).tolist(),
        "rotations": np.asarray(rotations, dtype=np.float64).tolist(),
        "translation": np.asarray(translation, dtype=np.float64).tolist(),
        "shape_keys": bool(shape_keys),
        "build_rig": bool(build_rig),
        "armature": armature,
        "seed": int(seed),
    }


def _report(obj, head: HeadModel, shape_keys: bool) -> dict:
    raw = obj.get(PROP)
    state = json.loads(raw) if isinstance(raw, str) else {}
    return {
        "ok": True,
        "name": obj.name,
        "armature": state.get("armature", ""),
        "vertices": head.vertex_count,
        "quads": int(head.quads.shape[0]),
        "joints": list(head.joint_names),
        "deformation_joints": list(_skin_rows(head)[0]),
        "expressions": head.expression_dim,
        "shape_keys": bool(shape_keys),
        "version": head.version,
        "variant": head.variant,
        "sha256": head.sha256,
    }


def _path(text: str):
    from pathlib import Path

    path = Path(text)
    if not path.is_file():
        raise ValueError(f"GNM archive is no longer available: {path}")
    return path


def _apply_existing(obj, head, state, identity, expression, rotations, translation, seed) -> None:
    import blinder

    author_keys = bool(state["shape_keys"])
    build_rig = bool(state["build_rig"])
    bind = math_core.bind_vertices(
        head.template_vertices, identity, head.identity_basis, model.zeros(head.expression_dim), head.expression_basis
    )
    if not author_keys:
        bind = bind + math_core.apply_basis(expression, head.expression_basis)
    corrective = _correctives(head, rotations) if build_rig else None
    if build_rig:
        blocks = obj.data.shape_keys.key_blocks if obj.data.shape_keys is not None else None
        if blocks is None or "Basis" not in blocks:
            raise ValueError(f"{obj.name!r} is missing its Basis shape key")
        basis_co = math_core.to_blender(bind)
        _set_coords(blocks["Basis"], basis_co)
        if author_keys:
            for index, name in enumerate(head.expression_names):
                _set_coords(blocks[name], basis_co + math_core.to_blender(head.expression_basis[index]))
                _set_key_value(blocks[name], float(expression[index]))
        if "pose_corrective" in blocks:
            if corrective is not None and float(np.max(np.abs(corrective))) > 0.0:
                _set_coords(blocks["pose_corrective"], basis_co + math_core.to_blender(corrective))
                blocks["pose_corrective"].value = 1.0
            else:
                _set_coords(blocks["pose_corrective"], basis_co)
                blocks["pose_corrective"].value = 0.0
        arm = blinder.data.objects.get(state["armature"])
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(f"GNM armature {state['armature']!r} is missing")
        _set_rest(arm, head, identity)
        _pose_armature(arm, head, math_core.bind_joints(head.template_joints, identity, head.joint_basis), rotations)
        arm.location = math_core.to_blender(translation).tolist()
    else:
        _set_vertices(obj.data, math_core.to_blender(model.posed_vertices(head, identity, expression, rotations, translation)))
    obj[PROP] = json.dumps(_state(
        head, identity, expression, rotations, translation, author_keys, build_rig, state.get("armature", ""), seed
    ))


def _set_rest(arm, head: HeadModel, identity: np.ndarray) -> None:
    import blinder

    joints = math_core.to_blender(math_core.bind_joints(head.template_joints, identity, head.joint_basis))
    _activate(arm)
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        _edit_rest_bones(arm.data, head, joints)
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")


def _activate(obj) -> None:
    import blinder

    for other in blinder.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    blinder.context.view_layer.objects.active = obj
