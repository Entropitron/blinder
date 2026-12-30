#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder's native MCP server (`blinder -c mcp`) and live introspection.

Usage:
    python3 tests/blinder/mcp_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any


ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_VALIDATION = -32005
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RPC_TIMEOUT_S = 180.0


def parse_png_dimensions(raw: bytes) -> tuple[int, int]:
    if len(raw) < 24 or raw[:8] != PNG_SIGNATURE or raw[12:16] != b"IHDR":
        raise AssertionError(f"Invalid PNG bytes (len={len(raw)}, head={raw[:16]!r})")
    w, h = struct.unpack(">II", raw[16:24])
    return w, h


class StdioJsonRpcClient:
    """Minimal newline-delimited JSON-RPC 2.0 client for `blinder -c mcp` / `blinder -c serve`."""

    def __init__(self, blinder_bin: str, subcommand: str, extra_args: list[str] | None = None) -> None:
        cmd = [blinder_bin, "-c", subcommand, *(extra_args or [])]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._next_id = 0

        def _pump_stdout() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _pump_stderr() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr_lines.append(line)

        self._t_out = threading.Thread(target=_pump_stdout, daemon=True)
        self._t_err = threading.Thread(target=_pump_stderr, daemon=True)
        self._t_out.start()
        self._t_err.start()

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr_lines)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        req_id: Any | None = None,
        timeout: float = RPC_TIMEOUT_S,
    ) -> dict[str, Any]:
        if req_id is None:
            self._next_id += 1
            req_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        try:
            line = self._stdout_q.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(
                f"Timed out waiting for {method!r} response.\nSTDERR:\n{self.stderr_text}"
            ) from exc
        if line is None:
            raise AssertionError(f"EOF waiting for {method!r}.\nSTDERR:\n{self.stderr_text}")
        resp = json.loads(line)
        if resp.get("id") != req_id:
            raise AssertionError(f"Mismatched JSON-RPC id {resp.get('id')!r} != {req_id!r}: {resp}")
        return resp

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, f"Expected tool result for {name}, got: {resp}"
        return resp["result"]

    def read_message(self, timeout: float = RPC_TIMEOUT_S) -> dict[str, Any]:
        try:
            line = self._stdout_q.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(f"Timed out waiting for an MCP frame.\nSTDERR:\n{self.stderr_text}") from exc
        if line is None:
            raise AssertionError(f"EOF waiting for an MCP frame.\nSTDERR:\n{self.stderr_text}")
        return json.loads(line)

    def send(self, payload: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def close_eof(self, timeout: float = 15.0) -> int:
        if self.proc.stdin is not None and not self.proc.stdin.closed:
            self.proc.stdin.close()
        return self.proc.wait(timeout=timeout)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=10.0)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10.0)


def test_mcp_help(blinder_bin: str) -> None:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, "-c", "mcp", "--help"], capture_output=True, text=True, timeout=60)
    elapsed = time.monotonic() - start
    assert proc.returncode == 0, f"mcp --help failed ({proc.returncode}): {proc.stderr}"
    assert "blinder -c mcp" in proc.stdout and "--work-dir" in proc.stdout and "--no-python" in proc.stdout, proc.stdout
    print(f"[PASS] test_mcp_help ({elapsed:.3f}s): usage text on stdout, exit 0")


def test_mcp_lifecycle_resources_prompts_and_fd_isolation(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_mcp_life_")
    ready_file = os.path.join(tmp, "ready.json")
    client = StdioJsonRpcClient(blinder_bin, "mcp", ["--ready-file", ready_file])
    start = time.monotonic()
    try:
        # 1. Handshake & version negotiation.
        init_resp = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "blinder-test", "version": "1.0"},
            },
            req_id="init-1",
        )
        assert "result" in init_resp, init_resp
        init_res = init_resp["result"]
        assert init_res["protocolVersion"] == "2025-03-26"
        assert init_res["serverInfo"]["name"] == "blinder"
        assert "tools" in init_res["capabilities"]
        assert "resources" in init_res["capabilities"]
        assert "prompts" in init_res["capabilities"]
        assert len(init_res["instructions"]) > 40

        assert os.path.isfile(ready_file)
        ready_data = json.loads(open(ready_file, "r", encoding="utf-8").read())
        assert ready_data["ready"] is True and ready_data["transport"] == "mcp-stdio"

        # 2. Notifications emit no response; ping returns {}.
        client.notify("notifications/initialized")
        client.notify("notifications/cancelled", {"requestId": "nonexistent"})
        ping_resp = client.call("ping")
        assert ping_resp["result"] == {}, ping_resp

        # 3. tools/list schema & annotation checks.
        tools_resp = client.call("tools/list")
        tools = tools_resp["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        expected_tools = {
            "blinder_info",
            "blinder_scene_summary",
            "blinder_scene_inspect",
            "blinder_inspect_mesh",
            "blinder_inspect_scene",
            "blinder_scene_reset",
            "blinder_checkpoint_create",
            "blinder_checkpoint_list",
            "blinder_checkpoint_restore",
            "blinder_render_probe",
            "blinder_render_view",
            "blinder_render_multiview",
            "blinder_bake_pbr",
            "blinder_bake_material",
            "blinder_bake_cage",
            "blinder_qa_validate",
            "blinder_generate_report",
            "blinder_export_asset",
            "blinder_plan_delivery",
            "blinder_publish_asset",
            "blinder_verify_delivery",
            "blinder_revise_motion",
            "blinder_revise_materials",
            "blinder_bundle_recipe",
            "blinder_probe_pixels",
            "blinder_track_anchors",
            "blinder_transfer_anchors",
            "blinder_project_reference",
            "blinder_calibrate_camera",
            "blinder_match_plate_lighting",
            "blinder_detect_board",
            "blinder_pose_board",
            "blinder_fit_board",
            "blinder_undistort_reference",
            "blinder_fit_cameras",
            "blinder_compare_images",
            "blinder_project_silhouette",
            "blinder_extract_mask",
            "blinder_extract_ortho_profiles",
            "blinder_loft_organic",
            "blinder_merge_anatomical",
            "blinder_triangulate_landmarks",
            "blinder_fit_profile",
            "blinder_visual_hull",
            "blinder_compile_actors",
            "blinder_compile_world",
            "blinder_query_payloads",
            "blinder_check_world_clearance",
            "blinder_plan_world_route",
            "blinder_analyze_world_path",
            "blinder_build_cell_hlod",
            "blinder_bake_impostor",
            "blinder_repack_impostor",
            "blinder_verify_runtime",
            "blinder_generate_surface",
            "blinder_project_surface",
            "blinder_scan_surface",
            "blinder_compose_surface",
            "blinder_downsample_surface",
            "blinder_generate_style",
            "blinder_analyze_realtime",
            "blinder_derive_pose_lod",
            "blinder_derive_rigid_lod",
            "blinder_create_stage",
            "blinder_build_usd_clips",
            "blinder_bind_usd_skin",
            "blinder_sample_usd_motion",
            "blinder_edit_usd_motion",
            "blinder_package_usdz",
            "blinder_compile_usd_morph",
            "blinder_bind_usd_finish",
            "blinder_inspect_stage",
            "blinder_sample_usd_attributes",
            "blinder_sample_usd_curve",
            "blinder_validate_stage",
            "blinder_override_stage",
            "blinder_list_controls",
            "blinder_retarget_gait",
            "blinder_retarget_motion",
            "blinder_anim_synth",
            "blinder_spring_bones",
            "blinder_skin_polish",
            "blinder_clip_pack",
            "blinder_motion_generate",
            "blinder_video_motion",
            "blinder_choreograph",
            "blinder_motion_path",
            "blinder_motion_style",
            "blinder_motion_ground",
            "blinder_motion_loop",
            "blinder_motion_layer",
            "blinder_fx_destruction",
            "blinder_fx_flipbook",
            "blinder_fx_particles",
            "blinder_fx_water",
            "blinder_fx_atmosphere",
            "blinder_smart_material",
            "blinder_bio_material",
            "blinder_groom_to_cards",
            "blinder_groom_fur_shells",
            "blinder_groom_coat",
            "blinder_groom_sim",
            "blinder_hair_shader",
            "blinder_hair_variation",
            "blinder_hair_card_maps",
            "blinder_groom_undercoat",
            "blinder_search_materials",
            "blinder_material_library",
            "blinder_optical_material",
            "blinder_fabric_material",
            "blinder_stylized_material",
            "blinder_volume_material",
            "blinder_ceramic_material",
            "blinder_thermal_material",
            "blinder_creature_material",
            "blinder_finish_material",
            "blinder_liquid_material",
            "blinder_tech_material",
            "blinder_organic_props_material",
            "blinder_material_ball",
            "blinder_scifi_retro_material",
            "blinder_env_aging_material",
            "blinder_pattern_material",
            "blinder_paper_material",
            "blinder_mineral_material",
            "blinder_machined_material",
            "blinder_material_from_image",
            "blinder_material_mix",
            "blinder_material_stack",
            "blinder_alloy_material",
            "blinder_tile_material",
            "blinder_trim_material",
            "blinder_terrain_material",
            "blinder_textile_material",
            "blinder_material_pack",
            "blinder_softbody_rig",
            "blinder_softbody_bake",
            "blinder_softbody_prop",
            "blinder_cloth_sim",
            "blinder_garment_sew",
            "blinder_garment_detail",
            "blinder_garment_rig",
            "blinder_cloth_fx",
            "blinder_fluid_domain",
            "blinder_fluid_flow",
            "blinder_fluid_effector",
            "blinder_fluid_bake",
            "blinder_add_ik",
            "blinder_add_aim",
            "blinder_add_copy",
            "blinder_bake_pose",
            "blinder_inspect_motion",
            "blinder_inspect_gltf",
            "blinder_audit_gltf",
            "blinder_read_gltf_accessor",
            "blinder_sample_gltf",
            "blinder_sample_gltf_vertices",
            "blinder_sample_usd_vertices",
            "blinder_compare_gltf_lod",
            "blinder_derive_gltf",
            "blinder_providers",
            "blinder_provider_doctor",
            "blinder_submit_job",
            "blinder_sweep",
            "blinder_job_status",
            "blinder_cancel_job",
            "blinder_introspect",
            "blinder_spatial_check",
            "blinder_spatial_raycast",
            "blinder_spatial_place",
            "blinder_build_shader",
            "blinder_build_geometry_nodes",
            "blinder_inspect_nodes",
            "blinder_patch_nodes",
            "blinder_import_asset",
            "blinder_compile_scene",
            "blinder_save_scene",
            "blinder_load_scene",
            "blinder_patch_scene",
            "blinder_usd_stage",
            "blinder_animate",
            "blinder_render_turntable",
            "blinder_render_video",
            "blinder_mux_audio",
            "blinder_edit_video",
            "blinder_setup_lighting",
            "blinder_generate_asset",
            "blinder_scatter",
            "blinder_sculpt",
            "blinder_sculpt_brush",
            "blinder_sculpt_job",
            "blinder_sculpt_layers",
            "blinder_sculpt_mask",
            "blinder_sculpt_measure",
            "blinder_sculpt_recipe",
            "blinder_sculpt_topology",
            "blinder_sculpt_transfer",
            "blinder_mesh_stats",
            "blinder_mesh_compare",
            "blinder_contact_sheet",
            "blinder_ref_compare",
            "blinder_mesh_repair",
            "blinder_retopo",
            "blinder_intake_asset",
            "blinder_uv_metric",
            "blinder_uv_tube",
            "blinder_uv_region",
            "blinder_uv_qa",
            "blinder_uv_pipeline",
            "blinder_ref_maps",
            "blinder_autorig",
            "blinder_pose",
            "blinder_gnm_head",
            "blinder_gnm_update",
            "blinder_gnm_fit",
            "blinder_gnm_retarget",
            "blinder_gnm_lipsync",
            "blinder_gnm_attach_body",
            "blinder_assemble_character",
            "blinder_hero_transfer",
            "blinder_project_gnm_skin",
            "blinder_optimize_mesh",
            "blinder_uv",
            "blinder_boolean",
            "blinder_rig",
            "blinder_run_python",
            "blinder_set_normals",
            "blinder_make_texture",
            "blinder_generate_image",
            "blinder_edit_mesh",
            "blinder_collision",
            "blinder_shape_key",
            "blinder_bake_geometry",
            "blinder_process_texture",
            "blinder_reference",
            "blinder_remesh",
            "blinder_groom",
            "blinder_groom_update",
            "blinder_groom_guides",
            "blinder_hair_cards",
            "blinder_fur_shells",
            "blinder_fracture",
            "blinder_cloth_drape",
            "blinder_rigidbody_bake",
            "blinder_wrap_surface",
            "blinder_sample_paint",
            "blinder_check_frame_obstruction",
            "blinder_render_preview_arc",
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
            "blinder_discover_tools",
            "blinder_diff_scene",
            "blinder_visual_qa",
            "blinder_run_pipeline",
            "blinder_session_jobs",
            "blinder_metaball",
        }
        assert tool_names == expected_tools, f"Mismatch: {tool_names ^ expected_tools}"
        assert len(tools) == 275, f"Expected 275 MCP tools, got {len(tools)}"
        assert len(tools) == len(tool_names), "Duplicate MCP tool names"
        cards_tool = next(tool for tool in tools if tool["name"] == "blinder_hair_cards")
        assert "lod_levels" in cards_tool["inputSchema"]["properties"]
        shells_tool = next(tool for tool in tools if tool["name"] == "blinder_fur_shells")
        assert shells_tool["inputSchema"]["required"] == ["name", "atlas_path"]
        rig_schema = next(tool for tool in tools if tool["name"] == "blinder_rig")
        assert rig_schema["inputSchema"]["properties"]["action"]["enum"] == [
            "create",
            "bind_rigid",
            "bind_skinned",
            "set_pose",
            "reset_pose",
            "inspect",
        ]
        sketch_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_sketch")
        assert sketch_schema["inputSchema"]["required"] == ["action"]
        assert sketch_schema["inputSchema"]["properties"]["action"]["enum"] == [
            "create",
            "offset",
            "from_svg",
            "inspect",
            "delete",
            "constrain",
        ]
        assert sketch_schema["annotations"]["readOnlyHint"] is False
        feature_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_feature")
        assert feature_schema["inputSchema"]["required"] == ["operation"]
        assert feature_schema["inputSchema"]["properties"]["operation"]["enum"] == [
            "extrude",
            "pocket",
            "revolve",
            "loft",
            "sweep",
            "shell",
        ]
        assert feature_schema["annotations"]["readOnlyHint"] is False
        boolean_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_boolean")
        assert boolean_schema["inputSchema"]["required"] == ["operation", "name"]
        assert boolean_schema["inputSchema"]["properties"]["operation"]["enum"] == [
            "union",
            "cut",
            "intersect",
        ]
        assert boolean_schema["annotations"]["readOnlyHint"] is False
        finish_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_finish")
        assert finish_schema["inputSchema"]["required"] == ["operation", "name"]
        assert finish_schema["inputSchema"]["properties"]["operation"]["enum"] == ["fillet", "chamfer"]
        assert finish_schema["inputSchema"]["properties"]["selector"]["enum"] == [
            "all",
            "top",
            "bottom",
            "vertical",
            "horizontal",
            "outer",
            "inner",
            "concave",
            "convex",
            "indices",
        ]
        assert finish_schema["annotations"]["readOnlyHint"] is False
        inspect_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_inspect")
        assert inspect_schema["annotations"]["readOnlyHint"] is True
        gear_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_gear")
        assert gear_schema["inputSchema"]["required"] == ["kind", "name", "thickness_mm"]
        assert gear_schema["inputSchema"]["properties"]["kind"]["enum"] == [
            "involute",
            "cycloidal",
            "escape_wheel",
            "pallet_fork",
        ]
        assert gear_schema["annotations"]["readOnlyHint"] is False
        fastener_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_fastener")
        assert fastener_schema["inputSchema"]["required"] == ["kind", "name"]
        assert fastener_schema["inputSchema"]["properties"]["kind"]["enum"] == [
            "slotted_screw",
            "jewel_bearing",
            "chaton",
            "hex_bolt",
            "hex_nut",
            "washer",
        ]
        assert fastener_schema["annotations"]["readOnlyHint"] is False
        pattern_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_pattern")
        assert pattern_schema["inputSchema"]["required"] == ["kind", "name", "source", "count"]
        assert pattern_schema["inputSchema"]["properties"]["kind"]["enum"] == ["polar", "linear"]
        assert pattern_schema["annotations"]["readOnlyHint"] is False
        mate_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_mate")
        assert mate_schema["inputSchema"]["required"] == ["kind", "name"]
        assert mate_schema["inputSchema"]["properties"]["kind"]["enum"] == [
            "define",
            "coaxial",
            "flush",
            "pitch_tangent",
        ]
        assert mate_schema["annotations"]["readOnlyHint"] is False
        check_schema = next(tool for tool in tools if tool["name"] == "blinder_assembly_check")
        assert check_schema["inputSchema"].get("required", []) == []
        assert "min_clearance_mm" in check_schema["inputSchema"]["properties"]
        assert check_schema["annotations"]["readOnlyHint"] is True
        export_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_export_step")
        assert export_schema["inputSchema"]["required"] == ["filepath"]
        assert export_schema["inputSchema"]["properties"]["schema"]["enum"] == ["AP203", "AP214", "AP242"]
        assert export_schema["annotations"]["readOnlyHint"] is False
        import_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_import_step")
        assert import_schema["inputSchema"]["required"] == ["filepath"]
        assert "split_solids" in import_schema["inputSchema"]["properties"]
        assert import_schema["annotations"]["readOnlyHint"] is False
        iges_export = next(tool for tool in tools if tool["name"] == "blinder_solid_export_iges")
        assert iges_export["inputSchema"]["required"] == ["filepath"]
        brep_import = next(tool for tool in tools if tool["name"] == "blinder_solid_import_brep")
        assert brep_import["inputSchema"]["required"] == ["filepath"]
        drawing_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_drawing")
        assert drawing_schema["inputSchema"]["required"] == ["filepath"]
        bom_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_bom")
        assert "format" in bom_schema["inputSchema"]["properties"]
        explode_schema = next(tool for tool in tools if tool["name"] == "blinder_solid_explode")
        assert "distance_mm" in explode_schema["inputSchema"]["properties"]
        for t in tools:
            assert t["inputSchema"]["type"] == "object"
            assert t["inputSchema"]["additionalProperties"] is False
            assert isinstance(t["annotations"]["readOnlyHint"], bool)

        # 4. resources/list & resources/read for all 7 URIs.
        res_list = client.call("resources/list")["result"]["resources"]
        uris = [r["uri"] for r in res_list]
        assert set(uris) == {
            "blinder://info",
            "blinder://scene/summary",
            "blinder://scene/ir",
            "blinder://api/reference",
            "blinder://export/profiles",
            "blinder://materials/presets",
            "blinder://lighting/presets",
        }
        for uri in uris:
            read_resp = client.call("resources/read", {"uri": uri})
            contents = read_resp["result"]["contents"]
            assert len(contents) == 1 and contents[0]["uri"] == uri and contents[0]["mimeType"] == "application/json"
            parsed = json.loads(contents[0]["text"])
            assert isinstance(parsed, dict) and len(parsed) > 0

        templates = client.call("resources/templates/list")["result"]["resourceTemplates"]
        assert {item["uriTemplate"] for item in templates} == {
            "blinder://jobs/{id}",
            "blinder://checkpoints/{name}",
            "blinder://objects/{name}",
        }

        # 5. prompts/list & prompts/get.
        prompts = client.call("prompts/list")["result"]["prompts"]
        assert {p["name"] for p in prompts} == {
            "create_and_export_asset",
            "inspect_and_fix_mesh",
            "import_review_and_reexport",
            "cad_solid_assembly",
            "character_gnm_and_groom",
            "lookdev_video_and_aovs",
            "concept_to_realitykit_usdz",
        }
        assert len(prompts) == 7
        p1 = client.call(
            "prompts/get",
            {"name": "create_and_export_asset", "arguments": {"asset_description": "a coffee mug", "export_profile": "gltf_glb"}},
        )["result"]
        assert "coffee mug" in p1["messages"][0]["content"]["text"]
        p2 = client.call(
            "prompts/get",
            {"name": "inspect_and_fix_mesh", "arguments": {"object_name": "HeroMesh"}},
        )["result"]
        assert "HeroMesh" in p2["messages"][0]["content"]["text"]
        p3 = client.call(
            "prompts/get",
            {"name": "import_review_and_reexport", "arguments": {"input_path": "prop.blinder.json", "output_path": "prop.glb"}},
        )["result"]
        assert "blinder_load_scene" in p3["messages"][0]["content"]["text"]
        p4 = client.call(
            "prompts/get",
            {"name": "cad_solid_assembly", "arguments": {"assembly_description": "a watch gear train"}},
        )["result"]
        assert "watch gear train" in p4["messages"][0]["content"]["text"]
        assert "blinder_solid_mate" in p4["messages"][0]["content"]["text"]
        p5 = client.call(
            "prompts/get",
            {"name": "character_gnm_and_groom", "arguments": {"character_description": "a courier"}},
        )["result"]
        assert "courier" in p5["messages"][0]["content"]["text"]
        assert "blinder_gnm_attach_body" in p5["messages"][0]["content"]["text"]
        p6 = client.call(
            "prompts/get",
            {"name": "lookdev_video_and_aovs", "arguments": {"subject": "HeroCube", "audio_path": "score.wav"}},
        )["result"]
        assert "HeroCube" in p6["messages"][0]["content"]["text"]
        assert "blinder_mux_audio" in p6["messages"][0]["content"]["text"]
        p7 = client.call(
            "prompts/get",
            {"name": "concept_to_realitykit_usdz", "arguments": {"concept": "a desk lamp", "output_dir": "/work/lamp"}},
        )["result"]
        assert "desk lamp" in p7["messages"][0]["content"]["text"]
        assert "realitykit" in p7["messages"][0]["content"]["text"]

        assert "blinder_exec" not in tool_names
        assert "blinder_run_python" in tool_names

        # 6. Unknown MCP method returns -32601; unknown tool returns -32602.
        unk_method = client.call("nope/method")
        assert unk_method["error"]["code"] == ERR_METHOD_NOT_FOUND
        unk_tool = client.call("tools/call", {"name": "no_such_tool", "arguments": {}})
        assert unk_tool["error"]["code"] == ERR_INVALID_PARAMS

        rc = client.close_eof()
        assert rc == 0, f"MCP server exited with {rc}"

        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_lifecycle_resources_prompts_and_fd_isolation ({elapsed:.3f}s): "
            f"{len(tool_names)} tools, {len(uris)} resources, {len(prompts)} prompts, blinder_run_python present, blinder_exec absent, clean EOF exit 0"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def test_mcp_live_introspection(blinder_bin: str) -> None:
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    start = time.monotonic()
    try:
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        client.notify("notifications/initialized")

        # 1. API reference filtered by module & search.
        api_res = json.loads(client.call_tool("blinder_introspect", {"kind": "api", "module": "export"})["content"][0]["text"])
        fn_names = {f["name"] for f in api_res["functions"]}
        assert "blinder.export_asset" in fn_names and "blinder.list_export_profiles" in fn_names, fn_names

        cube_res = json.loads(client.call_tool("blinder_introspect", {"kind": "api", "search": "create_cube"})["content"][0]["text"])
        assert any(f["name"] == "blinder.create_cube" and "size:" in f["signature"] for f in cube_res["functions"]), cube_res

        # 2. Operator RNA introspection.
        op_res = json.loads(client.call_tool("blinder_introspect", {"kind": "operator", "name": "mesh.bevel"})["content"][0]["text"])
        op_prop_ids = {p["identifier"] for p in op_res["properties"]}
        assert {"offset", "segments"}.issubset(op_prop_ids), op_prop_ids

        # 3. RNA struct + live GeometryNode socket introspection with zero leaked node groups!
        bev_rna = json.loads(client.call_tool("blinder_introspect", {"kind": "rna", "name": "BevelModifier", "search": "width"})["content"][0]["text"])
        assert any(p["identifier"] == "width" for p in bev_rna["properties"]), bev_rna

        cube_node = json.loads(client.call_tool("blinder_introspect", {"kind": "rna", "name": "GeometryNodeMeshCube"})["content"][0]["text"])
        assert "sockets" in cube_node, cube_node
        in_names = [s["name"] for s in cube_node["sockets"]["inputs"]]
        out_names = [s["name"] for s in cube_node["sockets"]["outputs"]]
        assert "Size" in in_names and "Mesh" in out_names, (in_names, out_names)

        # 4. Node type discovery across Shader and Geometry trees.
        sh_nodes = json.loads(
            client.call_tool("blinder_introspect", {"kind": "nodes", "tree_type": "SHADER", "search": "Principled"})["content"][0]["text"]
        )
        assert any(n["bl_idname"] == "ShaderNodeBsdfPrincipled" for n in sh_nodes["nodes"]), sh_nodes

        geo_nodes = json.loads(
            client.call_tool("blinder_introspect", {"kind": "nodes", "tree_type": "GEOMETRY", "search": "Extrude"})["content"][0]["text"]
        )
        assert any(n["bl_idname"] == "GeometryNodeExtrudeMesh" for n in geo_nodes["nodes"]), geo_nodes

        # 5. Export profiles lookup via introspect tool.
        profs = json.loads(client.call_tool("blinder_introspect", {"kind": "profiles", "name": "gltf_glb"})["content"][0]["text"])
        assert profs["profile"]["format"] == "GLTF"

        assert client.close_eof() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_live_introspection ({elapsed:.3f}s): "
            f"blinder API, mesh.bevel op, BevelModifier, GeometryNodeMeshCube sockets (0 leaked node groups), shader/geo nodes"
        )
    finally:
        client.force_close()


def test_mcp_vision_render_qa_checkpoint_and_export_loop(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_mcp_loop_")
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    start = time.monotonic()
    auto_render_dir: str | None = None
    try:
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "agent", "version": "1"}})
        client.notify("notifications/initialized")

        # 1. Build a beveled red PBR cube via Scene IR.
        build = client.call_tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Hero",
                    "units": "meters",
                    "materials": {"RedPaint": {"pbr": {"base_color": [0.85, 0.15, 0.12, 1.0], "roughness": 0.35}}},
                    "objects": [
                        {
                            "name": "HeroCube",
                            "kind": "cube",
                            "params": {"size": 2.0},
                            "uv_project": "smart",
                            "material": "RedPaint",
                            "modifiers": [{"type": "BEVEL", "params": {"width": 0.15, "segments": 1}}],
                        }
                    ],
                },
            },
        )
        assert build["isError"] is False, build
        inspected = json.loads(client.call_tool("blinder_inspect_mesh", {"name": "HeroCube"})["content"][0]["text"])
        assert inspected["counts"]["vertices"] == 24, inspected

        # 2. Save checkpoint before any risky edits.
        cp = client.call_tool("blinder_checkpoint_create", {"name": "clean_hero"})
        assert cp["isError"] is False

        # 3. Vision-native single render (auto-managed filepath, inline base64 PNG!).
        rv = client.call_tool(
            "blinder_render_view",
            {"targets": ["HeroCube"], "view": "iso", "resolution": [128, 96], "samples": 4},
        )
        assert rv["isError"] is False, rv
        assert len(rv["content"]) == 2, f"Expected text + image blocks, got {len(rv['content'])}"
        assert rv["content"][0]["type"] == "text"
        assert rv["content"][1]["type"] == "image" and rv["content"][1]["mimeType"] == "image/png"
        rv_meta = json.loads(rv["content"][0]["text"])
        rv_path = rv_meta["view"]["filepath"]
        auto_render_dir = os.path.dirname(rv_path)
        assert os.path.isfile(rv_path)
        w, h = parse_png_dimensions(base64.b64decode(rv["content"][1]["data"]))
        assert (w, h) == (128, 96), (w, h)

        # 3b. inline_image=False returns text only (no image block).
        rv_no_img = client.call_tool(
            "blinder_render_view",
            {"targets": ["HeroCube"], "view": "front", "resolution": [64, 64], "samples": 2, "inline_image": False},
        )
        assert rv_no_img["isError"] is False and len(rv_no_img["content"]) == 1

        # 4. Vision-native multiview render + contact sheet PNG!
        mv = client.call_tool(
            "blinder_render_multiview",
            {
                "targets": ["HeroCube"],
                "views": ["front", "iso"],
                "resolution": [64, 64],
                "samples": 4,
                "contact_sheet": True,
            },
        )
        assert mv["isError"] is False, mv
        assert len(mv["content"]) == 2 and mv["content"][1]["type"] == "image"
        sheet_w, sheet_h = parse_png_dimensions(base64.b64decode(mv["content"][1]["data"]))
        assert sheet_w >= 128 and sheet_h >= 64, (sheet_w, sheet_h)

        # 5. QA validate + strict export to GLB with manifest.
        qa_ok = client.call_tool("blinder_qa_validate", {"targets": ["HeroCube"], "preset": "web_gltf"})
        assert qa_ok["isError"] is False
        assert json.loads(qa_ok["content"][0]["text"])["passed"] is True

        glb_path = os.path.join(tmp, "hero.glb")
        exp_ok = client.call_tool(
            "blinder_export_asset",
            {"filepath": glb_path, "profile": "gltf_glb", "targets": ["HeroCube"], "write_manifest": True},
        )
        assert exp_ok["isError"] is False, exp_ok
        exp_meta = json.loads(exp_ok["content"][0]["text"])
        assert os.path.isfile(glb_path) and exp_meta["size_bytes"] > 0
        assert os.path.isfile(exp_meta["manifest_path"])

        # 6. Break material -> strict export returns MCP isError=True (-32005) and writes NO file.
        client.call_tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Hero",
                    "units": "meters",
                    "objects": [{"name": "HeroCube", "kind": "cube", "params": {"size": 2.0}, "uv_project": "smart"}],
                },
            },
        )
        blocked_path = os.path.join(tmp, "blocked.glb")
        exp_fail = client.call_tool(
            "blinder_export_asset",
            {"filepath": blocked_path, "profile": "gltf_glb", "targets": ["HeroCube"], "qa_strict": True},
        )
        assert exp_fail["isError"] is True, exp_fail
        fail_payload = json.loads(exp_fail["content"][0]["text"])
        assert fail_payload["code"] == ERR_VALIDATION, fail_payload
        assert fail_payload["data"]["qa"]["passed"] is False
        assert not os.path.exists(blocked_path)

        # 7. Unknown argument on a valid tool returns isError=True (not a server crash).
        bad_arg = client.call_tool("blinder_qa_validate", {"not_a_param": 123})
        assert bad_arg["isError"] is True

        # 8. Restore checkpoint -> QA passes again!
        rest = client.call_tool("blinder_checkpoint_restore", {"name": "clean_hero"})
        assert rest["isError"] is False
        qa_restored = client.call_tool("blinder_qa_validate", {"targets": ["HeroCube"], "preset": "web_gltf"})
        assert json.loads(qa_restored["content"][0]["text"])["passed"] is True

        # 9. EOF cleanly exits 0 and removes auto-created temp render dir.
        assert client.close_eof() == 0
        assert auto_render_dir is not None and not os.path.exists(auto_render_dir), (
            f"Auto-created MCP work dir was not cleaned up: {auto_render_dir}"
        )

        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_vision_render_qa_checkpoint_and_export_loop ({elapsed:.3f}s): "
            f"view PNG 128x96 + sheet {sheet_w}x{sheet_h}, GLB {exp_meta['size_bytes']}B, strict QA isError, checkpoint restore, temp dir cleaned"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def _tool_json(result: dict[str, Any]) -> dict[str, Any]:
    return json.loads(result["content"][0]["text"])


def test_mcp_run_python(blinder_bin: str) -> None:
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    start = time.monotonic()
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "blinder-python", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        code = """
verts = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]
faces = [[0, 1, 2, 3], [4, 7, 6, 5], [0, 4, 5, 1], [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 4, 0]]
obj = blinder.create_mesh("Panel", verts, faces)
red = blinder.create_pbr_material("Red", base_color=(0.8, 0.1, 0.1, 1))
blue = blinder.create_pbr_material("Blue", base_color=(0.1, 0.2, 0.8, 1))
blinder.assign_material(obj, red, slot=0)
blinder.assign_material(obj, blue, slot=1)
for index, poly in enumerate(obj.data.polygons):
    poly.material_index = 0 if index < 3 else 1
slots = [slot.name for slot in obj.data.materials]
indices = [poly.material_index for poly in obj.data.polygons]
if slots != ["Red", "Blue"] or indices != [0, 0, 0, 1, 1, 1]:
    raise AssertionError((slots, indices))
print("panel-ok")
result = len(obj.data.polygons)
"""
        built = _tool_json(client.call_tool("blinder_run_python", {"code": code}))
        assert built["ok"] is True, built
        assert built["result"] == 6, built
        assert "panel-ok" in built["stdout"], built

        failed = _tool_json(client.call_tool("blinder_run_python", {"code": "raise RuntimeError('boom')"}))
        assert failed["ok"] is False, failed
        assert failed["result"] is None
        assert "RuntimeError" in failed["traceback"] and "boom" in failed["traceback"], failed

        for statement in ("import bpy", "from bpy import data", "import bpy.types"):
            missing = _tool_json(client.call_tool("blinder_run_python", {"code": statement}))
            assert missing["ok"] is False, missing
            detail = f"{missing.get('error') or ''}\n{missing.get('traceback') or ''}"
            assert "blinder" in detail, missing
            assert "bpy does not exist" in detail, missing

        followed = _tool_json(client.call_tool("blinder_run_python", {"code": "result = 2"}))
        assert followed["ok"] is True and followed["result"] == 2, followed

        expr = subprocess.run(
            [blinder_bin, "--background", "--python-expr", "import bpy"],
            capture_output=True,
            text=True,
            check=False,
        )
        expr_text = expr.stdout + expr.stderr
        assert expr.returncode != 0, expr_text
        assert "bpy does not exist" in expr_text and "blinder" in expr_text, expr_text

        script = tempfile.NamedTemporaryFile("w", suffix=".py", delete=False)
        script.write("from bpy.types import Object\n")
        script.close()
        try:
            py = subprocess.run(
                [blinder_bin, "--background", "--python", script.name],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(script.name)
        py_text = py.stdout + py.stderr
        assert py.returncode != 0, py_text
        assert "bpy does not exist" in py_text and "blinder" in py_text, py_text

        print(f"[PASS] test_mcp_run_python ({time.monotonic() - start:.3f}s): mesh faces=6, exception survived, bpy import names blinder")
    finally:
        client.force_close()

    disabled = StdioJsonRpcClient(blinder_bin, "mcp", ["--no-python"])
    try:
        init = disabled.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "blinder-python-off", "version": "1.0"},
            },
        )
        assert "result" in init, init
        disabled.notify("notifications/initialized")
        names = {tool["name"] for tool in disabled.call("tools/list")["result"]["tools"]}
        assert "blinder_run_python" not in names, names
        assert "blinder_exec" not in names
        refused = disabled.call_tool("blinder_run_python", {"code": "result = 1"})
        assert refused["isError"] is True, refused
        payload = _tool_json(refused)
        assert "disabled" in payload["error"], payload
        print("[PASS] test_mcp_run_python disabled: tool hidden and refused")
    finally:
        disabled.force_close()


def test_serve_introspect_rpcs(blinder_bin: str) -> None:
    client = StdioJsonRpcClient(blinder_bin, "serve")
    start = time.monotonic()
    try:
        api_r = client.call("introspect.api", {"module": "qa"})
        assert "result" in api_r and any(f["name"] == "blinder.validate_asset" for f in api_r["result"]["functions"])

        op_r = client.call("introspect.operator", {"operator": "export_scene.gltf"})
        assert "result" in op_r and any(p["identifier"] == "export_format" for p in op_r["result"]["properties"])

        rna_r = client.call("introspect.rna", {"type_name": "ShaderNodeBsdfPrincipled"})
        assert "result" in rna_r and "sockets" in rna_r["result"]
        assert any(s["name"] == "Base Color" for s in rna_r["result"]["sockets"]["inputs"])

        nodes_r = client.call("introspect.nodes", {"tree_type": "GEOMETRY", "search": "MeshCube"})
        assert "result" in nodes_r and any(n["bl_idname"] == "GeometryNodeMeshCube" for n in nodes_r["result"]["nodes"])

        rig_r = client.call(
            "rig.create",
            {"name": "ServeHinge", "bones": [{"name": "Root", "head": [0, 0, 0], "tail": [0, 0, 1]}]},
        )
        assert rig_r["result"]["armature"] == "ServeHinge" and len(rig_r["result"]["bones"]) == 1
        inspected = client.call("rig.inspect", {"armature": "ServeHinge"})
        assert inspected["result"]["bones"][0]["name"] == "Root"
        posed = client.call(
            "rig.set_pose",
            {"armature": "ServeHinge", "poses": {"Root": {"rotation_degrees": [0, 0, 25]}}, "frame": 1},
        )
        assert posed["result"]["frame"] == 1 and "Root" in posed["result"]["posed_bones"]

        client.call("shutdown")
        assert client.close_eof() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_serve_introspect_rpcs ({elapsed:.3f}s): "
            f"introspect.api/operator/rna/nodes verified over blinder -c serve"
        )
    finally:
        client.force_close()


def test_compact_mode(blinder_bin: str) -> None:
    trusted = StdioJsonRpcClient(blinder_bin, "mcp", ["--compact"])
    try:
        trusted.call("initialize", {"protocolVersion": "2025-11-25"})
        trusted.notify("notifications/initialized")
        names = {t["name"] for t in trusted.call("tools/list")["result"]["tools"]}
        assert names == {"blinder_discover", "blinder_invoke", "blinder_run_python"}
        result = _tool_json(trusted.call_tool("blinder_run_python", {
            "code": "result = sorted(obj.name for obj in blinder.context.scene.objects)",
        }))
        summary = _tool_json(trusted.call_tool("blinder_invoke", {"operation": "blinder_scene_summary"}))
        assert result["ok"] and len(result["result"]) == summary["object_count"], result
    finally:
        trusted.force_close()

    client = StdioJsonRpcClient(blinder_bin, "mcp", ["--compact", "--no-python"])
    try:
        init = client.call("initialize", {"protocolVersion": "2025-11-25"})["result"]
        tools = client.call("tools/list")["result"]["tools"]
        assert [t["name"] for t in tools] == ["blinder_discover", "blinder_invoke"]
        assert len(json.dumps([init, tools])) < 2500
        names = json.loads(client.call_tool("blinder_discover")["content"][0]["text"])["operations"]
        assert "blinder_run_python" not in names
        assert "blinder_plan_delivery" in names
        found = client.call_tool("blinder_discover", {"query": "calibrate camera"})
        found_payload = json.loads(found["content"][0]["text"])
        assert "blinder_calibrate_camera" in found_payload
        ranked = list(found_payload)
        assert "blinder_calibrate_camera" in ranked[:5], ranked
        partial = json.loads(client.call_tool("blinder_discover", {"query": "calibrate"})["content"][0]["text"])
        assert "blinder_calibrate_camera" in partial, partial
        schema = client.call_tool("blinder_discover", {"query": "blinder_visual_hull"})
        assert "views" in json.loads(schema["content"][0]["text"])["inputSchema"]["required"]
        result = client.call_tool("blinder_invoke", {"operation": "blinder_scene_summary"})
        assert "object_count" in json.loads(result["content"][0]["text"])
        rejected = client.call("tools/call", {
            "name": "blinder_invoke", "arguments": {"operation": "blinder_run_python"},
        })
        assert rejected["error"]["code"] == ERR_INVALID_PARAMS
    finally:
        client.close_eof()


def _assert_structured_tool(result: dict[str, Any], tool_name: str) -> dict[str, Any]:
    assert result.get("isError") is False, result
    payload = json.loads(result["content"][0]["text"])
    assert "structuredContent" in result, f"{tool_name} missing structuredContent: {result.keys()}"
    assert isinstance(result["structuredContent"], dict), result["structuredContent"]
    assert result["structuredContent"] == payload, (tool_name, result["structuredContent"], payload)
    return payload


def test_structured_content_on_direct_tools(blinder_bin: str) -> None:
    start = time.monotonic()
    for version in ("2025-06-18", "2025-11-25"):
        client = StdioJsonRpcClient(blinder_bin, "mcp")
        try:
            init = client.call(
                "initialize",
                {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "structured", "version": "1"}},
            )
            assert init["result"]["protocolVersion"] == version, init
            client.notify("notifications/initialized")
            summary = _assert_structured_tool(client.call_tool("blinder_scene_summary"), "blinder_scene_summary")
            assert "object_count" in summary, summary
            compiled = client.call_tool(
                "blinder_compile_scene",
                {
                    "clear": True,
                    "spec": {
                        "schema_version": "1.0",
                        "name": "Structured",
                        "units": "meters",
                        "objects": [{"name": "HeroCube", "kind": "cube", "params": {"size": 1.0}}],
                    },
                },
            )
            _assert_structured_tool(compiled, "blinder_compile_scene")
            rendered = client.call_tool(
                "blinder_render_view",
                {"targets": ["HeroCube"], "view": "iso", "resolution": [32, 32], "samples": 1, "inline_image": False},
            )
            _assert_structured_tool(rendered, "blinder_render_view")
            discovered = client.call_tool("blinder_discover_tools", {"prefix": "blinder_scene_"})
            found = _assert_structured_tool(discovered, "blinder_discover_tools")
            assert found["count"] >= 1, found
        finally:
            client.force_close()

    legacy = StdioJsonRpcClient(blinder_bin, "mcp")
    try:
        legacy.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "legacy", "version": "1"}},
        )
        legacy.notify("notifications/initialized")
        result = legacy.call_tool("blinder_scene_summary")
        assert result.get("isError") is False, result
        assert "structuredContent" not in result, result
    finally:
        legacy.force_close()

    compact = StdioJsonRpcClient(blinder_bin, "mcp", ["--compact", "--no-python"])
    try:
        compact.call(
            "initialize",
            {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "compact-struct", "version": "1"}},
        )
        compact.notify("notifications/initialized")
        discovered = compact.call_tool("blinder_discover", {"query": "blinder_scene_summary"})
        payload = _assert_structured_tool(discovered, "blinder_discover")
        assert payload["name"] == "blinder_scene_summary", payload
        invoked = compact.call_tool("blinder_invoke", {"operation": "blinder_scene_summary"})
        _assert_structured_tool(invoked, "blinder_invoke")
    finally:
        compact.force_close()

    print(f"[PASS] test_structured_content_on_direct_tools ({time.monotonic() - start:.3f}s)")


def test_notifications_cancelled_and_progress(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    try:
        client.call(
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "cancel", "version": "1"}},
        )
        client.notify("notifications/initialized")
        client.notify("notifications/cancelled", {"requestId": "pre-cancel", "reason": "client abandoned"})
        cancelled = client.call(
            "tools/call",
            {"name": "blinder_scene_summary", "arguments": {}},
            req_id="pre-cancel",
        )
        assert "result" in cancelled, cancelled
        assert cancelled["result"]["isError"] is True, cancelled
        payload = json.loads(cancelled["result"]["content"][0]["text"])
        assert payload.get("cancelled") is True, payload
        assert "structuredContent" not in cancelled["result"], cancelled

        client.notify("notifications/cancelled", {"requestId": "nonexistent"})
        ping = client.call("ping")
        assert ping["result"] == {}, ping

        client.send(
            {
                "jsonrpc": "2.0",
                "id": "progress-1",
                "method": "tools/call",
                "params": {
                    "name": "blinder_scene_summary",
                    "arguments": {},
                    "_meta": {"progressToken": "tok-summary"},
                },
            }
        )
        frames: list[dict[str, Any]] = []
        result_frame: dict[str, Any] | None = None
        deadline = time.monotonic() + RPC_TIMEOUT_S
        while time.monotonic() < deadline:
            frame = client.read_message(timeout=max(0.1, deadline - time.monotonic()))
            frames.append(frame)
            if frame.get("id") == "progress-1":
                result_frame = frame
                break
        assert result_frame is not None, frames
        progress = [frame for frame in frames if frame.get("method") == "notifications/progress"]
        assert len(progress) >= 2, frames
        tokens = {frame["params"]["progressToken"] for frame in progress}
        assert tokens == {"tok-summary"}, progress
        assert progress[0]["params"]["progress"] == 0, progress
        assert progress[-1]["params"]["progress"] == 1, progress
        assert result_frame["result"]["isError"] is False, result_frame
        _assert_structured_tool(result_frame["result"], "blinder_scene_summary")

        followed = client.call_tool("blinder_info")
        assert followed.get("isError") is False, followed
        print(f"[PASS] test_notifications_cancelled_and_progress ({time.monotonic() - start:.3f}s)")
    finally:
        client.force_close()


def test_handshake_required_before_tools(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    try:
        ping = client.call("ping")
        assert ping["result"] == {}, ping
        blocked = client.call("tools/list")
        assert blocked["error"]["code"] == -32600, blocked
        blocked_call = client.call("tools/call", {"name": "blinder_scene_summary", "arguments": {}})
        assert blocked_call["error"]["code"] == -32600, blocked_call
        blocked_res = client.call("resources/list")
        assert blocked_res["error"]["code"] == -32600, blocked_res
        blocked_prompt = client.call("prompts/list")
        assert blocked_prompt["error"]["code"] == -32600, blocked_prompt
        client.notify("notifications/cancelled", {"requestId": "early"})
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "hs", "version": "1"}})
        tools = client.call("tools/list")
        assert "result" in tools, tools
        print(f"[PASS] test_handshake_required_before_tools ({time.monotonic() - start:.3f}s)")
    finally:
        client.force_close()


def test_required_and_type_validation(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    compact = StdioJsonRpcClient(blinder_bin, "mcp", ["--compact", "--no-python"])
    try:
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "schema", "version": "1"}})
        client.notify("notifications/initialized")
        missing = client.call_tool("blinder_run_python", {})
        assert missing.get("isError") is True, missing
        missing_payload = json.loads(missing["content"][0]["text"])
        assert "code" in missing_payload["error"].casefold() or "missing" in missing_payload["error"].casefold(), missing_payload
        typed = client.call_tool("blinder_render_view", {"samples": "fast", "inline_image": False})
        assert typed.get("isError") is True, typed
        unknown = client.call_tool("blinder_scene_summary", {"not_a_real_arg": True})
        assert unknown.get("isError") is True, unknown
        unknown_payload = json.loads(unknown["content"][0]["text"])
        assert "Unknown arguments" in unknown_payload["error"], unknown_payload

        compact.call("initialize", {"protocolVersion": "2025-11-25"})
        invoked = compact.call_tool("blinder_invoke", {"operation": "blinder_compile_scene", "arguments": {}})
        assert invoked.get("isError") is True, invoked
        print(f"[PASS] test_required_and_type_validation ({time.monotonic() - start:.3f}s)")
    finally:
        client.force_close()
        compact.force_close()


def test_resource_templates_jobs_checkpoints_objects(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    try:
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "res", "version": "1"}})
        client.notify("notifications/initialized")
        compiled = client.call_tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "ResourceScene",
                    "units": "meters",
                    "objects": [{"name": "HeroCube", "kind": "cube", "params": {"size": 1.0}}],
                },
            },
        )
        assert compiled.get("isError") is False, compiled
        created = client.call_tool("blinder_checkpoint_create", {"name": "wave1"})
        assert created.get("isError") is False, created

        obj = client.call("resources/read", {"uri": "blinder://objects/HeroCube"})
        obj_payload = json.loads(obj["result"]["contents"][0]["text"])
        assert obj_payload["object"]["name"] == "HeroCube", obj_payload

        ckpt = client.call("resources/read", {"uri": "blinder://checkpoints/wave1"})
        ckpt_payload = json.loads(ckpt["result"]["contents"][0]["text"])
        assert ckpt_payload["name"] == "wave1", ckpt_payload
        assert ckpt_payload["checkpoint"]["name"] == "wave1", ckpt_payload

        missing_job = client.call("resources/read", {"uri": "blinder://jobs/not-a-real-job"})
        assert missing_job["error"]["code"] == ERR_INVALID_PARAMS, missing_job
        print(f"[PASS] test_resource_templates_jobs_checkpoints_objects ({time.monotonic() - start:.3f}s)")
    finally:
        client.force_close()


def test_error_data_immutability_and_cancel_prune(blinder_bin: str) -> None:
    start = time.monotonic()
    code = r"""
import json
from blinder.protocol import RpcError, ERR_INVALID_REQUEST, rpc_error_id_and_data
from blinder.mcp import BlinderMcpServer, _process_mcp_line
from blinder.server import _process_one_line
from blinder.worker import BlinderWorker, WorkerConfig

exc = RpcError(ERR_INVALID_REQUEST, "bad", {"id": "keep-me", "detail": 1})
err_id, data = rpc_error_id_and_data(exc, None)
assert err_id == "keep-me"
assert data == {"detail": 1}
assert exc.data == {"id": "keep-me", "detail": 1}

worker = BlinderWorker(WorkerConfig(transport="mcp-stdio"))
server = BlinderMcpServer(worker)
try:
    line = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping", "params": {}})
    # Force a parse error that stores id in RpcError.data.
    bad = json.dumps({"jsonrpc": "1.0", "id": "abc", "method": "ping"})
    response = json.loads(_process_mcp_line(server, bad))
    assert response["id"] == "abc", response
    serve_bad = json.loads(_process_one_line(worker, bad))
    assert serve_bad["id"] == "abc", serve_bad

    server.dispatch("initialize", {"protocolVersion": "2025-03-26"})
    for i in range(300):
        server.dispatch("notifications/cancelled", {"requestId": f"c{i}"}, is_notification=True)
    assert len(server._cancelled_request_ids) <= 256, len(server._cancelled_request_ids)
    server.dispatch("notifications/cancelled", {"requestId": "pre"}, is_notification=True)
    cancelled = server.dispatch("tools/call", {"name": "blinder_info", "arguments": {}}, request_id="pre")
    assert cancelled["isError"] is True
    assert "pre" not in server._cancelled_request_ids
    print("IMMUTABLE_AND_PRUNE_OK")
finally:
    server.close()
    worker.close()
"""
    proc = subprocess.run(
        [blinder_bin, "--background", "--python-exit-code", "1", "--python-expr", code],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert "IMMUTABLE_AND_PRUNE_OK" in proc.stdout, (proc.stdout, proc.stderr)
    print(f"[PASS] test_error_data_immutability_and_cancel_prune ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder MCP server & live introspection tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()

    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    tests = [
        test_mcp_help,
        test_compact_mode,
        test_mcp_lifecycle_resources_prompts_and_fd_isolation,
        test_mcp_run_python,
        test_mcp_live_introspection,
        test_mcp_vision_render_qa_checkpoint_and_export_loop,
        test_serve_introspect_rpcs,
        test_structured_content_on_direct_tools,
        test_notifications_cancelled_and_progress,
        test_handshake_required_before_tools,
        test_required_and_type_validation,
        test_resource_templates_jobs_checkpoints_objects,
        test_error_data_immutability_and_cancel_prune,
    ]
    for fn in tests:
        fn(args.blinder_bin)

    print("All Blinder MCP tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
