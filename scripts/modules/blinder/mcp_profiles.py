# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Named MCP tool profiles and tools/list schema compaction."""

from __future__ import annotations

import os
import re
from typing import Any, Iterable

PROFILE_NAMES = ("full", "core", "cad", "character", "lookdev", "game", "video")

# Essential scene, object, transform, inspect, import/export, render, and QA tools.
CORE_TOOLS = frozenset(
    {
        "blinder_discover_tools",
        "blinder_info",
        "blinder_scene_summary",
        "blinder_scene_inspect",
        "blinder_inspect_mesh",
        "blinder_inspect_scene",
        "blinder_scene_reset",
        "blinder_checkpoint_create",
        "blinder_checkpoint_list",
        "blinder_checkpoint_restore",
        "blinder_import_asset",
        "blinder_export_asset",
        "blinder_compile_scene",
        "blinder_save_scene",
        "blinder_load_scene",
        "blinder_patch_scene",
        "blinder_generate_asset",
        "blinder_edit_mesh",
        "blinder_spatial_place",
        "blinder_spatial_check",
        "blinder_spatial_raycast",
        "blinder_mesh_stats",
        "blinder_mesh_compare",
        "blinder_mesh_repair",
        "blinder_set_normals",
        "blinder_qa_validate",
        "blinder_render_view",
        "blinder_render_multiview",
        "blinder_render_probe",
        "blinder_setup_lighting",
        "blinder_introspect",
        "blinder_usd_stage",
        "blinder_boolean",
        "blinder_uv",
        "blinder_optimize_mesh",
        "blinder_check_frame_obstruction",
        "blinder_plan_delivery",
        "blinder_publish_asset",
        "blinder_generate_report",
        "blinder_run_python",
        "blinder_diff_scene",
        "blinder_visual_qa",
        "blinder_run_pipeline",
        "blinder_session_jobs",
    }
)

_CAD_EXTRA = frozenset(
    {
        "blinder_solid_create",
        "blinder_solid_tessellate",
        "blinder_solid_inspect",
        "blinder_solid_sketch",
        "blinder_solid_feature",
        "blinder_solid_boolean",
        "blinder_solid_finish",
        "blinder_solid_gear",
        "blinder_solid_fastener",
        "blinder_solid_pattern",
        "blinder_solid_mate",
        "blinder_assembly_check",
        "blinder_solid_export_step",
        "blinder_solid_import_step",
        "blinder_solid_export_iges",
        "blinder_solid_import_iges",
        "blinder_solid_export_brep",
        "blinder_solid_import_brep",
        "blinder_solid_drawing",
        "blinder_solid_bom",
        "blinder_solid_explode",
        "blinder_sculpt_measure",
        "blinder_sweep",
    }
)

_CHARACTER_EXTRA = frozenset(
    {
        "blinder_gnm_head",
        "blinder_gnm_update",
        "blinder_gnm_fit",
        "blinder_gnm_retarget",
        "blinder_gnm_lipsync",
        "blinder_gnm_attach_body",
        "blinder_assemble_character",
        "blinder_project_gnm_skin",
        "blinder_hero_transfer",
        "blinder_groom",
        "blinder_groom_update",
        "blinder_groom_guides",
        "blinder_groom_to_cards",
        "blinder_groom_fur_shells",
        "blinder_groom_coat",
        "blinder_groom_sim",
        "blinder_groom_undercoat",
        "blinder_hair_cards",
        "blinder_hair_shader",
        "blinder_hair_variation",
        "blinder_hair_card_maps",
        "blinder_fur_shells",
        "blinder_cloth_drape",
        "blinder_cloth_sim",
        "blinder_cloth_fx",
        "blinder_garment_sew",
        "blinder_garment_detail",
        "blinder_garment_rig",
        "blinder_wrap_surface",
        "blinder_autorig",
        "blinder_intake_asset",
        "blinder_pose",
        "blinder_rig",
        "blinder_skin_polish",
        "blinder_spring_bones",
        "blinder_list_controls",
        "blinder_add_ik",
        "blinder_add_aim",
        "blinder_add_copy",
        "blinder_bake_pose",
        "blinder_animate",
        "blinder_shape_key",
        "blinder_anim_synth",
        "blinder_clip_pack",
        "blinder_retarget_motion",
        "blinder_retarget_gait",
        "blinder_motion_generate",
        "blinder_choreograph",
        "blinder_motion_path",
        "blinder_motion_style",
        "blinder_motion_ground",
        "blinder_motion_loop",
        "blinder_motion_layer",
        "blinder_sculpt",
        "blinder_sculpt_job",
        "blinder_sculpt_brush",
        "blinder_sculpt_recipe",
        "blinder_sculpt_layers",
        "blinder_sculpt_mask",
        "blinder_sculpt_topology",
        "blinder_sculpt_transfer",
        "blinder_sculpt_measure",
        "blinder_softbody_rig",
        "blinder_softbody_bake",
        "blinder_softbody_prop",
        "blinder_loft_organic",
        "blinder_merge_anatomical",
    }
)

_LOOKDEV_EXTRA = frozenset(
    {
        "blinder_build_shader",
        "blinder_make_texture",
        "blinder_generate_image",
        "blinder_process_texture",
        "blinder_bake_material",
        "blinder_bake_pbr",
        "blinder_material_ball",
        "blinder_search_materials",
        "blinder_material_library",
        "blinder_material_mix",
        "blinder_material_stack",
        "blinder_alloy_material",
        "blinder_tile_material",
        "blinder_trim_material",
        "blinder_terrain_material",
        "blinder_textile_material",
        "blinder_material_pack",
        "blinder_material_from_image",
        "blinder_smart_material",
        "blinder_bio_material",
        "blinder_optical_material",
        "blinder_fabric_material",
        "blinder_volume_material",
        "blinder_stylized_material",
        "blinder_ceramic_material",
        "blinder_thermal_material",
        "blinder_creature_material",
        "blinder_finish_material",
        "blinder_liquid_material",
        "blinder_tech_material",
        "blinder_organic_props_material",
        "blinder_scifi_retro_material",
        "blinder_env_aging_material",
        "blinder_pattern_material",
        "blinder_paper_material",
        "blinder_mineral_material",
        "blinder_machined_material",
        "blinder_revise_materials",
        "blinder_render_video",
        "blinder_render_turntable",
        "blinder_render_preview_arc",
        "blinder_edit_video",
        "blinder_mux_audio",
        "blinder_fit_cameras",
        "blinder_calibrate_camera",
        "blinder_match_plate_lighting",
        "blinder_contact_sheet",
        "blinder_probe_pixels",
        "blinder_compare_images",
        "blinder_reference",
        "blinder_ref_compare",
        "blinder_visual_qa",
    }
)

_GAME_EXTRA = frozenset(
    {
        "blinder_retopo",
        "blinder_remesh",
        "blinder_derive_pose_lod",
        "blinder_derive_rigid_lod",
        "blinder_build_cell_hlod",
        "blinder_bake_impostor",
        "blinder_repack_impostor",
        "blinder_uv_metric",
        "blinder_uv_tube",
        "blinder_uv_region",
        "blinder_uv_qa",
        "blinder_uv_pipeline",
        "blinder_bake_cage",
        "blinder_bake_pbr",
        "blinder_generate_image",
        "blinder_bake_geometry",
        "blinder_ref_maps",
        "blinder_inspect_gltf",
        "blinder_audit_gltf",
        "blinder_derive_gltf",
        "blinder_package_usdz",
        "blinder_compare_gltf_lod",
        "blinder_verify_delivery",
        "blinder_verify_runtime",
        "blinder_analyze_realtime",
        "blinder_rig",
        "blinder_collision",
        "blinder_autorig",
        "blinder_intake_asset",
        "blinder_downsample_surface",
        "blinder_sample_gltf",
        "blinder_read_gltf_accessor",
    }
)

_VIDEO_EXTRA = frozenset(
    {
        "blinder_animate",
        "blinder_render_turntable",
        "blinder_render_video",
        "blinder_render_preview_arc",
        "blinder_edit_video",
        "blinder_mux_audio",
        "blinder_fit_cameras",
        "blinder_calibrate_camera",
        "blinder_match_plate_lighting",
        "blinder_anim_synth",
        "blinder_clip_pack",
        "blinder_video_motion",
        "blinder_motion_loop",
        "blinder_motion_layer",
        "blinder_inspect_motion",
        "blinder_setup_lighting",
    }
)

PROFILE_TOOLS: dict[str, frozenset[str] | None] = {
    "full": None,
    "core": CORE_TOOLS,
    "cad": CORE_TOOLS | _CAD_EXTRA,
    "character": CORE_TOOLS | _CHARACTER_EXTRA,
    "lookdev": CORE_TOOLS | _LOOKDEV_EXTRA,
    "game": CORE_TOOLS | _GAME_EXTRA,
    "video": CORE_TOOLS | _VIDEO_EXTRA,
}

_SCHEMA_KEEP = frozenset(
    {
        "type",
        "required",
        "enum",
        "items",
        "properties",
        "additionalProperties",
        "prefixItems",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minItems",
        "maxItems",
        "minLength",
        "maxLength",
        "minProperties",
        "maxProperties",
        "const",
        "anyOf",
        "oneOf",
        "allOf",
        "not",
        "pattern",
        "uniqueItems",
        "$ref",
        "$defs",
        "definitions",
    }
)

_ABBREV = frozenset({"e.g", "i.e", "etc", "vs", "mr", "mrs", "dr", "approx"})
_SENTENCE_END = re.compile(r"[.!?]")


class ProfileError(ValueError):
    """Invalid MCP profile specification."""


def env_flag_enabled(name: str) -> bool:
    raw = os.environ.get(name, "")
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def valid_profiles_text() -> str:
    return ", ".join(PROFILE_NAMES)


def parse_profile_spec(raw: str | None) -> tuple[str, ...]:
    """Return normalized profile names. Empty input means the default full profile."""
    if raw is None:
        return ("full",)
    text = raw.strip()
    if not text:
        return ("full",)
    names: list[str] = []
    seen: set[str] = set()
    for part in text.split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name not in PROFILE_TOOLS:
            raise ProfileError(
                f"Unknown MCP profile {part.strip()!r}. Valid profiles: {valid_profiles_text()}."
            )
        if name not in seen:
            seen.add(name)
            names.append(name)
    if not names:
        raise ProfileError(
            f"Unknown MCP profile {raw!r}. Valid profiles: {valid_profiles_text()}."
        )
    return tuple(names)


def resolve_profile_tools(profile_names: Iterable[str], registered: Iterable[str]) -> frozenset[str] | None:
    """Return the allowed tool names, or None when the full catalog is active."""
    names = tuple(profile_names)
    if not names or "full" in names:
        return None
    allowed: set[str] = set()
    registered_set = set(registered)
    for name in names:
        tools = PROFILE_TOOLS[name]
        if tools is None:
            return None
        allowed.update(tools)
    unknown = sorted(tool for tool in allowed if tool not in registered_set)
    if unknown:
        raise ProfileError(
            "MCP profile references unregistered tools: " + ", ".join(unknown)
        )
    return frozenset(allowed)


def resolve_runtime_profile(cli_profile: str | None) -> tuple[str, ...]:
    raw = cli_profile if cli_profile is not None else os.environ.get("BLINDER_MCP_PROFILE")
    return parse_profile_spec(raw)


def first_sentence(text: str) -> str:
    collapsed = " ".join(text.split())
    if not collapsed:
        return collapsed
    index = 0
    while True:
        match = _SENTENCE_END.search(collapsed, index)
        if match is None:
            return collapsed
        end = match.end()
        if end < len(collapsed) and not collapsed[end].isspace():
            index = end
            continue
        token = collapsed[: match.start()].rsplit(" ", 1)[-1].rstrip(".").casefold()
        if token in _ABBREV:
            index = end
            continue
        return collapsed[:end]
    return collapsed


def compact_schema(node: Any) -> Any:
    if isinstance(node, dict):
        compacted: dict[str, Any] = {}
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                compacted[key] = {prop: compact_schema(schema) for prop, schema in value.items()}
            elif key in _SCHEMA_KEEP:
                compacted[key] = compact_schema(value)
        return compacted
    if isinstance(node, list):
        return [compact_schema(item) for item in node]
    return node


def compact_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """Return a tools/list entry with a one-sentence description and a trimmed schema."""
    return {
        "name": tool["name"],
        "description": first_sentence(str(tool.get("description", ""))),
        "inputSchema": compact_schema(tool.get("inputSchema", {})),
    }


def discover_match_score(name: str, description: str, query: str) -> int:
    """Score a tool against a keyword query. Zero means no token matched."""
    folded_query = query.casefold().strip()
    if not folded_query:
        return 1
    hay_name = name.casefold()
    hay_desc = str(description or "").casefold()
    hay = hay_name + " " + hay_desc
    words = folded_query.split()
    if hay_name == folded_query:
        return 1000
    score = 0
    if folded_query in hay_name:
        score += 200
    elif folded_query in hay:
        score += 80
    matched = 0
    for word in words:
        if word in hay_name:
            score += 40
            matched += 1
        elif word in hay_desc:
            score += 10
            matched += 1
    if matched == 0:
        return 0
    score += matched * 15
    if matched == len(words):
        score += 50
    if hay_name.startswith(folded_query) or any(hay_name.startswith(word) for word in words):
        score += 20
    return score


def rank_discover_names(
    names: list[str],
    tool_index: dict[str, dict[str, Any]],
    query: str,
) -> list[str]:
    """Return names that match `query`, highest score first. Empty query keeps input order."""
    if not str(query or "").strip():
        return list(names)
    scored: list[tuple[int, str]] = []
    for name in names:
        tool = tool_index.get(name) or {}
        score = discover_match_score(name, str(tool.get("description", "")), query)
        if score > 0:
            scored.append((score, name))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [name for _score, name in scored]


def discover_registered_tools(
    tool_index: dict[str, dict[str, Any]],
    *,
    query: str = "",
    profile: str | None = None,
    prefix: str = "",
    include_schema: bool = False,
    python_enabled: bool = True,
) -> dict[str, Any]:
    names = sorted(tool_index)
    if not python_enabled:
        names = [name for name in names if name != "blinder_run_python"]
    if profile:
        selected = parse_profile_spec(profile)
        allowed = resolve_profile_tools(selected, tool_index)
        if allowed is not None:
            names = [name for name in names if name in allowed]
    if prefix:
        names = [name for name in names if name.startswith(prefix)]
    names = rank_discover_names(names, tool_index, query)
    matches: list[dict[str, Any]] = []
    for name in names:
        tool = tool_index[name]
        item: dict[str, Any] = {
            "name": name,
            "description": tool.get("description", ""),
        }
        if include_schema:
            item["inputSchema"] = tool.get("inputSchema", {})
        matches.append(item)
    return {"count": len(matches), "tools": matches}
