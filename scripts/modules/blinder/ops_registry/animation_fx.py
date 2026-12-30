# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Motion, retarget-adjacent synthesis, and FX bake tools."""

from __future__ import annotations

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
    "blinder_inspect_motion": Operation(
        "motion_qa.inspect_motion",
        "Check skinning, bind pose, deformation and world-space joint/socket targets. Supply frames as "
        "sample name to frame number; samples named bind or rest must match the bind pose.",
        {"armature": _STRING, "meshes": _NAMES, "frames": {"type": "object", "additionalProperties": _INT},
         "max_influences": _INT, "weight_epsilon": _NUMBER, "weight_sum_tolerance": _NUMBER,
         "discontinuity": _NUMBER, "max_vertex_step": _NUMBER, "max_dimension": _NUMBER,
         "bounds_min": _vector(3), "bounds_max": _vector(3), "bind_tolerance": _NUMBER,
         "rest_tolerance": _NUMBER, "target_tolerance": _NUMBER, "fail_on_warnings": _BOOL,
         "targets": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["name", "frame", "position"],
             "properties": {"name": _STRING, "frame": {"type": ["string", "integer"]},
                            "kind": {"type": "string", "enum": ["joint", "joint_tail", "socket"]},
                            "position": _vector(3), "tolerance": _NUMBER},
         }}},
        ("armature", "frames"), read_only=True,
    ),
    "blinder_anim_synth": Operation(
        "anim_synth.synthesize",
        "Bake a procedural clip onto a biped, quadruped, or bird autorig. "
        "clip is idle, walk, run, trot, gallop, jump, sit, wave, turn_left, or turn_right. "
        "Cyclic clips repeat the first pose on the last frame.",
        {
            "armature": {**_STRING, "description": "Autorig armature name."},
            "clip": {
                "type": "string",
                "enum": ["idle", "walk", "run", "trot", "gallop", "jump", "sit", "wave", "turn_left", "turn_right"],
            },
            "speed": {"type": "number", "exclusiveMinimum": 0},
            "stride": {"type": "number", "exclusiveMinimum": 0},
            "weight": {"type": "number", "exclusiveMinimum": 0},
            "bounce": {"type": "number", "exclusiveMinimum": 0},
            "style": {"anyOf": [{"type": "string", "enum": ["subtle", "neutral", "broad"]}, {"type": "number", "exclusiveMinimum": 0}]},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "cycles": {"type": "integer", "minimum": 1},
            "in_place": _BOOL,
        },
        ("armature",),
    ),
    "blinder_spring_bones": Operation(
        "spring_bones.solve",
        "Bake damped spring motion onto tail, ear, cape, collar, or hair chains. "
        "stiffness, damping, gravity, drag, and inertia shape the swing. "
        "ground and capsules keep tips clear. loop runs a pre-roll so a cyclic clip meets itself.",
        {
            "armature": {**_STRING, "description": "Armature that owns the secondary chains."},
            "chains": {
                "type": "array",
                "items": {"type": "array", "items": _STRING, "minItems": 1},
                "minItems": 1,
                "description": "Ordered bone chains. Omitted chains are detected from bone names.",
            },
            "stiffness": {"type": "number", "exclusiveMinimum": 0},
            "damping": {"type": "number", "minimum": 0, "maximum": 1},
            "gravity": {"type": "number", "minimum": 0},
            "drag": {"type": "number", "minimum": 0},
            "inertia": {"type": "number", "exclusiveMinimum": 0},
            "loop": _BOOL,
            "ground": _NUMBER,
            "capsules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["start", "end", "radius"],
                    "properties": {
                        "start": _vector(3),
                        "end": _vector(3),
                        "radius": {"type": "number", "exclusiveMinimum": 0},
                    },
                },
            },
            "frames": {
                "type": "object",
                "additionalProperties": False,
                "required": ["start", "end"],
                "properties": {"start": _INT, "end": _INT},
            },
            "radius": {"type": "number", "exclusiveMinimum": 0},
            "warmup_cycles": {"type": "integer", "minimum": 1},
        },
        ("armature",),
    ),
    "blinder_skin_polish": Operation(
        "skin_polish.polish",
        "Stress-test joint bends on a skinned mesh, smooth noisy weights near pinched joints, "
        "and bake volume-preserving corrective shapes keyed to the bend.",
        {
            "mesh": {**_STRING, "description": "Skinned mesh name."},
            "armature": {**_STRING, "description": "Armature the mesh is skinned to."},
            "joints": {"type": "array", "items": _STRING, "minItems": 1},
            "bend_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 150},
            "smooth_iterations": {"type": "integer", "minimum": 0},
            "smooth_factor": {"type": "number", "minimum": 0, "maximum": 1},
        },
        ("mesh", "armature"),
    ),
    "blinder_clip_pack": Operation(
        "clip_pack.build",
        "Stitch animation clips with quaternion cross-fades, optional root motion, "
        "foot-contact events, curve compression, and GLB plus USDZ export.",
        {
            "armature": {**_STRING, "description": "Armature that owns the clips."},
            "output_dir": {**_STRING, "description": "Directory for the pack files."},
            "clips": {"type": "array", "items": _STRING, "minItems": 1},
            "root_motion": _BOOL,
            "blend_frames": {"type": "integer", "minimum": 1},
            "fps": {"type": "number", "exclusiveMinimum": 0},
        },
        ("armature", "output_dir"),
    ),
    "blinder_motion_generate": Operation(
        "motion_gen.generate",
        "Generate a text-to-motion clip, retarget it onto an autorig with foot locking, "
        "and score the result. provider mock is the offline fallback. "
        "http, hy-motion, momask, mdm, and motiongpt post to endpoint, or to "
        "BLINDER_MOTION_ENDPOINT and per-alias BLINDER_<ALIAS>_ENDPOINT values. "
        "Optional skeleton, path, keyframes, and constraints are forwarded when the backend accepts them. "
        "UniMate and Kimodo jobs use blinder_submit_job.",
        {
            "target": {**_STRING, "description": "Target autorig armature name."},
            "prompt": {**_STRING, "description": "Motion description."},
            "provider": {**_STRING, "description": "mock, http, hy-motion, momask, mdm, or motiongpt."},
            "frames": {"type": "integer", "minimum": 2},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer"},
            "endpoint": _STRING,
            "foot_lock": _BOOL,
            "skeleton": {
                "anyOf": [_STRING, {"type": "object"}, {"type": "array"}],
                "description": "Optional target skeleton or T-pose forwarded to the backend.",
            },
            "constraints": {
                "anyOf": [{"type": "object"}, {"type": "array"}],
                "description": "Optional motion constraints forwarded to the backend.",
            },
            "path": {
                "type": "array",
                "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 3},
                "description": "Optional root waypoints forwarded to the backend.",
            },
            "keyframes": {"type": "array", "description": "Optional keyframe constraints forwarded to the backend."},
        },
        ("target", "prompt"),
    ),
    "blinder_video_motion": Operation(
        "video_motion.ingest",
        "Load a JSON, NPZ, or BVH pose track, denoise it, align the feet to the ground, "
        "and retarget it onto a Blinder rig with foot locking. "
        "A mocap_anything job can write the track first.",
        {
            "target": {**_STRING, "description": "Target autorig armature name."},
            "filepath": {**_STRING, "description": "JSON, NPZ, or BVH pose track."},
            "backend": {"type": "string", "enum": ["json", "npz", "wham", "gvhmr", "vitpose", "mediapipe", "mocap_anything", "sam3d"]},
            "denoise": {"type": "string", "enum": ["none", "one_euro", "savgol", "both"]},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "foot_lock": _BOOL,
        },
        ("target", "filepath"),
    ),
    "blinder_choreograph": Operation(
        "choreography.choreograph",
        "Compile action beats into full-body motion on a Blinder rig. "
        "Beats are approach, anticipate, leap, land, turn, reach, look_at, idle_hold, and recoil. "
        "spring adds secondary follow-through when the rig has those chains.",
        {
            "armature": {**_STRING, "description": "Armature to animate."},
            "beats": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "anyOf": [
                        {
                            "type": "string",
                            "enum": [
                                "approach", "anticipate", "leap", "land", "turn",
                                "reach", "look_at", "idle_hold", "recoil",
                            ],
                        },
                        {
                            "type": "object",
                            "additionalProperties": True,
                            "required": ["action"],
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "enum": [
                                        "approach", "anticipate", "leap", "land", "turn",
                                        "reach", "look_at", "idle_hold", "recoil",
                                    ],
                                },
                                "target": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                                "duration": {"type": "number", "exclusiveMinimum": 0},
                                "height": {"type": "number", "minimum": 0},
                                "yaw": {"type": "number"},
                                "amount": {"type": "number"},
                                "hand": {"type": "string"},
                            },
                        },
                    ]
                },
            },
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "spring": _BOOL,
            "ground": _NUMBER,
        },
        ("armature", "beats"),
    ),
    "blinder_motion_path": Operation(
        "motion_path.follow",
        "Warp a locomotion clip onto a 3D path. The root follows the spline, "
        "yaw tracks the tangent, bank follows curvature, and pitch follows slope. "
        "A world directory can supply the path through world_route.",
        {
            "armature": {**_STRING, "description": "Armature to animate."},
            "path": {
                "type": "array",
                "minItems": 2,
                "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            },
            "clip": {"type": "string", "enum": ["walk", "run", "trot", "gallop"]},
            "speed": {"type": "number", "exclusiveMinimum": 0},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "stride": {"type": "number", "exclusiveMinimum": 0},
            "bank": {"type": "number", "minimum": 0},
            "terrain": _STRING,
            "world_dir": _STRING,
            "start": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "goal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "size": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "bounds": {"type": "array"},
            "spacing": {"type": "number", "exclusiveMinimum": 0},
            "load_aabbs": {"type": "array"},
        },
        ("armature",),
    ),
    "blinder_motion_style": Operation(
        "motion_style.restyle",
        "Restyle a clip as sneaky, heavy, exhausted, heroic, or playful. "
        "Adjusts spine posture, stride cadence, center-of-gravity drop, head bob, and limb swing.",
        {
            "armature": {**_STRING, "description": "Armature that owns the clip."},
            "style": {"type": "string", "enum": ["sneaky", "heavy", "exhausted", "heroic", "playful"]},
            "clip": {"type": "string"},
            "fps": {"type": "number", "exclusiveMinimum": 0},
        },
        ("armature",),
    ),
    "blinder_motion_ground": Operation(
        "motion_ground.polish",
        "Repair quaternion flips, clamp velocity spikes, enforce joint limits, "
        "and snap feet or paws onto a floor, terrain mesh, or stairs. "
        "Returns a motion_qa report with actionable metrics.",
        {
            "armature": {**_STRING, "description": "Armature that owns the clip."},
            "terrain": _STRING,
            "ground": _NUMBER,
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "max_speed": {"type": "number", "exclusiveMinimum": 0},
            "max_accel": {"type": "number", "exclusiveMinimum": 0},
            "joint_limit": {"type": "number", "exclusiveMinimum": 0},
            "frames": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"start": {"type": "integer"}, "end": {"type": "integer"}},
            },
        },
        ("armature",),
    ),
    "blinder_motion_loop": Operation(
        "motion_loop.loop",
        "Turn a baked clip into a seamless loop. The pass finds a phase-matched cut, "
        "crossfades the window with quaternion slerp, matches root velocity, and bakes "
        "<armature>_loop.",
        {
            "armature": {**_STRING, "description": "Armature that owns the clip."},
            "frames": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"start": {"type": "integer"}, "end": {"type": "integer"}},
            },
            "blend_frames": {"type": "integer", "minimum": 1},
            "fps": {"type": "number", "exclusiveMinimum": 0},
        },
        ("armature",),
    ),
    "blinder_motion_layer": Operation(
        "motion_layer.layer",
        "Layer an overlay clip onto an armature action. overlay is another armature or a "
        "BVH, glTF, GLB, or NPZ filepath. override slerps listed bones toward the overlay. "
        "additive applies the overlay delta from its first frame. Bakes <armature>_layer.",
        {
            "armature": {**_STRING, "description": "Armature that owns the base clip."},
            "overlay": {**_STRING, "description": "Overlay armature name or clip filepath."},
            "bones": {"type": "array", "items": _STRING, "minItems": 1},
            "mode": {"type": "string", "enum": ["override", "additive"]},
            "weight": {"type": "number", "minimum": 0, "maximum": 1},
            "frames": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"start": {"type": "integer"}, "end": {"type": "integer"}},
            },
        },
        ("armature", "overlay"),
    ),
    "blinder_fx_destruction": Operation(
        "fx_destruction.destroy",
        "Fracture a mesh and simulate every shard in one Bullet bake. Pieces collide "
        "with each other, the floor, and animated colliders. There is no blast by default: "
        "if strength and spin are omitted they stay 0, and the pieces fall and crack under "
        "gravity, including when a piece is released on frame_start. An explosion happens "
        "only when the caller sets strength or spin above zero. "
        "mode gravity releases pieces by height, direction, or explicit frames, then "
        "writes the baked shard animation and a VAT pack. "
        "Piece names are {source}_fracture_{index}, plus _{island} when one cell splits. "
        "release_frames may map those names to frames, or list one frame per piece in that order. "
        "Stdio MCP reads a cancel notification between requests, so a cancel cannot arrive during a bake that is already running. "
        "A timeout can stop that bake.",
        {
            "name": {**_STRING, "description": "Source mesh name."},
            "output_dir": {**_STRING, "description": "Directory for the VAT pack."},
            "count": {"type": "integer", "minimum": 2, "maximum": 1000},
            "seed": {"type": "integer", "minimum": 0},
            "frames": {"type": "integer", "minimum": 2, "maximum": 100000},
            "frame_start": {"type": "integer"},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "mode": {"type": "string", "enum": ["radial", "directional", "gravity"], "default": "radial"},
            "origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "strength": {"type": "number", "minimum": 0, "default": 0},
            "spin": {"type": "number", "minimum": 0, "default": 0},
            "gravity": {"type": "number", "minimum": 0},
            "floor": _NUMBER,
            "bounce": {"type": "number", "minimum": 0, "maximum": 1},
            "release": {"type": "string", "enum": ["height", "direction", "frames"]},
            "release_frames": {
                "description": "Piece name to frame, or one frame per piece. Names are {source}_fracture_{index}, plus _{island} if a cell splits.",
                "oneOf": [
                    {"type": "object", "additionalProperties": {"type": "integer"}},
                    {"type": "array", "items": {"type": "integer"}},
                ],
            },
            "release_start": {"type": "integer"},
            "carrier": {**_STRING, "description": "Animated object that carries the shards until release."},
            "colliders": {"type": "array", "items": _STRING},
            "substeps_per_frame": {"type": "integer", "minimum": 1, "maximum": 1000},
            "solver_iterations": {"type": "integer", "minimum": 1, "maximum": 1000},
        },
        ("name", "output_dir"),
    ),
    "blinder_fx_flipbook": Operation(
        "fx_flipbook.generate",
        "Generate a 4x4 or 8x8 VFX flipbook for fire, smoke, explosion, sparks, "
        "shockwave, magic_burst, or splash, plus optional normal, flowmap, and billboard export.",
        {
            "output_dir": {**_STRING, "description": "Directory for the sheet and maps."},
            "preset": {
                "type": "string",
                "enum": ["fire", "smoke", "explosion", "sparks", "shockwave", "magic_burst", "splash"],
            },
            "grid": {"type": "integer", "enum": [4, 8]},
            "size": {"type": "integer", "minimum": 8, "maximum": 256},
            "loop": _BOOL,
            "seed": {"type": "integer", "minimum": 0},
            "normals": _BOOL,
            "flowmap": _BOOL,
            "billboard": _BOOL,
        },
        ("output_dir",),
    ),
    "blinder_fx_particles": Operation(
        "fx_particles.bake",
        "Simulate sparks, embers, dust, rain, snow, magic swirl, slash ribbons, or lightning "
        "with curl turbulence, gravity, drag, and floor or mesh bounce, then export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for the baked particle or ribbon files."},
            "preset": {
                "type": "string",
                "enum": ["sparks", "embers", "dust", "rain", "snow", "magic_swirl", "slash_ribbon", "lightning_arc"],
            },
            "count": {"type": "integer", "minimum": 1, "maximum": 256},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer", "minimum": 0},
            "origin": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "gravity": _NUMBER,
            "drag": {"type": "number", "minimum": 0},
            "turbulence": {"type": "number", "minimum": 0},
            "floor": _NUMBER,
            "bounce": {"type": "number", "minimum": 0, "maximum": 1},
            "collider": _STRING,
            "ribbon_width": {"type": "number", "exclusiveMinimum": 0},
            "samples": {"type": "integer", "minimum": 3, "maximum": 64},
        },
        ("output_dir",),
    ),
    "blinder_fx_water": Operation(
        "fx_water.generate",
        "Generate a looping ocean, pond, impact-ripple, or waterfall mesh with shape keys, "
        "a position VAT, and seamless normal and foam maps, then export glTF and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for the water mesh, maps, and exports."},
            "mode": {"type": "string", "enum": ["ocean", "pond", "ripple", "waterfall"]},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "size": {"type": "number", "exclusiveMinimum": 0},
            "resolution": {"type": "integer", "minimum": 4, "maximum": 64},
            "amplitude": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer", "minimum": 0},
            "impacts": {"type": "integer", "minimum": 1, "maximum": 16},
        },
        ("output_dir",),
    ),
    "blinder_fx_atmosphere": Operation(
        "fx_atmosphere.create",
        "Build god rays, ground fog, Fresnel shields, holograms, or weather presets "
        "for rain, snow, sandstorm, and neon haze, then export glTF and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for the atmosphere export."},
            "preset": {
                "type": "string",
                "enum": ["god_rays", "fog", "shield", "hologram", "rain", "snow", "sandstorm", "neon_haze"],
            },
            "preview": _BOOL,
            "seed": {"type": "integer", "minimum": 0},
        },
        ("output_dir",),
    ),
}
