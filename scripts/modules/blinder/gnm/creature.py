# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Eyeball, ear, and tongue bones for a retargeted creature face."""

from __future__ import annotations

import json

import numpy as np

from . import hybrid_jaw, landmarks as landmark_table

_BONES = ("eye_l", "eye_r", "ear_l", "ear_r", "tongue")


def apply_creature_bones(obj, landmarks: dict) -> dict:
    """Place eye, ear, and tongue bones on the face armature."""
    basis = hybrid_jaw._basis_coords(obj)
    marks = landmark_table.landmark_positions(basis, _with_ears(basis, landmarks))
    hinge, tip = hybrid_jaw._hinge_and_tip(marks)
    arm = hybrid_jaw._ensure_armature(obj, hinge, tip)
    placements = _placements(marks, hinge, tip)
    _write_bones(arm, placements)
    _skin_features(obj, basis, placements)
    state = hybrid_jaw._read_state(obj)
    state["creature_bones"] = True
    state["creature"] = {
        "armature": arm.name,
        "bones": {name: {key: value.tolist() for key, value in item.items()} for name, item in placements.items()},
    }
    obj[hybrid_jaw.RETARGET_PROP] = json.dumps(state)
    return state["creature"]


def pose_creature(obj, expression: dict) -> bool:
    """Pose eyes and tongue from OpenXR look and tongue weights."""
    import blinder
    from mathutils import Euler

    state = hybrid_jaw._read_state(obj)
    creature = state.get("creature") if isinstance(state.get("creature"), dict) else None
    if not creature:
        return False
    arm = blinder.data.objects.get(creature.get("armature", ""))
    if arm is None:
        return False
    posed = False
    for side, suffix in (("eye_l", "l"), ("eye_r", "r")):
        bone = arm.pose.bones.get(side)
        if bone is None:
            continue
        bone.rotation_mode = "XYZ"
        yaw = 0.35 * (float(expression.get(f"eyes_look_left_{suffix}", 0.0)) - float(expression.get(f"eyes_look_right_{suffix}", 0.0)))
        pitch = 0.35 * (float(expression.get(f"eyes_look_down_{suffix}", 0.0)) - float(expression.get(f"eyes_look_up_{suffix}", 0.0)))
        bone.rotation_euler = Euler((pitch, 0.0, yaw))
        posed = True
    tongue = arm.pose.bones.get("tongue")
    if tongue is not None:
        tongue.rotation_mode = "XYZ"
        tongue.location = (
            0.01 * (float(expression.get("tongue_left", 0.0)) - float(expression.get("tongue_right", 0.0))),
            -0.03 * float(expression.get("tongue_out", 0.0)),
            0.01 * (float(expression.get("tongue_up", 0.0)) - float(expression.get("tongue_down", 0.0))),
        )
        posed = True
    return posed


def _with_ears(vertices, landmarks) -> dict:
    marks = dict(landmarks)
    if "ear_l" not in marks or "ear_r" not in marks:
        side = vertices[:, 0]
        high = vertices[:, 2] >= np.quantile(vertices[:, 2], 0.7)
        if "ear_l" not in marks:
            ids = np.flatnonzero(high) if np.any(high) else np.arange(len(vertices))
            marks["ear_l"] = vertices[ids[np.argmax(side[ids])]]
        if "ear_r" not in marks:
            ids = np.flatnonzero(high) if np.any(high) else np.arange(len(vertices))
            marks["ear_r"] = vertices[ids[np.argmin(side[ids])]]
    return marks


def _placements(marks, hinge, tip) -> dict:
    left_eye = 0.5 * (marks["left_eye_outer"] + marks["left_eye_inner"])
    right_eye = 0.5 * (marks["right_eye_outer"] + marks["right_eye_inner"])
    mouth = 0.5 * (marks["upper_lip_mid"] + marks["lower_lip_mid"])
    forward = tip - hinge
    if float(np.linalg.norm(forward)) < 1e-8:
        forward = np.array([0.0, -1.0, 0.0])
    forward = forward / np.linalg.norm(forward)
    return {
        "eye_l": {"head": left_eye, "tail": left_eye + 0.02 * forward},
        "eye_r": {"head": right_eye, "tail": right_eye + 0.02 * forward},
        "ear_l": {"head": marks["ear_l"], "tail": marks["ear_l"] + np.array([0.0, 0.0, 0.02])},
        "ear_r": {"head": marks["ear_r"], "tail": marks["ear_r"] + np.array([0.0, 0.0, 0.02])},
        "tongue": {"head": mouth - 0.02 * forward, "tail": mouth + 0.04 * forward},
    }


def _write_bones(arm, placements) -> None:
    import blinder
    from mathutils import Vector

    blinder.context.view_layer.objects.active = arm
    arm.select_set(True)
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        bones = arm.data.edit_bones
        head = bones.get("head")
        jaw = bones.get("jaw")
        for name, item in placements.items():
            bone = bones.get(name) or bones.new(name)
            bone.head = Vector(item["head"].tolist())
            bone.tail = Vector(item["tail"].tolist())
            bone.use_deform = True
            bone.parent = jaw if name == "tongue" and jaw is not None else head
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")


def _skin_features(obj, vertices, placements) -> None:
    for name, item in placements.items():
        group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
        center = 0.5 * (item["head"] + item["tail"])
        radius = max(float(np.linalg.norm(item["tail"] - item["head"])), 0.015)
        delta = np.linalg.norm(vertices - center, axis=1)
        for index, distance in enumerate(delta.tolist()):
            if distance > radius * 1.8:
                continue
            weight = float(np.clip(1.0 - distance / (radius * 1.8), 0.0, 1.0))
            if weight > 1e-4:
                group.add([index], weight, "REPLACE")
    _ = _BONES
