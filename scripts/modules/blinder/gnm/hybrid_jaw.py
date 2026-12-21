# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hybrid jaw bone for a retargeted face.

The jaw bone carries the rigid arc of ``jaw_drop`` and, when those keys exist,
``jaw_sideways_left`` and ``jaw_sideways_right``. Skin weights stay on the lower
side of the mouth seam. The shape key keeps only the fleshy residual.
"""

from __future__ import annotations

import json

import numpy as np

from . import landmarks as landmark_table

RETARGET_PROP = "blinder_gnm_retarget"
_JAW_SHAPES = ("jaw_drop", "jaw_sideways_left", "jaw_sideways_right", "jaw_left", "jaw_right")


def apply_hybrid_jaw(obj, landmarks: dict, seam_masks: dict | None, jaw_max_angle_deg: float) -> dict:
    """Add the jaw bone, skin the lower jaw, and factor rigid motion out of the keys."""
    import blinder

    mesh = obj.data
    basis = _basis_coords(obj)
    marks = landmark_table.landmark_positions(basis, landmarks)
    hinge, tip = _hinge_and_tip(marks)
    groups = _groups(obj)
    labels = landmark_table.seam_labels(
        basis.shape[0],
        seam_masks if isinstance(seam_masks, dict) else {},
        vertices=basis,
        groups=groups,
        landmarks=marks,
    )
    weights = jaw_weights(basis, labels, hinge, tip, marks)
    arm = _ensure_armature(obj, hinge, tip)
    _write_weights(obj, weights)
    angles = {}
    keys = mesh.shape_keys.key_blocks if mesh.shape_keys is not None else None
    if keys is not None:
        for name in _JAW_SHAPES:
            if name not in keys:
                continue
            posed = np.array([item.co[:] for item in keys[name].data], dtype=np.float64)
            axis, angle = _factored_rotation(basis, posed, hinge, tip, name, jaw_max_angle_deg)
            rigid = rotate_points(basis, hinge, axis, angle, weights)
            residual = posed - rigid
            residual[np.linalg.norm(residual, axis=1) < 1e-7] = 0.0
            _set_key(keys[name], basis + residual)
            angles[name] = {"axis": axis.tolist(), "angle": float(angle)}
    state = _read_state(obj)
    state["jaw_bone"] = True
    state["jaw_max_angle_deg"] = float(jaw_max_angle_deg)
    state["jaw"] = {
        "armature": arm.name,
        "hinge": hinge.tolist(),
        "tip": tip.tolist(),
        "angles": angles,
    }
    obj[RETARGET_PROP] = json.dumps(state)
    _ = blinder
    return state["jaw"]


def apply_expression(obj, expression: dict) -> dict:
    """Set retargeted shape keys and the jaw pose from an OpenXR weight dict."""
    if not isinstance(expression, dict) or not expression:
        raise ValueError("expression must be a nonempty OpenXR weight object")
    keys = obj.data.shape_keys.key_blocks if obj.data.shape_keys is not None else None
    if keys is None:
        raise ValueError(f"{obj.name!r} has no shape keys")
    applied = {}
    for name, value in expression.items():
        weight = float(value)
        if not np.isfinite(weight):
            raise ValueError(f"expression {name!r} must be finite")
        if name in keys:
            keys[name].value = weight
            applied[name] = weight
    state = _read_state(obj)
    jaw = state.get("jaw") if isinstance(state.get("jaw"), dict) else None
    posed = False
    if jaw:
        posed = _pose_jaw(obj, jaw, expression)
    from . import creature

    creature_posed = creature.pose_creature(obj, expression)
    return {"ok": True, "name": obj.name, "shapes": applied, "jaw_posed": posed, "creature_posed": creature_posed}


def jaw_weights(vertices, labels, hinge, tip, marks) -> np.ndarray:
    """Smooth lower-jaw weights. Upper lip and upper muzzle stay at zero."""
    points = np.asarray(vertices, dtype=np.float64)
    labels = np.asarray(labels, dtype=np.int8)
    hinge = np.asarray(hinge, dtype=np.float64)
    tip = np.asarray(tip, dtype=np.float64)
    axis = tip - hinge
    length = float(np.linalg.norm(axis))
    if length < 1e-8:
        raise ValueError("jaw hinge and chin are coincident")
    direction = axis / length
    weights = np.zeros(points.shape[0], dtype=np.float64)
    mouth = _mouth_center(marks, hinge, tip)
    for index, point in enumerate(points):
        if labels[index] == landmark_table.SEAM_UPPER_LIP:
            continue
        if labels[index] != landmark_table.SEAM_LOWER_LIP and not _lower_side(point, mouth, tip, marks):
            continue
        along = float(np.clip(np.dot(point - hinge, direction) / length, 0.0, 1.0))
        radial = float(np.linalg.norm((point - hinge) - along * axis))
        radius = 0.55 * length + 1e-6
        if radial > radius and labels[index] != landmark_table.SEAM_LOWER_LIP:
            continue
        fade = 1.0 - np.clip(radial / radius, 0.0, 1.0)
        weights[index] = along * along * (3.0 - 2.0 * along) * (0.35 + 0.65 * fade)
        if labels[index] == landmark_table.SEAM_LOWER_LIP:
            weights[index] = max(weights[index], 0.85)
    weights[labels == landmark_table.SEAM_UPPER_LIP] = 0.0
    return weights


def rotate_points(points, origin, axis, angle, weights) -> np.ndarray:
    """Rotate points around ``origin`` by ``angle * weight``."""
    pts = np.asarray(points, dtype=np.float64)
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / max(float(np.linalg.norm(axis)), 1e-12)
    weights = np.asarray(weights, dtype=np.float64)
    rel = pts - origin
    angles = weights * float(angle)
    cosine = np.cos(angles)[:, None]
    sine = np.sin(angles)[:, None]
    cross = np.cross(axis, rel)
    proj = np.sum(rel * axis, axis=1)[:, None] * axis
    return origin + rel * cosine + cross * sine + proj * (1.0 - cosine)


def _factored_rotation(basis, posed, hinge, tip, name, jaw_max_angle_deg):
    rest = tip - hinge
    moved_tip = _nearest_point(posed, basis, tip)
    opened = moved_tip - hinge
    if name in ("jaw_drop",):
        axis = np.cross(rest, np.array([0.0, 0.0, 1.0]))
        if float(np.linalg.norm(axis)) < 1e-8:
            axis = np.array([1.0, 0.0, 0.0])
    else:
        axis = np.array([0.0, 0.0, 1.0])
    axis = axis / np.linalg.norm(axis)
    angle = _signed_angle(rest, opened, axis)
    limit = np.deg2rad(float(jaw_max_angle_deg))
    angle = float(np.clip(angle, -limit, limit))
    # Pick the sign that moves the chin toward the transferred pose.
    plus = rotate_points(tip[None, :], hinge, axis, angle, np.array([1.0]))[0]
    minus = rotate_points(tip[None, :], hinge, axis, -angle, np.array([1.0]))[0]
    if np.linalg.norm(minus - moved_tip) < np.linalg.norm(plus - moved_tip):
        angle = -angle
    return axis, angle


def _signed_angle(rest, opened, axis) -> float:
    a = rest / max(float(np.linalg.norm(rest)), 1e-12)
    b = opened / max(float(np.linalg.norm(opened)), 1e-12)
    cosine = float(np.clip(np.dot(a, b), -1.0, 1.0))
    angle = float(np.arccos(cosine))
    if float(np.dot(np.cross(a, b), axis)) < 0.0:
        angle = -angle
    return angle


def _hinge_and_tip(marks: dict) -> tuple[np.ndarray, np.ndarray]:
    hinges = [marks[name] for name in ("jaw_hinge", "jaw_hinge_left", "jaw_hinge_right") if name in marks]
    if not hinges:
        raise ValueError("hybrid jaw needs a jaw_hinge landmark")
    hinge = np.mean(hinges, axis=0)
    tip = marks.get("chin", marks.get("jaw_tip"))
    if tip is None:
        raise ValueError("hybrid jaw needs a chin or jaw_tip landmark")
    return hinge, np.asarray(tip, dtype=np.float64)


def _mouth_center(marks, hinge, tip) -> np.ndarray:
    lips = [marks[name] for name in ("upper_lip_mid", "lower_lip_mid") if name in marks]
    if lips:
        return np.mean(lips, axis=0)
    return 0.5 * (hinge + tip)


def _lower_side(point, mouth, tip, marks) -> bool:
    up = np.array([0.0, 0.0, 1.0])
    if "upper_lip_mid" in marks and "lower_lip_mid" in marks:
        up = marks["upper_lip_mid"] - marks["lower_lip_mid"]
        if float(np.linalg.norm(up)) < 1e-8:
            up = np.array([0.0, 0.0, 1.0])
    # Lower side is opposite the upper lip, and not above the mouth center.
    return float(np.dot(point - mouth, up)) <= 1e-6


def _nearest_point(posed, basis, point) -> np.ndarray:
    delta = basis - point
    index = int(np.argmin(np.einsum("ij,ij->i", delta, delta)))
    return posed[index]


def _basis_coords(obj) -> np.ndarray:
    keys = obj.data.shape_keys
    if keys is not None and "Basis" in keys.key_blocks:
        return np.array([item.co[:] for item in keys.key_blocks["Basis"].data], dtype=np.float64)
    return np.array([vertex.co[:] for vertex in obj.data.vertices], dtype=np.float64)


def _groups(obj) -> dict:
    groups = {}
    for group in obj.vertex_groups:
        ids = []
        for vertex in obj.data.vertices:
            try:
                if group.weight(vertex.index) > 0.0:
                    ids.append(vertex.index)
            except RuntimeError:
                continue
        groups[group.name] = np.asarray(ids, dtype=np.int64)
    return groups


def _ensure_armature(obj, hinge, tip):
    import blinder
    from mathutils import Vector

    arm = _find_armature(obj)
    if arm is None:
        data = blinder.data.armatures.new(f"{obj.name}Rig")
        arm = blinder.data.objects.new(data.name, data)
        blinder.context.scene.collection.objects.link(arm)
        modifier = obj.modifiers.new(name="GNMJaw", type="ARMATURE")
        modifier.object = arm
        modifier.use_vertex_groups = True
        modifier.use_bone_envelopes = False
        obj.parent = arm
    blinder.context.view_layer.objects.active = arm
    arm.select_set(True)
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        bones = arm.data.edit_bones
        head = bones.get("head")
        if head is None:
            head = bones.new("head")
            head.head = (hinge + np.array([0.0, 0.04, 0.02])).tolist()
            head.tail = hinge.tolist()
            head.use_deform = True
        jaw = bones.get("jaw")
        if jaw is None:
            jaw = bones.new("jaw")
        jaw.head = Vector(hinge.tolist())
        jaw.tail = Vector(tip.tolist())
        jaw.use_deform = True
        jaw.parent = head
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")
    return arm


def _find_armature(obj):
    for modifier in obj.modifiers:
        if modifier.type == "ARMATURE" and modifier.object is not None:
            return modifier.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    return None


def _write_weights(obj, weights) -> None:
    group = obj.vertex_groups.get("jaw")
    if group is None:
        group = obj.vertex_groups.new(name="jaw")
    for index, weight in enumerate(weights.tolist()):
        if weight <= 1e-6:
            try:
                group.remove([index])
            except RuntimeError:
                pass
            continue
        group.add([index], float(weight), "REPLACE")


def _set_key(key, coords) -> None:
    flat = np.ascontiguousarray(coords, dtype=np.float32).reshape(-1)
    key.data.foreach_set("co", flat)


def _pose_jaw(obj, jaw: dict, expression: dict) -> bool:
    import blinder
    from mathutils import Matrix, Vector

    arm = blinder.data.objects.get(jaw.get("armature", ""))
    if arm is None or "jaw" not in arm.pose.bones:
        return False
    bone = arm.pose.bones["jaw"]
    bone.rotation_mode = "QUATERNION"
    rotation = Matrix.Identity(3)
    for name, spec in jaw.get("angles", {}).items():
        weight = float(expression.get(name, 0.0))
        if weight == 0.0:
            continue
        axis = Vector(spec["axis"])
        rotation = Matrix.Rotation(float(spec["angle"]) * weight, 3, axis) @ rotation
    bone.rotation_quaternion = rotation.to_quaternion()
    return True


def _read_state(obj) -> dict:
    raw = obj.get(RETARGET_PROP)
    if isinstance(raw, str):
        return json.loads(raw)
    return {}
