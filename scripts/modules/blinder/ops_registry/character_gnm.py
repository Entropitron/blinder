# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Autorig, pose, rig controls, retarget, and GNM character tools."""

from __future__ import annotations

import sys

from ..autorig import DESCRIPTION as _AUTORIG_DESCRIPTION
# Read the pose text from the submodule. Importing ``blinder.autorig.pose`` again
# would replace the ``pose`` callable on the package with the module object.
_POSE_DESCRIPTION = sys.modules["blinder.autorig.pose"].DESCRIPTION
from .core import (
    Operation,
    _STRING,
    _BOOL,
    _UNIT,
    _NUMBER,
    _MAP_OR_SCALAR,
    _INT,
    _NAMES,
    _CONTROL,
    _BAKE,
    _vector,
    _INDEX,
    _USD_SHAPE,
    _GLTF_SURFACE,
    _CORNERS,
    _ANCHOR,
    _ANCHORS,
    _SAMPLE_FRAME,
    _FRAMES,
    _OBSTRUCTION_VIEW,
    _RENDER_MODE,
    _ATTRIBUTE_PROPS,
    _SCAN_VIEW,
    _SPECULAR_VIEW,
    _VIEW,
    _INTRINSICS,
    _DISTORTION,
    _BOARD_VIEW,
    _BUDGETS,
    _BASIS_TARGET,
    _DELIVERY,
    _SCULPT_RENDERS,
)


TOOLS = {
    "blinder_retarget_motion": Operation(
        "retarget.retarget",
        "Retarget a BVH, NPZ, glTF, or Mixamo clip onto a Blinder autorig skeleton. "
        "Bone names match through Mixamo, BVH, Rigify, SMPL, SOMA, and quadruped aliases, plus optional overrides. "
        "Rotations use a rest-pose delta, root travel is scaled by hip height, "
        "and planted feet or paws are locked with IK.",
        {
            "target": {**_STRING, "description": "Target autorig armature name."},
            "source": {**_STRING, "description": "Source armature already in the scene."},
            "filepath": {**_STRING, "description": "BVH, NPZ, glTF, or GLB clip path."},
            "mapping": {
                "type": "object",
                "additionalProperties": _STRING,
                "description": "Optional target-bone to source-bone overrides.",
            },
            "foot_lock": {**_BOOL, "description": "Lock planted feet. Default true."},
            "root_scale": {"type": "number", "exclusiveMinimum": 0, "description": "Root travel scale. Default is the hip-height ratio."},
            "fps": {"type": "number", "exclusiveMinimum": 0},
        },
        ("target",),
    ),
    "blinder_retarget_gait": Operation(
        "gait.retarget",
        "Transfer in-place glTF/GLB clips to an unanimated articulated .blinder.json in meters. "
        "Use aligned local axes and standing hip-knee-ankle-contact chains below the root. Names refer "
        "to target objects; source_names maps differing target names to source names. Foot plants are "
        "full-sole, on Z=0. Supply donor stride in glTF meters and stance phases keyed by side. "
        "Resample at 24 Hz and write a new sibling recipe; the live scene does not change.",
        {"source": _STRING, "filepath": _STRING, "output": _STRING, "root": _STRING,
         "source_names": {"type": "object", "additionalProperties": _STRING},
         "stride_scale": {"type": "number", "exclusiveMinimum": 0, "default": 1},
         "legs": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["side", "hip", "knee", "ankle", "contact"],
             "properties": {"side": _STRING, "hip": _STRING, "knee": _STRING, "ankle": _STRING,
                            "contact": _STRING, "pole": _vector(3)},
         }},
         "clips": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["name", "animation"],
             "properties": {"name": _STRING, "animation": {**_INT, "minimum": 0}, "translation_m_yup": _vector(3),
                            "loop": {**_BOOL, "description": "Require matching end poses and weld numerical noise."},
                            "stance_phase": {"type": "object", "additionalProperties": {**_vector(2), "items": _UNIT}}},
         }}}, ("source", "filepath", "output", "root", "legs", "clips"),
    ),
    "blinder_list_controls": Operation(
        "rig_controls.list_controls", "List constraints on an object and its pose bones, or one named bone.",
        {"owner": _STRING, "bone": _STRING}, ("owner",), read_only=True,
    ),
    "blinder_add_ik": Operation(
        "rig_controls.add_ik",
        "Solve an IK chain from a named tip bone toward a target object or bone. Use a pole target to "
        "control bend. chain_count=0 uses all parents. Bake the result before exporting.",
        {**_CONTROL, "armature": _STRING, "chain_count": _INT, "pole_target": _STRING,
         "pole_angle": _NUMBER, "pole_angle_degrees": _NUMBER, "pole_subtarget": _STRING,
         "use_tail": _BOOL, "use_stretch": _BOOL, "use_location": _BOOL,
         "use_rotation": _BOOL, "iterations": _INT},
        ("armature", "bone", "target"),
    ),
    "blinder_add_aim": Operation(
        "rig_controls.add_aim",
        "Aim an object or bone at a target. Use TRACK_Y for a bone or TRACK_NEGATIVE_Z for a camera.",
        {**_CONTROL, "owner": _STRING, "kind": {"type": "string", "enum": ["damped_track", "track_to", "locked_track"]},
         "track_axis": _STRING, "up_axis": _STRING, "lock_axis": _STRING, "head_tail": _UNIT, "use_target_z": _BOOL},
        ("owner", "target"),
    ),
    "blinder_add_copy": Operation(
        "rig_controls.add_copy",
        "Drive an object or pose bone from another transform. Set owner_space and target_space to LOCAL "
        "to transfer local motion between aligned rest axes.",
        {**_CONTROL, "owner": _STRING, "kind": {"type": "string", "enum": ["location", "rotation", "scale", "transforms"]},
         "axes": _NAMES, "invert": _NAMES, "use_offset": _BOOL, "mix_mode": _STRING,
         "owner_space": _STRING, "target_space": _STRING, "head_tail": _UNIT, "remove_target_shear": _BOOL},
        ("owner", "target"),
    ),
    "blinder_bake_pose": Operation(
        "rig_controls.bake_pose",
        "Sample solved pose bones and key the current action, including the end frame. By default removes "
        "ALL constraints on sampled bones; checkpoint before baking. Live constraints are not a recipe.",
        {**_BAKE, "armature": _STRING, "bones": _NAMES, "clear_constraints": _BOOL, "channels": _NAMES},
        ("armature", "frame_start", "frame_end"),
    ),
    "blinder_autorig": Operation(
        "autorig.autorig",
        _AUTORIG_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "Exactly one of templates, create, adjust, weights, edit_weights, check, template_save, remove. "
                    "templates lists built-in biped, quadruped, bird, custom and saved templates. "
                    "create places joints from the mesh and binds with blinder_rig bind_skinned. "
                    "template is biped, quadruped, bird, custom, or a saved name. "
                    "weights.method is geodesic_voxel (default), bone_heat, proximity, from_regions, or blender_auto. "
                    "max_influences defaults to 4. check returns weight sum error and influence counts."
                ),
                "properties": {
                    "templates": {"type": "object"},
                    "create": {"type": "object"},
                    "adjust": {"type": "object"},
                    "weights": {"type": "object"},
                    "edit_weights": {"type": "object"},
                    "check": {"type": "object"},
                    "template_save": {"type": "object"},
                    "remove": {"type": "object"},
                },
            },
            "dry_run": {**_BOOL, "default": False},
            "verify": {"description": "Accepted and not applied."},
            "checkpoint": {"anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}]},
            "device": {"description": "Ignored. Weights run on CPU.", "anyOf": [{"type": "string"}, {"type": "object"}]},
            "threads": {"type": "integer", "minimum": 1},
            "seed": {"type": "integer", "default": 0},
            "request_id": {**_STRING},
        },
        ("action",),
    ),
    "blinder_pose": Operation(
        "autorig.pose",
        _POSE_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "Exactly one of set, ik, library, from_image, evaluate, to_rest, reset. "
                    "set is FK pose-bone rotation. pose names a library entry. "
                    "ik calls blinder_add_ik. library ops are save, list, load, apply, mirror, delete. "
                    "from_image takes keypoints. An estimator returns ESTIMATOR_MISSING. "
                    "evaluate reports volume loss and edge stretch. "
                    "to_rest inverts linear blend skinning for a FLOAT_VECTOR edit and refuses a singular matrix."
                ),
                "properties": {
                    "set": {"type": "object"},
                    "ik": {"type": "object"},
                    "library": {"type": "object"},
                    "from_image": {"type": "object"},
                    "evaluate": {"type": "object"},
                    "to_rest": {"type": "object"},
                    "reset": {"type": "object"},
                },
            },
            "dry_run": {**_BOOL, "default": False},
            "verify": {"description": "Accepted and not applied."},
            "checkpoint": {"anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}]},
            "device": {"description": "Ignored. Posing runs on CPU.", "anyOf": [{"type": "string"}, {"type": "object"}]},
            "threads": {"type": "integer", "minimum": 1},
            "seed": {"type": "integer", "default": 0},
            "request_id": {**_STRING},
        },
        ("action",),
    ),
    "blinder_gnm_head": Operation(
        "gnm.create_head",
        "Create a GNM head or body from a local .npz archive. "
        "Missing weights return DEPENDENCY_MISSING. Blinder does not download them. "
        "Identity is coefficients, or gender plus ethnicity drawn from the local decoder. "
        "A body can instead sample correlated skeletal proportions and edit per-bone skel_* lengths. "
        "Expression is coefficients or expression_name. "
        "Rotations are axis-angle vectors in joint order, in the archive rotation frame. "
        "The mesh is authored in Z-up metres with UDIM tiles 1001-1007 and an armature. "
        "A body armature has 64 control bones and 24 swing-twist helpers. "
        "Relative shape keys are authored when the expression basis is small.",
        {
            "name": {**_STRING, "description": "Object name. Default GNMHead, or GNMBody when variant is body."},
            "model": {"type": "string", "description": "Path to a .npz archive or a directory that contains one."},
            "version": {"type": "string", "description": "Optional GNM version. Must match the archive when both are set."},
            "variant": {
                "type": "string",
                "enum": ["head", "openxr_head", "body"],
                "description": "Shape variant. Default openxr_head when model is a directory or a search root.",
            },
            "identity": {"type": "array", "items": {"type": "number"}},
            "gender": {"type": "string", "enum": ["female", "male"]},
            "ethnicity": {
                "type": "string",
                "enum": ["middle_eastern", "asian", "white", "black"],
                "description": "Identity-decoder category stored in the published model.",
            },
            "seed": {"type": "integer"},
            "expression": {"type": "array", "items": {"type": "number"}},
            "expression_name": {"type": "string"},
            "rotations": {
                "type": "array",
                "items": {"type": "number"},
                "description": "Joint axis-angle values, three numbers per joint.",
            },
            "translation": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "blendshapes": {"type": "string", "enum": ["auto", "all", "none"]},
            "build_rig": _BOOL,
            "materials": _BOOL,
            "skeletal_sample": {
                **_BOOL,
                "description": "Sample correlated body proportions and independent surface residuals.",
            },
            "bone_edits": {
                "type": "object",
                "additionalProperties": {"type": "number"},
                "description": "Per-bone axial edits keyed by joint or skel_<joint>.",
            },
            "bone_units": {
                "type": "string",
                "enum": ["sigma", "delta"],
                "description": "sigma multiplies the marginal 1-sigma scale. delta writes the raw length delta.",
            },
        },
        (),
    ),
    "blinder_gnm_update": Operation(
        "gnm.update_head",
        "Change identity, expression, or pose on a GNM head or body. "
        "The mesh object and anything parented to it stay. "
        "Omitted fields keep the values stored on the object. "
        "A body accepts skeletal_sample and per-bone bone_edits. "
        "On a retargeted face, expression may be an OpenXR weight object; "
        "that updates the shape keys and the jaw bone together.",
        {
            "name": _STRING,
            "identity": {"type": "array", "items": {"type": "number"}},
            "gender": {"type": "string", "enum": ["female", "male"]},
            "ethnicity": {"type": "string", "enum": ["middle_eastern", "asian", "white", "black"]},
            "seed": {"type": "integer"},
            "expression": {
                "anyOf": [
                    {"type": "array", "items": {"type": "number"}},
                    {"type": "object"},
                ]
            },
            "expression_name": {"type": "string"},
            "rotations": {"type": "array", "items": {"type": "number"}},
            "translation": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "skeletal_sample": _BOOL,
            "bone_edits": {"type": "object", "additionalProperties": {"type": "number"}},
            "bone_units": {"type": "string", "enum": ["sigma", "delta"]},
        },
        ("name",),
    ),
    "blinder_gnm_retarget": Operation(
        "gnm.retarget",
        "Retarget GNM or source-mesh blendshapes onto a target face with deformation transfer. "
        "Landmarks are {name: [x, y, z] or vertex index}. "
        "Seam masks keep the upper and lower lip, and the eyelids, from matching across an opening. "
        "Missing GNM weights return DEPENDENCY_MISSING. "
        "jaw_bone adds a jaw bone and leaves only the fleshy residual in jaw_drop. "
        "landmarks may be \"auto\" to detect features and mouth seams. "
        "creature_bones adds eye, ear, and tongue bones. "
        "Oral-cavity hygiene keeps teeth, tongue, and inner-lip vertices on their own side of the jaw seam.",
        {
            "target_object": _STRING,
            "landmarks": {"anyOf": [{"type": "object"}, {"type": "string", "enum": ["auto"]}]},
            "source_object": _STRING,
            "source_landmarks": {"anyOf": [{"type": "object"}, {"type": "string", "enum": ["auto"]}]},
            "model": {"type": "string", "description": "Path to a .npz archive or a directory that contains one."},
            "variant": {"type": "string", "enum": ["head", "openxr_head"]},
            "shapes": {"type": "array", "items": _STRING},
            "seam_masks": {"type": "object"},
            "jaw_bone": _BOOL,
            "jaw_max_angle_deg": {"type": "number", "exclusiveMinimum": 0},
            "creature_bones": _BOOL,
        },
        ("target_object", "landmarks"),
    ),
    "blinder_gnm_attach_body": Operation(
        "gnm.attach_body",
        "Stitch an existing face armature onto a body armature. Loads no weights. "
        "Create a GNM Body v4 with blinder_gnm_head and variant \"body\". "
        "The face keeps its shape keys and facial bones. "
        "The face armature is parented to the body head bone so posing and gait clips carry it. "
        "Grooms on the face surface stay attached.",
        {
            "face": {**_STRING, "description": "Face mesh object name."},
            "body_rig": {**_STRING, "description": "Body armature object name."},
            "body_mesh": {**_STRING, "description": "Optional body mesh, recorded on the face."},
            "head_bone": {**_STRING, "description": "Body bone that carries the face. Default head."},
            "align": {**_BOOL, "description": "Move the face onto the head bone before parenting. Default true."},
            "groom": {**_STRING, "description": "Optional groom to keep on the face surface."},
            "merge_armatures": {
                **_BOOL,
                "description": "Copy facial bones into the body armature. Default false keeps two armatures.",
            },
        },
        ("face", "body_rig"),
    ),
    "blinder_assemble_character": Operation(
        "assemble_character.assemble_character",
        "Assemble a character from a head, body, optional garment, and optional groom. "
        "GNM weights are used when they are installed. Missing weights do not stop the assembly. "
        "The result is a manifest of the objects that were created or reused.",
        {
            "output_dir": {**_STRING, "description": "Optional directory for character_manifest.json."},
            "name": {**_STRING, "description": "Character name prefix. Default Character."},
            "face": {**_STRING, "description": "Existing face mesh. A GNM head or stand-in is created when omitted."},
            "body": {**_STRING, "description": "Existing body mesh."},
            "body_rig": {**_STRING, "description": "Existing body armature."},
            "garment": {**_STRING, "description": "Existing garment mesh, or a sew preset such as shirt."},
            "groom": {**_BOOL, "description": "Grow a short groom on the face."},
            "cards": {**_BOOL, "description": "Build hair cards when an atlas can be written."},
            "merge_armatures": {**_BOOL, "description": "Merge the face armature into the body. Default false."},
            "simulate_garment": {**_BOOL, "description": "Drape the garment hem after fitting."},
            "solver": {"type": "string", "enum": ["numpy", "xpbd"], "description": "Garment solver. Default numpy."},
            "atlas_path": {**_STRING, "description": "Optional hair-card atlas PNG."},
        },
        (),
    ),
    "blinder_gnm_lipsync": Operation(
        "gnm.lipsync",
        "Bake OpenXR lip-sync onto a GNM head, a GNM body, or a retargeted face. "
        "Pass a PCM WAV path, a video or non-WAV audio file when FFmpeg is available, "
        "a phoneme, viseme, or text transcript, or a curves.json file from Audio2Face. "
        "Blinks, eye saccades, and small head nods are added by default. "
        "Shape keys and the hybrid jaw bone are keyframed when they exist.",
        {
            "name": _STRING,
            "audio": _STRING,
            "transcript": {"anyOf": [{"type": "string"}, {"type": "array"}]},
            "curves": {**_STRING, "description": "Audio2Face-style curves.json path."},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "blink": _BOOL,
            "saccades": _BOOL,
            "nods": _BOOL,
            "start_frame": {"type": "integer", "minimum": 0},
        },
        ("name",),
    ),
    "blinder_gnm_fit": Operation(
        "gnm.fit",
        "Submit a GNM prediction job for a portrait, several photos, a video, or landmarks. "
        "The provider runs outside Blinder. Poll blinder_job_status. "
        "When import_to_scene is true, the first completed status builds the head.",
        {
            "task": {
                "type": "string",
                "enum": ["fit_image", "fit_images", "fit_video", "predict_landmarks"],
            },
            "inputs": {"type": "array", "items": _STRING, "minItems": 1},
            "parameters": {"type": "object"},
        },
        ("task", "inputs"),
    ),
}
