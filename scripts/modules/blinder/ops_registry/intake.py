# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""AI-mesh intake tool."""

from __future__ import annotations

from .core import Operation, _BOOL, _STRING

_RETOPO = {
    "type": "object",
    "additionalProperties": True,
    "description": (
        "blinder_retopo options. target, symmetry, sharp_angle, flow, and Weft options "
        "backend, dino_tier, weft_checkpoint, dino_cache_dir, weft_model, weft_field."
    ),
    "properties": {
        "target": {"type": "object", "description": "Exactly one of faces, edge_length, ratio, tris."},
        "symmetry": {"type": "string", "enum": ["off", "auto", "force", "exact"]},
        "sharp_angle": {"type": "number", "minimum": 0, "maximum": 180},
        "backend": {"type": "string", "enum": ["weft", "quadriflow"]},
        "dino_tier": {
            "type": "string",
            "enum": ["off", "dinov2-small", "dinov2-base", "dinov2-large", "dinov2-giant"],
        },
        "weft_checkpoint": {**_STRING},
        "dino_cache_dir": {**_STRING},
        "weft_model": {
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {
                "path": {**_STRING},
                "sha256": {**_STRING},
            },
        },
        "weft_field": {**_STRING},
        "flow": {"type": "object", "additionalProperties": True},
    },
}

_BAKE = {
    "type": "object",
    "additionalProperties": False,
    "description": (
        "High-to-low bake through bake_pbr. The low mesh is the bake target and "
        "source_objects is the textured source. normal is the bake_pbr normal map."
    ),
    "properties": {
        "maps": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "string",
                "enum": ["base_color", "metallic", "roughness", "normal", "ao", "opacity"],
            },
        },
        "resolution": {
            "anyOf": [
                {"type": "integer", "minimum": 4},
                {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 2,
                    "items": {"type": "integer", "minimum": 4},
                },
            ],
        },
        "samples": {"type": "integer", "minimum": 1},
        "pack": {"type": "string"},
        "output_dir": {**_STRING},
    },
}

_EXPORT_ITEM = {
    "type": "object",
    "additionalProperties": False,
    "required": ["filepath"],
    "properties": {
        "filepath": {**_STRING},
        "profile": {**_STRING},
    },
}

TOOLS = {
    "blinder_intake_asset": Operation(
        "intake.intake_asset",
        "One-call AI-mesh intake. Import a file or take a scene object, repair a duplicate, "
        "retopo, unwrap, bake PBR maps from the untouched textured source, build LODs, export, "
        "run QA, and optionally rig. Exactly one of filepath or object. generator direct3d or "
        "trellis2 is recorded; trellis2 falls back to a normal import when this build rejects it. "
        "keep_source defaults to true. Default repair is the retopo prep steps plus "
        "fix_self_intersections on a duplicate. stop_after ends the pipeline after repair, retopo, "
        "uv, bake, export, or rig. dry_run plans stages and writes nothing. SkinTokens returns "
        "rig_job_id from the live worker pool.",
        {
            "filepath": {**_STRING, "description": "Asset path to import. Do not pass object as well."},
            "object": {**_STRING, "description": "Existing mesh object name. Do not pass filepath as well."},
            "generator": {
                "type": "string",
                "enum": ["direct3d", "trellis2"],
                "description": "Optional generator tag. direct3d uses Direct3D-V3 import cleanup. trellis2 is recorded.",
            },
            "keep_source": {**_BOOL, "default": True, "description": "Keep the textured source object. Default true."},
            "repair": {
                "description": (
                    "Preset name or list of repair steps. Default is retopo prep plus fix_self_intersections, "
                    "run on a duplicate so the textured source stays untouched."
                ),
                "anyOf": [
                    {"type": "string", "minLength": 1},
                    {"type": "array", "minItems": 1, "items": {"type": "object"}},
                ],
            },
            "retopo": _RETOPO,
            "uv": {
                "type": "object",
                "additionalProperties": True,
                "description": "blinder_uv_pipeline options applied to the low mesh.",
            },
            "bake": _BAKE,
            "lods": {
                "type": "array",
                "minItems": 1,
                "description": "LOD chain built from the low mesh after bake. Ratios, triangle counts, or spec objects.",
                "items": {
                    "anyOf": [
                        {"type": "number", "exclusiveMinimum": 0},
                        {"type": "integer", "minimum": 4},
                        {"type": "object"},
                    ],
                },
            },
            "export": {
                "description": "One export {filepath, profile} or a list of those objects.",
                "anyOf": [
                    _EXPORT_ITEM,
                    {"type": "array", "minItems": 1, "items": _EXPORT_ITEM},
                ],
            },
            "qa": {
                "description": "true or a qa.validate_asset options object. Runs on the low mesh.",
                "anyOf": [_BOOL, {"type": "object"}],
            },
            "rig": {
                "type": "string",
                "enum": ["none", "autorig", "skintokens"],
                "default": "none",
                "description": "none, autorig, or skintokens. skintokens submits a provider job and returns rig_job_id.",
            },
            "stop_after": {
                "type": "string",
                "enum": ["repair", "retopo", "uv", "bake", "export", "rig"],
                "description": "Stop after this stage and mark later stages skipped.",
            },
            "dry_run": {**_BOOL, "default": False, "description": "Plan stages. Do not mutate the scene or write outputs."},
        },
        (),
    ),
}
