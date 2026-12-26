# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Map ARKit 52 blendshape names onto GNM and OpenXR shape keys.

A correspondence is used only when the target mesh already has that shape.
Missing ARKit names are reported and no new shapes are invented.
"""

from __future__ import annotations

ARKIT_52 = (
    "eyeBlinkLeft",
    "eyeLookDownLeft",
    "eyeLookInLeft",
    "eyeLookOutLeft",
    "eyeLookUpLeft",
    "eyeSquintLeft",
    "eyeWideLeft",
    "eyeBlinkRight",
    "eyeLookDownRight",
    "eyeLookInRight",
    "eyeLookOutRight",
    "eyeLookUpRight",
    "eyeSquintRight",
    "eyeWideRight",
    "jawForward",
    "jawLeft",
    "jawRight",
    "jawOpen",
    "mouthClose",
    "mouthFunnel",
    "mouthPucker",
    "mouthLeft",
    "mouthRight",
    "mouthSmileLeft",
    "mouthSmileRight",
    "mouthFrownLeft",
    "mouthFrownRight",
    "mouthDimpleLeft",
    "mouthDimpleRight",
    "mouthStretchLeft",
    "mouthStretchRight",
    "mouthRollLower",
    "mouthRollUpper",
    "mouthShrugLower",
    "mouthShrugUpper",
    "mouthPressLeft",
    "mouthPressRight",
    "mouthLowerDownLeft",
    "mouthLowerDownRight",
    "mouthUpperUpLeft",
    "mouthUpperUpRight",
    "browDownLeft",
    "browDownRight",
    "browInnerUp",
    "browOuterUpLeft",
    "browOuterUpRight",
    "cheekPuff",
    "cheekSquintLeft",
    "cheekSquintRight",
    "noseSneerLeft",
    "noseSneerRight",
    "tongueOut",
)

# Candidate GNM / OpenXR / retarget names, first match wins.
_CORRESPONDENCE: dict[str, tuple[str, ...]] = {
    "eyeBlinkLeft": ("eyes_closed_l", "eyeBlinkLeft", "eyeBlink_L"),
    "eyeBlinkRight": ("eyes_closed_r", "eyeBlinkRight", "eyeBlink_R"),
    "eyeLookDownLeft": ("eyes_look_down_l", "eyeLookDownLeft"),
    "eyeLookDownRight": ("eyes_look_down_r", "eyeLookDownRight"),
    "eyeLookInLeft": ("eyes_look_right_l", "eyeLookInLeft"),
    "eyeLookOutLeft": ("eyes_look_left_l", "eyeLookOutLeft"),
    "eyeLookUpLeft": ("eyes_look_up_l", "eyeLookUpLeft"),
    "eyeLookInRight": ("eyes_look_left_r", "eyeLookInRight"),
    "eyeLookOutRight": ("eyes_look_right_r", "eyeLookOutRight"),
    "eyeLookUpRight": ("eyes_look_up_r", "eyeLookUpRight"),
    "eyeSquintLeft": ("eyes_squint_l", "squint", "eyeSquintLeft"),
    "eyeSquintRight": ("eyes_squint_r", "squint", "eyeSquintRight"),
    "jawLeft": ("jaw_left", "jaw_sideways_left", "jawLeft"),
    "jawRight": ("jaw_right", "jaw_sideways_right", "jawRight"),
    "jawOpen": ("jaw_drop", "jawOpen"),
    "mouthClose": ("lips_toward", "mouthClose"),
    "mouthFunnel": ("lip_funneler_lt", "funneler", "mouthFunnel"),
    "mouthPucker": ("lip_pucker_l", "pucker", "mouthPucker"),
    "mouthLeft": ("mouth_left", "mouthLeft"),
    "mouthRight": ("mouth_right", "mouthRight"),
    "mouthSmileLeft": ("lip_corner_puller_l", "smile_wide", "happy", "mouthSmileLeft"),
    "mouthSmileRight": ("lip_corner_puller_r", "smile_wide", "happy", "mouthSmileRight"),
    "mouthFrownLeft": ("lip_corner_depressor_l", "corners_down", "mouthFrownLeft"),
    "mouthFrownRight": ("lip_corner_depressor_r", "corners_down", "mouthFrownRight"),
    "mouthStretchLeft": ("lip_stretcher_l", "mouthStretchLeft"),
    "mouthStretchRight": ("lip_stretcher_r", "mouthStretchRight"),
    "mouthRollLower": ("lips_roll_in", "mouthRollLower"),
    "mouthRollUpper": ("lips_roll_in", "mouthRollUpper"),
    "mouthPressLeft": ("lip_pressor_l", "mouthPressLeft"),
    "mouthPressRight": ("lip_pressor_r", "mouthPressRight"),
    "mouthLowerDownLeft": ("lower_lip_depressor_l", "mouthLowerDownLeft"),
    "mouthLowerDownRight": ("lower_lip_depressor_r", "mouthLowerDownRight"),
    "mouthUpperUpLeft": ("upper_lip_raiser_l", "mouthUpperUpLeft"),
    "mouthUpperUpRight": ("upper_lip_raiser_r", "mouthUpperUpRight"),
    "cheekPuff": ("blow", "cheek_puff", "cheekPuff"),
    "noseSneerLeft": ("snarl", "noseSneerLeft"),
    "noseSneerRight": ("snarl", "noseSneerRight"),
    "tongueOut": ("tongue_out", "tongueOut"),
    "browInnerUp": ("brow_inner_up", "surprise", "browInnerUp"),
    "browDownLeft": ("brow_down_l", "browDownLeft"),
    "browDownRight": ("brow_down_r", "browDownRight"),
    "browOuterUpLeft": ("brow_outer_up_l", "browOuterUpLeft"),
    "browOuterUpRight": ("brow_outer_up_r", "browOuterUpRight"),
}


def map_arkit(shape_names: list[str] | tuple[str, ...] | set[str]) -> dict:
    """Return ARKit names that correspond to ``shape_names``, plus unmapped names."""
    present = {str(name) for name in shape_names}
    mapped: dict[str, str] = {}
    unmapped: list[str] = []
    for ark in ARKIT_52:
        hit = next((name for name in _CORRESPONDENCE.get(ark, ()) if name in present), None)
        if hit is None and ark in present:
            hit = ark
        if hit is None:
            unmapped.append(ark)
        else:
            mapped[ark] = hit
    return {
        "mapped": mapped,
        "unmapped": unmapped,
        "mapped_count": len(mapped),
        "unmapped_count": len(unmapped),
    }


def apply_arkit_aliases(mesh_name: str) -> dict:
    """Duplicate existing corresponding keys under ARKit names. Does not invent shapes."""
    import blinder

    obj = blinder.data.objects.get(mesh_name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {mesh_name!r} was not found")
    keys = obj.data.shape_keys
    names = [] if keys is None else [block.name for block in keys.key_blocks]
    report = map_arkit(names)
    created = []
    if keys is not None:
        for ark, source in report["mapped"].items():
            if ark in keys.key_blocks or source not in keys.key_blocks:
                continue
            src = keys.key_blocks[source]
            dest = obj.shape_key_add(name=ark, from_mix=False)
            for index, item in enumerate(src.data):
                dest.data[index].co = item.co
            created.append(ark)
    report["created"] = created
    report["mesh"] = obj.name
    report["ok"] = True
    return report
