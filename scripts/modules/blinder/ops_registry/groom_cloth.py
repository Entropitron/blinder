# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Groom, hair, cloth, garment, and soft-body tools."""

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
    "blinder_groom_to_cards": Operation(
        "groom_cards.to_cards",
        "Convert a curve groom into hair-card ribbons and write albedo, alpha, normal, "
        "depth, root-to-tip, and flow atlas PNGs, then export glTF and USDZ.",
        {
            "name": {**_STRING, "description": "Hair curves object to convert."},
            "output_dir": {**_STRING, "description": "Directory for card atlases and exports."},
            "width": {"type": "number", "exclusiveMinimum": 0},
            "lod_levels": {"type": "integer", "minimum": 0, "maximum": 4},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
        },
        ("name", "output_dir"),
    ),
    "blinder_groom_fur_shells": Operation(
        "groom_cards.fur_shells",
        "Build concentric fur-shell layers and write strand-dot, alpha, height, and density "
        "maps, then export glTF and USDZ. The existing blinder_fur_shells tool is unchanged.",
        {
            "name": {**_STRING, "description": "Groom or surface mesh to grow shells on."},
            "output_dir": {**_STRING, "description": "Directory for shell maps and exports."},
            "layers": {"type": "integer", "minimum": 2, "maximum": 8},
            "thickness": {"type": "number", "exclusiveMinimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("name", "output_dir"),
    ),
    "blinder_groom_coat": Operation(
        "groom_coat.apply",
        "Groom a surface with anatomic fur flow, zone length and density masks, "
        "curl, braid, or clump styling, and a coat pattern on skin and strands.",
        {
            "name": {**_STRING, "description": "Surface mesh to groom."},
            "output_dir": {**_STRING, "description": "Directory for the coat texture and exports."},
            "pattern": {
                "type": "string",
                "enum": ["stripes", "spots", "piebald", "tuxedo", "badger", "gradient"],
            },
            "style": {"type": "string", "enum": ["curl", "braid", "clump"]},
            "count": {"type": "integer", "minimum": 4, "maximum": 500000},
            "count_cap": {
                "type": "integer",
                "minimum": 4,
                "maximum": 500000,
                "description": "Optional maximum allowed strand count (default 500000).",
            },
            "seed": {"type": "integer", "minimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
        },
        ("name", "output_dir"),
    ),
    "blinder_groom_sim": Operation(
        "groom_sim.bake",
        "Simulate groom guides with wind, gravity, inertia, stiffness, damping, and capsule "
        "collision, then bake animated hair-card morphs to glTF and USD plus BasisCurves. "
        "Optional deform_surface pins roots to an animated mesh so inertia follows that motion. "
        "Optional collision_mesh pushes penetrating strand points out of the body. "
        "frames defaults to a cap of 120; pass frame_cap to raise that limit.",
        {
            "name": {**_STRING, "description": "Hair curves object to simulate."},
            "output_dir": {**_STRING, "description": "Directory for the animated export."},
            "frames": {
                "type": "integer",
                "minimum": 2,
                "description": "Simulation frames. Must be <= frame_cap (default 120).",
            },
            "frame_cap": {
                "type": "integer",
                "minimum": 2,
                "description": "Maximum allowed frames. Default 120.",
            },
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "wind": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "wind_strength": {"type": "number", "minimum": 0},
            "gravity": {"type": "number", "minimum": 0},
            "stiffness": {"type": "number", "exclusiveMinimum": 0},
            "damping": {"type": "number", "minimum": 0},
            "inertia": {"type": "number", "minimum": 0},
            "motion": {
                "type": "number",
                "minimum": 0,
                "description": "Sine root offset used when deform_surface is omitted.",
            },
            "capsule_radius": {"type": "number", "exclusiveMinimum": 0},
            "capsule_center": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "capsule_height": {"type": "number", "exclusiveMinimum": 0},
            "deform_surface": {
                **_STRING,
                "description": (
                    "Optional mesh whose evaluated armature or shape-key pose moves strand roots. "
                    "Omit to keep the sine motion offset."
                ),
            },
            "collision_mesh": {
                **_STRING,
                "description": (
                    "Optional body mesh. Strand points that penetrate it are pushed out along "
                    "the surface normal. Capsule collision still runs."
                ),
            },
        },
        ("name", "output_dir"),
    ),
    "blinder_hair_shader": Operation(
        "hair_shader.apply",
        "Apply a melanin hair or fur preset to guide curves and bake a card material with "
        "anisotropy, sheen, and specular for glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "jet_black",
                    "chestnut",
                    "auburn",
                    "blonde",
                    "platinum",
                    "silver_gray",
                    "dyed_ombre",
                    "double_coat_animal",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional hair curves object to shade."},
            "root_color": {
                "type": "array",
                "items": _NUMBER,
                "minItems": 3,
                "maxItems": 4,
                "description": "Optional RGB root color driven along strands via HairInfo.Intercept.",
            },
            "tip_color": {
                "type": "array",
                "items": _NUMBER,
                "minItems": 3,
                "maxItems": 4,
                "description": "Optional RGB tip color driven along strands via HairInfo.Intercept.",
            },
            "emission_tip_strength": {
                "type": "number",
                "minimum": 0,
                "description": "Optional tip emission strength driven by HairInfo.Intercept.",
            },
            "iridescence": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "Optional view- and intercept-driven spectral iridescence weight (0..1).",
            },
        },
        ("output_dir",),
    ),
    "blinder_hair_variation": Operation(
        "hair_variation.apply",
        "Bake per-strand melanin jitter, root-to-tip bleach, salt-and-pepper gray, root AO, "
        "and wetness onto groom attributes and card textures.",
        {
            "name": {**_STRING, "description": "Hair curves object to vary."},
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "melanin": {"type": "number", "minimum": 0, "maximum": 1},
            "redness": {"type": "number", "minimum": 0, "maximum": 1},
            "jitter": {"type": "number", "minimum": 0, "maximum": 1},
            "bleach": {"type": "number", "minimum": 0, "maximum": 1},
            "gray": {"type": "number", "minimum": 0, "maximum": 1},
            "wetness": {"type": "number", "minimum": 0, "maximum": 1},
            "seed": {"type": "integer", "minimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
        },
        ("name", "output_dir"),
    ),
    "blinder_hair_card_maps": Operation(
        "hair_card_maps.bake",
        "Bake hair-card flow, specular shift, self-shadow AO, and dithered alpha maps, "
        "then export the card to glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
            "strands": {"type": "integer", "minimum": 2, "maximum": 32},
            "name": {**_STRING, "description": "Optional hair-card mesh to shade."},
        },
        ("output_dir",),
    ),
    "blinder_groom_undercoat": Operation(
        "groom_undercoat.bake",
        "Project groom root density and coat color onto the skin albedo and roughness "
        "so parted or thin fur does not leave bare skin.",
        {
            "skin": {**_STRING, "description": "Skin mesh that receives the bleed."},
            "groom": {**_STRING, "description": "Hair curves whose roots tint the skin."},
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "coat": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "skin_color": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "radius": {"type": "number", "exclusiveMinimum": 0},
            "part": {"type": "number", "minimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("skin", "groom", "output_dir"),
    ),
    "blinder_softbody_rig": Operation(
        "softbody_rig.setup",
        "Detect soft-body zones on a rigged character, lock hinge joints, and write jiggle bones or a vertex goal group.",
        {
            "output_dir": {**_STRING, "description": "Directory for softbody_rig.json and the rigged GLB."},
            "mesh": {**_STRING, "description": "Skinned character mesh."},
            "armature": {**_STRING, "description": "Optional autorig armature. The mesh armature modifier is used when omitted."},
            "preset": {
                "type": "string",
                "enum": ["muscle_firm", "fat_soft", "cartoon_squash", "ears_tail", "plush_toy", "water_balloon"],
            },
            "mode": {"type": "string", "enum": ["jiggle_bones", "vertex_goal"]},
            "zones": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "bone": _STRING,
                        "center": _vector(3),
                        "radius": {"type": "number", "exclusiveMinimum": 0},
                        "goal": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                },
            },
            "frames": {"type": "integer", "minimum": 4, "maximum": 48},
        },
        ("output_dir", "mesh"),
    ),
    "blinder_softbody_bake": Operation(
        "softbody_bake.bake",
        "Bake a soft-body character to jiggle-bone keys, a runtime spring rig, or a vertex animation texture.",
        {
            "output_dir": {**_STRING, "description": "Directory for the baked GLB, USDZ, and optional VAT."},
            "mesh": {**_STRING, "description": "Skinned character mesh."},
            "armature": {**_STRING, "description": "Optional autorig armature. The mesh armature modifier is used when omitted."},
            "mode": {"type": "string", "enum": ["baked_bones", "runtime_rig", "vat", "point_cache"]},
            "frames": {"type": "integer", "minimum": 4, "maximum": 48},
            "preroll": {"type": "integer", "minimum": 0, "maximum": 48},
            "loop": {"type": "boolean"},
        },
        ("output_dir", "mesh"),
    ),
    "blinder_softbody_prop": Operation(
        "softbody_prop.simulate",
        "Drop a squishy prop onto a collider and export a VAT, GLB, USDZ, and preview.",
        {
            "output_dir": {**_STRING, "description": "Directory for the prop bake, preview, and exports."},
            "preset": {"type": "string", "enum": ["stuffed_animal", "water_balloon", "cushion", "jelly"]},
            "mesh": {**_STRING, "description": "Optional existing prop mesh. A preset mesh is created when omitted."},
            "frames": {"type": "integer", "minimum": 4, "maximum": 48},
            "drop_height": {"type": "number", "exclusiveMinimum": 0},
        },
        ("output_dir",),
    ),
    "blinder_cloth_sim": Operation(
        "cloth_sim.simulate",
        "Simulate XPBD cloth with pins, wind, and capsule collision, then export a USD point cache, glTF morphs, and a VAT.",
        {
            "output_dir": {**_STRING, "description": "Directory for the cache, morphs, and VAT."},
            "preset": {"type": "string", "enum": ["flag", "cape", "curtain", "tablecloth", "skirt"]},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "columns": {"type": "integer", "minimum": 4, "maximum": 24},
            "rows": {"type": "integer", "minimum": 4, "maximum": 24},
        },
        ("output_dir",),
    ),
    "blinder_garment_sew": Operation(
        "garment_sew.sew",
        "Sew a sized shirt, hoodie, pants, skirt, jacket, dress, or cloak onto a body and export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for the pattern and exports."},
            "garment": {"type": "string", "enum": ["shirt", "hoodie", "pants", "skirt", "jacket", "dress", "cloak"]},
            "body": {**_STRING, "description": "Optional body mesh used for sizing."},
            "armature": {**_STRING, "description": "Optional autorig armature used for sizing."},
            "resolution": {"type": "integer", "minimum": 4, "maximum": 16},
        },
        ("output_dir",),
    ),
    "blinder_garment_detail": Operation(
        "garment_detail.detail",
        "Add garment trims and bake fold and tension wrinkles to normal and displacement maps.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "garment": {**_STRING, "description": "Optional garment mesh to trim."},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("output_dir",),
    ),
    "blinder_garment_rig": Operation(
        "garment_rig.fit",
        "Transfer body weights onto a garment, push out poke-through, mark a simulated hem, and export GLB and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for the hybrid rig exports."},
            "garment": {**_STRING, "description": "Garment mesh to fit."},
            "body": {**_STRING, "description": "Weighted body mesh."},
            "armature": {**_STRING, "description": "Autorig armature."},
            "simulated": {"type": "string", "enum": ["hem", "skirt", "cape"]},
            "margin": {"type": "number", "minimum": 0, "maximum": 0.1},
        },
        ("output_dir", "garment", "body", "armature"),
    ),
    "blinder_cloth_fx": Operation(
        "cloth_fx.apply",
        "Rip, scorch, wet-cling, or loop a wind bake on cloth, then export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for masks and exports."},
            "effect": {"type": "string", "enum": ["rip", "scorch", "wet", "wind", "all"]},
            "frames": {"type": "integer", "minimum": 4, "maximum": 24},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 128},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("output_dir",),
    ),
}
